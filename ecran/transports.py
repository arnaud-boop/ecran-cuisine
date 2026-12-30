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
from .tram import DUREE_PARCOURS, construire_requete_parcours, lire_parcours, resumer_parcours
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

# Messages de perturbation (SIRI SX) que Ruter publie chez Entur, rattachés à l'arrêt,
# à chaque départ et à la ligne (D-033). Ils arrivent dans la même requête.
CHAMPS_SITUATION = (
    "situations { id summary { value language } description { value language } "
    "validityPeriod { startTime endTime } }"
)

# includeCancelledTrips vaut false par défaut chez Entur : sans lui, un trajet annulé
# disparaît de la liste au lieu d'arriver avec cancellation à true, et la page ne peut
# pas afficher "Annulé". Le schéma de la ligne (tram.py) ne le demande pas : un tram
# annulé ne roule pas.
CHAMPS_ARRET = f"""
    id
    name
    {CHAMPS_SITUATION}
    estimatedCalls(numberOfDepartures: $nombre, timeRange: $fenetre, includeCancelledTrips: true) {{
      realtime
      cancellation
      aimedDepartureTime
      expectedDepartureTime
      destinationDisplay {{ frontText }}
      quay {{ id }}
      {CHAMPS_SITUATION}
      serviceJourney {{ line {{ publicCode transportMode {CHAMPS_SITUATION} }} }}
    }}"""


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
class Message:
    """Message de perturbation de Ruter, en anglais si possible."""

    id: str
    titre: str
    texte: str
    debut: datetime | None
    fin: datetime | None

    def en_cours(self, maintenant: datetime) -> bool:
        return (self.debut is None or self.debut <= maintenant) and (
            self.fin is None or maintenant <= self.fin
        )


@dataclass(frozen=True)
class ArretLu:
    id: str
    nom: str
    trouve: bool  # faux si Entur ne connaît pas l'identifiant
    departs: tuple[Depart, ...]
    messages: tuple[Message, ...] = ()


LANGUES = ("en", "nb", "no", "nn")  # anglais d'abord (D-033), sinon norvégien


def _texte_en_anglais(textes: object) -> str:
    """Choisit le texte anglais d'une liste [{value, language}], sinon le norvégien."""
    if not isinstance(textes, list):
        return ""
    par_langue = {}
    for texte in textes:
        if isinstance(texte, dict) and isinstance(texte.get("value"), str):
            par_langue.setdefault(str(texte.get("language") or ""), texte["value"].strip())
    for langue in LANGUES:
        if par_langue.get(langue):
            return par_langue[langue]
    return next((valeur for valeur in par_langue.values() if valeur), "")


def _moment(valeur: object) -> datetime | None:
    if not isinstance(valeur, str):
        return None
    try:
        moment = datetime.fromisoformat(valeur)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def lire_messages(situations: object) -> list[Message]:
    """Messages d'une liste "situations" d'Entur. Ignore ceux sans titre."""
    messages = []
    for situation in situations if isinstance(situations, list) else []:
        if not isinstance(situation, dict):
            continue
        titre = _texte_en_anglais(situation.get("summary"))
        if not titre:
            continue
        periode = situation.get("validityPeriod") or {}
        messages.append(
            Message(
                id=str(situation.get("id") or titre),
                titre=titre,
                texte=_texte_en_anglais(situation.get("description")),
                debut=_moment(periode.get("startTime")) if isinstance(periode, dict) else None,
                fin=_moment(periode.get("endTime")) if isinstance(periode, dict) else None,
            )
        )
    return messages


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
        # Messages de l'arrêt, puis de chaque départ gardé et de sa ligne, sans doublon.
        messages = {m.id: m for m in lire_messages(lieu.get("situations"))}
        for appel in lieu.get("estimatedCalls") or []:
            depart = _lire_depart(appel)
            if depart is None:
                continue
            if arret.lignes and depart.ligne not in arret.lignes:
                continue
            departs.append(depart)
            ligne = (appel.get("serviceJourney") or {}).get("line") or {}
            for message in lire_messages(appel.get("situations")) + lire_messages(ligne.get("situations")):
                messages.setdefault(message.id, message)
        nom = arret.nom or str(lieu.get("name") or arret.id)
        resultat.append(ArretLu(arret.id, nom, True, tuple(departs), tuple(messages.values())))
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
        messages = [
            {"titre": message.titre, "texte": message.texte}
            for message in arret.messages
            if message.en_cours(maintenant)
        ]
        resultat.append(
            {"nom": arret.nom, "introuvable": not arret.trouve, "sens": sens, "messages": messages}
        )
    return resultat


def etat_du_trafic(arrets: list[dict]) -> dict:
    """Ligne d'état de l'accueil : "normal", ou les titres des perturbations en cours."""
    titres = list(dict.fromkeys(m["titre"] for arret in arrets for m in arret.get("messages", [])))
    return {"normal": not titres, "titres": titres}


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
        self._parcours: tuple[datetime, list] | None = None  # (lu à, trajets)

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
            return {"etat": "reglage", "message": MESSAGE_REGLAGE, "arrets": [], "trafic": None}
        resumes = resumer(arrets, maintenant) if arrets is not None else []
        if self.suspendu:
            etat, message = "pause", MESSAGE_PAUSE
        elif arrets is None:
            etat = "indisponible" if erreur else "attente"
            message = erreur or "Chargement des départs…"
        elif erreur:
            etat, message = "ancienne", f"{erreur} Départs lus à {_heure(recu_a)}."
        else:
            etat, message = "ok", f"Mis à jour à {_heure(recu_a)}."
        trafic = etat_du_trafic(resumes) if arrets is not None else None
        return {"etat": etat, "message": message, "arrets": resumes, "trafic": trafic}

    # Vue Tram : où sont les trams qui arrivent (lu à la demande, D-033)

    def parcours(self) -> dict:
        """Position des trams qui arrivent à chaque arrêt, entre deux arrêts de la ligne.

        Lu seulement quand la vue Tram est ouverte : la réponse est grosse (environ
        55 Ko). Gardé 25 secondes. Aucune lecture écran éteint ni pendant une pause
        demandée par Entur.
        """
        maintenant = self._horloge()
        with self._verrou:
            garde = self._parcours
            pause = self._pause_jusqua
        if not self.reglages.configure:
            return {"etat": "reglage", "lignes": []}
        if garde is not None and maintenant - garde[0] < DUREE_PARCOURS:
            return {"etat": "ok", "lignes": resumer_parcours(garde[1], maintenant)}
        if self.suspendu or (pause is not None and maintenant < pause):
            return {"etat": "ancienne" if garde else "pause", "lignes": resumer_parcours(garde[1], maintenant) if garde else []}
        entetes = {"ET-Client-Name": self.reglages.client, "Accept-Encoding": "gzip"}
        try:
            reponse = self._requete(URL, entetes, construire_requete_parcours(self.reglages.arrets))
            if reponse.statut != 200:
                raise ValueError(f"code {reponse.statut}")
            trajets = lire_parcours(json.loads(reponse.corps), self.reglages.arrets)
        except (OSError, ValueError) as erreur:
            journal.warning("Entur (parcours des trams) : %s", erreur)
            if garde is not None:
                return {"etat": "ancienne", "lignes": resumer_parcours(garde[1], maintenant)}
            return {"etat": "indisponible", "lignes": []}
        with self._verrou:
            self._parcours = (maintenant, trajets)
        return {"etat": "ok", "lignes": resumer_parcours(trajets, maintenant)}


def _heure(moment: datetime | None) -> str:
    return moment.astimezone(FUSEAU).strftime("%H:%M") if moment else "?"
