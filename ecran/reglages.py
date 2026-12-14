"""Lecture des réglages de la maison.

Les vraies valeurs sont dans local/reglages.toml, ignoré par Git.
Le dépôt contient seulement reglages.exemple.toml, avec des valeurs inventées.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
DOSSIER_LOCAL = RACINE / "local"
FICHIER_LOCAL = DOSSIER_LOCAL / "reglages.toml"
FICHIER_EXEMPLE = RACINE / "reglages.exemple.toml"

PORT_PAR_DEFAUT = 8765

# Met.no demande des coordonnées à 4 décimales au plus.
DECIMALES_COORDONNEES = 4

# Entur : en-tête ET-Client-Name au format "<organisation>-<application>", en minuscules,
# sans espace. Tant que la valeur commence par "exemple-", l'écran n'appelle pas Entur.
FORME_CLIENT_ENTUR = re.compile(r"[a-z0-9_]+(-[a-z0-9_]+)+")
PREFIXE_EXEMPLE = "exemple-"
FORME_ARRET = re.compile(r"NSR:StopPlace:[0-9]+")
INTERVALLE_TRANSPORTS = (30, 60)  # secondes entre deux lectures d'Entur
INTERVALLE_TRANSPORTS_PAR_DEFAUT = 30

# Repas : dépôt GitHub public "propriétaire/nom" qui contient content/index.md et
# content/recettes/. Tant que le dépôt commence par "exemple/", l'écran ne le lit pas.
FORME_DEPOT = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
FORME_BRANCHE = re.compile(r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*")
PREFIXE_DEPOT_EXEMPLE = "exemple/"
INTERVALLE_REPAS = (15, 30)  # minutes entre deux lectures du menu
INTERVALLE_REPAS_PAR_DEFAUT = 15

# Agenda : identifiant de l'agenda Google ("primary" : l'agenda principal du compte
# autorisé). Les fichiers d'accès Google sont dans local/ (voir ecran/agenda.py).
FORME_AGENDA = re.compile(r"[A-Za-z0-9._@+-]+")
INTERVALLE_AGENDA = (2, 30)  # minutes entre deux lectures
INTERVALLE_AGENDA_PAR_DEFAUT = 5

# Courses : dépôt GitHub privé "propriétaire/nom" et fichier de la liste (D-012, D-027).
# Tant que le dépôt commence par "exemple/", l'écran ne l'écrit pas.
FORME_FICHIER_COURSES = re.compile(r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*\.(md|txt)")
INTERVALLE_COURSES = (1, 30)  # minutes entre deux relectures de la liste
INTERVALLE_COURSES_PAR_DEFAUT = 5

# Écran : fichier bl_power du rétroéclairage, sur le Raspberry Pi seulement (étape 6).
FORME_RETROECLAIRAGE = re.compile(r"/sys/class/backlight/[A-Za-z0-9_.:-]+/bl_power")


class ErreurReglages(Exception):
    """Réglage absent ou invalide. Le message s'adresse à la personne qui règle l'écran."""


@dataclass(frozen=True)
class ReglagesMeteo:
    latitude: float
    longitude: float
    altitude: int | None
    contact: str

    @property
    def contact_valide(self) -> bool:
        """Vrai si le contact ressemble à une vraie adresse e-mail ou à un site web.

        La valeur de l'exemple finit par ".invalid" : elle ne compte pas.
        """
        contact = self.contact.strip()
        if not contact or contact.lower().endswith(".invalid"):
            return False
        return "@" in contact or contact.startswith(("http://", "https://"))


@dataclass(frozen=True)
class Arret:
    id: str  # identifiant Entur, par exemple NSR:StopPlace:1234
    nom: str  # nom affiché ; vide : le nom donné par Entur
    lignes: tuple[str, ...]  # lignes gardées (numéro public) ; vide : toutes


@dataclass(frozen=True)
class ReglagesTransports:
    client: str  # valeur de l'en-tête ET-Client-Name
    arrets: tuple[Arret, ...]
    intervalle: int  # secondes

    @property
    def client_valide(self) -> bool:
        return bool(FORME_CLIENT_ENTUR.fullmatch(self.client)) and not self.client.startswith(
            PREFIXE_EXEMPLE
        )

    @property
    def configure(self) -> bool:
        return self.client_valide and bool(self.arrets)


@dataclass(frozen=True)
class ReglagesRepas:
    depot: str  # "propriétaire/nom" sur GitHub
    branche: str
    intervalle: int  # minutes

    @property
    def configure(self) -> bool:
        return (
            bool(FORME_DEPOT.fullmatch(self.depot))
            and not self.depot.startswith(PREFIXE_DEPOT_EXEMPLE)
            and bool(FORME_BRANCHE.fullmatch(self.branche))
        )


@dataclass(frozen=True)
class ReglagesAgenda:
    agenda: str  # identifiant de l'agenda Google ; vide : pas d'agenda
    intervalle: int  # minutes

    @property
    def configure(self) -> bool:
        return bool(self.agenda)


@dataclass(frozen=True)
class ReglagesCourses:
    depot: str  # "propriétaire/nom" sur GitHub, dépôt privé
    fichier: str  # chemin du fichier de la liste dans le dépôt
    branche: str  # vide : la branche par défaut du dépôt
    intervalle: int  # minutes

    @property
    def configure(self) -> bool:
        return bool(FORME_DEPOT.fullmatch(self.depot)) and not self.depot.startswith(
            PREFIXE_DEPOT_EXEMPLE
        )


@dataclass(frozen=True)
class Reglages:
    port: int
    meteo: ReglagesMeteo
    transports: ReglagesTransports
    repas: ReglagesRepas
    agenda: ReglagesAgenda
    dossier_cache: Path
    retroeclairage: Path | None = None  # None : extinction simulée (Mac)
    courses: ReglagesCourses = ReglagesCourses("", "courses.md", "", INTERVALLE_COURSES_PAR_DEFAUT)


def lire(chemin: Path = FICHIER_LOCAL) -> Reglages:
    """Lit le fichier de réglages et vérifie les valeurs."""
    if not chemin.is_file():
        raise ErreurReglages(
            f"Fichier de réglages introuvable : {chemin}\n"
            f"Copie {FICHIER_EXEMPLE.name} vers local/reglages.toml, puis remplace les valeurs."
        )
    try:
        with chemin.open("rb") as fichier:
            donnees = tomllib.load(fichier)
    except tomllib.TOMLDecodeError as erreur:
        raise ErreurReglages(f"Fichier de réglages illisible ({chemin.name}) : {erreur}") from erreur

    serveur = donnees.get("serveur", {})
    port = serveur.get("port", PORT_PAR_DEFAUT)
    if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
        raise ErreurReglages("[serveur] port doit être un nombre entier entre 1024 et 65535.")

    meteo = donnees.get("meteo")
    if not isinstance(meteo, dict):
        raise ErreurReglages("La section [meteo] manque dans les réglages.")

    return Reglages(
        port=port,
        meteo=ReglagesMeteo(
            latitude=_coordonnee(meteo, "latitude", 90),
            longitude=_coordonnee(meteo, "longitude", 180),
            altitude=_altitude(meteo),
            contact=_texte(meteo, "contact", "meteo"),
        ),
        transports=_transports(donnees.get("transports")),
        repas=_repas(donnees.get("repas")),
        agenda=_agenda(donnees.get("agenda")),
        dossier_cache=chemin.parent / "cache",
        retroeclairage=_retroeclairage(donnees.get("ecran")),
        courses=_courses(donnees.get("courses")),
    )


def _courses(section: object) -> ReglagesCourses:
    """Section [courses], facultative : sans elle, l'ajout aux courses est indisponible."""
    if section is None:
        return ReglagesCourses("", "courses.md", "", INTERVALLE_COURSES_PAR_DEFAUT)
    if not isinstance(section, dict):
        raise ErreurReglages("[courses] doit être une section.")
    depot = _texte(section, "depot", "courses")
    if depot and not FORME_DEPOT.fullmatch(depot):
        raise ErreurReglages('[courses] depot doit avoir la forme "propriétaire/nom".')
    fichier = _texte(section, "fichier", "courses") or "courses.md"
    if not FORME_FICHIER_COURSES.fullmatch(fichier) or ".." in fichier:
        raise ErreurReglages('[courses] fichier doit être un chemin simple, par exemple "courses.md".')
    branche = _texte(section, "branche", "courses")
    if branche and (not FORME_BRANCHE.fullmatch(branche) or ".." in branche):
        raise ErreurReglages("[courses] branche contient des caractères non prévus.")
    intervalle = section.get("intervalle", INTERVALLE_COURSES_PAR_DEFAUT)
    minimum, maximum = INTERVALLE_COURSES
    if not isinstance(intervalle, int) or isinstance(intervalle, bool) or not (
        minimum <= intervalle <= maximum
    ):
        raise ErreurReglages(
            f"[courses] intervalle doit être un nombre de minutes entre {minimum} et {maximum}."
        )
    return ReglagesCourses(depot, fichier, branche, intervalle)


def _retroeclairage(section: object) -> Path | None:
    """Section [ecran], facultative. Sans "retroeclairage", l'extinction est simulée."""
    if section is None:
        return None
    if not isinstance(section, dict):
        raise ErreurReglages("[ecran] doit être une section.")
    chemin = _texte(section, "retroeclairage", "ecran")
    if not chemin:
        return None
    if not FORME_RETROECLAIRAGE.fullmatch(chemin):
        raise ErreurReglages(
            "[ecran] retroeclairage doit avoir la forme /sys/class/backlight/<écran>/bl_power."
        )
    return Path(chemin)


def _agenda(section: object) -> ReglagesAgenda:
    """Section [agenda], facultative : sans elle, le bloc Agenda reste vide."""
    if section is None:
        return ReglagesAgenda("", INTERVALLE_AGENDA_PAR_DEFAUT)
    if not isinstance(section, dict):
        raise ErreurReglages("[agenda] doit être une section.")
    agenda = _texte(section, "agenda", "agenda") or "primary"
    if not FORME_AGENDA.fullmatch(agenda):
        raise ErreurReglages('[agenda] agenda contient des caractères non prévus (par exemple "primary").')
    intervalle = section.get("intervalle", INTERVALLE_AGENDA_PAR_DEFAUT)
    minimum, maximum = INTERVALLE_AGENDA
    if not isinstance(intervalle, int) or isinstance(intervalle, bool) or not (
        minimum <= intervalle <= maximum
    ):
        raise ErreurReglages(
            f"[agenda] intervalle doit être un nombre de minutes entre {minimum} et {maximum}."
        )
    return ReglagesAgenda(agenda, intervalle)


def _repas(section: object) -> ReglagesRepas:
    """Section [repas], facultative : sans elle, le bloc Dîner reste vide."""
    if section is None:
        return ReglagesRepas("", "", INTERVALLE_REPAS_PAR_DEFAUT)
    if not isinstance(section, dict):
        raise ErreurReglages("[repas] doit être une section.")
    depot = _texte(section, "depot", "repas")
    if depot and not FORME_DEPOT.fullmatch(depot):
        raise ErreurReglages('[repas] depot doit avoir la forme "propriétaire/nom".')
    branche = _texte(section, "branche", "repas") or "main"
    if not FORME_BRANCHE.fullmatch(branche) or ".." in branche:
        raise ErreurReglages("[repas] branche contient des caractères non prévus.")
    intervalle = section.get("intervalle", INTERVALLE_REPAS_PAR_DEFAUT)
    minimum, maximum = INTERVALLE_REPAS
    if not isinstance(intervalle, int) or isinstance(intervalle, bool) or not (
        minimum <= intervalle <= maximum
    ):
        raise ErreurReglages(
            f"[repas] intervalle doit être un nombre de minutes entre {minimum} et {maximum}."
        )
    return ReglagesRepas(depot, branche, intervalle)


def _transports(section: object) -> ReglagesTransports:
    """Section [transports], facultative : sans elle, le bloc Transports reste vide."""
    if section is None:
        return ReglagesTransports("", (), INTERVALLE_TRANSPORTS_PAR_DEFAUT)
    if not isinstance(section, dict):
        raise ErreurReglages("[transports] doit être une section.")

    client = _texte(section, "client", "transports")
    if client and not FORME_CLIENT_ENTUR.fullmatch(client):
        raise ErreurReglages(
            "[transports] client doit avoir la forme organisation-application, "
            "en minuscules, sans espace (par exemple maison-ecrancuisine)."
        )

    intervalle = section.get("intervalle", INTERVALLE_TRANSPORTS_PAR_DEFAUT)
    minimum, maximum = INTERVALLE_TRANSPORTS
    if not isinstance(intervalle, int) or isinstance(intervalle, bool) or not (
        minimum <= intervalle <= maximum
    ):
        raise ErreurReglages(
            f"[transports] intervalle doit être un nombre de secondes entre {minimum} et {maximum}."
        )

    arrets = section.get("arrets", [])
    if not isinstance(arrets, list):
        raise ErreurReglages("[transports] arrets doit être une liste entre crochets.")
    return ReglagesTransports(client, tuple(_arret(a) for a in arrets), intervalle)


def _arret(valeur: object) -> Arret:
    if not isinstance(valeur, dict):
        raise ErreurReglages("[transports] chaque arrêt s'écrit { id = \"NSR:StopPlace:...\" }.")
    identifiant = valeur.get("id")
    if not isinstance(identifiant, str) or not FORME_ARRET.fullmatch(identifiant.strip()):
        raise ErreurReglages(
            f"[transports] identifiant d'arrêt invalide : {identifiant!r}. "
            "Il a la forme NSR:StopPlace:1234."
        )
    nom = valeur.get("nom", "")
    if not isinstance(nom, str):
        raise ErreurReglages("[transports] le nom d'un arrêt doit être un texte entre guillemets.")
    lignes = valeur.get("lignes", [])
    if not isinstance(lignes, list) or not all(
        isinstance(ligne, (str, int)) and not isinstance(ligne, bool) for ligne in lignes
    ):
        raise ErreurReglages("[transports] lignes doit être une liste, par exemple [\"12\"].")
    return Arret(identifiant.strip(), nom.strip(), tuple(str(ligne).strip() for ligne in lignes))


def _coordonnee(section: dict, cle: str, limite: float) -> float:
    valeur = section.get(cle)
    if not isinstance(valeur, (int, float)) or isinstance(valeur, bool):
        raise ErreurReglages(f"[meteo] {cle} manque ou n'est pas un nombre.")
    if not -limite <= valeur <= limite:
        raise ErreurReglages(f"[meteo] {cle} doit être entre -{limite} et {limite}.")
    return round(float(valeur), DECIMALES_COORDONNEES)


def _altitude(section: dict) -> int | None:
    valeur = section.get("altitude")
    if valeur is None:
        return None
    if not isinstance(valeur, (int, float)) or isinstance(valeur, bool):
        raise ErreurReglages("[meteo] altitude doit être un nombre de mètres.")
    return round(valeur)


def _texte(section: dict, cle: str, nom_section: str) -> str:
    valeur = section.get(cle, "")
    if not isinstance(valeur, str):
        raise ErreurReglages(f"[{nom_section}] {cle} doit être un texte entre guillemets.")
    return valeur.strip()
