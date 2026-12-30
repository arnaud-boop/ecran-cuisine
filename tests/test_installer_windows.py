"""L'installateur Windows, sans Windows : chemins, raccourci attendu, comparaison.

L'écriture et la relecture du raccourci (COM de Windows) s'essaient sur la machine de
GitHub (workflow essai-windows).
"""

from __future__ import annotations

import contextlib
import io
import os
import unittest
from pathlib import Path
from unittest import mock

import installer_windows as installateur
import tavla
from ecran import IDENTIFIANT_WINDOWS


class TestInstallateur(unittest.TestCase):
    def test_raccourci_attendu(self):
        voulu = installateur.attendu()
        self.assertTrue(voulu["cible"].endswith(os.path.join("local", "python-tavla", "Scripts", "pythonw.exe")))
        self.assertEqual(voulu["arguments"], f'"{Path(tavla.__file__).resolve()}"')
        self.assertTrue(voulu["icone"].endswith("tavla.ico"))
        self.assertTrue(Path(voulu["icone"]).is_file())
        # Le même identifiant que le programme (tavla.py) : l'icône épinglée relance Tavla.
        self.assertEqual(voulu["identifiant"], IDENTIFIANT_WINDOWS)
        self.assertNotIn(" ", IDENTIFIANT_WINDOWS)
        self.assertLessEqual(len(IDENTIFIANT_WINDOWS), 128)

    def test_menu_demarrer_de_l_utilisateur(self):
        with mock.patch.dict(os.environ, {"APPDATA": os.path.join("C:", "Users", "Tavla", "AppData", "Roaming")}):
            sans, avec = installateur.raccourcis(False), installateur.raccourcis(True)
        self.assertEqual([c.name for c in sans], ["Tavla.lnk"])
        self.assertEqual(sans[0].parent.name, "Programs")
        self.assertEqual(len(avec), 2)
        self.assertEqual(avec[1].parent.name, "Startup")  # seulement avec --demarrage

    def test_comparer(self):
        voulu = {"cible": r"C:\Tavla\pythonw.exe", "identifiant": IDENTIFIANT_WINDOWS}
        self.assertEqual(installateur.comparer({"cible": voulu["cible"], "identifiant": IDENTIFIANT_WINDOWS}, voulu), [])
        ecarts = installateur.comparer({"cible": r"C:\Autre\python.exe", "identifiant": None}, voulu)
        self.assertEqual(len(ecarts), 2)

    def test_hors_de_windows(self):
        if os.name == "nt":
            self.skipTest("seulement hors de Windows")
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            self.assertEqual(installateur.main([]), 1)
        self.assertIn("tavla.command", sortie.getvalue())


if __name__ == "__main__":
    unittest.main()
