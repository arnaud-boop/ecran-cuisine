"""Serveur HTTP local : la page, ses fichiers et les données en JSON.

Le serveur écoute seulement sur 127.0.0.1 et ne sert que les fichiers du dossier web/.
Il refuse aussi une requête dont l'en-tête Host n'est pas 127.0.0.1 ou localhost : un
site ouvert dans le navigateur ne peut donc pas lire les données par une adresse
détournée (attaque dite "DNS rebinding").
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import threading
import urllib.parse
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import NOM_APPLICATION, VERSION
from .agenda import ServiceAgenda
from .courses import ErreurCourses, ServiceCourses
from .meteo import ServiceMeteo
from .minuteurs import ServiceMinuteurs
from .radio import stations_pour_la_page
from .recherche import ServiceRecherche
from .reglages import RACINE
from .repas import FORME_SLUG, ServiceRepas
from .soleil import Soleil
from .transports import ServiceTransports
from .veille import Ecran

ADRESSE = "127.0.0.1"
DOSSIER_WEB = RACINE / "web"

TAILLE_MAXIMUM_CORPS = 4096  # octets : un article tient en bien moins

TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}

journal = logging.getLogger(__name__)


class ServeurEcran(ThreadingHTTPServer):
    daemon_threads = True
    # Python met SO_REUSEADDR sur le port (http.server). Sous Windows, cela rend le port
    # partageable : un second programme pourrait écouter sur le même port que Tavla. On y
    # met SO_EXCLUSIVEADDRUSE à la place (voir server_bind) : un second serveur échoue,
    # comme sur le Mac.
    allow_reuse_address = os.name != "nt"
    # File d'attente des connexions. La valeur de Python (5) est trop petite : au
    # chargement, la page ouvre une dizaine de connexions d'un coup, et une connexion
    # refusée apparaît comme "Serveur local injoignable" (vu le 14/12/2026).
    request_queue_size = 64

    def __init__(
        self,
        port: int,
        meteo: ServiceMeteo,
        transports: ServiceTransports,
        repas: ServiceRepas,
        agenda: ServiceAgenda,
        ecran: Ecran,
        courses: ServiceCourses,
        soleil: Soleil | None = None,
        recherche: ServiceRecherche | None = None,
        dossier_web: Path = DOSSIER_WEB,
        premier_plan: Callable[[], None] | None = None,
        quitter: Callable[[], None] | None = None,
        minuteurs: ServiceMinuteurs | None = None,
    ) -> None:
        self.meteo = meteo
        self.transports = transports
        self.repas = repas
        self.agenda = agenda
        self.ecran = ecran
        self.courses = courses
        self.soleil = soleil
        self.recherche = recherche
        # Dans l'application seulement (tavla.py) : remettre la fenêtre devant, et la fermer.
        self.premier_plan = premier_plan
        self.quitter = quitter
        self.minuteurs = minuteurs
        self.dossier_web = dossier_web.resolve()
        super().__init__((ADRESSE, port), Gestionnaire)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows seulement
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    @property
    def port(self) -> int:
        return self.server_address[1]

    @property
    def hotes_autorises(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    @property
    def origines_autorisees(self) -> set[str]:
        return {f"http://{hote}" for hote in self.hotes_autorises}


def fichier_statique(dossier_web: Path, chemin_url: str) -> Path | None:
    """Fichier de web/ qui correspond au chemin demandé, ou None.

    Refuse tout ce qui sort de web/ (par exemple "/../local/reglages.toml"), les dossiers
    et les types de fichiers non prévus.

    Refuse aussi "\\" et ":", qu'aucun fichier de web/ n'utilise. Sous Windows, ils font un
    autre chemin : un lecteur ("C:\\..."), un partage réseau ("\\\\machine\\...", que
    Windows irait ouvrir avant toute vérification) ou une partie cachée d'un fichier
    ("app.js::$DATA").
    """
    chemin = urllib.parse.unquote(chemin_url)
    if "\x00" in chemin or "\\" in chemin or ":" in chemin:
        return None
    if chemin in ("", "/"):
        chemin = "/index.html"
    try:
        fichier = (dossier_web / chemin.lstrip("/")).resolve()
    except (OSError, ValueError):
        return None
    if not fichier.is_relative_to(dossier_web) or not fichier.is_file():
        return None
    if fichier.suffix.lower() not in TYPES:
        return None
    return fichier


class Gestionnaire(BaseHTTPRequestHandler):
    server: ServeurEcran
    server_version = f"{NOM_APPLICATION}/{VERSION}"
    sys_version = ""

    def do_GET(self) -> None:
        if not self._hote_autorise():
            self._envoyer_texte(HTTPStatus.FORBIDDEN, "Adresse non autorisée.")
            return

        adresse = urllib.parse.urlsplit(self.path)
        chemin = adresse.path

        if chemin == "/api/meteo":
            self._envoyer_json(self.server.meteo.etat_pour_la_page())
            return
        if chemin == "/api/transports":
            self._envoyer_json(self.server.transports.etat_pour_la_page())
            return
        if chemin == "/api/tram":
            self._envoyer_json(self.server.transports.parcours())
            return
        if chemin == "/api/soleil":
            # Sans point de calcul, la page garde l'apparence "jour".
            soleil = self.server.soleil
            self._envoyer_json(soleil.etat_pour_la_page() if soleil else {"etat": "reglage", "au_debut": "jour", "passages": []})
            return
        if chemin == "/api/radio":
            self._envoyer_json(stations_pour_la_page())
            return
        if chemin == "/api/courses":
            if urllib.parse.parse_qs(adresse.query).get("relire") == ["1"]:
                self.server.courses.actualiser(forcer=True)
            self._envoyer_json(self.server.courses.etat_pour_la_page())
            return
        if chemin == "/api/ecran":
            # "application" : la page est dans la fenêtre de Tavla, où l'on peut la quitter.
            self._envoyer_json({**self.server.ecran.etat(), "application": self.server.quitter is not None})
            return
        if chemin == "/api/minuteurs" and self.server.minuteurs is not None:
            self._envoyer_json(self.server.minuteurs.etat())
            return
        if chemin == "/api/agenda":
            self._envoyer_json(self.server.agenda.etat_pour_la_page())
            return
        if chemin == "/api/agenda/mois":
            demande = urllib.parse.parse_qs(adresse.query).get("mois", [""])[0]
            trouve = re.fullmatch(r"(\d{4})-(\d{2})", demande)
            try:
                if trouve is None:
                    raise ValueError(demande)
                self._envoyer_json(self.server.agenda.mois(int(trouve[1]), int(trouve[2])))
            except ValueError:
                self._envoyer_json({"erreur": "Mois invalide, forme attendue : 2027-04."}, HTTPStatus.BAD_REQUEST)
            return
        if chemin == "/api/repas":
            self._envoyer_json(self.server.repas.etat_pour_la_page())
            return
        if chemin == "/api/recette":
            slug = urllib.parse.parse_qs(adresse.query).get("slug", [""])[0]
            fiche = self.server.repas.recette(slug) if FORME_SLUG.fullmatch(slug) else None
            if fiche is None:
                self._envoyer_json({"erreur": "Fiche introuvable."}, HTTPStatus.NOT_FOUND)
            else:
                self._envoyer_json(fiche)
            return

        fichier = fichier_statique(self.server.dossier_web, chemin)
        if fichier is None:
            self._envoyer_texte(HTTPStatus.NOT_FOUND, "Introuvable.")
            return
        self._envoyer(HTTPStatus.OK, fichier.read_bytes(), TYPES[fichier.suffix.lower()], "no-cache")

    def do_POST(self) -> None:
        """Actions de la page : éteindre et rallumer l'écran, ajouter et retirer un article,
        ouvrir la fenêtre de recherche, les minuteurs, quitter l'application. Et pour un
        second lancement de l'application : remettre la première fenêtre devant.

        Une page d'un autre site, ouverte dans le même navigateur, pourrait envoyer un
        POST vers 127.0.0.1 : l'en-tête Origin, quand il est présent, doit être celui de
        l'écran.
        """
        origine = self.headers.get("Origin")
        if not self._hote_autorise() or (origine is not None and origine not in self.server.origines_autorisees):
            self._envoyer_texte(HTTPStatus.FORBIDDEN, "Adresse non autorisée.")
            return
        try:
            longueur = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            longueur = 0
        if longueur > TAILLE_MAXIMUM_CORPS:
            self._envoyer_texte(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Demande trop longue.")
            return
        corps = self.rfile.read(longueur) if longueur else b""
        try:
            donnees = json.loads(corps) if corps else {}
        except ValueError:
            donnees = None
        if not isinstance(donnees, dict):
            self._envoyer_texte(HTTPStatus.BAD_REQUEST, "Corps JSON attendu.")
            return

        chemin = urllib.parse.urlsplit(self.path).path
        if chemin == "/api/ecran/eteindre":
            self._envoyer_json(self.server.ecran.eteindre())
        elif chemin == "/api/ecran/allumer":
            self._envoyer_json(self.server.ecran.allumer())
        elif chemin in ("/api/courses/ajouter", "/api/courses/retirer"):
            try:
                if chemin.endswith("ajouter"):
                    resultat = self.server.courses.ajouter(donnees.get("article"))
                else:
                    resultat = self.server.courses.retirer(donnees.get("texte"), donnees.get("date"))
            except ErreurCourses as erreur:
                # La page garde l'article tapé et montre le message : rien n'est perdu.
                resultat = {**self.server.courses.etat_pour_la_page(), "ok": False, "annonce": str(erreur)}
            self._envoyer_json(resultat)
        elif chemin == "/api/chercher":
            # La page envoie seulement "web" ou "claude" : les adresses sont dans le serveur.
            if self.server.recherche is None:
                self._envoyer_json({"ok": False, "etat": "echec", "message": "Recherche non disponible."})
                return
            try:
                self._envoyer_json(self.server.recherche.ouvrir(donnees.get("choix")))
            except ValueError:
                self._envoyer_json({"ok": False, "erreur": "Choix inconnu."}, HTTPStatus.BAD_REQUEST)
        elif chemin.startswith("/api/minuteurs/") and self.server.minuteurs is not None:
            self._action_minuteur(chemin.removeprefix("/api/minuteurs/"), donnees)
        elif chemin == "/api/premier-plan" and self.server.premier_plan is not None:
            self.server.premier_plan()
            self._envoyer_json({"ok": True})
        elif chemin == "/api/quitter" and self.server.quitter is not None:
            # La réponse part d'abord : la fermeture arrête aussi ce serveur.
            self._envoyer_json({"ok": True})
            threading.Thread(target=self.server.quitter, name="quitter", daemon=True).start()
        else:
            self._envoyer_texte(HTTPStatus.NOT_FOUND, "Introuvable.")

    def _action_minuteur(self, action: str, donnees: dict) -> None:
        minuteurs = self.server.minuteurs
        actions = {
            "lancer": lambda: minuteurs.lancer(donnees.get("secondes")),
            "ajouter": lambda: minuteurs.ajouter(donnees.get("id"), donnees.get("minutes")),
            "arreter": lambda: minuteurs.arreter_minuteur(donnees.get("id")),
            "remettre": lambda: minuteurs.remettre(donnees.get("id")),
            "arreter-sonnerie": lambda: minuteurs.arreter_sonnerie(donnees.get("ids")),
        }
        if action not in actions:
            self._envoyer_texte(HTTPStatus.NOT_FOUND, "Introuvable.")
            return
        try:
            self._envoyer_json(actions[action]())
        except ValueError:
            self._envoyer_json({"erreur": "Demande de minuteur invalide."}, HTTPStatus.BAD_REQUEST)

    def _hote_autorise(self) -> bool:
        hote = (self.headers.get("Host") or "").strip().lower()
        return hote in self.server.hotes_autorises

    def _envoyer_json(self, donnees: dict, statut: HTTPStatus = HTTPStatus.OK) -> None:
        corps = json.dumps(donnees, ensure_ascii=False).encode("utf-8")
        self._envoyer(statut, corps, "application/json; charset=utf-8", "no-store")

    def _envoyer_texte(self, statut: HTTPStatus, texte: str) -> None:
        self._envoyer(statut, texte.encode("utf-8"), "text/plain; charset=utf-8", "no-store")

    def _envoyer(self, statut: HTTPStatus, corps: bytes, type_contenu: str, cache: str) -> None:
        self.send_response(statut)
        self.send_header("Content-Type", type_contenu)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(corps)

    def log_message(self, format: str, *args: object) -> None:
        # Le journal de chaque requête de la page n'apporte rien : niveau "debug" seulement.
        journal.debug("%s %s", self.address_string(), format % args)
