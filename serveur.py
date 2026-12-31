#!/usr/bin/env python3
"""Lance l'écran de cuisine.

    python3 serveur.py            démarre le serveur sur http://127.0.0.1:<port>
    python3 serveur.py --ouvrir   démarre le serveur et ouvre la page dans Chrome (Mac)

L'application, avec sa propre fenêtre, est tavla.py (D-045). serveur.py n'a besoin d'aucun
paquet.

Les réglages sont lus dans local/reglages.toml (modèle : reglages.exemple.toml).
Ctrl+C arrête le serveur.
"""

import sys

if sys.version_info < (3, 13):
    sys.exit("Python 3.13 ou plus récent est nécessaire.")

import argparse
import logging
import signal
import subprocess
import threading

from ecran.application import Application
from ecran.reglages import ErreurReglages, lire


def ouvrir_dans_le_navigateur(url: str) -> None:
    """Sur le Mac : Chrome s'il est installé, sinon le navigateur par défaut."""
    if sys.platform != "darwin":
        return
    if subprocess.run(["open", "-a", "Google Chrome", url], capture_output=True).returncode != 0:
        subprocess.run(["open", url], capture_output=True)


def arret_demande(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description="Serveur local de l'écran de cuisine.")
    parser.add_argument("--ouvrir", action="store_true", help="ouvre la page dans le navigateur")
    parser.add_argument("--detail", action="store_true", help="journal détaillé")
    arguments = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if arguments.detail else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    try:
        reglages = lire()
    except ErreurReglages as erreur:
        print(erreur, file=sys.stderr)
        return 1

    try:
        application = Application(reglages)
    except OSError as erreur:
        print(f"Le port {reglages.port} est déjà pris ? ({erreur})", file=sys.stderr)
        return 1

    url = application.url
    print(f"Écran de cuisine : {url}  (Ctrl+C pour arrêter)", flush=True)
    application.demarrer()
    if arguments.ouvrir:
        threading.Thread(target=ouvrir_dans_le_navigateur, args=(url,), daemon=True).start()

    # Fenêtre du Terminal fermée (SIGHUP), arrêt demandé (SIGTERM) ou Ctrl+Pause sous
    # Windows (SIGBREAK) : même arrêt qu'avec Ctrl+C, pour que les services s'arrêtent
    # proprement (la veille revient à la normale si un minuteur tournait). Sous Windows,
    # fermer la fenêtre de la console arrête Python sans ce passage.
    for nom in ("SIGHUP", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, nom):
            signal.signal(getattr(signal, nom), arret_demande)

    try:
        application.servir()
    except KeyboardInterrupt:
        print("\nArrêt du serveur.")
    finally:
        application.arreter()
    return 0


if __name__ == "__main__":
    sys.exit(main())
