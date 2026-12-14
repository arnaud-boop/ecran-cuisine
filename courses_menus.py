#!/usr/bin/env python3
"""Reprendre la liste des courses de l'écran pendant la préparation des menus (D-028).

    python3.13 courses_menus.py lire
        Affiche les articles ajoutés depuis l'écran, un par ligne, et note sur ce Mac
        lesquels ont été lus (local/cache/courses-lues.json).

    python3.13 courses_menus.py retirer
        Retire de la liste les articles notés par "lire", et seulement eux. Un article
        ajouté depuis l'écran après "lire" reste dans la liste. Le fichier est relu
        juste avant l'écriture (sha), avec un nouvel essai si GitHub répond 409.

À lancer dans le Terminal du Mac, depuis le dossier du projet. La commande utilise le
jeton de local/github-jeton.txt et ne l'affiche jamais. Les articles vont sur la
sortie standard ; les messages vont sur la sortie d'erreur.
"""

import sys

if sys.version_info < (3, 13):
    sys.exit("Python 3.13 ou plus récent est nécessaire.")

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ecran.courses import Article, ErreurCourses, ServiceCourses
from ecran.reglages import ErreurReglages, lire

FICHIER_LUS = Path(__file__).resolve().parent / "local" / "cache" / "courses-lues.json"
DUREE_MAXIMUM = timedelta(hours=48)  # au-delà, la lecture est trop ancienne : relancer "lire"

USAGE = "Usage : python3.13 courses_menus.py lire | retirer"


def message(texte: str) -> None:
    print(texte, file=sys.stderr)


def lire_liste(service: ServiceCourses, fichier_lus: Path, maintenant: datetime) -> int:
    articles = service.lire_liste()
    fichier_lus.parent.mkdir(parents=True, exist_ok=True)
    contenu = {
        "depot": service.reglages.depot,
        "lu_a": maintenant.isoformat(),
        "articles": [{"texte": a.texte, "date": a.date} for a in articles],
    }
    temporaire = fichier_lus.with_name(fichier_lus.name + ".tmp")
    temporaire.write_text(json.dumps(contenu, ensure_ascii=False), encoding="utf-8")
    os.replace(temporaire, fichier_lus)
    for article in articles:
        print(article.texte)
    if articles:
        message(
            f"{len(articles)} article(s) lu(s). Après les avoir repris dans la liste de la "
            "semaine : python3.13 courses_menus.py retirer"
        )
    else:
        message("La liste de l'écran est vide.")
    return 0


def retirer_lus(service: ServiceCourses, fichier_lus: Path, maintenant: datetime) -> int:
    try:
        contenu = json.loads(fichier_lus.read_text(encoding="utf-8"))
        lu_a = datetime.fromisoformat(contenu["lu_a"])
        lus = [Article(str(a["texte"]), str(a["date"])) for a in contenu["articles"]]
        depot = contenu["depot"]
    except (OSError, ValueError, KeyError, TypeError):
        message("Aucune lecture notée : lancer d'abord python3.13 courses_menus.py lire. Rien n'est retiré.")
        return 1
    if depot != service.reglages.depot or maintenant - lu_a > DUREE_MAXIMUM:
        message("La lecture notée est trop ancienne : relancer python3.13 courses_menus.py lire. Rien n'est retiré.")
        return 1
    if not lus:
        fichier_lus.unlink(missing_ok=True)
        message("Aucun article lu : rien à retirer.")
        return 0
    nombre = service.retirer_lus(lus)
    fichier_lus.unlink(missing_ok=True)
    restants = len(service.etat_pour_la_page()["articles"])
    message(f"{nombre} article(s) retiré(s) de la liste de l'écran. {restants} article(s) ajouté(s) entre-temps restent.")
    return 0


def main(
    arguments: list[str],
    service: ServiceCourses | None = None,
    fichier_lus: Path = FICHIER_LUS,
    maintenant: datetime | None = None,
) -> int:
    if len(arguments) != 1 or arguments[0] not in ("lire", "retirer"):
        message(USAGE)
        return 2
    if service is None:
        try:
            reglages = lire().courses
        except ErreurReglages as erreur:
            message(str(erreur))
            return 1
        if not reglages.configure:
            message("Réglage manquant : la section [courses] de local/reglages.toml.")
            return 1
        service = ServiceCourses(reglages)
    maintenant = maintenant or datetime.now(timezone.utc)
    try:
        if arguments[0] == "lire":
            return lire_liste(service, fichier_lus, maintenant)
        return retirer_lus(service, fichier_lus, maintenant)
    except ErreurCourses as erreur:
        message(str(erreur) if arguments[0] == "lire" else f"{erreur} Rien n'est retiré.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
