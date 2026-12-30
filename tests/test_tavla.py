"""tavla.py sans fenêtre : ces tests n'ont pas besoin de pywebview."""

from __future__ import annotations

import http.server
import logging
import socket
import tempfile
import threading
import unittest
from pathlib import Path

import tavla
from ecran.serveur_web import ServeurEcran
from ecran.veille import Ecran, RetroeclairageSimule
from tests.test_serveur_web import FauxAgenda, FauxCourses, FauxRepas, FauxTransports, FausseMeteo


def serveur_tavla(**options):
    serveur = ServeurEcran(0, FausseMeteo(), FauxTransports(), FauxRepas(), FauxAgenda(),
                           Ecran(RetroeclairageSimule(), []), FauxCourses(), **options)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    return serveur


class TestFenetre(unittest.TestCase):
    def test_windows_plein_ecran_sans_bord(self):
        self.assertEqual(tavla.options_de_fenetre("win32", None),
                         {"fullscreen": True, "frameless": True, "easy_drag": False, "on_top": False})

    def test_mac_fenetre_normale_en_16_10(self):
        options = tavla.options_de_fenetre("darwin", (1470, 956))
        self.assertNotIn("frameless", options)
        hauteur_page = options["height"] - tavla.BARRE_DE_TITRE_MAC
        self.assertAlmostEqual(options["width"] / hauteur_page, 1.6, places=2)
        self.assertLessEqual(options["width"], 1470)
        self.assertLessEqual(options["height"], 956)

    def test_mac_sans_bord_a_la_taille_de_l_ecran(self):
        options = tavla.options_de_fenetre("darwin", (1470, 956), sans_bord=True)
        self.assertEqual((options["x"], options["y"], options["width"], options["height"]), (0, 0, 1470, 956))
        self.assertTrue(options["frameless"])
        self.assertFalse(options["easy_drag"])  # la fenêtre ne bouge pas sous le doigt

    def test_adresse_en_paysage(self):
        self.assertEqual(tavla.adresse(8765), "http://127.0.0.1:8765/?sens=paysage")
        self.assertEqual(tavla.adresse(8765, "passage"), "http://127.0.0.1:8765/?sens=paysage&apparence=passage")
        self.assertEqual(tavla.lire_les_arguments(["--apparence", "passage"]).apparence, "passage")

    def test_icones_du_depot(self):
        self.assertTrue(tavla.icone_du_systeme("win32").endswith("tavla.ico"))
        self.assertTrue(tavla.icone_du_systeme("darwin").endswith("tavla-512.png"))


class TestSecondLancement(unittest.TestCase):
    def test_tavla_revient_devant(self):
        appels = []
        serveur = serveur_tavla(premier_plan=lambda: appels.append(True), quitter=lambda: None)
        self.addCleanup(serveur.server_close)
        self.addCleanup(serveur.shutdown)
        self.assertEqual(tavla.demander_le_premier_plan(serveur.port), "tavla")
        self.assertEqual(appels, [True])

    def test_serveur_de_tavla_sans_fenetre(self):
        serveur = serveur_tavla()
        self.addCleanup(serveur.server_close)
        self.addCleanup(serveur.shutdown)
        self.assertEqual(tavla.demander_le_premier_plan(serveur.port), "serveur")

    def test_autre_programme(self):
        autre = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
        threading.Thread(target=autre.serve_forever, daemon=True).start()
        self.addCleanup(autre.server_close)
        self.addCleanup(autre.shutdown)
        self.assertEqual(tavla.demander_le_premier_plan(autre.server_address[1]), "autre")

    def test_rien_ne_repond(self):
        with socket.socket() as libre:
            libre.bind(("127.0.0.1", 0))
            port = libre.getsockname()[1]
        self.assertEqual(tavla.demander_le_premier_plan(port, delai=1), "autre")

    def test_messages(self):
        self.assertIn("serveur.py", tavla.message_au_lancement("serveur", 8765))
        self.assertIn("8765", tavla.message_au_lancement("autre", 8765))
        page = tavla.page_de_message("<script>\nligne")
        self.assertIn("&lt;script&gt;<br>ligne", page)
        self.assertNotIn("<script>", page)


class TestJournal(unittest.TestCase):
    def test_fichier_de_taille_limitee(self):
        racine = logging.getLogger()
        avant = list(racine.handlers)
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier) / "local" / "tavla.log"
            try:
                gestionnaire = tavla.configurer_journal(fichier)
                self.assertEqual(gestionnaire.maxBytes, tavla.TAILLE_DU_JOURNAL)
                self.assertEqual(gestionnaire.backupCount, 1)
                logging.getLogger("tavla").info("essai du journal")
                gestionnaire.flush()
                self.assertIn("essai du journal", fichier.read_text(encoding="utf-8"))
            finally:
                for g in racine.handlers[:]:
                    if g not in avant:
                        racine.removeHandler(g)
                        g.close()

    def test_sortie_absente_vers_le_journal(self):
        # Sous pythonw, sys.stderr manque : une erreur imprévue va dans le journal.
        with self.assertLogs("tavla.sortie", level="ERROR") as vu:
            sortie = tavla.VersLeJournal(logging.ERROR)
            sortie.write("Traceback (most recent call last):\n  ligne 2\n")
            sortie.write("fin sans retour")
        self.assertEqual([r.getMessage() for r in vu.records], ["Traceback (most recent call last):", "  ligne 2"])


if __name__ == "__main__":
    unittest.main()
