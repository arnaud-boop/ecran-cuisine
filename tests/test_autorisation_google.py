"""Tests de l'autorisation Google : fichiers locaux, PKCE, demandes envoyées à Google.

Le client et les jetons sont inventés.
"""

from __future__ import annotations

import base64
import hashlib
import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from ecran.autorisation_google import (
    PERMISSION,
    URL_AUTORISATION,
    Client,
    ErreurAcces,
    champs_echange,
    enregistrer_jeton,
    lire_client,
    lire_jeton,
    preparer_autorisation,
)
from tests.aide import verifier_droits_du_jeton

CLIENT = Client("id-essai", "secret-essai")


class TestFichiers(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = Path(dossier.name)

    def test_client_de_type_desktop_app(self):
        fichier = self.dossier / "google-client.json"
        fichier.write_text(json.dumps({"installed": {"client_id": "a", "client_secret": "b"}}), encoding="utf-8")
        self.assertEqual(lire_client(fichier), Client("a", "b"))

    def test_client_d_un_autre_type_refuse(self):
        fichier = self.dossier / "google-client.json"
        fichier.write_text(json.dumps({"web": {"client_id": "a", "client_secret": "b"}}), encoding="utf-8")
        with self.assertRaisesRegex(ErreurAcces, "Desktop app"):
            lire_client(fichier)

    def test_fichiers_absents(self):
        with self.assertRaisesRegex(ErreurAcces, "console Google"):
            lire_client(self.dossier / "absent.json")
        with self.assertRaisesRegex(ErreurAcces, "autoriser_agenda.py"):
            lire_jeton(self.dossier / "absent.json")

    def test_jeton_lisible_par_le_seul_utilisateur(self):
        fichier = self.dossier / "local" / "google-jeton.json"
        enregistrer_jeton("rafraichir-essai", PERMISSION, fichier)
        self.assertEqual(lire_jeton(fichier), "rafraichir-essai")
        verifier_droits_du_jeton(self, fichier)
        # Un nouveau jeton remplace l'ancien, avec les mêmes droits.
        enregistrer_jeton("rafraichir-autre", PERMISSION, fichier)
        self.assertEqual(lire_jeton(fichier), "rafraichir-autre")
        verifier_droits_du_jeton(self, fichier)


class TestAutorisation(unittest.TestCase):
    def test_adresse_d_autorisation(self):
        demande = preparer_autorisation(CLIENT, 51234)
        adresse = urllib.parse.urlsplit(demande.url)
        parametres = dict(urllib.parse.parse_qsl(adresse.query))
        self.assertEqual(f"{adresse.scheme}://{adresse.netloc}{adresse.path}", URL_AUTORISATION)
        self.assertEqual(parametres["client_id"], "id-essai")
        self.assertEqual(parametres["redirect_uri"], "http://127.0.0.1:51234")
        self.assertEqual(parametres["response_type"], "code")
        self.assertEqual(parametres["state"], demande.etat)
        self.assertNotIn("secret-essai", demande.url)

    def test_une_seule_permission_en_lecture(self):
        parametres = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(preparer_autorisation(CLIENT, 1).url).query))
        self.assertEqual(parametres["scope"], "https://www.googleapis.com/auth/calendar.events.owned.readonly")

    def test_pkce_s256(self):
        demande = preparer_autorisation(CLIENT, 1)
        parametres = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(demande.url).query))
        attendu = base64.urlsafe_b64encode(hashlib.sha256(demande.verificateur.encode()).digest()).decode().rstrip("=")
        self.assertEqual(parametres["code_challenge_method"], "S256")
        self.assertEqual(parametres["code_challenge"], attendu)
        self.assertTrue(43 <= len(demande.verificateur) <= 128)

    def test_echange_du_code(self):
        demande = preparer_autorisation(CLIENT, 51234)
        champs = champs_echange(CLIENT, demande, "code-essai")
        self.assertEqual(champs["grant_type"], "authorization_code")
        self.assertEqual(champs["code"], "code-essai")
        self.assertEqual(champs["code_verifier"], demande.verificateur)
        self.assertEqual(champs["redirect_uri"], "http://127.0.0.1:51234")

    def test_deux_demandes_differentes(self):
        premiere, seconde = preparer_autorisation(CLIENT, 1), preparer_autorisation(CLIENT, 1)
        self.assertNotEqual(premiere.etat, seconde.etat)
        self.assertNotEqual(premiere.verificateur, seconde.verificateur)


if __name__ == "__main__":
    unittest.main()
