"""Le module partagé par serveur.py et tavla.py : création, démarrage et arrêt."""

from __future__ import annotations

import dataclasses
import http.client
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ecran.application import Application
from ecran.reglages import FICHIER_EXEMPLE, lire


class TestApplication(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        local = Path(self.dossier.name)
        self.reglages = dataclasses.replace(lire(FICHIER_EXEMPLE), port=0, dossier_cache=local / "cache")
        self.local = local

    def tearDown(self):
        self.dossier.cleanup()

    def application(self, **options):
        application = Application(self.reglages, dossier_local=self.local, **options)
        self.addCleanup(application.arreter)
        return application

    def sans_services(self, application):
        """Aucun service ne démarre pour de vrai : pas de réseau, pas de jeton."""
        for service in (application.meteo, application.transports, application.repas, application.agenda,
                        application.courses, application.recherche):
            for methode in ("demarrer", "arreter"):
                patch = mock.patch.object(service, methode)
                patch.start()
                self.addCleanup(patch.stop)

    def test_creation_et_arret(self):
        application = self.application()
        self.assertGreater(application.port, 0)
        self.assertEqual(application.url, f"http://127.0.0.1:{application.port}")
        self.assertEqual(application.recherche.profil, self.local / "navigateur")
        application.arreter()
        application.arreter()  # un second arrêt ne fait rien
        # Le port est rendu.
        with socket.socket() as essai:
            essai.bind(("127.0.0.1", application.port))

    def test_a_la_sonnerie_l_ecran_se_rallume_et_tavla_revient_devant(self):
        devant = []
        application = self.application(sonnerie=lambda: devant.append(True))
        application.ecran.eteindre()
        for appel in application.minuteurs.a_la_sonnerie:
            appel()
        self.assertTrue(application.ecran.etat()["allume"])
        self.assertEqual(devant, [True])
        # Le serveur seul (serveur.py) n'a pas de fenêtre à ramener : l'écran se rallume quand même.
        self.assertEqual(len(self.application().minuteurs.a_la_sonnerie), 1)

    def test_port_deja_pris(self):
        premiere = self.application()
        with self.assertRaises(OSError):
            Application(dataclasses.replace(self.reglages, port=premiere.port), dossier_local=self.local)

    def test_serveur_en_fond_puis_arret(self):
        application = self.application(quitter=lambda: None)
        self.sans_services(application)
        application.demarrer(en_fond=True)
        connexion = http.client.HTTPConnection("127.0.0.1", application.port, timeout=5)
        connexion.request("GET", "/api/ecran")
        self.assertTrue(json.loads(connexion.getresponse().read())["application"])
        connexion.close()
        application.meteo.demarrer.assert_called_once()
        application.recherche.demarrer.assert_called_once()
        application.arreter()
        application.recherche.arreter.assert_called_once()
        application.meteo.arreter.assert_called_once()
        # Une nouvelle Tavla reprend le port aussitôt.
        suivante = Application(dataclasses.replace(self.reglages, port=application.port), dossier_local=self.local)
        suivante.arreter()


if __name__ == "__main__":
    unittest.main()
