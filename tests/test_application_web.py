"""Routes de l'application (tavla.py) : remettre la fenêtre devant et quitter."""

from __future__ import annotations

import http.client
import json
import threading
import unittest

from ecran.serveur_web import ServeurEcran
from ecran.veille import Ecran, RetroeclairageSimule
from tests.test_serveur_web import FauxAgenda, FauxCourses, FauxRepas, FauxTransports, FausseMeteo


class TestRoutesDeLApplication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.devant = []
        cls.quitte = threading.Event()
        cls.serveur = ServeurEcran(
            0, FausseMeteo(), FauxTransports(), FauxRepas(), FauxAgenda(), Ecran(RetroeclairageSimule(), []), FauxCourses(),
            premier_plan=lambda: cls.devant.append(True), quitter=cls.quitte.set,
        )
        threading.Thread(target=cls.serveur.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.serveur.shutdown()
        cls.serveur.server_close()

    def demander(self, chemin, methode="POST", origine=None, hote=None):
        connexion = http.client.HTTPConnection("127.0.0.1", self.serveur.port, timeout=5)
        entetes = {"Content-Type": "application/json"}
        if origine:
            entetes["Origin"] = origine
        if hote:
            entetes["Host"] = hote
        connexion.request(methode, chemin, body=b"{}" if methode == "POST" else None, headers=entetes)
        reponse = connexion.getresponse()
        resultat = reponse.status, reponse.read(), reponse.getheader("Server")
        connexion.close()
        return resultat

    def test_la_page_sait_qu_elle_est_dans_l_application(self):
        statut, corps, _ = self.demander("/api/ecran", methode="GET")
        self.assertEqual(statut, 200)
        self.assertTrue(json.loads(corps)["application"])

    def test_premier_plan(self):
        avant = len(self.devant)
        statut, corps, serveur = self.demander("/api/premier-plan")
        self.assertEqual((statut, json.loads(corps)), (200, {"ok": True}))
        self.assertEqual(len(self.devant), avant + 1)
        self.assertTrue(serveur.startswith("ecran-cuisine/"))  # un second lancement reconnaît Tavla

    def test_quitter(self):
        statut, corps, _ = self.demander("/api/quitter", origine=f"http://127.0.0.1:{self.serveur.port}")
        self.assertEqual((statut, json.loads(corps)), (200, {"ok": True}))
        self.assertTrue(self.quitte.wait(2))

    def test_protegees_comme_les_autres_actions(self):
        avant = len(self.devant)
        for chemin in ("/api/premier-plan", "/api/quitter"):
            with self.subTest(chemin=chemin):
                self.assertEqual(self.demander(chemin, origine="https://site-pirate.invalid")[0], 403)
                self.assertEqual(self.demander(chemin, hote="site-pirate.invalid")[0], 403)
                self.assertEqual(self.demander(chemin, methode="GET")[0], 404)
        self.assertEqual(len(self.devant), avant)


if __name__ == "__main__":
    unittest.main()
