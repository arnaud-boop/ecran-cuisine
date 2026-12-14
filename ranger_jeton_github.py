#!/usr/bin/env python3
"""Range une fois le jeton GitHub des courses dans local/github-jeton.txt.

    python3.13 ranger_jeton_github.py

À lancer dans l'application Terminal. Le jeton se colle dans la question posée :
rien ne s'affiche pendant la saisie, et le jeton n'apparaît dans aucune commande.
Le script vérifie ensuite qu'il peut lire le dépôt des courses réglé dans
local/reglages.toml, section [courses]. Il n'affiche jamais le jeton.
"""

import sys

if sys.version_info < (3, 13):
    sys.exit("Python 3.13 ou plus récent est nécessaire.")

import getpass

from ecran.courses import FICHIER_JETON, ErreurCourses, ServiceCourses, enregistrer_jeton
from ecran.reglages import ErreurReglages, lire


def main() -> int:
    try:
        reglages = lire().courses
    except ErreurReglages as erreur:
        print(erreur)
        return 1
    if not reglages.configure:
        print("Réglage manquant : la section [courses] de local/reglages.toml.")
        return 1

    jeton = getpass.getpass("Colle le jeton GitHub (rien ne s'affiche), puis appuie sur Entrée : ").strip()
    if not jeton.startswith("github_pat_"):
        print("Ce n'est pas un jeton fine-grained (il commence par github_pat_). Rien n'est enregistré.")
        return 1
    enregistrer_jeton(jeton)
    print(f"Jeton enregistré dans local/{FICHIER_JETON.name}.")

    service = ServiceCourses(reglages)
    try:
        visibilite = service.verifier_acces()
    except ErreurCourses as erreur:
        print("Vérification :", erreur)
        return 1
    print(f"Le jeton ouvre le dépôt {reglages.depot} ({visibilite}).")
    if visibilite != "privé":
        print("Attention : ce dépôt est public. Passe-le en privé sur github.com (Settings).")
    print("L'écriture sera vérifiée au premier article ajouté depuis l'écran.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
