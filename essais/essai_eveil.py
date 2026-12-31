"""Essai réel du blocage de la veille (4o), sur la machine Windows de GitHub (workflow
essai-windows).

powercfg /requests liste les programmes qui empêchent la veille de l'écran (DISPLAY) et du
système (SYSTEM). On vérifie que la demande de Tavla y apparaît pendant qu'un minuteur
tourne, et qu'elle disparaît quand il n'y en a plus. On note aussi, pour information, si une
demande est liée au fil qui l'a faite (un autre fil peut-il la retirer ? disparaît-elle avec
son fil ?). Affiche un résumé ; code 1 si un point manque. Il faut les droits
d'administrateur (machine de GitHub).

    python essais/essai_eveil.py
"""

import ctypes
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ecran.eveil import ES_CONTINUOUS, EveilWindows  # noqa: E402
from ecran.minuteurs import ServiceMinuteurs  # noqa: E402

ATTENTE_S = 1.0


def demandes() -> dict[str, list[str]]:
    """Les sections de powercfg /requests (DISPLAY, SYSTEM...) et leurs lignes."""
    sortie = subprocess.run(["powercfg", "/requests"], capture_output=True, text=True, check=True).stdout
    sections: dict[str, list[str]] = {}
    courante = None
    for ligne in (l.strip() for l in sortie.splitlines()):
        if ligne.endswith(":") and ligne[:-1].isupper():
            courante = ligne[:-1]
            sections[courante] = []
        elif ligne and courante and ligne != "None.":
            sections[courante].append(ligne)
    return sections


def python_bloque() -> tuple[bool, bool]:
    """(écran, système) : Python est-il dans DISPLAY, dans SYSTEM ?"""
    lu = demandes()
    dans = lambda section: any("python" in ligne.lower() for ligne in lu.get(section, []))
    return dans("DISPLAY"), dans("SYSTEM")


def main() -> int:
    manques = []

    def verifier(nom: str, ok: bool, detail: str = "") -> None:
        print(f"{'OK  ' if ok else 'MANQUE'} {nom}{' : ' + detail if detail else ''}", flush=True)
        if not ok:
            manques.append(nom)

    verifier("rien avant", python_bloque() == (False, False), str(python_bloque()))

    # 1. Le service des minuteurs : son fil demande, puis retire.
    service = ServiceMinuteurs(EveilWindows(), [])
    service.demarrer()
    service.lancer(180)
    time.sleep(ATTENTE_S)
    verifier("minuteur lancé : écran et système gardés", python_bloque() == (True, True), str(python_bloque()))
    identifiant = service.etat()["minuteurs"][0]["id"]
    service.arreter_minuteur(identifiant)
    time.sleep(ATTENTE_S)
    verifier("minuteur arrêté : veille normale", python_bloque() == (False, False), str(python_bloque()))
    service.lancer(720)
    time.sleep(ATTENTE_S)
    service.arreter()
    verifier("Tavla fermée avec un minuteur : veille normale", python_bloque() == (False, False), str(python_bloque()))

    # 2. Pour information : la demande est-elle liée au fil qui la fait ?
    pose, fin = threading.Event(), threading.Event()

    def poser() -> None:
        EveilWindows().regler(True)
        pose.set()
        fin.wait(10)

    fil = threading.Thread(target=poser)
    fil.start()
    pose.wait(5)
    time.sleep(ATTENTE_S)
    print(f"INFO demande faite par un autre fil : {python_bloque()} (écran, système)", flush=True)
    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint32(ES_CONTINUOUS))  # retirée d'ici
    time.sleep(ATTENTE_S)
    print(f"INFO retirée par un autre fil que le sien : {python_bloque()}", flush=True)
    fin.set()
    fil.join()
    time.sleep(ATTENTE_S)
    print(f"INFO après la fin du fil qui l'a faite : {python_bloque()}", flush=True)

    print("Résumé :", "tout est bon" if not manques else f"manque {', '.join(manques)}", flush=True)
    return 1 if manques else 0


if __name__ == "__main__":
    sys.exit(main())
