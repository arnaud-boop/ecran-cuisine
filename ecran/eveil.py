"""Empêcher la veille automatique pendant qu'un minuteur tourne, et peu après sa sonnerie
(étape 4o, durée dans minuteurs.py).

Sinon, la veille arrête tout et le minuteur ne sonne pas.

- Windows : SetThreadExecutionState, par ctypes (sans paquet). ES_SYSTEM_REQUIRED remet à
  zéro le délai de veille du système, ES_DISPLAY_REQUIRED celui de l'écran. Les deux :
  Microsoft écrit que sur un appareil "Modern Standby" sur batterie, les demandes "system
  required" s'arrêtent 5 minutes après le délai de veille (page de PowerSetRequest, lue le
  31/12/2026). Garder l'écran allumé empêche la mise en veille par inactivité. "Éteindre"
  n'est qu'une page noire sous Windows : l'écran reste donc allumé, en noir, jusqu'à la
  sonnerie. La veille demandée par le bouton d'alimentation n'est pas bloquée.
- Mac : caffeinate, tant qu'un minuteur tourne. Il s'arrête aussi seul quand le serveur
  s'arrête (option -w).
- Ailleurs : rien.

regler() est appelé par un seul fil, toujours le même (celui du service des minuteurs) :
l'état demandé par SetThreadExecutionState vaut pour le fil qui l'appelle.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

CAFFEINATE = "/usr/bin/caffeinate"

journal = logging.getLogger(__name__)


class EveilSans:
    """Système sans blocage de la veille : rien à faire."""

    def regler(self, actif: bool) -> None:
        pass


class EveilWindows:
    def __init__(self, fonction: Callable[[int], int] | None = None) -> None:
        self._fonction = fonction  # SetThreadExecutionState, chargée au premier appel
        self._actif = False

    def _appeler(self, drapeaux: int) -> int:
        if self._fonction is None:
            import ctypes

            fonction = ctypes.windll.kernel32.SetThreadExecutionState
            fonction.argtypes = [ctypes.c_uint32]
            fonction.restype = ctypes.c_uint32
            self._fonction = fonction
        return self._fonction(drapeaux)

    def regler(self, actif: bool) -> None:
        if actif == self._actif:
            return
        self._actif = actif
        drapeaux = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if actif else 0)
        try:
            reussi = self._appeler(drapeaux) != 0
        except (OSError, AttributeError) as erreur:
            journal.warning("Veille de Windows : appel impossible (%s).", erreur)
            return
        if not reussi:
            journal.warning("Veille de Windows : SetThreadExecutionState a échoué (0x%08X).", drapeaux)
        elif actif:
            journal.info("Veille de Windows bloquée : un minuteur tourne.")
        else:
            journal.info("Veille de Windows revenue à la normale.")


class EveilMac:
    def __init__(self, lanceur: Callable[..., subprocess.Popen] = subprocess.Popen, pid: int | None = None) -> None:
        self._lanceur = lanceur
        self._pid = os.getpid() if pid is None else pid
        self._processus: subprocess.Popen | None = None  # lancé ici : le seul que l'on arrête

    def regler(self, actif: bool) -> None:
        if actif:
            if self._processus is None or self._processus.poll() is not None:
                try:
                    self._processus = self._lanceur(
                        [CAFFEINATE, "-d", "-i", "-w", str(self._pid)],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                except OSError as erreur:
                    journal.warning("Veille du Mac : caffeinate n'a pas démarré (%s).", erreur)
            return
        processus, self._processus = self._processus, None
        if processus is not None and processus.poll() is None:
            processus.terminate()
            try:
                processus.wait(timeout=5)
            except subprocess.TimeoutExpired:
                processus.kill()


def eveil_du_systeme(systeme: str = sys.platform, caffeinate_present: bool | None = None) -> EveilSans | EveilWindows | EveilMac:
    if systeme == "win32":
        return EveilWindows()
    if systeme == "darwin":
        if caffeinate_present is None:
            caffeinate_present = Path(CAFFEINATE).is_file()
        if caffeinate_present:
            return EveilMac()
    return EveilSans()
