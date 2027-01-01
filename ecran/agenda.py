"""Agenda : événements du jour et des 7 jours suivants, API Google Calendar. Tavla lit
l'agenda et peut y ajouter un événement (D-053). Elle ne modifie et ne supprime rien : ce
module n'a aucune fonction pour le faire.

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

Ajout d'un événement (documentation lue le 01/01/2027) :
https://developers.google.com/workspace/calendar/api/v3/reference/events/insert et
https://developers.google.com/workspace/calendar/api/v3/reference/events
- La page choisit l'identifiant, le serveur vérifie sa forme (lettres a à v et chiffres,
  de 5 à 1024 caractères, unique dans l'agenda). Un même envoi garde le même identifiant :
  si la réponse de Google se perd, le nouvel essai reçoit 409 ("The requested identifier
  already exists", https://developers.google.com/workspace/calendar/api/guides/errors) au
  lieu de créer un double. Google ne garantit pas de toujours voir ce double à la création : avant un
  nouvel essai, Tavla demande donc d'abord si l'événement existe déjà (events.get).
- La fin est exclue ("The (exclusive) end time") : une journée entière le 9 finit le 10.
- Une heure est envoyée avec son décalage et le fuseau Europe/Oslo. Une heure qui
  n'existe pas (la nuit du passage à l'heure d'été) est refusée. Une heure qui existe deux
  fois (la nuit du retour à l'heure d'hiver) est la première des deux.
- Rappels : reminders.useDefault, les rappels par défaut de l'agenda, comme pour un
  événement créé sur le téléphone. La documentation ne dit pas ce qui se passe sans ce
  champ : Tavla l'écrit donc toujours.
- Jamais d'invité, rien d'autre que le titre, le lieu, le début et la fin.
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
    peut_ajouter,
)
from .reglages import ReglagesAgenda
from .reseau import Reponse, requete_get, requete_post_formulaire, requete_post_json

URL_EVENEMENTS = "https://www.googleapis.com/calendar/v3/calendars/{agenda}/events"
URL_EVENEMENT = URL_EVENEMENTS + "/{evenement}"
FUSEAU = ZoneInfo("Europe/Oslo")
NB_JOURS_A_VENIR = 7  # jours après aujourd'hui, dans la vue "À venir"
NB_MAXIMUM = 250  # événements sur les 8 jours, largement assez
NB_MAXIMUM_MOIS = 2500  # le plus grand nombre permis par Google pour une page
DUREE_CACHE_MOIS = timedelta(minutes=5)  # un mois consulté est relu après 5 minutes
NB_MOIS_GARDES = 24  # mois gardés en mémoire, les plus anciens lus sont oubliés
MARGE_JETON = timedelta(minutes=2)  # renouveler le jeton d'accès un peu avant sa fin
ATTENTES_APRES_ERREUR = [timedelta(minutes=m) for m in (1, 2, 5, 10)]
DECALAGE_SECONDES = (0.0, 10.0)

# Ajout d'un événement
LONGUEUR_TITRE = 80  # caractères, comme un article des Courses
LONGUEUR_LIEU = 80
FORME_IDENTIFIANT = re.compile(r"[a-v0-9]{26,64}")  # choisi par la page, base32hex
FORME_JOUR = re.compile(r"\d{4}-\d{2}-\d{2}")
ANNEES_PERMISES = range(2000, 2100)
DUREE_RECENTS = timedelta(minutes=5)  # un événement ajouté reste montré, même si Google tarde
NB_ENVOIS_GARDES = 50

MESSAGE_REGLAGE = "Réglage manquant : la section [agenda] de local/reglages.toml."
MESSAGE_AUTORISATION = "Autorisation Google expirée ou retirée : relancer python3.13 autoriser_agenda.py."
MESSAGE_PANNE = "Google ne répond pas. Rien n'est perdu."
MESSAGE_REFUS = "Google refuse l'ajout. À faire sur le téléphone."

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
    identifiant: str = ""  # l'identifiant de Google, pour marquer "Ajouté" dans la page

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
        identifiant = str(element.get("id") or "")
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
                    Evenement(
                        titre, False, heure_debut, heure_fin,
                        lieu=lieu, description=description, identifiant=identifiant,
                    )
                )
            elif "date" in debut:
                premier = date.fromisoformat(debut["date"])
                lendemain = date.fromisoformat(fin["date"]) if "date" in fin else premier + timedelta(days=1)
                evenements.append(
                    Evenement(
                        titre, True, None, None, premier, max(lendemain, premier + timedelta(days=1)),
                        lieu=lieu, description=description, identifiant=identifiant,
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
                "id": evenement.identifiant,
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
            jours.append(
                {
                    "jour": f"Demain, {nom}" if ecart == 1 else nom.capitalize(),
                    "date": jour.isoformat(),
                    "evenements": du_jour,
                }
            )
    return jours


# --- Ajout d'un événement : ce que la page envoie, vérifié ici --------------------------


class SaisieInvalide(ValueError):
    """La demande d'ajout ne peut pas partir chez Google. Le message dit pourquoi."""


@dataclass(frozen=True)
class Saisie:
    """Un événement à ajouter, vérifié. debut et fin : heures d'Oslo, None pour la journée."""

    identifiant: str
    titre: str
    lieu: str
    jour: date
    debut: datetime | None
    fin: datetime | None
    reprise: bool  # la page a déjà envoyé cet identifiant : il existe peut-être déjà

    @property
    def journee(self) -> bool:
        return self.debut is None


def texte_sur_une_ligne(valeur: object, nom: str, longueur: int) -> str:
    """Un texte tapé sur l'écran : une ligne, sans espaces en trop, sans caractère de contrôle."""
    if not isinstance(valeur, str):
        raise SaisieInvalide(f"{nom} manquant.")
    propre = " ".join(valeur.split())
    if any(ord(c) < 32 or 127 <= ord(c) < 160 for c in propre):
        raise SaisieInvalide(f"{nom} : caractère non permis.")
    if len(propre) > longueur:
        raise SaisieInvalide(f"{nom} trop long ({longueur} caractères au plus).")
    return propre


def heure_d_oslo(jour: date, minutes: int) -> datetime:
    """Le jour à cette heure d'Oslo (minutes depuis minuit, 1440 et plus : les jours suivants).

    Lève SaisieInvalide si l'heure n'existe pas ce jour-là (passage à l'heure d'été). Une
    heure qui existe deux fois (retour à l'heure d'hiver) est la première des deux.
    """
    jour = jour + timedelta(days=minutes // 1440)
    locale = datetime.combine(jour, time(minutes % 1440 // 60, minutes % 60), tzinfo=FUSEAU)
    if locale.astimezone(timezone.utc).astimezone(FUSEAU).replace(tzinfo=None) != locale.replace(tzinfo=None):
        raise SaisieInvalide(
            f"{locale:%H:%M} n'existe pas cette nuit-là à Oslo : c'est le passage à l'heure d'été."
        )
    return locale


def entier(valeur: object, nom: str, minimum: int, maximum: int) -> int:
    if type(valeur) is not int or not minimum <= valeur <= maximum:
        raise SaisieInvalide(f"{nom} invalide.")
    return valeur


def lire_saisie(donnees: dict) -> Saisie:
    """Vérifie tout ce que la page envoie. Lève SaisieInvalide.

    Attendu : id (choisi par la page), titre (1 à 80 caractères), lieu (80 au plus,
    facultatif), jour ("2027-01-05"), puis soit journee vrai, soit debut (minutes depuis
    minuit) et duree (minutes, moins de 24 heures) ; reprise, vrai pour un nouvel essai.
    """
    identifiant = donnees.get("id")
    if not isinstance(identifiant, str) or not FORME_IDENTIFIANT.fullmatch(identifiant):
        raise SaisieInvalide("Identifiant d'envoi invalide.")
    titre = texte_sur_une_ligne(donnees.get("titre"), "Titre", LONGUEUR_TITRE)
    if not titre:
        raise SaisieInvalide("Titre vide.")
    lieu = texte_sur_une_ligne(donnees.get("lieu", ""), "Lieu", LONGUEUR_LIEU)
    texte_jour = donnees.get("jour")
    try:
        if not isinstance(texte_jour, str) or not FORME_JOUR.fullmatch(texte_jour):
            raise ValueError(texte_jour)
        jour = date.fromisoformat(texte_jour)
    except ValueError as erreur:
        raise SaisieInvalide("Date invalide.") from erreur
    if jour.year not in ANNEES_PERMISES:
        raise SaisieInvalide("Date trop lointaine.")
    reprise = donnees.get("reprise", False) is True
    if donnees.get("journee") is True:
        return Saisie(identifiant, titre, lieu, jour, None, None, reprise)
    debut = entier(donnees.get("debut"), "Heure de début", 0, 1439)
    duree = entier(donnees.get("duree"), "Durée", 1, 1439)
    heure_debut = heure_d_oslo(jour, debut)
    heure_fin = heure_d_oslo(jour, debut + duree)
    if heure_fin <= heure_debut:
        raise SaisieInvalide("La fin doit être après le début.")
    return Saisie(identifiant, titre, lieu, jour, heure_debut, heure_fin, reprise)


def corps_pour_google(saisie: Saisie) -> dict:
    """La demande envoyée à Google : ces champs seulement, jamais d'invité."""
    if saisie.journee:
        debut = {"date": saisie.jour.isoformat()}
        fin = {"date": (saisie.jour + timedelta(days=1)).isoformat()}  # fin exclue : le lendemain
    else:
        debut = {"dateTime": saisie.debut.isoformat(timespec="seconds"), "timeZone": "Europe/Oslo"}  # type: ignore[union-attr]
        fin = {"dateTime": saisie.fin.isoformat(timespec="seconds"), "timeZone": "Europe/Oslo"}  # type: ignore[union-attr]
    corps: dict = {
        "id": saisie.identifiant,
        "summary": saisie.titre,
        "start": debut,
        "end": fin,
        "reminders": {"useDefault": True},
    }
    if saisie.lieu:
        corps["location"] = saisie.lieu
    return corps


def evenement_de_la_saisie(saisie: Saisie) -> Evenement:
    """L'événement tel que Tavla l'a envoyé, pour le montrer avant la prochaine lecture."""
    if saisie.journee:
        return Evenement(
            saisie.titre, True, None, None, saisie.jour, saisie.jour + timedelta(days=1),
            lieu=saisie.lieu, identifiant=saisie.identifiant,
        )
    return Evenement(saisie.titre, False, saisie.debut, saisie.fin, lieu=saisie.lieu, identifiant=saisie.identifiant)


def premier_jour(evenement: Evenement) -> date:
    if evenement.journee:
        return evenement.jour_debut  # type: ignore[return-value]
    return evenement.debut.astimezone(FUSEAU).date()  # type: ignore[union-attr]


def erreur_de_google(reponse: Reponse, action: str) -> Exception:
    """L'erreur à lever pour une réponse inattendue : ErreurAcces si Google refuse pour de
    bon, ValueError si c'est passager (trop de requêtes, panne de Google)."""
    if reponse.statut == 429 or (reponse.statut == 403 and b"ratelimitexceeded" in reponse.corps.lower()):
        return ValueError(f"trop de requêtes (code {reponse.statut})")
    if reponse.statut in (400, 401, 403, 404):
        return ErreurAcces(f"Google refuse {action} (code {reponse.statut}).")
    return ValueError(f"code {reponse.statut}")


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
        requete_json: Callable[[str, dict[str, str], object], Reponse] = requete_post_json,
    ) -> None:
        self.reglages = reglages
        self._fichier_client = fichier_client
        self._fichier_jeton = fichier_jeton
        self._fichier_cache = fichier_cache
        self._get = requete_get
        self._post = requete_post
        self._post_json = requete_json
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._arret = threading.Event()

        self._jeton_acces: str | None = None
        self._fin_jeton: datetime | None = None
        self._rafraichissement: str | None = None  # le jeton du fichier qui a donné _jeton_acces
        self._evenements: list[Evenement] | None = None
        self._jour: date | None = None  # jour des événements gardés
        self._recu_a: datetime | None = None
        self._erreur: str | None = None
        self._acces_refuse = False  # autorisation absente, expirée ou retirée
        self._nb_erreurs = 0
        self._prochaine: datetime | None = None
        self._mois: dict[str, tuple[datetime, list[Evenement]]] = {}  # "2027-04" : (lu à, événements)
        # Ajouts : un seul à la fois. Pour chaque identifiant déjà envoyé, l'événement ajouté,
        # ou "incertain" si Google n'a pas répondu (il existe peut-être).
        self._verrou_ajout = threading.Lock()
        self._envois: dict[str, Evenement | str] = {}
        self._recents: dict[str, tuple[datetime, Evenement]] = {}  # ajoutés il y a peu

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
            evenements = self._avec_recents(self._lire(aujourd_hui, maintenant), maintenant)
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
            evenements = self._avec_recents(self._lire_url(url, maintenant), maintenant)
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
        # Les fichiers sont relus à chaque fois : après une nouvelle autorisation (la
        # permission d'ajouter, par exemple), le nouveau jeton sert tout de suite.
        client = lire_client(self._fichier_client)
        jeton = lire_jeton(self._fichier_jeton)
        with self._verrou:
            if (
                not forcer
                and self._jeton_acces
                and self._fin_jeton
                and self._rafraichissement == jeton
                and maintenant < self._fin_jeton - MARGE_JETON
            ):
                return self._jeton_acces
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
            self._rafraichissement = jeton
            return self._jeton_acces

    # Ajout d'un événement (D-053). Aucune fonction ne modifie ni ne supprime.

    def ajout_permis(self) -> bool:
        """Vrai si le jeton enregistré permet d'ajouter : la page montre alors "Ajouter"."""
        return self.reglages.configure and peut_ajouter(self._fichier_jeton)

    def ajouter(self, donnees: dict) -> dict:
        """Ajoute un événement chez Google, une seule fois par identifiant.

        Lève SaisieInvalide si la demande n'est pas valable. Rend {"ok": True, "id", "jour"},
        ou {"ok": False, "erreur": "panne"} quand Google ne répond pas (l'événement existe
        peut-être : le nouvel essai le vérifie), ou {"ok": False, "erreur": "refus"}.
        Le journal ne contient jamais le titre ni le lieu.
        """
        saisie = lire_saisie(donnees)
        if not self.ajout_permis():
            journal.warning("Agenda : ajout demandé sans la permission d'ajouter.")
            return {"ok": False, "erreur": "refus", "message": MESSAGE_REFUS}
        with self._verrou_ajout:  # deux touchers, ou un nouvel essai pendant l'attente : l'un après l'autre
            with self._verrou:
                deja = self._envois.get(saisie.identifiant)
            if isinstance(deja, Evenement):
                return self._reussite(deja)  # déjà ajouté : rien de plus chez Google
            maintenant = self._horloge()
            try:
                evenement = None
                if deja is not None or saisie.reprise:
                    evenement = self._lire_evenement(saisie.identifiant, maintenant)
                if evenement is None:
                    evenement = self._inserer(saisie, maintenant)
            except ErreurAcces as erreur:
                journal.warning("Agenda : ajout refusé : %s", erreur)
                self._retenir(saisie.identifiant, "incertain")
                return {"ok": False, "erreur": "refus", "message": MESSAGE_REFUS}
            except (OSError, ValueError) as erreur:
                journal.warning("Agenda : pas de réponse de Google pour un ajout : %s", type(erreur).__name__)
                self._retenir(saisie.identifiant, "incertain")
                return {"ok": False, "erreur": "panne", "message": MESSAGE_PANNE}
            self._retenir(saisie.identifiant, evenement)
        self._montrer(evenement, maintenant)
        journal.info("Agenda : événement ajouté.")
        return self._reussite(evenement)

    def _url_evenements(self) -> str:
        return URL_EVENEMENTS.format(agenda=urllib.parse.quote(self.reglages.agenda, safe=""))

    def _inserer(self, saisie: Saisie, maintenant: datetime) -> Evenement:
        """events.insert. Lève ErreurAcces (refus), OSError ou ValueError (pas de réponse sûre)."""
        corps = corps_pour_google(saisie)
        for essai in range(2):
            jeton = self._jeton_valide(maintenant, forcer=essai > 0)
            reponse = self._post_json(self._url_evenements(), {"Authorization": f"Bearer {jeton}"}, corps)
            if reponse.statut == 401 and essai == 0:
                continue  # jeton d'accès refusé : un nouveau, une seule fois
            if reponse.statut in (200, 201):
                try:
                    lus = lire_evenements({"items": [json.loads(reponse.corps)]})
                except ValueError:
                    lus = []
                return lus[0] if lus else evenement_de_la_saisie(saisie)
            if reponse.statut == 409:
                # L'identifiant existe déjà : un envoi précédent est arrivé chez Google.
                try:
                    existant = self._lire_evenement(saisie.identifiant, maintenant)
                except (ErreurAcces, OSError, ValueError):
                    existant = None
                return existant or evenement_de_la_saisie(saisie)
            raise erreur_de_google(reponse, "l'ajout")
        raise ErreurAcces("Google refuse l'ajout.")

    def _lire_evenement(self, identifiant: str, maintenant: datetime) -> Evenement | None:
        """events.get : l'événement de cet identifiant, ou None s'il n'existe pas (ou plus)."""
        url = URL_EVENEMENT.format(
            agenda=urllib.parse.quote(self.reglages.agenda, safe=""), evenement=identifiant
        )
        for essai in range(2):
            jeton = self._jeton_valide(maintenant, forcer=essai > 0)
            reponse = self._get(url, {"Authorization": f"Bearer {jeton}", "Accept-Encoding": "gzip"})
            if reponse.statut == 401 and essai == 0:
                continue
            if reponse.statut in (404, 410):
                return None
            if reponse.statut != 200:
                raise erreur_de_google(reponse, "la lecture de l'événement")
            lus = lire_evenements({"items": [json.loads(reponse.corps)]})
            return lus[0] if lus else None  # supprimé ("cancelled") : comme absent
        raise ErreurAcces("Google refuse la lecture de l'événement.")

    def _retenir(self, identifiant: str, valeur: Evenement | str) -> None:
        with self._verrou:
            self._envois.pop(identifiant, None)
            self._envois[identifiant] = valeur
            while len(self._envois) > NB_ENVOIS_GARDES:
                del self._envois[next(iter(self._envois))]

    def _montrer(self, evenement: Evenement, maintenant: datetime) -> None:
        """L'événement ajouté apparaît tout de suite : dans les 7 jours gardés, et dans le mois
        relu à la prochaine demande. Il reste ajouté aux lectures des 5 minutes suivantes, au
        cas où Google ne le renverrait pas encore."""
        with self._verrou:
            self._recents[evenement.identifiant] = (maintenant, evenement)
            if self._evenements is not None:
                self._evenements = [
                    e for e in self._evenements if e.identifiant != evenement.identifiant
                ] + [evenement]
            self._mois.clear()
        self._enregistrer_cache()

    def _avec_recents(self, evenements: list[Evenement], maintenant: datetime) -> list[Evenement]:
        """Ajoute à une lecture de Google les événements ajoutés il y a peu qu'elle n'a pas
        encore. Un événement que Google a renvoyé une fois est oublié ici : s'il est supprimé
        ensuite sur le téléphone, il disparaît de Tavla à la lecture suivante."""
        presents = {e.identifiant for e in evenements if e.identifiant}
        with self._verrou:
            for cle, (quand, _) in list(self._recents.items()):
                if cle in presents or not timedelta(0) <= maintenant - quand <= DUREE_RECENTS:
                    del self._recents[cle]
            recents = [e for _, e in self._recents.values()]
        return evenements + recents

    @staticmethod
    def _reussite(evenement: Evenement) -> dict:
        return {"ok": True, "id": evenement.identifiant, "jour": premier_jour(evenement).isoformat()}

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
                    e.get("identifiant", ""),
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
                        "identifiant": e.identifiant,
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
        # "ajout" : la page montre "Ajouter" seulement si le jeton le permet.
        commun = {"aujourdhui": aujourd_hui.isoformat(), "ajout": self.ajout_permis()}

        if not self.reglages.configure:
            return {"etat": "reglage", "message": MESSAGE_REGLAGE, "evenements": [], "a_venir": [], **commun}
        if evenements is None or jour != aujourd_hui:
            # Rien de lu pour aujourd'hui : les événements d'hier ne sont pas montrés.
            etat = "reglage" if acces_refuse else ("indisponible" if erreur else "attente")
            message = erreur or "Chargement de l'agenda…"
            return {"etat": etat, "message": message, "evenements": [], "a_venir": [], **commun}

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
            **commun,
        }
