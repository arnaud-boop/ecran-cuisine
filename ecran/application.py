"""Les services de Tavla et leur serveur, créés, démarrés et arrêtés ensemble.

Utilisé par serveur.py (le serveur seul : la page s'ouvre dans un navigateur) et par
tavla.py (l'application, avec sa fenêtre, D-045).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from .agenda import ServiceAgenda
from .courses import ServiceCourses
from .eveil import eveil_du_systeme
from .meteo import ServiceMeteo
from .minuteurs import ServiceMinuteurs
from .recherche import ServiceRecherche, navigateur_du_systeme
from .reglages import DOSSIER_LOCAL, Reglages
from .repas import ServiceRepas
from .serveur_web import ADRESSE, ServeurEcran
from .soleil import Soleil
from .transports import ServiceTransports
from .veille import Ecran, creer_retroeclairage


class Application:
    """Crée les services et le serveur. Lève OSError si le port est déjà pris."""

    def __init__(
        self,
        reglages: Reglages,
        premier_plan: Callable[[], None] | None = None,
        quitter: Callable[[], None] | None = None,
        dossier_local: Path = DOSSIER_LOCAL,
        sonnerie: Callable[[], None] | None = None,
    ) -> None:
        self.meteo = ServiceMeteo(reglages.meteo, fichier_cache=reglages.dossier_cache / "meteo.json")
        self.transports = ServiceTransports(reglages.transports)
        self.repas = ServiceRepas(reglages.repas, fichier_cache=reglages.dossier_cache / "repas.json")
        self.agenda = ServiceAgenda(reglages.agenda, fichier_cache=reglages.dossier_cache / "agenda.json")
        # Bouton "Chercher" (D-043) : une seconde fenêtre de navigateur, avec son profil dans
        # local/navigateur (ignoré par Git).
        self.recherche = ServiceRecherche(dossier_local / "navigateur", navigateur_du_systeme())
        # Éteint, l'écran arrête les lectures d'Entur (D-019) et ferme la fenêtre de recherche.
        self.ecran = Ecran(creer_retroeclairage(reglages.retroeclairage), [self.transports, self.recherche])
        self.courses = ServiceCourses(reglages.courses)
        # Jour et nuit selon le soleil (D-038), au point de la météo.
        self.soleil = Soleil(reglages.meteo.latitude, reglages.meteo.longitude)
        # Minuteurs (4o) : à la sonnerie, l'écran se rallume et, dans l'application, Tavla
        # passe devant la fenêtre de Chercher (sonnerie). La veille attend (minuteurs.py).
        self.minuteurs = ServiceMinuteurs(eveil_du_systeme(), [self.ecran.allumer] + ([sonnerie] if sonnerie else []))
        self.serveur = ServeurEcran(
            reglages.port, self.meteo, self.transports, self.repas, self.agenda, self.ecran, self.courses,
            self.soleil, self.recherche, premier_plan=premier_plan, quitter=quitter, minuteurs=self.minuteurs,
        )
        self._verrou = threading.Lock()
        self._arretee = False
        self._fil: threading.Thread | None = None

    @property
    def port(self) -> int:
        return self.serveur.port

    @property
    def url(self) -> str:
        return f"http://{ADRESSE}:{self.port}"

    def demarrer(self, en_fond: bool = False) -> None:
        """Démarre les services. Avec en_fond, le serveur répond aussi, dans un fil à part ;
        sinon, l'appelant lance servir()."""
        for service in (self.meteo, self.transports, self.repas, self.agenda, self.courses):
            service.demarrer()
        self.recherche.demarrer()
        self.minuteurs.demarrer()
        if en_fond:
            self._fil = threading.Thread(target=self.serveur.serve_forever, name="serveur", daemon=True)
            self._fil.start()

    def servir(self) -> None:
        self.serveur.serve_forever()

    def arreter(self) -> None:
        """Arrête la recherche, le serveur et les services, une seule fois. Un second appel
        attend la fin du premier : le programme ne se termine pas au milieu."""
        with self._verrou:
            if self._arretee:
                return
            self._arretee = True
            self.recherche.arreter()
            if self._fil is not None:
                self.serveur.shutdown()
            for service in (self.meteo, self.transports, self.repas, self.agenda, self.courses):
                service.arreter()
            self.minuteurs.arreter()  # la veille revient à la normale
            self.serveur.server_close()
