"""Éteindre et rallumer l'écran.

Sur le Mac, l'extinction est simulée : la page se couvre de noir, et rien d'autre ne
change. Sur le Raspberry Pi (étape 6), le serveur coupera aussi le rétroéclairage en
écrivant dans le fichier bl_power de l'écran : 4 l'éteint, 0 le rallume
(recherche-logiciel.md, section 4.8). Ce fichier se règle dans local/reglages.toml,
section [ecran] ; sans réglage, l'extinction reste simulée.

Tant que l'écran est éteint, le serveur ne lit plus Entur (D-019). Au rallumage, les
départs sont relus tout de suite. Météo, menu et agenda gardent leur rythme.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Protocol
from zoneinfo import ZoneInfo

FUSEAU = ZoneInfo("Europe/Oslo")
VALEUR_ETEINT = "4"
VALEUR_ALLUME = "0"

journal = logging.getLogger(__name__)


class Suspendable(Protocol):
    def suspendre(self) -> None: ...

    def reprendre(self) -> None: ...


class RetroeclairageSimule:
    """Mac : rien à couper, la page affiche un écran noir."""

    description = "simulé (écran noir dans la page)"

    def regler(self, allume: bool) -> bool:
        return True


class Retroeclairage:
    """Raspberry Pi : écrit 4 (éteint) ou 0 (allumé) dans le fichier bl_power."""

    def __init__(self, chemin: Path) -> None:
        self.chemin = chemin
        self.description = f"rétroéclairage ({chemin})"

    def regler(self, allume: bool) -> bool:
        try:
            self.chemin.write_text(VALEUR_ALLUME if allume else VALEUR_ETEINT, encoding="ascii")
        except OSError as erreur:
            # L'écran noir de la page reste en place : l'extinction est alors seulement simulée.
            journal.error("Rétroéclairage non réglé (%s) : %s", self.chemin, erreur)
            return False
        return True


def creer_retroeclairage(chemin: Path | None) -> RetroeclairageSimule | Retroeclairage:
    return Retroeclairage(chemin) if chemin else RetroeclairageSimule()


class Ecran:
    """État allumé ou éteint de l'écran, partagé par la page et les services."""

    def __init__(
        self,
        retroeclairage: RetroeclairageSimule | Retroeclairage,
        a_suspendre: list[Suspendable],
        horloge: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._retroeclairage = retroeclairage
        self._a_suspendre = a_suspendre
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._allume = True
        self._depuis = horloge()
        self._retroeclairage_ok = True

    def eteindre(self) -> dict:
        with self._verrou:
            if self._allume:
                self._allume = False
                self._depuis = self._horloge()
                for service in self._a_suspendre:
                    service.suspendre()
                self._retroeclairage_ok = self._retroeclairage.regler(False)
                journal.info("Écran éteint (%s).", self._retroeclairage.description)
        return self.etat()

    def allumer(self) -> dict:
        with self._verrou:
            if not self._allume:
                self._allume = True
                self._depuis = self._horloge()
                self._retroeclairage_ok = self._retroeclairage.regler(True)
                for service in self._a_suspendre:
                    service.reprendre()
                journal.info("Écran rallumé.")
        return self.etat()

    def etat(self) -> dict:
        with self._verrou:
            return {
                "allume": self._allume,
                "depuis": self._depuis.astimezone(FUSEAU).strftime("%H:%M"),
                "retroeclairage": self._retroeclairage.description,
                "retroeclairage_ok": self._retroeclairage_ok,
            }
