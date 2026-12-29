"""Météo de Met.no : Locationforecast 2.0, variante compact.

Règles de Met.no suivies ici (https://api.met.no/doc/TermsOfService, lu le 14/12/2026) :
- chaque requête porte un User-Agent qui nomme l'application et donne un contact ;
- aucune nouvelle requête avant l'heure donnée par l'en-tête Expires ;
- If-Modified-Since reprend le Last-Modified précédent : Met.no répond 304 si rien n'a changé ;
- coordonnées à 4 décimales au plus (arrondies dans reglages.py) ;
- réponses compressées en gzip acceptées ;
- un code 203 signale une version dépréciée de l'API : il est noté dans le journal ;
- les requêtes planifiées partent avec un petit décalage au hasard, pas à l'heure pile.

Les heures de l'API sont en UTC. L'écran les montre en heure d'Oslo.
La dernière prévision reçue est gardée sur le disque (local/cache/) et reste affichée
quand Met.no ne répond pas.
"""

from __future__ import annotations

import email.utils
import json
import logging
import math
import os
import random
import re
import threading
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from . import NOM_APPLICATION, VERSION
from .reglages import ReglagesMeteo
from .reseau import Reponse, requete_get

URL_BASE = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
FUSEAU = ZoneInfo("Europe/Oslo")

DUREE_PAR_DEFAUT = timedelta(minutes=30)  # si la réponse n'a pas d'en-tête Expires valide
INTERVALLE_MINIMUM = timedelta(minutes=5)  # jamais deux requêtes plus proches que ça
ATTENTES_APRES_ERREUR = [timedelta(minutes=m) for m in (5, 10, 20, 30)]
ATTENTE_APRES_REFUS = timedelta(hours=1)  # code 403
ATTENTE_APRES_429 = timedelta(minutes=30)  # code 429 sans en-tête Retry-After
DECALAGE_SECONDES = (5.0, 60.0)  # décalage au hasard avant une requête planifiée
REVEIL_MAXIMUM_SECONDES = 300.0  # la boucle se réveille au moins toutes les 5 minutes

# L'accueil montre les 6 premières heures et aujourd'hui ; la vue détaillée (toucher
# sur le bloc) montre tout.
NB_HEURES = 24
NB_JOURS = 7
# Quatre périodes par jour (D-038), comme Yr : nuit, matin, après-midi, soir.
PERIODES = ("Nuit", "Matin", "Après-midi", "Soir")  # 0-6 h, 6-12 h, 12-18 h, 18-24 h
# Début de la pluie ou de la neige sur l'accueil : dans les 12 prochaines heures, dès
# 0,1 mm en une heure.
HORIZON_PRECIPITATION = 12
SEUIL_PRECIPITATION = 0.1

MESSAGE_REGLAGE = "Réglage manquant : le contact pour Met.no, dans local/reglages.toml."

JOURS_SEMAINE = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]

# Libellés français des codes de Met.no. Le code complet peut finir par _day, _night ou
# _polartwilight : le libellé dépend seulement de la partie avant le "_".
# Les fautes de frappe "lightssleet..." et "lightssnow..." sont celles de Met.no.
LIBELLES = {
    "clearsky": "Ciel dégagé",
    "fair": "Peu nuageux",
    "partlycloudy": "Partiellement nuageux",
    "cloudy": "Nuageux",
    "fog": "Brouillard",
    "lightrainshowers": "Faibles averses de pluie",
    "rainshowers": "Averses de pluie",
    "heavyrainshowers": "Fortes averses de pluie",
    "lightrainshowersandthunder": "Faibles averses de pluie et orage",
    "rainshowersandthunder": "Averses de pluie et orage",
    "heavyrainshowersandthunder": "Fortes averses de pluie et orage",
    "lightsleetshowers": "Faibles averses de neige fondue",
    "sleetshowers": "Averses de neige fondue",
    "heavysleetshowers": "Fortes averses de neige fondue",
    "lightssleetshowersandthunder": "Faibles averses de neige fondue et orage",
    "sleetshowersandthunder": "Averses de neige fondue et orage",
    "heavysleetshowersandthunder": "Fortes averses de neige fondue et orage",
    "lightsnowshowers": "Faibles averses de neige",
    "snowshowers": "Averses de neige",
    "heavysnowshowers": "Fortes averses de neige",
    "lightssnowshowersandthunder": "Faibles averses de neige et orage",
    "snowshowersandthunder": "Averses de neige et orage",
    "heavysnowshowersandthunder": "Fortes averses de neige et orage",
    "lightrain": "Pluie faible",
    "rain": "Pluie",
    "heavyrain": "Forte pluie",
    "lightrainandthunder": "Pluie faible et orage",
    "rainandthunder": "Pluie et orage",
    "heavyrainandthunder": "Forte pluie et orage",
    "lightsleet": "Neige fondue faible",
    "sleet": "Neige fondue",
    "heavysleet": "Forte neige fondue",
    "lightsleetandthunder": "Neige fondue faible et orage",
    "sleetandthunder": "Neige fondue et orage",
    "heavysleetandthunder": "Forte neige fondue et orage",
    "lightsnow": "Neige faible",
    "snow": "Neige",
    "heavysnow": "Forte neige",
    "lightsnowandthunder": "Neige faible et orage",
    "snowandthunder": "Neige et orage",
    "heavysnowandthunder": "Forte neige et orage",
}

FORME_SYMBOLE = re.compile(r"[a-z]+(_[a-z]+)?")

journal = logging.getLogger(__name__)


def maintenant_utc() -> datetime:
    return datetime.now(timezone.utc)


def arrondir(valeur: float) -> int:
    """Arrondi à l'entier le plus proche, 0,5 vers l'extérieur (-2,5 donne -3, 2,5 donne 3).

    round() de Python arrondit 0,5 vers le nombre pair (round(-2.5) donne -2).
    """
    entier = math.floor(abs(valeur) + 0.5)
    return entier if valeur >= 0 else -entier


# --- Requête ---------------------------------------------------------------------------


def construire_url(reglages: ReglagesMeteo) -> str:
    parametres = [("lat", _nombre(reglages.latitude)), ("lon", _nombre(reglages.longitude))]
    if reglages.altitude is not None:
        parametres.append(("altitude", str(reglages.altitude)))
    return f"{URL_BASE}?{urllib.parse.urlencode(parametres)}"


def construire_user_agent(reglages: ReglagesMeteo) -> str:
    """Nom de l'application, version et contact, comme le demande Met.no."""
    return f"{NOM_APPLICATION}/{VERSION} {reglages.contact}"


def _nombre(valeur: float) -> str:
    """Écrit une coordonnée avec 4 décimales au plus, sans zéros inutiles."""
    texte = f"{valeur:.4f}".rstrip("0").rstrip(".")
    return "0" if texte in ("", "-0") else texte


def lire_date_http(valeur: str | None) -> datetime | None:
    """Lit une date d'en-tête HTTP ("Mon, 14 Dec 2026 08:38:09 GMT") en UTC."""
    if not valeur:
        return None
    try:
        moment = email.utils.parsedate_to_datetime(valeur)
    except (TypeError, ValueError, IndexError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _attente_retry_after(valeur: str | None, maintenant: datetime) -> timedelta | None:
    if not valeur:
        return None
    valeur = valeur.strip()
    if valeur.isdigit():
        return timedelta(seconds=int(valeur))
    moment = lire_date_http(valeur)
    if moment is None:
        return None
    return max(moment - maintenant, timedelta(0))


def verifier_structure(donnees: object) -> None:
    """Lève ValueError si la réponse n'a pas la forme attendue de Locationforecast."""
    try:
        serie = donnees["properties"]["timeseries"]  # type: ignore[index]
    except (KeyError, TypeError) as erreur:
        raise ValueError("pas de properties.timeseries") from erreur
    if not isinstance(serie, list) or not serie:
        raise ValueError("properties.timeseries est vide")


# --- Service ---------------------------------------------------------------------------


class ServiceMeteo:
    """Garde la dernière prévision de Met.no et la met à jour quand c'est permis."""

    def __init__(
        self,
        reglages: ReglagesMeteo,
        fichier_cache: Path | None = None,
        requete: Callable[[str, dict[str, str]], Reponse] = requete_get,
        horloge: Callable[[], datetime] = maintenant_utc,
    ) -> None:
        self.reglages = reglages
        self.url = construire_url(reglages)
        self.user_agent = construire_user_agent(reglages)
        self._fichier_cache = fichier_cache
        self._requete = requete
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._arret = threading.Event()

        self._donnees: dict | None = None
        self._last_modified: str | None = None
        self._expires: datetime | None = None
        self._recu_a: datetime | None = None
        self._derniere_requete: datetime | None = None
        self._erreur: str | None = None
        self._nb_erreurs = 0
        self._prochaine_tentative: datetime | None = None

        self._charger_cache()

    # Boucle de fond

    def demarrer(self) -> None:
        """Lance la mise à jour en arrière-plan."""
        if not self.reglages.contact_valide:
            journal.warning(MESSAGE_REGLAGE)
            return
        threading.Thread(target=self._boucle, name="meteo", daemon=True).start()

    def arreter(self) -> None:
        self._arret.set()

    def _boucle(self) -> None:
        while not self._arret.is_set():
            self.actualiser()
            prochaine = self.prochaine_requete()
            attente = 0.0 if prochaine is None else (prochaine - self._horloge()).total_seconds()
            # Plafond : si l'horloge de la machine saute (réglage de l'heure au démarrage
            # du Pi), la boucle recalcule l'attente au moins toutes les 5 minutes.
            attente = min(max(attente, 0.0), REVEIL_MAXIMUM_SECONDES)
            self._arret.wait(attente + random.uniform(*DECALAGE_SECONDES))

    # Mise à jour

    def prochaine_requete(self) -> datetime | None:
        """Heure à partir de laquelle Met.no peut être interrogé de nouveau (None : tout de suite)."""
        with self._verrou:
            bornes = []
            if self._donnees is not None and self._expires is not None:
                bornes.append(self._expires)
            if self._prochaine_tentative is not None:
                bornes.append(self._prochaine_tentative)
            if self._derniere_requete is not None:
                bornes.append(self._derniere_requete + INTERVALLE_MINIMUM)
            return max(bornes) if bornes else None

    def actualiser(self) -> bool:
        """Interroge Met.no si c'est permis. Rend True si une requête est partie.

        Ne lève pas d'exception : une panne de Met.no laisse la dernière prévision en place.
        """
        if not self.reglages.contact_valide:
            with self._verrou:
                self._erreur = MESSAGE_REGLAGE
            return False

        maintenant = self._horloge()
        prochaine = self.prochaine_requete()
        if prochaine is not None and maintenant < prochaine:
            return False

        entetes = {"User-Agent": self.user_agent, "Accept-Encoding": "gzip"}
        with self._verrou:
            if self._donnees is not None and self._last_modified:
                entetes["If-Modified-Since"] = self._last_modified
            self._derniere_requete = maintenant

        try:
            reponse = self._requete(self.url, entetes)
        except (OSError, ValueError) as erreur:
            journal.warning("Met.no injoignable : %s", erreur)
            self._noter_erreur("Met.no ne répond pas.", maintenant)
            return True

        self._traiter(reponse, maintenant)
        return True

    def _traiter(self, reponse: Reponse, maintenant: datetime) -> None:
        statut = reponse.statut
        if statut in (200, 203):
            if statut == 203:
                journal.warning("Met.no signale une version dépréciée de Locationforecast (code 203).")
            try:
                donnees = json.loads(reponse.corps)
                verifier_structure(donnees)
            except ValueError as erreur:
                journal.warning("Réponse de Met.no illisible : %s", erreur)
                self._noter_erreur("Réponse de Met.no illisible.", maintenant)
                return
            with self._verrou:
                self._donnees = donnees
                self._last_modified = reponse.entete("Last-Modified")
                self._expires = _expiration(reponse, maintenant)
                self._recu_a = maintenant
                self._reussite()
                expires = self._expires
            self._enregistrer_cache()
            journal.info("Météo reçue de Met.no, valable jusqu'à %s.", _heure(expires))

        elif statut == 304 and self._donnees is not None:
            with self._verrou:
                self._expires = _expiration(reponse, maintenant)
                self._recu_a = maintenant
                self._reussite()
                expires = self._expires
            self._enregistrer_cache()
            journal.info("Météo inchangée (304), valable jusqu'à %s.", _heure(expires))

        elif statut == 429:
            attente = _attente_retry_after(reponse.entete("Retry-After"), maintenant)
            journal.warning("Met.no demande de ralentir (429).")
            self._noter_erreur("Met.no demande de ralentir.", maintenant, attente or ATTENTE_APRES_429)

        elif statut == 403:
            journal.error(
                "Met.no refuse la requête (403). Vérifier le contact dans local/reglages.toml."
            )
            self._noter_erreur("Met.no refuse la requête (403).", maintenant, ATTENTE_APRES_REFUS)

        else:
            journal.warning("Met.no a répondu %s.", statut)
            self._noter_erreur(f"Met.no a répondu {statut}.", maintenant)

    def _reussite(self) -> None:
        # Appelée sous verrou.
        self._erreur = None
        self._nb_erreurs = 0
        self._prochaine_tentative = None

    def _noter_erreur(
        self, message: str, maintenant: datetime, attente: timedelta | None = None
    ) -> None:
        with self._verrou:
            if attente is None:
                attente = ATTENTES_APRES_ERREUR[min(self._nb_erreurs, len(ATTENTES_APRES_ERREUR) - 1)]
            self._erreur = message
            self._nb_erreurs += 1
            self._prochaine_tentative = maintenant + attente

    # Cache sur le disque

    def _charger_cache(self) -> None:
        fichier = self._fichier_cache
        if fichier is None or not fichier.is_file():
            return
        try:
            contenu = json.loads(fichier.read_text(encoding="utf-8"))
            if contenu.get("url") != self.url:
                return  # autres coordonnées : la prévision gardée ne vaut plus
            verifier_structure(contenu["donnees"])
            self._donnees = contenu["donnees"]
            self._last_modified = contenu.get("last_modified")
            self._expires = _lire_iso(contenu.get("expires"))
            self._recu_a = _lire_iso(contenu.get("recu_a"))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as erreur:
            journal.warning("Cache météo ignoré : %s", erreur)
            self._donnees = None
            self._last_modified = None
            self._expires = None
            self._recu_a = None

    def _enregistrer_cache(self) -> None:
        fichier = self._fichier_cache
        if fichier is None:
            return
        with self._verrou:
            contenu = {
                "url": self.url,
                "last_modified": self._last_modified,
                "expires": self._expires.isoformat() if self._expires else None,
                "recu_a": self._recu_a.isoformat() if self._recu_a else None,
                "donnees": self._donnees,
            }
        try:
            fichier.parent.mkdir(parents=True, exist_ok=True)
            temporaire = fichier.with_name(fichier.name + ".tmp")
            temporaire.write_text(json.dumps(contenu), encoding="utf-8")
            os.replace(temporaire, fichier)
        except OSError as erreur:
            journal.warning("Cache météo non enregistré : %s", erreur)

    # Pour la page

    def etat_pour_la_page(self) -> dict:
        """Ce que la page affiche : textes et nombres prêts, heures d'Oslo."""
        with self._verrou:
            donnees = self._donnees
            erreur = self._erreur
        maintenant = self._horloge()

        resume = resumer(donnees, maintenant) if donnees is not None else resume_vide()
        prevision_de = _mise_a_jour(donnees) if donnees is not None else None

        if not self.reglages.contact_valide:
            etat, message = "reglage", MESSAGE_REGLAGE
        elif donnees is None:
            etat = "indisponible" if erreur else "attente"
            message = erreur or "Chargement de la météo…"
        elif erreur:
            etat = "ancienne"
            message = f"{erreur} Dernière prévision {decrire_moment(prevision_de, maintenant)}."
        else:
            etat = "ok"
            message = f"Prévision {decrire_moment(prevision_de, maintenant)}."
        resume.update({"etat": etat, "message": message})
        return resume


def _expiration(reponse: Reponse, maintenant: datetime) -> datetime:
    return lire_date_http(reponse.entete("Expires")) or maintenant + DUREE_PAR_DEFAUT


def _lire_iso(valeur: str | None) -> datetime | None:
    if not valeur:
        return None
    moment = datetime.fromisoformat(valeur)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _heure(moment: datetime | None) -> str:
    return moment.astimezone(FUSEAU).strftime("%H:%M") if moment else "?"


def _mise_a_jour(donnees: dict) -> datetime | None:
    try:
        return _lire_iso(donnees["properties"]["meta"]["updated_at"])
    except (KeyError, TypeError, ValueError):
        return None


# --- Résumé pour la page ---------------------------------------------------------------


def resume_vide() -> dict:
    return {"maintenant": None, "heures": [], "jours": [], "precipitation": None}


def decrire_moment(moment: datetime | None, maintenant: datetime) -> str:
    """ "de 10:28" le jour même, "du 13/12 à 10:28" sinon (heure d'Oslo)."""
    if moment is None:
        return "d'heure inconnue"
    local = moment.astimezone(FUSEAU)
    if local.date() == maintenant.astimezone(FUSEAU).date():
        return f"de {local:%H:%M}"
    return f"du {local:%d/%m} à {local:%H:%M}"


def lire_serie(donnees: dict) -> list[tuple[datetime, dict]]:
    """Points de la prévision, triés, avec leur heure en UTC. Ignore un point mal formé."""
    serie = []
    for point in donnees["properties"]["timeseries"]:
        try:
            moment = datetime.fromisoformat(point["time"])
            contenu = point["data"]
        except (KeyError, TypeError, ValueError):
            continue
        if not isinstance(contenu, dict):
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        serie.append((moment.astimezone(timezone.utc), contenu))
    serie.sort(key=lambda point: point[0])
    return serie


def resumer(donnees: dict, maintenant: datetime) -> dict:
    """Résume la prévision : l'heure en cours, les heures suivantes et les jours."""
    serie = lire_serie(donnees)
    debut = _indice_courant(serie, maintenant)
    if debut is None:
        return resume_vide()

    moment, contenu = serie[debut]
    courant = _decrire_point(moment, contenu)

    heures = []
    for moment, contenu in serie[debut + 1 :]:
        if len(heures) == NB_HEURES or "next_1_hours" not in contenu:
            break
        heures.append(_decrire_point(moment, contenu))

    return {
        "maintenant": courant,
        "heures": heures,
        "jours": _resumer_jours(serie[debut:], maintenant),
        "precipitation": _debut_precipitation(serie[debut:], maintenant),
    }


def _indice_courant(serie: list[tuple[datetime, dict]], maintenant: datetime) -> int | None:
    """Indice du point qui couvre l'heure en cours, ou du premier point à venir."""
    for indice, (moment, _) in enumerate(serie):
        if moment > maintenant:
            if indice > 0 and serie[indice - 1][0] + timedelta(hours=1) > maintenant:
                return indice - 1
            return indice
    if serie and serie[-1][0] + timedelta(hours=1) > maintenant:
        return len(serie) - 1
    return None  # prévision entièrement passée


def _details(contenu: dict) -> dict:
    details = contenu.get("instant", {}).get("details", {})
    return details if isinstance(details, dict) else {}


def _symbole_et_pluie(contenu: dict, ordre: tuple[str, ...]) -> tuple[str | None, float | None]:
    for cle in ordre:
        bloc = contenu.get(cle)
        if not isinstance(bloc, dict):
            continue
        symbole = bloc.get("summary", {}).get("symbol_code")
        pluie = bloc.get("details", {}).get("precipitation_amount")
        if isinstance(symbole, str):
            return symbole, pluie if isinstance(pluie, (int, float)) else None
    return None, None


def _pictogramme(symbole: str | None) -> dict:
    """Chemin du pictogramme officiel et libellé français d'un code de Met.no."""
    if not symbole or not FORME_SYMBOLE.fullmatch(symbole):
        return {"symbole": None, "icone": None, "libelle": ""}
    base = symbole.split("_")[0]
    return {
        "symbole": symbole,
        "icone": f"/meteo/{symbole}.svg",
        "libelle": LIBELLES.get(base, symbole),
    }


def _temperature(contenu: dict) -> int | None:
    valeur = _details(contenu).get("air_temperature")
    return arrondir(valeur) if isinstance(valeur, (int, float)) else None


def _decrire_point(moment: datetime, contenu: dict) -> dict:
    symbole, pluie = _symbole_et_pluie(contenu, ("next_1_hours", "next_6_hours", "next_12_hours"))
    vent = _details(contenu).get("wind_speed")
    return {
        "heure": f"{moment.astimezone(FUSEAU).hour} h",
        "temperature": _temperature(contenu),
        "pluie": round(pluie, 1) if pluie is not None else None,
        "vent": arrondir(vent) if isinstance(vent, (int, float)) else None,
        **_pictogramme(symbole),
    }


def _nom_du_jour(jour: date, aujourd_hui: date) -> str:
    ecart = (jour - aujourd_hui).days
    if ecart == 0:
        return "Aujourd'hui"
    if ecart == 1:
        return "Demain"
    return JOURS_SEMAINE[jour.weekday()]


def _resumer_jours(serie: list[tuple[datetime, dict]], maintenant: datetime) -> list[dict]:
    """Minimum, maximum, pluie et pictogramme pour aujourd'hui et les jours suivants.

    Pour aujourd'hui, seules les heures qui restent comptent. La pluie additionne chaque
    période une seule fois : 1 heure tant que la prévision est horaire, 6 heures ensuite.
    Le pictogramme est celui des 6 heures qui commencent le plus près de midi.
    """
    aujourd_hui = maintenant.astimezone(FUSEAU).date()
    jours_voulus = [aujourd_hui + timedelta(days=n) for n in range(NB_JOURS)]
    par_jour: dict[date, dict] = {
        jour: {"temperatures": [], "pluie": 0.0, "midi": None, "periodes": [None] * len(PERIODES)}
        for jour in jours_voulus
    }

    couvert_jusqua: datetime | None = None
    for moment, contenu in serie:
        local = moment.astimezone(FUSEAU)
        jour = par_jour.get(local.date())
        if jour is None:
            continue

        temperature = _details(contenu).get("air_temperature")
        if isinstance(temperature, (int, float)):
            jour["temperatures"].append(temperature)

        if couvert_jusqua is None or moment >= couvert_jusqua:
            for cle, duree in (("next_1_hours", 1), ("next_6_hours", 6)):
                bloc = contenu.get(cle)
                if isinstance(bloc, dict):
                    quantite = bloc.get("details", {}).get("precipitation_amount")
                    if isinstance(quantite, (int, float)):
                        jour["pluie"] += quantite
                        couvert_jusqua = moment + timedelta(hours=duree)
                    break

        symbole, _ = _symbole_et_pluie(contenu, ("next_6_hours", "next_1_hours"))
        if symbole:
            ecart_midi = abs(local.hour + local.minute / 60 - 12)
            if jour["midi"] is None or ecart_midi < jour["midi"][0]:
                jour["midi"] = (ecart_midi, symbole)
            # Période : le pictogramme des 6 heures du premier point de la période.
            # Les périodes déjà passées aujourd'hui restent vides.
            rang = local.hour // 6
            if jour["periodes"][rang] is None:
                jour["periodes"][rang] = symbole

    resultat = []
    for jour in jours_voulus:
        valeurs = par_jour[jour]
        if not valeurs["temperatures"]:
            continue
        resultat.append(
            {
                "nom": _nom_du_jour(jour, aujourd_hui),
                "min": arrondir(min(valeurs["temperatures"])),
                "max": arrondir(max(valeurs["temperatures"])),
                "pluie": round(valeurs["pluie"], 1),
                **_pictogramme(valeurs["midi"][1] if valeurs["midi"] else None),
                "periodes": [_pictogramme(symbole) if symbole else None for symbole in valeurs["periodes"]],
            }
        )
    return resultat


def _sorte_de_precipitation(symbole: str, temperature: int | None) -> str:
    base = symbole.split("_")[0]
    if "sleet" in base:
        return "neige fondue"
    if "snow" in base:
        return "neige"
    if "rain" in base or temperature is None or temperature > 0:
        return "pluie"
    return "neige"


def _debut_precipitation(serie: list[tuple[datetime, dict]], maintenant: datetime) -> dict | None:
    """L'heure où la pluie ou la neige commence, dans les 12 prochaines heures.

    None s'il pleut déjà dans l'heure en cours (la page montre alors la quantité du
    jour), ou s'il ne pleut pas. Seules les prévisions heure par heure comptent.
    """
    aujourd_hui = maintenant.astimezone(FUSEAU).date()
    for rang, (moment, contenu) in enumerate(serie[: HORIZON_PRECIPITATION + 1]):
        bloc = contenu.get("next_1_hours")
        if not isinstance(bloc, dict):
            return None
        quantite = bloc.get("details", {}).get("precipitation_amount")
        if not isinstance(quantite, (int, float)) or quantite < SEUIL_PRECIPITATION:
            continue
        if rang == 0:
            return None
        symbole = bloc.get("summary", {}).get("symbol_code")
        local = moment.astimezone(FUSEAU)
        return {
            "sorte": _sorte_de_precipitation(symbole if isinstance(symbole, str) else "", _temperature(contenu)),
            "heure": f"{local.hour} h",
            "demain": local.date() != aujourd_hui,
        }
    return None
