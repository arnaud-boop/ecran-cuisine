"""Courses : articles à acheter, ajoutés depuis l'écran (D-012, D-027).

La liste est un fichier Markdown du petit dépôt GitHub privé des courses, lu et écrit
par l'API GitHub (https://docs.github.com/en/rest/repos/contents, lu le 14/12/2026) :
- lecture : GET /repos/{propriétaire}/{dépôt}/contents/{fichier}, qui donne le contenu
  en Base64 et le "sha" de la version ;
- écriture : PUT sur la même adresse, avec le nouveau contenu et le "sha" de la version
  remplacée. Si le fichier a changé entre-temps (la préparation des menus le vide),
  GitHub répond 409 : on relit le fichier et on refait l'écriture.

Format du fichier, lisible par un humain et par Claude Code :

    # Courses à ajouter

    Articles ajoutés depuis l'écran de cuisine, un par ligne : date d'ajout, puis
    l'article. La préparation des menus les reprend dans la prochaine liste de
    courses, puis vide ce fichier.

    - 14/12/2026 : lait
    - 15/12/2026 : papier toilette

Une ligne "- article" sans date, écrite à la main, est aussi lue et gardée.
Le jeton GitHub est dans local/github-jeton.txt (ignoré par Git), jamais affiché.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import random
import re
import threading
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .reglages import DOSSIER_LOCAL, ReglagesCourses
from .reseau import Reponse, requete_get, requete_json

URL_DEPOT = "https://api.github.com/repos/{depot}"
URL_CONTENU = "https://api.github.com/repos/{depot}/contents/{fichier}"
VERSION_API = "2022-11-28"
FICHIER_JETON = DOSSIER_LOCAL / "github-jeton.txt"
FUSEAU = ZoneInfo("Europe/Oslo")

LONGUEUR_MAXIMUM = 80  # caractères pour un article
NB_ESSAIS = 3  # écriture : premier essai et deux nouveaux essais après un conflit
RELECTURE_MINIMUM = timedelta(seconds=20)  # relecture demandée par la page
ATTENTES_APRES_ERREUR = [timedelta(minutes=m) for m in (1, 2, 5)]

MESSAGE_REGLAGE = "Réglage manquant : la section [courses] de local/reglages.toml."
MESSAGE_JETON = "Jeton GitHub absent : lancer python3.13 ranger_jeton_github.py."
MESSAGE_JETON_REFUSE = "Jeton GitHub refusé : le recréer, puis relancer python3.13 ranger_jeton_github.py."

ENTETE_FICHIER = """# Courses à ajouter

Articles ajoutés depuis l'écran de cuisine, un par ligne : date d'ajout, puis
l'article. La préparation des menus les reprend dans la prochaine liste de
courses, puis vide ce fichier.
"""

LIGNE_ARTICLE = re.compile(r"\s*[-*]\s+(?:(\d{2}/\d{2}/\d{4})\s*:\s*)?(.*?)\s*")

journal = logging.getLogger(__name__)


class ErreurCourses(Exception):
    """Écriture ou lecture impossible. Le message s'affiche sur la page."""


class ErreurAccesGitHub(ErreurCourses):
    """Jeton absent ou refusé."""


@dataclass(frozen=True)
class Article:
    texte: str
    date: str  # "14/12/2026", ou "" pour une ligne écrite à la main sans date

    def meme_article(self, texte: str) -> bool:
        return self.texte.casefold() == texte.casefold()


def maintenant_utc() -> datetime:
    return datetime.now(timezone.utc)


# --- Format du fichier -----------------------------------------------------------------


def lire_articles(contenu: str) -> list[Article]:
    """Articles du fichier, dans l'ordre. Les autres lignes (titre, texte) sont ignorées."""
    articles = []
    for ligne in contenu.splitlines():
        trouve = LIGNE_ARTICLE.fullmatch(ligne)
        if trouve and trouve.group(2):
            articles.append(Article(trouve.group(2), trouve.group(1) or ""))
    return articles


def ecrire_articles(articles: list[Article]) -> str:
    lignes = [f"- {a.date} : {a.texte}" if a.date else f"- {a.texte}" for a in articles]
    corps = "\n".join(lignes)
    return f"{ENTETE_FICHIER}\n{corps}\n" if lignes else ENTETE_FICHIER


def nettoyer_article(texte: object) -> str:
    """Article tapé sur l'écran : une ligne, sans espaces en trop. Lève ErreurCourses."""
    if not isinstance(texte, str):
        raise ErreurCourses("Article manquant.")
    propre = " ".join(texte.split())
    if not propre:
        raise ErreurCourses("Article vide : tape d'abord ce qu'il faut acheter.")
    if len(propre) > LONGUEUR_MAXIMUM:
        raise ErreurCourses(f"Article trop long ({LONGUEUR_MAXIMUM} caractères au plus).")
    return propre


# --- Jeton -----------------------------------------------------------------------------


def lire_jeton(chemin: Path = FICHIER_JETON) -> str:
    try:
        jeton = chemin.read_text(encoding="utf-8").strip()
    except OSError as erreur:
        raise ErreurAccesGitHub(MESSAGE_JETON) from erreur
    if not jeton:
        raise ErreurAccesGitHub(MESSAGE_JETON)
    return jeton


def enregistrer_jeton(jeton: str, chemin: Path = FICHIER_JETON) -> None:
    """Écrit le jeton, lisible par le seul utilisateur du Mac (0600)."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = chemin.with_name(chemin.name + ".tmp")
    descripteur = os.open(temporaire, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descripteur, "w", encoding="utf-8") as fichier:
        fichier.write(jeton.strip() + "\n")
    os.replace(temporaire, chemin)
    os.chmod(chemin, 0o600)


def entetes_github(jeton: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {jeton}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": VERSION_API,
        "User-Agent": "ecran-cuisine",
    }


# --- Service ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Version:
    sha: str | None  # None : le fichier n'existe pas encore
    articles: list[Article]


class ServiceCourses:
    """Lit et écrit la liste des courses. Une seule écriture à la fois."""

    def __init__(
        self,
        reglages: ReglagesCourses,
        fichier_jeton: Path = FICHIER_JETON,
        requete_get: Callable[[str, dict[str, str]], Reponse] = requete_get,
        requete_json: Callable[[str, str, dict[str, str], object], Reponse] = requete_json,
        horloge: Callable[[], datetime] = maintenant_utc,
    ) -> None:
        self.reglages = reglages
        self._fichier_jeton = fichier_jeton
        self._get = requete_get
        self._json = requete_json
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._verrou_ecriture = threading.Lock()
        self._arret = threading.Event()

        self._articles: list[Article] | None = None
        self._lu_a: datetime | None = None
        self._erreur: str | None = None
        self._acces_refuse = False
        self._nb_erreurs = 0
        self._prochaine: datetime | None = None

    def url(self) -> str:
        chemin = URL_CONTENU.format(
            depot=self.reglages.depot, fichier=urllib.parse.quote(self.reglages.fichier)
        )
        if self.reglages.branche:
            chemin += "?" + urllib.parse.urlencode({"ref": self.reglages.branche})
        return chemin

    # Boucle de fond : relecture régulière, pour voir la liste vidée par les menus

    def demarrer(self) -> None:
        if not self.reglages.configure:
            journal.warning(MESSAGE_REGLAGE)
            return
        threading.Thread(target=self._boucle, name="courses", daemon=True).start()

    def arreter(self) -> None:
        self._arret.set()

    def _boucle(self) -> None:
        while not self._arret.is_set():
            self.actualiser()
            with self._verrou:
                prochaine = self._prochaine
            attente = 60.0 if prochaine is None else (prochaine - self._horloge()).total_seconds()
            self._arret.wait(min(max(attente, 1.0), 300.0) + random.uniform(0.0, 5.0))

    def actualiser(self, forcer: bool = False) -> bool:
        """Relit la liste si c'est l'heure (ou si forcer, au plus toutes les 20 secondes)."""
        if not self.reglages.configure:
            return False
        maintenant = self._horloge()
        with self._verrou:
            if forcer:
                if self._lu_a is not None and maintenant - self._lu_a < RELECTURE_MINIMUM and not self._erreur:
                    return False
            elif self._prochaine is not None and maintenant < self._prochaine:
                return False
        try:
            version = self._lire()
        except ErreurCourses as erreur:
            self._noter_erreur(str(erreur), maintenant, isinstance(erreur, ErreurAccesGitHub))
            return True
        self._noter_lecture(version.articles, maintenant)
        return True

    # Lecture et écriture sur GitHub

    def verifier_acces(self) -> str:
        """Vérifie que le jeton ouvre le dépôt. Rend "privé" ou "public". Lève ErreurCourses."""
        jeton = lire_jeton(self._fichier_jeton)
        try:
            reponse = self._get(URL_DEPOT.format(depot=self.reglages.depot), entetes_github(jeton))
        except (OSError, ValueError) as erreur:
            raise ErreurCourses("GitHub ne répond pas.") from erreur
        if reponse.statut in (401, 403):
            raise ErreurAccesGitHub(MESSAGE_JETON_REFUSE)
        if reponse.statut == 404:
            raise ErreurCourses(
                "Dépôt introuvable avec ce jeton : vérifier le nom du dépôt et le choix du dépôt "
                "dans le jeton."
            )
        if reponse.statut != 200:
            raise ErreurCourses(f"GitHub a répondu {reponse.statut}.")
        try:
            return "privé" if json.loads(reponse.corps)["private"] else "public"
        except (ValueError, KeyError, TypeError) as erreur:
            raise ErreurCourses("Réponse de GitHub illisible.") from erreur

    def _lire(self) -> Version:
        """Lève ErreurCourses (ou ErreurAccesGitHub)."""
        jeton = lire_jeton(self._fichier_jeton)
        try:
            reponse = self._get(self.url(), entetes_github(jeton))
        except (OSError, ValueError) as erreur:
            journal.warning("GitHub injoignable (courses) : %s", erreur)
            raise ErreurCourses("GitHub ne répond pas.") from erreur
        if reponse.statut == 404:
            # Pas encore de fichier : il sera créé au premier article. Un dépôt inconnu
            # répond aussi 404 : l'écriture le dira alors.
            return Version(None, [])
        if reponse.statut in (401, 403):
            journal.warning("Courses : GitHub refuse la lecture (%s).", reponse.statut)
            raise ErreurAccesGitHub(MESSAGE_JETON_REFUSE)
        if reponse.statut != 200:
            journal.warning("Courses : GitHub a répondu %s.", reponse.statut)
            raise ErreurCourses(f"GitHub a répondu {reponse.statut}.")
        try:
            donnees = json.loads(reponse.corps)
            contenu = base64.b64decode(donnees["content"]).decode("utf-8")
            return Version(str(donnees["sha"]), lire_articles(contenu))
        except (ValueError, KeyError, TypeError) as erreur:
            journal.warning("Courses : réponse de GitHub illisible : %s", erreur)
            raise ErreurCourses("Réponse de GitHub illisible.") from erreur

    def _ecrire(self, articles: list[Article], sha: str | None, message: str) -> int:
        """Rend le code de GitHub : 200 ou 201 si c'est écrit, 409 si le fichier a changé."""
        jeton = lire_jeton(self._fichier_jeton)
        corps: dict[str, str] = {
            "message": message,
            "content": base64.b64encode(ecrire_articles(articles).encode("utf-8")).decode("ascii"),
        }
        if sha:
            corps["sha"] = sha
        if self.reglages.branche:
            corps["branch"] = self.reglages.branche
        url = URL_CONTENU.format(depot=self.reglages.depot, fichier=urllib.parse.quote(self.reglages.fichier))
        try:
            reponse = self._json("PUT", url, entetes_github(jeton), corps)
        except (OSError, ValueError) as erreur:
            journal.warning("GitHub injoignable (courses, écriture) : %s", erreur)
            raise ErreurCourses("GitHub ne répond pas : rien n'a changé. Réessaie.") from erreur
        if reponse.statut in (401, 403):
            raise ErreurAccesGitHub(MESSAGE_JETON_REFUSE)
        if reponse.statut == 404:
            raise ErreurCourses("Dépôt des courses introuvable : vérifier [courses] et le jeton.")
        return reponse.statut

    def _modifier(self, changement: Callable[[list[Article]], tuple[list[Article], str] | None]) -> str | None:
        """Relit, applique le changement, écrit. Recommence si le fichier a changé (409)."""
        with self._verrou_ecriture:
            for essai in range(NB_ESSAIS):
                version = self._lire()
                resultat = changement(list(version.articles))
                if resultat is None:
                    self._noter_lecture(version.articles, self._horloge())
                    return None  # rien à écrire
                articles, message = resultat
                statut = self._ecrire(articles, version.sha, message)
                if statut in (200, 201):
                    self._noter_lecture(articles, self._horloge())
                    return message
                if statut in (409, 422):
                    journal.info("Courses : le fichier a changé (code %s), nouvel essai.", statut)
                    continue
                journal.warning("Courses : GitHub a répondu %s à l'écriture.", statut)
                raise ErreurCourses(f"GitHub a répondu {statut} : rien n'a changé. Réessaie.")
        raise ErreurCourses("La liste a changé plusieurs fois pendant l'écriture. Réessaie.")

    def ajouter(self, texte: object) -> dict:
        """Ajoute un article à la liste. Rend l'état pour la page, avec un message."""
        article = nettoyer_article(texte)
        aujourd_hui = self._horloge().astimezone(FUSEAU).strftime("%d/%m/%Y")

        def changement(articles: list[Article]) -> tuple[list[Article], str] | None:
            if any(a.meme_article(article) for a in articles):
                return None
            return articles + [Article(article, aujourd_hui)], f'Écran de cuisine : ajout de "{article}"'

        ecrit = self._modifier(changement)
        message = f"Ajouté : {article}." if ecrit else f"{article} est déjà dans la liste."
        return {**self.etat_pour_la_page(), "ok": True, "annonce": message}

    def lire_liste(self) -> list[Article]:
        """Lit la liste sur GitHub, sans cache. Lève ErreurCourses."""
        version = self._lire()
        self._noter_lecture(version.articles, self._horloge())
        return version.articles

    def retirer_lus(self, lus: list[Article]) -> int:
        """Retire les articles lus, chacun une fois, et garde tous les autres.

        Un article ajouté depuis l'écran après la lecture n'est pas dans "lus" : il
        reste. Relit le sha juste avant d'écrire et recommence après un 409. Rend le
        nombre d'articles retirés.
        """
        retires = {"nombre": 0}

        def changement(articles: list[Article]) -> tuple[list[Article], str] | None:
            restants = list(articles)
            nombre = 0
            for lu in lus:
                for position, existant in enumerate(restants):
                    if existant.meme_article(lu.texte) and existant.date == lu.date:
                        del restants[position]
                        nombre += 1
                        break
            retires["nombre"] = nombre
            if nombre == 0:
                return None
            return restants, f"Préparation des menus : {nombre} article(s) repris"

        self._modifier(changement)
        return retires["nombre"]

    def retirer(self, texte: object, date: object) -> dict:
        """Retire un article de la liste (le premier qui a ce texte et cette date)."""
        article = nettoyer_article(texte)
        date = date if isinstance(date, str) else ""

        def changement(articles: list[Article]) -> tuple[list[Article], str] | None:
            for position, existant in enumerate(articles):
                if existant.meme_article(article) and existant.date == date:
                    reste = articles[:position] + articles[position + 1 :]
                    return reste, f'Écran de cuisine : retrait de "{existant.texte}"'
            return None  # déjà retiré, par exemple par la préparation des menus

        self._modifier(changement)
        return {**self.etat_pour_la_page(), "ok": True, "annonce": f"Retiré : {article}."}

    # État

    def _noter_lecture(self, articles: list[Article], moment: datetime) -> None:
        with self._verrou:
            self._articles = list(articles)
            self._lu_a = moment
            self._erreur = None
            self._acces_refuse = False
            self._nb_erreurs = 0
            self._prochaine = moment + timedelta(minutes=self.reglages.intervalle)

    def _noter_erreur(self, message: str, moment: datetime, acces_refuse: bool) -> None:
        with self._verrou:
            attente = ATTENTES_APRES_ERREUR[min(self._nb_erreurs, len(ATTENTES_APRES_ERREUR) - 1)]
            self._erreur = message
            self._acces_refuse = acces_refuse
            self._nb_erreurs += 1
            self._prochaine = moment + attente

    def etat_pour_la_page(self) -> dict:
        with self._verrou:
            articles = self._articles
            erreur = self._erreur
            acces_refuse = self._acces_refuse
            lu_a = self._lu_a
        if not self.reglages.configure:
            return {"etat": "reglage", "message": MESSAGE_REGLAGE, "articles": []}
        liste = [{"texte": a.texte, "date": a.date} for a in articles or []]
        if articles is None:
            etat = "reglage" if acces_refuse else ("indisponible" if erreur else "attente")
            return {"etat": etat, "message": erreur or "Lecture de la liste…", "articles": []}
        heure = lu_a.astimezone(FUSEAU).strftime("%H:%M") if lu_a else "?"
        if erreur:
            etat = "reglage" if acces_refuse else "ancienne"
            return {"etat": etat, "message": f"{erreur} Liste lue à {heure}.", "articles": liste}
        return {"etat": "ok", "message": f"Liste lue à {heure}.", "articles": liste}
