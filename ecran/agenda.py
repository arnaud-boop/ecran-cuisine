"""Agenda : événements du jour et des 7 jours suivants, API Google Calendar, en lecture seule.

Documentation Google suivie (lue le 14/12/2026) :
https://developers.google.com/workspace/calendar/api/v3/reference/events/list
- singleEvents=true : les événements qui se répètent arrivent déjà calculés, une
  occurrence par événement, sans l'événement modèle ;
- timeMin et timeMax : d'aujourd'hui minuit, heure d'Oslo, à minuit dans 8 jours ;
- orderBy=startTime : seulement avec singleEvents=true.

Une seule requête donne l'accueil (aujourd'hui) et la vue "À venir" (les 7 jours
suivants). La vue "Mois" lit à la demande le mois affiché, passé ou futur, en une
requête gardée quelques minutes. Chaque événement garde son heure de fin, son lieu et sa description pour
la vue de détail. Le nom de l'agenda (champ "summary" de la réponse) n'est jamais lu
ni affiché. Les derniers événements reçus restent affichés quand Google ne répond pas.
"""

from __future__ import annotations

import html
import json
import logging
import os
import random
import re
import threading
import urllib.parse
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .autorisation_google import (
    FICHIER_CLIENT,
    FICHIER_JETON,
    URL_JETON,
    ErreurAcces,
    champs_rafraichissement,
    lire_client,
    lire_jeton,
)
from .reglages import ReglagesAgenda
from .reseau import Reponse, requete_get, requete_post_formulaire

URL_EVENEMENTS = "https://www.googleapis.com/calendar/v3/calendars/{agenda}/events"
FUSEAU = ZoneInfo("Europe/Oslo")
NB_JOURS_A_VENIR = 7  # jours après aujourd'hui, dans la vue "À venir"
NB_MAXIMUM = 250  # événements sur les 8 jours, largement assez
NB_MAXIMUM_MOIS = 2500  # le plus grand nombre permis par Google pour une page
DUREE_CACHE_MOIS = timedelta(minutes=5)  # un mois consulté est relu après 5 minutes
NB_MOIS_GARDES = 24  # mois gardés en mémoire, les plus anciens lus sont oubliés
MARGE_JETON = timedelta(minutes=2)  # renouveler le jeton d'accès un peu avant sa fin
ATTENTES_APRES_ERREUR = [timedelta(minutes=m) for m in (1, 2, 5, 10)]
DECALAGE_SECONDES = (0.0, 10.0)

MESSAGE_REGLAGE = "Réglage manquant : la section [agenda] de local/reglages.toml."
MESSAGE_AUTORISATION = "Autorisation Google expirée ou retirée : relancer python3.13 autoriser_agenda.py."

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]

journal = logging.getLogger(__name__)


def maintenant_utc() -> datetime:
    return datetime.now(timezone.utc)


def bornes_du_jour(jour: date) -> tuple[datetime, datetime]:
    """Minuit et minuit suivant, à Oslo (23 ou 25 heures les jours de changement d'heure)."""
    debut = datetime.combine(jour, time(0), tzinfo=FUSEAU)
    fin = datetime.combine(jour + timedelta(days=1), time(0), tzinfo=FUSEAU)
    return debut, fin


def construire_url_periode(agenda: str, debut: datetime, fin: datetime, maximum: int) -> str:
    """Événements entre debut et fin, occurrences des événements répétés comprises."""
    parametres = {
        "singleEvents": "true",
        "orderBy": "startTime",
        "timeMin": debut.isoformat(),
        "timeMax": fin.isoformat(),
        "timeZone": "Europe/Oslo",
        "maxResults": str(maximum),
    }
    chemin = URL_EVENEMENTS.format(agenda=urllib.parse.quote(agenda, safe=""))
    return f"{chemin}?{urllib.parse.urlencode(parametres)}"


def construire_url(agenda: str, jour: date) -> str:
    """Événements d'aujourd'hui et des NB_JOURS_A_VENIR jours suivants, en une requête."""
    debut, _ = bornes_du_jour(jour)
    _, fin = bornes_du_jour(jour + timedelta(days=NB_JOURS_A_VENIR))
    return construire_url_periode(agenda, debut, fin, NB_MAXIMUM)


def bornes_du_mois(annee: int, mois: int) -> tuple[datetime, datetime]:
    """Premier jour du mois à minuit et premier jour du mois suivant à minuit, à Oslo."""
    premier = date(annee, mois, 1)
    suivant = date(annee + 1, 1, 1) if mois == 12 else date(annee, mois + 1, 1)
    return bornes_du_jour(premier)[0], bornes_du_jour(suivant)[0]


def nom_du_jour(jour: date) -> str:
    """ "lundi 14 décembre" """
    return f"{JOURS[jour.weekday()]} {jour.day} {MOIS[jour.month - 1]}"


def texte_sans_balises(texte: str) -> str:
    """Description Google (parfois en HTML) en texte simple, avec ses retours à la ligne."""
    texte = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", texte)
    texte = re.sub(r"(?i)<li[^>]*>", "• ", texte)
    texte = re.sub(r"<[^>]+>", "", texte)
    texte = html.unescape(texte).replace("\r", "")
    texte = re.sub(r"[ \t]+\n", "\n", texte)
    return re.sub(r"\n{3,}", "\n\n", texte).strip()


# --- Lecture des événements ------------------------------------------------------------


@dataclass(frozen=True)
class Evenement:
    titre: str
    journee: bool  # événement "toute la journée"
    debut: datetime | None  # heure de début, None pour toute la journée
    fin: datetime | None
    jour_debut: date | None = None  # toute la journée : premier jour
    jour_fin: date | None = None  # toute la journée : lendemain du dernier jour
    lieu: str = ""
    description: str = ""

    def couvre(self, jour: date) -> bool:
        """Vrai si l'événement a lieu, au moins en partie, ce jour-là (heure d'Oslo)."""
        if self.journee:
            return self.jour_debut is not None and self.jour_fin is not None and (
                self.jour_debut <= jour < self.jour_fin
            )
        debut_jour, fin_jour = bornes_du_jour(jour)
        assert self.debut is not None
        fin = self.fin if self.fin and self.fin > self.debut else self.debut + timedelta(seconds=1)
        return self.debut < fin_jour and fin > debut_jour


def lire_evenements(donnees: dict) -> list[Evenement]:
    """Événements d'une réponse events.list. Ignore les annulés et ceux mal formés."""
    if not isinstance(donnees, dict) or not isinstance(donnees.get("items"), list):
        raise ValueError("réponse sans liste d'événements")
    evenements = []
    for element in donnees["items"]:
        if not isinstance(element, dict) or element.get("status") == "cancelled":
            continue
        titre = str(element.get("summary") or "(sans titre)").strip()
        lieu = str(element.get("location") or "").strip()
        description = texte_sans_balises(str(element.get("description") or ""))
        debut, fin = element.get("start") or {}, element.get("end") or {}
        try:
            if "dateTime" in debut:
                heure_debut = datetime.fromisoformat(debut["dateTime"])
                heure_fin = datetime.fromisoformat(fin["dateTime"]) if "dateTime" in fin else None
                if heure_debut.tzinfo is None:
                    continue
                evenements.append(
                    Evenement(titre, False, heure_debut, heure_fin, lieu=lieu, description=description)
                )
            elif "date" in debut:
                premier = date.fromisoformat(debut["date"])
                lendemain = date.fromisoformat(fin["date"]) if "date" in fin else premier + timedelta(days=1)
                evenements.append(
                    Evenement(
                        titre, True, None, None, premier, max(lendemain, premier + timedelta(days=1)),
                        lieu=lieu, description=description,
                    )
                )
        except (KeyError, TypeError, ValueError):
            continue
    return evenements


def decrire_quand(evenement: Evenement) -> str:
    """Date et heures en toutes lettres, pour la vue de détail."""
    if evenement.journee:
        premier = evenement.jour_debut
        dernier = evenement.jour_fin - timedelta(days=1)  # type: ignore[operator]
        if premier == dernier:
            return f"{nom_du_jour(premier).capitalize()}, toute la journée"  # type: ignore[arg-type]
        return f"Du {nom_du_jour(premier)} au {nom_du_jour(dernier)}"  # type: ignore[arg-type]
    debut = evenement.debut.astimezone(FUSEAU)  # type: ignore[union-attr]
    fin = evenement.fin.astimezone(FUSEAU) if evenement.fin else None
    if fin is None or fin == debut:
        return f"{nom_du_jour(debut.date()).capitalize()}, {debut:%H:%M}"
    if fin.date() == debut.date():
        return f"{nom_du_jour(debut.date()).capitalize()}, {debut:%H:%M} – {fin:%H:%M}"
    return f"Du {nom_du_jour(debut.date())} {debut:%H:%M} au {nom_du_jour(fin.date())} {fin:%H:%M}"


def resumer_jour(evenements: list[Evenement], jour: date, maintenant: datetime) -> list[dict]:
    """Événements d'un jour, prêts pour la page : toute la journée d'abord, puis par heure."""
    debut_du_jour, fin_du_jour = bornes_du_jour(jour)

    def cle(evenement: Evenement) -> tuple:
        return (not evenement.journee, evenement.debut or debut_du_jour)

    resultat = []
    for evenement in sorted((e for e in evenements if e.couvre(jour)), key=cle):
        if evenement.journee:
            heure = "Journée"
            termine = False
        else:
            debut = evenement.debut.astimezone(FUSEAU)  # type: ignore[union-attr]
            fin = evenement.fin.astimezone(FUSEAU) if evenement.fin else None
            if debut < debut_du_jour:
                heure = f"jusqu'à {fin:%H:%M}" if fin and fin < fin_du_jour else "toute la journée"
            elif fin and debut < fin <= fin_du_jour:
                heure = f"{debut:%H:%M} – {fin:%H:%M}"
            else:
                heure = f"{debut:%H:%M}"
            termine = fin is not None and fin <= maintenant
        resultat.append(
            {
                "heure": heure,
                "titre": evenement.titre,
                "termine": termine,
                "quand": decrire_quand(evenement),
                "lieu": evenement.lieu,
                "description": evenement.description,
            }
        )
    return resultat


def resumer(evenements: list[Evenement], maintenant: datetime) -> list[dict]:
    """Événements d'aujourd'hui (heure d'Oslo), pour l'accueil."""
    return resumer_jour(evenements, maintenant.astimezone(FUSEAU).date(), maintenant)


def resumer_a_venir(evenements: list[Evenement], maintenant: datetime) -> list[dict]:
    """Les NB_JOURS_A_VENIR jours après aujourd'hui, seulement ceux qui ont des événements."""
    aujourd_hui = maintenant.astimezone(FUSEAU).date()
    jours = []
    for ecart in range(1, NB_JOURS_A_VENIR + 1):
        jour = aujourd_hui + timedelta(days=ecart)
        du_jour = resumer_jour(evenements, jour, maintenant)
        if du_jour:
            nom = nom_du_jour(jour)
            jours.append({"jour": f"Demain, {nom}" if ecart == 1 else nom.capitalize(), "evenements": du_jour})
    return jours


# --- Service ---------------------------------------------------------------------------


class ServiceAgenda:
    """Lit les événements du jour à intervalle régulier et garde la dernière lecture."""

    def __init__(
        self,
        reglages: ReglagesAgenda,
        fichier_client: Path = FICHIER_CLIENT,
        fichier_jeton: Path = FICHIER_JETON,
        fichier_cache: Path | None = None,
        requete_get: Callable[[str, dict[str, str]], Reponse] = requete_get,
        requete_post: Callable[[str, dict[str, str], dict[str, str]], Reponse] = requete_post_formulaire,
        horloge: Callable[[], datetime] = maintenant_utc,
    ) -> None:
        self.reglages = reglages
        self._fichier_client = fichier_client
        self._fichier_jeton = fichier_jeton
        self._fichier_cache = fichier_cache
        self._get = requete_get
        self._post = requete_post
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._arret = threading.Event()

        self._jeton_acces: str | None = None
        self._fin_jeton: datetime | None = None
        self._evenements: list[Evenement] | None = None
        self._jour: date | None = None  # jour des événements gardés
        self._recu_a: datetime | None = None
        self._erreur: str | None = None
        self._acces_refuse = False  # autorisation absente, expirée ou retirée
        self._nb_erreurs = 0
        self._prochaine: datetime | None = None
        self._mois: dict[str, tuple[datetime, list[Evenement]]] = {}  # "2027-04" : (lu à, événements)

        self._charger_cache()

    # Boucle de fond

    def demarrer(self) -> None:
        if not self.reglages.configure:
            journal.warning(MESSAGE_REGLAGE)
            return
        threading.Thread(target=self._boucle, name="agenda", daemon=True).start()

    def arreter(self) -> None:
        self._arret.set()

    def _boucle(self) -> None:
        while not self._arret.is_set():
            self.actualiser()
            prochaine = self.prochaine_requete()
            attente = 0.0 if prochaine is None else (prochaine - self._horloge()).total_seconds()
            # Réveil au moins toutes les minutes : à minuit, l'agenda du nouveau jour est lu.
            attente = min(max(attente, 0.0), 60.0)
            self._arret.wait(attente + random.uniform(*DECALAGE_SECONDES))

    def prochaine_requete(self) -> datetime | None:
        with self._verrou:
            return self._prochaine

    # Mise à jour

    def actualiser(self) -> bool:
        """Lit les événements du jour si c'est l'heure, ou si le jour a changé."""
        if not self.reglages.configure:
            return False
        maintenant = self._horloge()
        aujourd_hui = maintenant.astimezone(FUSEAU).date()
        with self._verrou:
            nouveau_jour = self._jour != aujourd_hui
            if self._prochaine is not None and maintenant < self._prochaine and not (
                nouveau_jour and not self._acces_refuse and self._nb_erreurs == 0
            ):
                return False

        try:
            evenements = self._lire(aujourd_hui, maintenant)
        except ErreurAcces as erreur:
            journal.warning("Agenda : %s", erreur)
            self._noter_erreur(str(erreur), maintenant, acces_refuse=True)
            return True
        except (OSError, ValueError) as erreur:
            journal.warning("Agenda : Google injoignable ou réponse illisible : %s", erreur)
            self._noter_erreur("Google ne répond pas.", maintenant)
            return True

        with self._verrou:
            self._evenements = evenements
            self._jour = aujourd_hui
            self._recu_a = maintenant
            self._erreur = None
            self._acces_refuse = False
            self._nb_erreurs = 0
            self._prochaine = maintenant + timedelta(minutes=self.reglages.intervalle)
        self._enregistrer_cache()
        return True

    def _lire(self, jour: date, maintenant: datetime) -> list[Evenement]:
        """Une lecture complète. Lève ErreurAcces, OSError ou ValueError."""
        return self._lire_url(construire_url(self.reglages.agenda, jour), maintenant)

    def _lire_url(self, url: str, maintenant: datetime) -> list[Evenement]:
        for essai in range(2):
            jeton = self._jeton_valide(maintenant, forcer=essai > 0)
            reponse = self._get(url, {"Authorization": f"Bearer {jeton}", "Accept-Encoding": "gzip"})
            if reponse.statut == 401 and essai == 0:
                continue  # jeton d'accès refusé : un nouveau, une seule fois
            if reponse.statut == 429 or (reponse.statut == 403 and b"RateLimitExceeded" in reponse.corps):
                raise ValueError(f"trop de requêtes (code {reponse.statut})")
            if reponse.statut in (401, 403):
                raise ErreurAcces(f"Google refuse la lecture de l'agenda (code {reponse.statut}).")
            if reponse.statut == 404:
                raise ErreurAcces("Agenda introuvable : vérifier [agenda] dans local/reglages.toml.")
            if reponse.statut != 200:
                raise ValueError(f"code {reponse.statut}")
            donnees = json.loads(reponse.corps)
            if isinstance(donnees, dict) and donnees.get("nextPageToken"):
                journal.warning("Agenda : plus d'événements que la limite d'une page, la fin manque.")
            return lire_evenements(donnees)
        raise ErreurAcces("Google refuse la lecture de l'agenda.")

    # Vue "Mois", lue à la demande

    def mois(self, annee: int, mois: int) -> dict:
        """Grille d'un mois et ses événements, lus à la demande et gardés 5 minutes.

        Lève ValueError si le mois n'existe pas.
        """
        cle = f"{annee:04d}-{mois:02d}"
        debut, fin = bornes_du_mois(annee, mois)  # ValueError si le mois n'existe pas
        maintenant = self._horloge()
        if not self.reglages.configure:
            return self._page_mois(annee, mois, None, maintenant, "reglage", MESSAGE_REGLAGE)
        with self._verrou:
            garde = self._mois.get(cle)
        if garde is not None and maintenant - garde[0] < DUREE_CACHE_MOIS:
            return self._page_mois(annee, mois, garde, maintenant, "ok", None)

        url = construire_url_periode(self.reglages.agenda, debut, fin, NB_MAXIMUM_MOIS)
        try:
            evenements = self._lire_url(url, maintenant)
        except ErreurAcces as erreur:
            journal.warning("Agenda (mois %s) : %s", cle, erreur)
            return self._page_mois(annee, mois, None, maintenant, "reglage", str(erreur))
        except (OSError, ValueError) as erreur:
            journal.warning("Agenda (mois %s) : Google injoignable ou réponse illisible : %s", cle, erreur)
            if garde is not None:
                return self._page_mois(annee, mois, garde, maintenant, "ancienne", "Google ne répond pas.")
            return self._page_mois(annee, mois, None, maintenant, "indisponible", "Google ne répond pas.")

        with self._verrou:
            self._mois[cle] = (maintenant, evenements)
            while len(self._mois) > NB_MOIS_GARDES:
                plus_ancien = min(self._mois, key=lambda c: self._mois[c][0])
                del self._mois[plus_ancien]
        return self._page_mois(annee, mois, (maintenant, evenements), maintenant, "ok", None)

    def _page_mois(
        self,
        annee: int,
        mois: int,
        garde: tuple[datetime, list[Evenement]] | None,
        maintenant: datetime,
        etat: str,
        erreur: str | None,
    ) -> dict:
        aujourd_hui = maintenant.astimezone(FUSEAU).date()
        premier = date(annee, mois, 1)
        nb_jours = (bornes_du_mois(annee, mois)[1].date() - premier).days
        evenements = garde[1] if garde else []
        jours = []
        for numero in range(1, nb_jours + 1):
            jour = date(annee, mois, numero)
            jours.append(
                {
                    "date": jour.isoformat(),
                    "numero": numero,
                    "aujourdhui": jour == aujourd_hui,
                    "titre": nom_du_jour(jour).capitalize(),
                    "evenements": resumer_jour(evenements, jour, maintenant),
                }
            )
        lu_a = garde[0].astimezone(FUSEAU).strftime("%H:%M") if garde else None
        if erreur is None:
            message = f"Mois lu à {lu_a}."
        elif lu_a and etat == "ancienne":
            message = f"{erreur} Mois lu à {lu_a}."
        else:
            message = erreur
        return {
            "etat": etat,
            "message": message,
            "mois": f"{annee:04d}-{mois:02d}",
            "titre": f"{MOIS[mois - 1].capitalize()} {annee}",
            "decalage": premier.weekday(),  # cases vides avant le 1er (semaine du lundi)
            "jours": jours,
        }

    def _jeton_valide(self, maintenant: datetime, forcer: bool = False) -> str:
        with self._verrou:
            if (
                not forcer
                and self._jeton_acces
                and self._fin_jeton
                and maintenant < self._fin_jeton - MARGE_JETON
            ):
                return self._jeton_acces
        client = lire_client(self._fichier_client)
        jeton = lire_jeton(self._fichier_jeton)
        reponse = self._post(URL_JETON, {}, champs_rafraichissement(client, jeton))
        try:
            donnees = json.loads(reponse.corps)
        except ValueError:
            donnees = {}
        if reponse.statut != 200 or "access_token" not in donnees:
            if donnees.get("error") in ("invalid_grant", "invalid_client", "unauthorized_client"):
                raise ErreurAcces(MESSAGE_AUTORISATION)
            raise ValueError(f"nouveau jeton refusé (code {reponse.statut})")
        duree = donnees.get("expires_in", 3600)
        duree = duree if isinstance(duree, (int, float)) else 3600
        with self._verrou:
            self._jeton_acces = str(donnees["access_token"])
            self._fin_jeton = maintenant + timedelta(seconds=duree)
            return self._jeton_acces

    def _noter_erreur(self, message: str, maintenant: datetime, acces_refuse: bool = False) -> None:
        with self._verrou:
            attente = ATTENTES_APRES_ERREUR[min(self._nb_erreurs, len(ATTENTES_APRES_ERREUR) - 1)]
            if acces_refuse:
                attente = max(attente, timedelta(minutes=10))
            self._erreur = message
            self._acces_refuse = acces_refuse
            self._nb_erreurs += 1
            self._prochaine = maintenant + attente

    # Cache sur le disque (local/cache/, ignoré par Git)

    def _charger_cache(self) -> None:
        fichier = self._fichier_cache
        if fichier is None or not fichier.is_file():
            return
        try:
            contenu = json.loads(fichier.read_text(encoding="utf-8"))
            if contenu.get("agenda") != self.reglages.agenda:
                return
            evenements = [
                Evenement(
                    e["titre"],
                    e["journee"],
                    datetime.fromisoformat(e["debut"]) if e["debut"] else None,
                    datetime.fromisoformat(e["fin"]) if e["fin"] else None,
                    date.fromisoformat(e["jour_debut"]) if e["jour_debut"] else None,
                    date.fromisoformat(e["jour_fin"]) if e["jour_fin"] else None,
                    e["lieu"],
                    e["description"],
                )
                for e in contenu["evenements"]
            ]
            jour = date.fromisoformat(contenu["jour"])
            recu_a = datetime.fromisoformat(contenu["recu_a"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as erreur:
            journal.warning("Cache de l'agenda ignoré : %s", erreur)
            return
        self._evenements, self._jour, self._recu_a = evenements, jour, recu_a

    def _enregistrer_cache(self) -> None:
        fichier = self._fichier_cache
        if fichier is None:
            return
        with self._verrou:
            if self._evenements is None or self._jour is None or self._recu_a is None:
                return
            contenu = {
                "agenda": self.reglages.agenda,
                "jour": self._jour.isoformat(),
                "recu_a": self._recu_a.isoformat(),
                "evenements": [
                    {
                        "titre": e.titre,
                        "journee": e.journee,
                        "debut": e.debut.isoformat() if e.debut else None,
                        "fin": e.fin.isoformat() if e.fin else None,
                        "jour_debut": e.jour_debut.isoformat() if e.jour_debut else None,
                        "jour_fin": e.jour_fin.isoformat() if e.jour_fin else None,
                        "lieu": e.lieu,
                        "description": e.description,
                    }
                    for e in self._evenements
                ],
            }
        try:
            fichier.parent.mkdir(parents=True, exist_ok=True)
            temporaire = fichier.with_name(fichier.name + ".tmp")
            temporaire.write_text(json.dumps(contenu, ensure_ascii=False), encoding="utf-8")
            os.replace(temporaire, fichier)
        except OSError as erreur:
            journal.warning("Cache de l'agenda non enregistré : %s", erreur)

    # Pour la page

    def etat_pour_la_page(self) -> dict:
        with self._verrou:
            evenements = self._evenements
            jour = self._jour
            erreur = self._erreur
            acces_refuse = self._acces_refuse
            recu_a = self._recu_a
        maintenant = self._horloge()
        aujourd_hui = maintenant.astimezone(FUSEAU).date()

        if not self.reglages.configure:
            return {"etat": "reglage", "message": MESSAGE_REGLAGE, "evenements": [], "a_venir": []}
        if evenements is None or jour != aujourd_hui:
            # Rien de lu pour aujourd'hui : les événements d'hier ne sont pas montrés.
            etat = "reglage" if acces_refuse else ("indisponible" if erreur else "attente")
            message = erreur or "Chargement de l'agenda…"
            return {"etat": etat, "message": message, "evenements": [], "a_venir": []}

        lu_a = recu_a.astimezone(FUSEAU).strftime("%H:%M") if recu_a else "?"
        if erreur:
            etat = "reglage" if acces_refuse else "ancienne"
            message = f"{erreur} Agenda lu à {lu_a}."
        else:
            etat, message = "ok", f"Mis à jour à {lu_a}."
        return {
            "etat": etat,
            "message": message,
            "evenements": resumer(evenements, maintenant),
            "a_venir": resumer_a_venir(evenements, maintenant),
        }
