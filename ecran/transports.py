"""Prochains départs des transports en commun : API Journey Planner v3 d'Entur.

Règles d'Entur suivies ici (developer.entur.no, pages "Getting started" et
"Rate Limiting", lues le 14/12/2026 par le fil Recherche) :
- chaque requête porte l'en-tête ET-Client-Name, "<organisation>-<application>" ;
- les en-têtes Rate-Limit-* donnent le quota : quand il reste peu de requêtes, on
  attend la fin de la fenêtre (Rate-Limit-Expiry-Time) ;
- une erreur 429 arrête les requêtes jusqu'à la fin de la fenêtre, sans nouvel essai
  immédiat.

Une seule requête GraphQL lit tous les arrêts des réglages, toutes les 30 à 60 secondes.
Quand l'écran est éteint, les lectures s'arrêtent (D-019) ; au rallumage, les départs
sont relus tout de suite, sauf si Entur a demandé une pause (quota ou erreur 429).
Les sens sont distingués par la destination affichée sur le véhicule (frontText).
Les heures d'Entur sont déjà en heure locale (+01:00 ou +02:00).
"""

from __future__ import annotations

import email.utils
import json
import logging
import random
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from .reglages import Arret, ReglagesTransports
from .reseau import Reponse, requete_post_json

URL = "https://api.entur.io/journey-planner/v3/graphql"
FUSEAU = ZoneInfo("Europe/Oslo")

NB_DEPARTS_DEMANDES = 40  # par arrêt, toutes lignes et tous sens confondus
FENETRE_SECONDES = 2 * 60 * 60  # départs des 2 prochaines heures
NB_DEPARTS_PAR_SENS = 20  # envoyés à la page : 3 sur l'accueil, tous dans la vue détaillée
DEPART_PASSE = timedelta(seconds=30)  # un départ passé depuis plus longtemps disparaît

SEUIL_QUOTA = 5  # en dessous, on attend la fin de la fenêtre de quota
ATTENTE_QUOTA_PAR_DEFAUT = timedelta(minutes=2)  # fenêtre observée : PT2M
ATTENTES_APRES_ERREUR = [timedelta(minutes=m) for m in (1, 2, 5)]
DECALAGE_SECONDES = (0.0, 5.0)

MESSAGE_REGLAGE = "Réglage manquant : la section [transports] de local/reglages.toml."
MESSAGE_PAUSE = "Écran éteint : départs non lus."

journal = logging.getLogger(__name__)

CHAMPS_ARRET = """
    id
    name
    estimatedCalls(numberOfDepartures: $nombre, timeRange: $fenetre) {
      realtime
      cancellation
      aimedDepartureTime
      expectedDepartureTime
      destinationDisplay { frontText }
      quay { id }
      serviceJourney { line { publicCode transportMode } }
    }"""


def maintenant_utc() -> datetime:
    return datetime.now(timezone.utc)


# --- Requête ---------------------------------------------------------------------------


def construire_requete(arrets: tuple[Arret, ...]) -> dict:
    """Requête GraphQL : un alias a0, a1... par arrêt, les identifiants en variables."""
    declarations = "".join(f"$id{i}: String!, " for i in range(len(arrets)))
    blocs = "".join(
        f"\n  a{i}: stopPlace(id: $id{i}) {{{CHAMPS_ARRET}\n  }}" for i in range(len(arrets))
    )
    requete = f"query Departs({declarations}$nombre: Int!, $fenetre: Int!) {{{blocs}\n}}"
    variables: dict[str, object] = {f"id{i}": arret.id for i, arret in enumerate(arrets)}
    variables.update({"nombre": NB_DEPARTS_DEMANDES, "fenetre": FENETRE_SECONDES})
    return {"query": requete, "variables": variables}


JS_DATE = re.compile(
    r"\w{3} (\w{3}) (\d{1,2}) (\d{4}) (\d{2}):(\d{2}):(\d{2}) GMT([+-]\d{2})(\d{2})"
)
MOIS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def lire_fin_de_quota(valeur: str | None) -> datetime | None:
    """Lit Rate-Limit-Expiry-Time, en UTC.

    Format observé le 14/12/2026 : "Mon Dec 14 2026 11:10:45 GMT-0000 (GMT)", celui de
    Date.toString() en JavaScript. Les formats HTTP et ISO 8601 sont aussi acceptés.
    """
    if not valeur:
        return None
    valeur = valeur.strip()
    trouve = JS_DATE.match(valeur)
    if trouve and trouve.group(1) in MOIS:
        mois, jour, annee, h, m, s, decalage_h, decalage_m = trouve.groups()
        signe = -1 if decalage_h.startswith("-") else 1
        decalage = timedelta(hours=abs(int(decalage_h)), minutes=int(decalage_m)) * signe
        try:
            moment = datetime(
                int(annee), MOIS.index(mois) + 1, int(jour), int(h), int(m), int(s),
                tzinfo=timezone(decalage),
            )
        except ValueError:
            return None
        return moment.astimezone(timezone.utc)
    try:
        moment = email.utils.parsedate_to_datetime(valeur)
    except (TypeError, ValueError, IndexError):
        try:
            moment = datetime.fromisoformat(valeur)
        except ValueError:
            return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


# --- Lecture de la réponse -------------------------------------------------------------


@dataclass(frozen=True)
class Depart:
    ligne: str
    mode: str
    destination: str
    attendu: datetime  # heure attendue, avec le temps réel quand il existe
    prevu: datetime  # heure de l'horaire
    temps_reel: bool
    annule: bool


@dataclass(frozen=True)
class ArretLu:
    id: str
    nom: str
    trouve: bool  # faux si Entur ne connaît pas l'identifiant
    departs: tuple[Depart, ...]


def lire_reponse(donnees: dict, arrets: tuple[Arret, ...]) -> list[ArretLu]:
    """Départs de chaque arrêt des réglages, filtrés par lignes. Ignore un départ mal formé.

    Lève ValueError si la réponse n'a aucune donnée (erreur GraphQL).
    """
    data = donnees.get("data") if isinstance(donnees, dict) else None
    if not isinstance(data, dict):
        erreurs = donnees.get("errors") if isinstance(donnees, dict) else None
        message = ""
        if isinstance(erreurs, list) and erreurs and isinstance(erreurs[0], dict):
            message = str(erreurs[0].get("message", ""))
        raise ValueError(f"réponse sans données {message}".strip())

    resultat = []
    for i, arret in enumerate(arrets):
        lieu = data.get(f"a{i}")
        if not isinstance(lieu, dict):
            resultat.append(ArretLu(arret.id, arret.nom or arret.id, False, ()))
            continue
        departs = []
        for appel in lieu.get("estimatedCalls") or []:
            depart = _lire_depart(appel)
            if depart is None:
                continue
            if arret.lignes and depart.ligne not in arret.lignes:
                continue
            departs.append(depart)
        nom = arret.nom or str(lieu.get("name") or arret.id)
        resultat.append(ArretLu(arret.id, nom, True, tuple(departs)))
    return resultat


def _lire_depart(appel: object) -> Depart | None:
    try:
        ligne = appel["serviceJourney"]["line"]  # type: ignore[index]
        attendu = datetime.fromisoformat(appel["expectedDepartureTime"])  # type: ignore[index]
        prevu = datetime.fromisoformat(appel["aimedDepartureTime"])  # type: ignore[index]
        destination = (appel.get("destinationDisplay") or {}).get("frontText")  # type: ignore[union-attr]
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if attendu.tzinfo is None or prevu.tzinfo is None:
        return None
    return Depart(
        ligne=str(ligne.get("publicCode") or "?"),
        mode=str(ligne.get("transportMode") or ""),
        destination=str(destination or "?"),
        attendu=attendu,
        prevu=prevu,
        temps_reel=appel.get("realtime") is True,  # type: ignore[union-attr]
        annule=appel.get("cancellation") is True,  # type: ignore[union-attr]
    )


# --- Résumé pour la page ---------------------------------------------------------------


def _cle_ligne(ligne: str) -> tuple[int, str]:
    """Trie "2", "12", "2N" dans l'ordre des numéros."""
    chiffres = re.match(r"\d+", ligne)
    return (int(chiffres.group()) if chiffres else 10**6, ligne)


def resumer(arrets: list[ArretLu], maintenant: datetime) -> list[dict]:
    """Pour chaque arrêt, les départs à venir groupés par ligne et destination."""
    resultat = []
    for arret in arrets:
        groupes: dict[tuple[str, str], list[Depart]] = {}
        for depart in arret.departs:
            if depart.attendu < maintenant - DEPART_PASSE:
                continue
            groupes.setdefault((depart.ligne, depart.destination), []).append(depart)

        sens = []
        for (ligne, destination) in sorted(groupes, key=lambda c: (_cle_ligne(c[0]), c[1])):
            departs = sorted(groupes[(ligne, destination)], key=lambda d: d.attendu)
            sens.append(
                {
                    "ligne": ligne,
                    "mode": departs[0].mode,
                    "destination": destination,
                    "departs": [
                        {
                            "heure": depart.attendu.astimezone(FUSEAU).isoformat(),
                            "temps_reel": depart.temps_reel,
                            "annule": depart.annule,
                        }
                        for depart in departs[:NB_DEPARTS_PAR_SENS]
                    ],
                }
            )
        resultat.append(
            {"nom": arret.nom, "introuvable": not arret.trouve, "sens": sens}
        )
    return resultat


# --- Service ---------------------------------------------------------------------------


class ServiceTransports:
    """Lit les départs à intervalle régulier et garde la dernière réponse valide."""

    def __init__(
        self,
        reglages: ReglagesTransports,
        requete: Callable[[str, dict[str, str], object], Reponse] = requete_post_json,
        horloge: Callable[[], datetime] = maintenant_utc,
    ) -> None:
        self.reglages = reglages
        self._requete = requete
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._arret = threading.Event()
        self._reveil = threading.Event()  # réveille la boucle : arrêt ou rallumage
        self._suspendu = False  # écran éteint : aucune lecture

        self._arrets: list[ArretLu] | None = None
        self._recu_a: datetime | None = None
        self._derniere_requete: datetime | None = None
        self._pause_jusqua: datetime | None = None  # quota épuisé ou erreur
        self._erreur: str | None = None
        self._nb_erreurs = 0

    # Boucle de fond

    def demarrer(self) -> None:
        if not self.reglages.configure:
            journal.warning(MESSAGE_REGLAGE)
            return
        threading.Thread(target=self._boucle, name="transports", daemon=True).start()

    def arreter(self) -> None:
        self._arret.set()
        self._reveil.set()

    def suspendre(self) -> None:
        """Écran éteint : plus aucune lecture d'Entur."""
        with self._verrou:
            self._suspendu = True

    def reprendre(self) -> None:
        """Écran rallumé : lecture tout de suite, sauf pause demandée par Entur."""
        with self._verrou:
            self._suspendu = False
            self._derniere_requete = None  # l'intervalle ne retarde pas cette lecture
        self._reveil.set()

    @property
    def suspendu(self) -> bool:
        with self._verrou:
            return self._suspendu

    def _boucle(self) -> None:
        while not self._arret.is_set():
            self.actualiser()
            if self.suspendu:
                attente = 300.0  # rien à lire : la boucle attend le rallumage
            else:
                prochaine = self.prochaine_requete()
                attente = 0.0 if prochaine is None else (prochaine - self._horloge()).total_seconds()
                attente = min(max(attente, 0.0), 300.0)  # recalcul au moins toutes les 5 minutes
                attente += random.uniform(*DECALAGE_SECONDES)
            self._reveil.wait(attente)
            self._reveil.clear()

    # Mise à jour

    def prochaine_requete(self) -> datetime | None:
        with self._verrou:
            bornes = []
            if self._derniere_requete is not None:
                bornes.append(self._derniere_requete + timedelta(seconds=self.reglages.intervalle))
            if self._pause_jusqua is not None:
                bornes.append(self._pause_jusqua)
            return max(bornes) if bornes else None

    def actualiser(self) -> bool:
        """Interroge Entur si c'est permis. Rend True si une requête est partie."""
        if not self.reglages.configure or self.suspendu:
            return False
        maintenant = self._horloge()
        prochaine = self.prochaine_requete()
        if prochaine is not None and maintenant < prochaine:
            return False

        with self._verrou:
            self._derniere_requete = maintenant
        entetes = {"ET-Client-Name": self.reglages.client, "Accept-Encoding": "gzip"}
        try:
            reponse = self._requete(URL, entetes, construire_requete(self.reglages.arrets))
        except (OSError, ValueError) as erreur:
            journal.warning("Entur injoignable : %s", erreur)
            self._noter_erreur("Entur ne répond pas.", maintenant)
            return True
        self._traiter(reponse, maintenant)
        return True

    def _traiter(self, reponse: Reponse, maintenant: datetime) -> None:
        fin_quota = lire_fin_de_quota(reponse.entete("Rate-Limit-Expiry-Time"))

        if reponse.statut == 429:
            attente = (fin_quota - maintenant) if fin_quota else ATTENTE_QUOTA_PAR_DEFAUT
            attente = max(attente, timedelta(seconds=self.reglages.intervalle))
            journal.warning("Entur : quota dépassé (429), pause jusqu'à %s.", _heure(maintenant + attente))
            self._noter_erreur("Entur demande de ralentir.", maintenant, attente)
            return

        if reponse.statut != 200:
            journal.warning("Entur a répondu %s.", reponse.statut)
            self._noter_erreur(f"Entur a répondu {reponse.statut}.", maintenant)
            return

        try:
            arrets = lire_reponse(json.loads(reponse.corps), self.reglages.arrets)
        except ValueError as erreur:
            journal.warning("Réponse d'Entur illisible : %s", erreur)
            self._noter_erreur("Réponse d'Entur illisible.", maintenant)
            return

        for arret in arrets:
            if not arret.trouve:
                journal.warning("Entur ne connaît pas l'arrêt %s.", arret.id)

        pause = None
        disponible = (reponse.entete("Rate-Limit-Available") or "").strip()
        if disponible.isdigit() and int(disponible) < SEUIL_QUOTA:
            pause = fin_quota or maintenant + ATTENTE_QUOTA_PAR_DEFAUT
            journal.warning("Entur : quota presque épuisé, pause jusqu'à %s.", _heure(pause))

        with self._verrou:
            self._arrets = arrets
            self._recu_a = maintenant
            self._erreur = None
            self._nb_erreurs = 0
            self._pause_jusqua = pause

    def _noter_erreur(
        self, message: str, maintenant: datetime, attente: timedelta | None = None
    ) -> None:
        with self._verrou:
            if attente is None:
                attente = ATTENTES_APRES_ERREUR[min(self._nb_erreurs, len(ATTENTES_APRES_ERREUR) - 1)]
            self._erreur = message
            self._nb_erreurs += 1
            self._pause_jusqua = maintenant + attente

    # Pour la page

    def etat_pour_la_page(self) -> dict:
        with self._verrou:
            arrets = self._arrets
            erreur = self._erreur
            recu_a = self._recu_a
        maintenant = self._horloge()

        if not self.reglages.configure:
            return {"etat": "reglage", "message": MESSAGE_REGLAGE, "arrets": []}
        if self.suspendu:
            return {
                "etat": "pause",
                "message": MESSAGE_PAUSE,
                "arrets": resumer(arrets, maintenant) if arrets is not None else [],
            }
        if arrets is None:
            return {
                "etat": "indisponible" if erreur else "attente",
                "message": erreur or "Chargement des départs…",
                "arrets": [],
            }
        if erreur:
            etat = "ancienne"
            message = f"{erreur} Départs lus à {_heure(recu_a)}."
        else:
            etat, message = "ok", f"Mis à jour à {_heure(recu_a)}."
        return {"etat": etat, "message": message, "arrets": resumer(arrets, maintenant)}


def _heure(moment: datetime | None) -> str:
    return moment.astimezone(FUSEAU).strftime("%H:%M") if moment else "?"
