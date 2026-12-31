"""Empêcher la veille automatique pendant qu'un minuteur tourne (étape 4o)."""

from __future__ import annotations

import subprocess
import unittest

from ecran.eveil import (
    ES_CONTINUOUS,
    ES_DISPLAY_REQUIRED,
    ES_SYSTEM_REQUIRED,
    EveilMac,
    EveilSans,
    EveilWindows,
    eveil_du_systeme,
)


class FausseFonction:
    """Remplace SetThreadExecutionState : garde les drapeaux, rend 0 en cas d'échec."""

    def __init__(self, resultat: int = 0x80000000) -> None:
        self.appels: list[int] = []
        self.resultat = resultat

    def __call__(self, drapeaux: int) -> int:
        self.appels.append(drapeaux)
        return self.resultat


class FauxProcessus:
    def __init__(self, commande: list[str], **options) -> None:
        self.commande = commande
        self.options = options
        self.code: int | None = None
        self.termine = False

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.termine = True
        self.code = -15

    def wait(self, timeout: float | None = None) -> int:
        return self.code


class TestWindows(unittest.TestCase):
    def test_systeme_et_ecran_puis_retour_a_la_normale(self):
        fonction = FausseFonction()
        eveil = EveilWindows(fonction)
        eveil.regler(True)
        eveil.regler(True)  # déjà demandé : pas de second appel
        eveil.regler(False)
        eveil.regler(False)
        self.assertEqual(fonction.appels, [ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED, ES_CONTINUOUS])
        self.assertEqual((ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED), (0x80000000, 0x1, 0x2))

    def test_echec_ecrit_dans_le_journal(self):
        eveil = EveilWindows(FausseFonction(resultat=0))
        with self.assertLogs("ecran.eveil", level="WARNING"):
            eveil.regler(True)


class TestMac(unittest.TestCase):
    def setUp(self):
        self.lances: list[FauxProcessus] = []
        self.eveil = EveilMac(lanceur=self.lancer, pid=4242)

    def lancer(self, commande, **options):
        processus = FauxProcessus(commande, **options)
        self.lances.append(processus)
        return processus

    def test_caffeinate_le_temps_des_minuteurs(self):
        self.eveil.regler(True)
        self.eveil.regler(True)
        self.assertEqual(len(self.lances), 1)
        # -d : écran, -i : veille du système, -w : s'arrête seul avec le serveur.
        self.assertEqual(self.lances[0].commande, ["/usr/bin/caffeinate", "-d", "-i", "-w", "4242"])
        self.assertIs(self.lances[0].options["stdout"], subprocess.DEVNULL)
        self.eveil.regler(False)
        self.assertTrue(self.lances[0].termine)

    def test_relance_si_caffeinate_s_est_arrete(self):
        self.eveil.regler(True)
        self.lances[0].code = 0
        self.eveil.regler(True)
        self.assertEqual(len(self.lances), 2)

    def test_n_arrete_que_son_processus(self):
        self.eveil.regler(False)  # rien de lancé : rien à arrêter
        self.assertEqual(self.lances, [])


class TestChoix(unittest.TestCase):
    def test_selon_le_systeme(self):
        self.assertIsInstance(eveil_du_systeme("win32"), EveilWindows)
        self.assertIsInstance(eveil_du_systeme("linux"), EveilSans)
        self.assertIsInstance(eveil_du_systeme("darwin", caffeinate_present=True), EveilMac)
        self.assertIsInstance(eveil_du_systeme("darwin", caffeinate_present=False), EveilSans)
        EveilSans().regler(True)  # ne fait rien


if __name__ == "__main__":
    unittest.main()
