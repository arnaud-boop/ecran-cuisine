"""Fondu jour et nuit (D-038, D-039) : lisible aussi quand il est lancé en retard (4p).

Le comportement se vérifie dans un vrai navigateur (compte rendu de la 4p). Ces tests gardent
seulement les deux points qui le rendent juste, pour qu'un changement ne les perde pas.
"""

from __future__ import annotations

import re
import unittest

from ecran.reglages import RACINE


class TestFondu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.style = (RACINE / "web" / "style.css").read_text(encoding="utf-8")
        cls.app = (RACINE / "web" / "app.js").read_text(encoding="utf-8")

    def test_le_fond_part_la_ou_il_en_serait(self):
        # Chaque couleur de fond glisse pendant --duree, avec un délai --avance négatif quand le
        # fondu est lancé en retard. Sans ce délai, le fond repart du début (texte de nuit sur
        # fond de jour, contraste de 1,04 mesuré).
        bloc = re.search(r"html\.fondu-lisible \{(.*?)\}", self.style, re.S)[1]
        fonds = re.findall(r"(--[\w-]+) var\(--duree\) linear([^,;]*)", bloc)
        self.assertEqual(len(fonds), 13)
        for nom, suite in fonds:
            with self.subTest(couleur=nom):
                self.assertEqual(suite.strip(), "var(--avance)")
        self.assertIn('html.style.setProperty("--avance"', self.app)

    def test_les_textes_peuvent_avoir_deja_bascule(self):
        # --retard peut être négatif : à un réveil après la bascule, les textes sont déjà ceux
        # de la nouvelle apparence.
        lancer = re.search(r"function lancerFondu\(.*?\n}\n", self.app, re.S)[0]
        self.assertIn('html.style.setProperty("--retard", `${debut + duree * BASCULE_DES_TEXTES - 500 - maintenant}ms`)', lancer)

    def test_un_fondu_suspendu_est_repris(self):
        # Veille de la machine pendant un fondu : suivreLeSoleil le reprend ou le termine.
        suivre = re.search(r"function suivreLeSoleil\(.*?\n}\n", self.app, re.S)[0]
        self.assertIn("fonduSuspendu()", suivre)
        self.assertIn("arreterLesTransitions();", re.search(r"function terminerFondu\(.*?\n}\n", self.app, re.S)[0])


if __name__ == "__main__":
    unittest.main()
