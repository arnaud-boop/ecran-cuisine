#!/usr/bin/env python3
"""Lance l'écran de cuisine.

    python3 serveur.py            démarre le serveur sur http://127.0.0.1:<port>
    python3 serveur.py --ouvrir   démarre le serveur et ouvre la page dans Chrome (Mac)

Les réglages sont lus dans local/reglages.toml (modèle : reglages.exemple.toml).
Ctrl+C arrête le serveur.
"""

import sys

if sys.version_info < (3, 13):
    sys.exit("Python 3.13 ou plus récent est nécessaire.")

import argparse
import logging
import subprocess
import threading

from ecran.agenda import ServiceAgenda
from ecran.courses import ServiceCourses
from ecran.meteo import ServiceMeteo
from ecran.reglages import ErreurReglages, lire
from ecran.repas import ServiceRepas
from ecran.serveur_web import ADRESSE, ServeurEcran
from ecran.soleil import Soleil
from ecran.transports import ServiceTransports
from ecran.veille import Ecran, creer_retroeclairage


def ouvrir_dans_le_navigateur(url: str) -> None:
    """Sur le Mac : Chrome s'il est installé, sinon le navigateur par défaut."""
    if sys.platform != "darwin":
        return
    if subprocess.run(["open", "-a", "Google Chrome", url], capture_output=True).returncode != 0:
        subprocess.run(["open", url], capture_output=True)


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

    meteo = ServiceMeteo(reglages.meteo, fichier_cache=reglages.dossier_cache / "meteo.json")
    transports = ServiceTransports(reglages.transports)
    repas = ServiceRepas(reglages.repas, fichier_cache=reglages.dossier_cache / "repas.json")
    agenda = ServiceAgenda(reglages.agenda, fichier_cache=reglages.dossier_cache / "agenda.json")
    # Éteint, l'écran arrête seulement les lectures d'Entur (D-019).
    ecran = Ecran(creer_retroeclairage(reglages.retroeclairage), [transports])
    courses = ServiceCourses(reglages.courses)
    # Jour et nuit selon le soleil (D-038), au point de la météo.
    soleil = Soleil(reglages.meteo.latitude, reglages.meteo.longitude)
    try:
        serveur = ServeurEcran(reglages.port, meteo, transports, repas, agenda, ecran, courses, soleil)
    except OSError as erreur:
        print(f"Le port {reglages.port} est déjà pris ? ({erreur})", file=sys.stderr)
        return 1

    url = f"http://{ADRESSE}:{serveur.port}"
    print(f"Écran de cuisine : {url}  (Ctrl+C pour arrêter)", flush=True)
    meteo.demarrer()
    transports.demarrer()
    repas.demarrer()
    agenda.demarrer()
    courses.demarrer()
    if arguments.ouvrir:
        threading.Thread(target=ouvrir_dans_le_navigateur, args=(url,), daemon=True).start()

    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt du serveur.")
    finally:
        meteo.arreter()
        transports.arreter()
        repas.arreter()
        agenda.arreter()
        courses.arreter()
        serveur.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
