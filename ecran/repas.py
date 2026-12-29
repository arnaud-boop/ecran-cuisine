"""Repas : menu de la semaine et fiches recettes du dépôt cuisine, en lecture seule.

Les fichiers Markdown sont lus sur raw.githubusercontent.com, sans jeton :
- le menu : content/index.md, un tableau | Jour | Plat | Temps | ;
- les fiches : content/recettes/<slug>.md, un en-tête YAML plat puis des sections.

Dans le tableau du menu, la case Plat contient un lien [[recettes/<slug>\\|Titre]] :
la barre verticale y est échappée ("\\|"), il faut donc la traiter avant de découper
la ligne sur "|".

Chaque lecture envoie If-None-Match avec l'ETag précédent : GitHub répond 304 si le
fichier n'a pas changé. Les derniers fichiers reçus sont gardés dans local/cache/ et
restent affichés quand GitHub ne répond pas.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import threading
import urllib.parse
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from . import NOM_APPLICATION, VERSION
from .reglages import ReglagesRepas
from .reseau import Reponse, requete_get

URL_BRUTE = "https://raw.githubusercontent.com/{depot}/{branche}/{chemin}"
CHEMIN_MENU = "content/index.md"
CHEMIN_RECETTE = "content/recettes/{slug}.md"
FUSEAU = ZoneInfo("Europe/Oslo")

FORME_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
ATTENTES_APRES_ERREUR = [timedelta(minutes=m) for m in (5, 10, 15)]
DECALAGE_SECONDES = (5.0, 60.0)

MESSAGE_REGLAGE = "Réglage manquant : la section [repas] de local/reglages.toml."

journal = logging.getLogger(__name__)


def maintenant_utc() -> datetime:
    return datetime.now(timezone.utc)


# --- Markdown : en-tête, tableaux, texte en ligne --------------------------------------


def lire_entete(texte: str) -> tuple[dict[str, str], str]:
    """Sépare l'en-tête YAML plat (entre deux lignes "---") du corps du fichier."""
    lignes = texte.splitlines()
    if not lignes or lignes[0].strip() != "---":
        return {}, texte
    for fin in range(1, len(lignes)):
        if lignes[fin].strip() == "---":
            entete = {}
            for ligne in lignes[1:fin]:
                cle, separateur, valeur = ligne.partition(":")
                if separateur:
                    entete[cle.strip()] = valeur.strip().strip("\"'")
            return entete, "\n".join(lignes[fin + 1 :])
    return {}, texte


BARRE_ECHAPPEE = "\x00"


def decouper_ligne_tableau(ligne: str) -> list[str]:
    """Cases d'une ligne de tableau. "\\|" reste une barre dans la case."""
    ligne = ligne.strip().replace("\\|", BARRE_ECHAPPEE)
    if ligne.startswith("|"):
        ligne = ligne[1:]
    if ligne.endswith("|"):
        ligne = ligne[:-1]
    return [case.strip().replace(BARRE_ECHAPPEE, "|") for case in ligne.split("|")]


def _est_separateur(cases: list[str]) -> bool:
    return all(re.fullmatch(r":?-{3,}:?", case) for case in cases)


MOTIF_EN_LIGNE = re.compile(
    r"\*\*(?P<gras>.+?)\*\*"
    r"|(?<![\w*])\*(?P<italique>[^*\s](?:[^*]*?[^*\s])?)\*(?![\w*])"
    r"|\[\[(?P<cible>[^\]|]+)(?:\|(?P<etiquette>[^\]]+))?\]\]"
    r"|\[(?P<texte_lien>[^\]]+)\]\((?P<url>[^)\s]+)\)"
)


def segments(texte: str, gras: bool = False, italique: bool = False) -> list[dict]:
    """Découpe un texte Markdown en morceaux : texte, gras, italique.

    Un lien garde seulement son texte : sur l'écran, un toucher ne quitte pas la page.
    """
    texte = texte.replace("\\|", "|")
    morceaux: list[dict] = []

    def ajouter(contenu: str, en_gras: bool, en_italique: bool) -> None:
        if not contenu:
            return
        morceau: dict = {"texte": contenu}
        if en_gras:
            morceau["gras"] = True
        if en_italique:
            morceau["italique"] = True
        precedent = morceaux[-1] if morceaux else None
        if precedent and precedent.keys() == morceau.keys() and all(
            precedent[c] == morceau[c] for c in morceau if c != "texte"
        ):
            precedent["texte"] += contenu
        else:
            morceaux.append(morceau)

    position = 0
    for trouve in MOTIF_EN_LIGNE.finditer(texte):
        ajouter(texte[position : trouve.start()], gras, italique)
        if trouve.group("gras") is not None:
            for morceau in segments(trouve.group("gras"), True, italique):
                ajouter(morceau["texte"], True, morceau.get("italique", False))
        elif trouve.group("italique") is not None:
            for morceau in segments(trouve.group("italique"), gras, True):
                ajouter(morceau["texte"], morceau.get("gras", False), True)
        elif trouve.group("cible") is not None:
            etiquette = trouve.group("etiquette") or trouve.group("cible").split("/")[-1]
            ajouter(etiquette, gras, italique)
        else:
            ajouter(trouve.group("texte_lien"), gras, italique)
        position = trouve.end()
    ajouter(texte[position:], gras, italique)
    return morceaux


def texte_brut(texte: str) -> str:
    return "".join(morceau["texte"] for morceau in segments(texte)).strip()


# --- Menu ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Plat:
    jour: str  # tel qu'écrit dans le menu, par exemple "Lun 14"
    date: date | None
    titre: str
    temps: str
    slug: str | None  # None : pas de fiche (par exemple "Restes")


@dataclass(frozen=True)
class Menu:
    titre: str
    debut: date | None
    plats: tuple[Plat, ...]


LIEN_RECETTE = re.compile(r"\[\[recettes/([^\]|]+)(?:\|([^\]]+))?\]\]")
NUMERO_DU_JOUR = re.compile(r"(\d{1,2})")


def lire_menu(texte: str) -> Menu:
    """Lit le premier tableau du menu. Lève ValueError s'il n'y a aucun plat."""
    entete, corps = lire_entete(texte)
    try:
        debut: date | None = date.fromisoformat(entete.get("date", ""))
    except ValueError:
        debut = None

    titre = ""
    plats: list[Plat] = []
    dans_le_tableau = False
    for ligne in corps.splitlines():
        propre = ligne.strip()
        if propre.startswith("# ") and not titre:
            titre = _sans_pictogramme(texte_brut(propre[2:]))
            continue
        if not propre.startswith("|"):
            if dans_le_tableau:
                break  # le menu est le premier tableau
            continue
        dans_le_tableau = True
        cases = decouper_ligne_tableau(propre)
        if _est_separateur(cases) or len(cases) < 2:
            continue
        jour = texte_brut(cases[0])
        if jour.lower() == "jour":
            continue  # ligne d'en-tête
        lien = LIEN_RECETTE.search(cases[1])
        slug = lien.group(1).strip() if lien else None
        if slug is not None and not FORME_SLUG.fullmatch(slug):
            slug = None
        titre_plat = (lien.group(2) or "").strip() if lien else ""
        plats.append(
            Plat(
                jour=jour,
                date=_date_du_jour(jour, debut),
                titre=titre_plat or texte_brut(cases[1]),
                temps=texte_brut(cases[2]) if len(cases) > 2 else "",
                slug=slug,
            )
        )
    if not plats:
        raise ValueError("aucun plat dans le tableau du menu")
    return Menu(titre or "Menu de la semaine", debut, tuple(plats))


def _date_du_jour(jour: str, debut: date | None) -> date | None:
    """Date d'un jour du menu ("Lun 14") : le jour 14 de la semaine qui commence à debut."""
    numero = NUMERO_DU_JOUR.search(jour)
    if numero is None or debut is None:
        return None
    for ecart in range(7):
        candidat = debut + timedelta(days=ecart)
        if candidat.day == int(numero.group(1)):
            return candidat
    return None


def _sans_pictogramme(texte: str) -> str:
    """Retire les pictogrammes du début d'un titre ("🍽️ Semaine du..." donne "Semaine du...")."""
    return re.sub(r"^[^\w(]+", "", texte).strip()


# --- Fiche recette ---------------------------------------------------------------------


def lire_recette(texte: str) -> dict:
    """Fiche prête pour la page : titre, temps et sections faites de blocs.

    Blocs : paragraphe, liste (puces), etapes (liste numérotée), tableau.
    Un paragraphe qui contient un lien vers un site extérieur est retiré : c'est une
    action pour le téléphone (par exemple "Mettre en favori"), sans effet sur l'écran.
    """
    entete, corps = lire_entete(texte)
    return {
        "titre": entete.get("title", "").strip(),
        "temps": entete.get("temps", "").strip(),
        "sections": lire_sections(corps),
    }


def lire_sections(corps: str) -> list[dict]:
    sections: list[dict] = [{"titre": None, "niveau": 0, "blocs": []}]
    paragraphe: list[str] = []
    liste: dict | None = None
    tableau: list[list[str]] | None = None

    def fermer() -> None:
        nonlocal paragraphe, liste, tableau
        blocs = sections[-1]["blocs"]
        if paragraphe:
            texte = " ".join(paragraphe)
            if not re.search(r"\]\(https?://", texte):
                blocs.append({"type": "paragraphe", "texte": segments(texte)})
            paragraphe = []
        if liste is not None:
            # Des éléments séparés par une ligne vide restent une seule liste, comme en
            # Markdown : les étapes gardent leur numéro (1, 2, 3...).
            if blocs and blocs[-1]["type"] == liste["type"]:
                blocs[-1]["elements"].extend(liste["elements"])
            else:
                blocs.append(liste)
            liste = None
        if tableau:
            blocs.append(
                {
                    "type": "tableau",
                    "entete": [segments(case) for case in tableau[0]],
                    "lignes": [[segments(case) for case in ligne] for ligne in tableau[1:]],
                }
            )
        tableau = None

    for brute in corps.splitlines():
        ligne = brute.strip()
        if not ligne:
            fermer()
            continue
        titre = re.match(r"(#{1,6})\s+(.*)", ligne)
        if titre:
            fermer()
            sections.append(
                {"titre": texte_brut(titre.group(2)), "niveau": len(titre.group(1)), "blocs": []}
            )
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", ligne):
            fermer()
            continue
        if ligne.startswith("|"):
            if tableau is None:
                fermer()
                tableau = []
            cases = decouper_ligne_tableau(ligne)
            if not _est_separateur(cases):
                tableau.append(cases)
            continue
        puce = re.match(r"[-*+]\s+(.*)", ligne)
        numero = re.match(r"\d+[.)]\s+(.*)", ligne)
        element = puce or numero
        if element:
            sorte = "liste" if puce else "etapes"
            if liste is None or liste["type"] != sorte:
                fermer()
                liste = {"type": sorte, "elements": []}
            liste["elements"].append(segments(element.group(1)))
            continue
        if liste is not None or tableau is not None:
            fermer()
        paragraphe.append(ligne)
    fermer()

    return [section for section in sections if section["titre"] or section["blocs"]]


# --- Service ---------------------------------------------------------------------------


@dataclass
class Fichier:
    texte: str
    etag: str | None


class ServiceRepas:
    """Lit le menu et les fiches de la semaine, et garde la dernière copie valide."""

    def __init__(
        self,
        reglages: ReglagesRepas,
        fichier_cache: Path | None = None,
        requete: Callable[[str, dict[str, str]], Reponse] = requete_get,
        horloge: Callable[[], datetime] = maintenant_utc,
    ) -> None:
        self.reglages = reglages
        self._fichier_cache = fichier_cache
        self._requete = requete
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._arret = threading.Event()

        self._menu_brut: Fichier | None = None
        self._recettes_brutes: dict[str, Fichier | None] = {}  # None : fiche absente
        self._menu: Menu | None = None
        self._recettes: dict[str, dict] = {}
        self._recu_a: datetime | None = None
        self._erreur: str | None = None
        self._nb_erreurs = 0
        self._prochaine: datetime | None = None

        self._charger_cache()

    def url(self, chemin: str) -> str:
        return URL_BRUTE.format(
            depot=self.reglages.depot,
            branche=urllib.parse.quote(self.reglages.branche, safe="/"),
            chemin=chemin,
        )

    # Boucle de fond

    def demarrer(self) -> None:
        if not self.reglages.configure:
            journal.warning(MESSAGE_REGLAGE)
            return
        threading.Thread(target=self._boucle, name="repas", daemon=True).start()

    def arreter(self) -> None:
        self._arret.set()

    def _boucle(self) -> None:
        while not self._arret.is_set():
            self.actualiser()
            with self._verrou:
                prochaine = self._prochaine
            attente = 0.0 if prochaine is None else (prochaine - self._horloge()).total_seconds()
            attente = min(max(attente, 0.0), 300.0)
            self._arret.wait(attente + random.uniform(*DECALAGE_SECONDES))

    # Mise à jour

    def prochaine_requete(self) -> datetime | None:
        with self._verrou:
            return self._prochaine

    def actualiser(self) -> bool:
        """Relit le menu puis les fiches de la semaine si c'est l'heure. Rend True si lu."""
        if not self.reglages.configure:
            return False
        maintenant = self._horloge()
        with self._verrou:
            if self._prochaine is not None and maintenant < self._prochaine:
                return False

        erreur = self._lire_menu()
        if erreur is None:
            erreur = self._lire_recettes()

        with self._verrou:
            if erreur is None:
                self._erreur = None
                self._nb_erreurs = 0
                self._recu_a = maintenant
                self._prochaine = maintenant + timedelta(minutes=self.reglages.intervalle)
            else:
                attente = ATTENTES_APRES_ERREUR[min(self._nb_erreurs, len(ATTENTES_APRES_ERREUR) - 1)]
                self._erreur = erreur
                self._nb_erreurs += 1
                self._prochaine = maintenant + attente
        self._enregistrer_cache()
        return True

    def _telecharger(self, chemin: str, precedent: Fichier | None) -> tuple[int, Fichier | None]:
        """Lit un fichier. Rend (code HTTP, fichier). Lève OSError ou ValueError."""
        entetes = {"User-Agent": f"{NOM_APPLICATION}/{VERSION}", "Accept-Encoding": "gzip"}
        if precedent is not None and precedent.etag:
            entetes["If-None-Match"] = precedent.etag
        reponse = self._requete(self.url(chemin), entetes)
        if reponse.statut == 200:
            return 200, Fichier(reponse.corps.decode("utf-8"), reponse.entete("ETag"))
        if reponse.statut == 304 and precedent is not None:
            return 304, precedent
        return reponse.statut, None

    def _lire_menu(self) -> str | None:
        """Relit le menu. Rend un message d'erreur, ou None si tout va bien."""
        with self._verrou:
            precedent = self._menu_brut
        try:
            statut, fichier = self._telecharger(CHEMIN_MENU, precedent)
        except (OSError, ValueError) as erreur:
            journal.warning("GitHub injoignable (menu) : %s", erreur)
            return "GitHub ne répond pas."
        if fichier is None:
            journal.warning("Menu : GitHub a répondu %s.", statut)
            return "Menu introuvable sur GitHub." if statut == 404 else f"GitHub a répondu {statut}."
        if statut == 304:
            return None
        try:
            menu = lire_menu(fichier.texte)
        except ValueError as erreur:
            journal.warning("Menu illisible : %s", erreur)
            return "Menu illisible."
        with self._verrou:
            self._menu_brut = fichier
            self._menu = menu
        journal.info("Menu lu : %s.", menu.titre)
        return None

    def _lire_recettes(self) -> str | None:
        with self._verrou:
            menu = self._menu
            anciennes = dict(self._recettes_brutes)
        if menu is None:
            return None
        slugs = list(dict.fromkeys(plat.slug for plat in menu.plats if plat.slug))
        nouvelles: dict[str, Fichier | None] = {}
        erreur = None
        for slug in slugs:
            precedent = anciennes.get(slug)
            try:
                statut, fichier = self._telecharger(CHEMIN_RECETTE.format(slug=slug), precedent)
            except (OSError, ValueError) as probleme:
                journal.warning("GitHub injoignable (fiche %s) : %s", slug, probleme)
                nouvelles[slug] = precedent
                erreur = "GitHub ne répond pas."
                continue
            if statut == 404:
                journal.warning("Fiche introuvable : %s.", slug)
                nouvelles[slug] = None
            elif fichier is None:
                journal.warning("Fiche %s : GitHub a répondu %s.", slug, statut)
                nouvelles[slug] = precedent
                erreur = f"GitHub a répondu {statut}."
            else:
                nouvelles[slug] = fichier
        recettes = {
            slug: lire_recette(fichier.texte) for slug, fichier in nouvelles.items() if fichier
        }
        with self._verrou:
            # Les fiches des plats qui ne sont plus au menu sont oubliées.
            self._recettes_brutes = nouvelles
            self._recettes = recettes
        return erreur

    # Cache sur le disque

    def _charger_cache(self) -> None:
        fichier = self._fichier_cache
        if fichier is None or not fichier.is_file():
            return
        try:
            contenu = json.loads(fichier.read_text(encoding="utf-8"))
            if (contenu.get("depot"), contenu.get("branche")) != (
                self.reglages.depot,
                self.reglages.branche,
            ):
                return
            menu_brut = Fichier(**contenu["menu"])
            recettes_brutes = {
                slug: Fichier(**valeur) if valeur else None
                for slug, valeur in contenu["recettes"].items()
            }
            menu = lire_menu(menu_brut.texte)
            recettes = {
                slug: lire_recette(valeur.texte) for slug, valeur in recettes_brutes.items() if valeur
            }
            recu_a = contenu.get("recu_a")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as erreur:
            journal.warning("Cache des repas ignoré : %s", erreur)
            return
        self._menu_brut, self._menu = menu_brut, menu
        self._recettes_brutes, self._recettes = recettes_brutes, recettes
        self._recu_a = datetime.fromisoformat(recu_a) if recu_a else None

    def _enregistrer_cache(self) -> None:
        fichier = self._fichier_cache
        if fichier is None:
            return
        with self._verrou:
            if self._menu_brut is None:
                return
            contenu = {
                "depot": self.reglages.depot,
                "branche": self.reglages.branche,
                "recu_a": self._recu_a.isoformat() if self._recu_a else None,
                "menu": vars(self._menu_brut),
                "recettes": {
                    slug: vars(valeur) if valeur else None
                    for slug, valeur in self._recettes_brutes.items()
                },
            }
        try:
            fichier.parent.mkdir(parents=True, exist_ok=True)
            temporaire = fichier.with_name(fichier.name + ".tmp")
            temporaire.write_text(json.dumps(contenu, ensure_ascii=False), encoding="utf-8")
            os.replace(temporaire, fichier)
        except OSError as erreur:
            journal.warning("Cache des repas non enregistré : %s", erreur)

    # Pour la page

    def etat_pour_la_page(self) -> dict:
        with self._verrou:
            menu = self._menu
            recettes = set(self._recettes)
            erreur = self._erreur
            recu_a = self._recu_a
        aujourd_hui = self._horloge().astimezone(FUSEAU).date()

        if not self.reglages.configure:
            return {"etat": "reglage", "message": MESSAGE_REGLAGE, "titre": "", "ce_soir": None, "semaine": []}
        if menu is None:
            return {
                "etat": "indisponible" if erreur else "attente",
                "message": erreur or "Chargement du menu…",
                "titre": "",
                "ce_soir": None,
                "semaine": [],
            }

        semaine = [
            {
                "jour": plat.jour,
                "date": plat.date.isoformat() if plat.date else None,
                "titre": plat.titre,
                "temps": plat.temps,
                "slug": plat.slug,
                "fiche": plat.slug in recettes,
                "aujourdhui": plat.date == aujourd_hui,
                "passe": plat.date is not None and plat.date < aujourd_hui,
            }
            for plat in menu.plats
        ]
        ce_soir = next((plat for plat in semaine if plat["aujourdhui"]), None)
        lu_a = recu_a.astimezone(FUSEAU).strftime("%H:%M") if recu_a else "?"
        if erreur:
            etat, message = "ancienne", f"{erreur} Menu lu à {lu_a}."
        else:
            etat, message = "ok", f"Menu lu à {lu_a}."
        return {
            "etat": etat,
            "message": message,
            "titre": menu.titre,
            "ce_soir": ce_soir,
            "semaine": semaine,
        }

    def recette(self, slug: str) -> dict | None:
        """Fiche d'un plat du menu, ou None si elle n'est pas connue."""
        with self._verrou:
            return self._recettes.get(slug)
