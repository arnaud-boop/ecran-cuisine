"""Tests de l'extinction : état de l'écran, rétroéclairage, pause des lectures d'Entur."""

from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from ecran.reseau import Reponse
from ecran.veille import Ecran, Retroeclairage, RetroeclairageSimule, creer_retroeclairage
from tests.aide import FauxEntur, Horloge, appel_entur, arret_entur, reponse_entur, utc
from tests.test_transports import REGLAGES, service

DEPART = utc("2026-12-14 11:00")


def reponse_type() -> Reponse:
    return reponse_entur(arret_entur("Arrêt", appel_entur("12", "Nordby", "2026-12-14T12:10:00+01:00")))


class FauxService:
    def __init__(self) -> None:
        self.appels: list[str] = []

    def suspendre(self) -> None:
        self.appels.append("suspendre")

    def reprendre(self) -> None:
        self.appels.append("reprendre")


class TestEcran(unittest.TestCase):
    def test_eteindre_puis_rallumer(self):
        horloge = Horloge(DEPART)
        faux = FauxService()
        ecran = Ecran(RetroeclairageSimule(), [faux], horloge)
        self.assertTrue(ecran.etat()["allume"])
        horloge.avancer(minutes=5)
        etat = ecran.eteindre()
        self.assertEqual((etat["allume"], etat["depuis"]), (False, "12:05"))
        self.assertEqual(etat["retroeclairage"], "simulé (écran noir dans la page)")
        self.assertTrue(ecran.allumer()["allume"])
        self.assertEqual(faux.appels, ["suspendre", "reprendre"])

    def test_deux_extinctions_de_suite(self):
        faux = FauxService()
        ecran = Ecran(RetroeclairageSimule(), [faux])
        ecran.eteindre()
        ecran.eteindre()
        ecran.allumer()
        ecran.allumer()
        self.assertEqual(faux.appels, ["suspendre", "reprendre"])

    def test_simule_sans_reglage(self):
        self.assertIsInstance(creer_retroeclairage(None), RetroeclairageSimule)


class TestRetroeclairage(unittest.TestCase):
    def test_ecrit_4_puis_0_dans_bl_power(self):
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier) / "bl_power"
            fichier.write_text("0", encoding="ascii")
            ecran = Ecran(creer_retroeclairage(fichier), [])
            ecran.eteindre()
            self.assertEqual(fichier.read_text(encoding="ascii"), "4")
            ecran.allumer()
            self.assertEqual(fichier.read_text(encoding="ascii"), "0")

    def test_fichier_inaccessible(self):
        absent = Path(tempfile.gettempdir()) / "pas-de-dossier-ici" / "bl_power"
        ecran = Ecran(Retroeclairage(absent), [])
        with self.assertLogs("ecran.veille", "ERROR"):
            etat = ecran.eteindre()
        # L'écran est quand même éteint pour la page (écran noir) ; le souci est signalé.
        self.assertEqual((etat["allume"], etat["retroeclairage_ok"]), (False, False))


class TestPauseDEntur(unittest.TestCase):
    def test_aucune_lecture_ecran_eteint(self):
        horloge = Horloge(DEPART)
        reseau = FauxEntur(reponse_type())
        transports = service(reseau, horloge)
        ecran = Ecran(RetroeclairageSimule(), [transports], horloge)
        transports.actualiser()
        ecran.eteindre()
        for _ in range(10):
            horloge.avancer(minutes=5)
            self.assertFalse(transports.actualiser())
        self.assertEqual(len(reseau.appels), 1)
        etat = transports.etat_pour_la_page()
        self.assertEqual((etat["etat"], etat["message"]), ("pause", "Écran éteint : départs non lus."))

    def test_lecture_tout_de_suite_au_rallumage(self):
        horloge = Horloge(DEPART)
        reseau = FauxEntur(reponse_type(), reponse_type())
        transports = service(reseau, horloge)
        ecran = Ecran(RetroeclairageSimule(), [transports], horloge)
        transports.actualiser()
        ecran.eteindre()
        horloge.avancer(seconds=10)  # moins que l'intervalle de 30 secondes
        ecran.allumer()
        self.assertTrue(transports._reveil.is_set(), "la boucle doit être réveillée")
        self.assertTrue(transports.actualiser())
        self.assertEqual(transports.etat_pour_la_page()["etat"], "ok")

    def test_rallumage_respecte_une_pause_demandee_par_entur(self):
        horloge = Horloge(DEPART)
        reseau = FauxEntur(Reponse(429, {"Rate-Limit-Expiry-Time": "Mon Dec 14 2026 11:02:00 GMT-0000 (GMT)"}))
        transports = service(reseau, horloge)
        ecran = Ecran(RetroeclairageSimule(), [transports], horloge)
        with self.assertLogs("ecran.transports", "WARNING"):
            transports.actualiser()
        ecran.eteindre()
        horloge.avancer(seconds=30)
        ecran.allumer()
        self.assertFalse(transports.actualiser(), "pause d'Entur jusqu'à 11:02")
        self.assertEqual(transports.prochaine_requete(), DEPART + timedelta(minutes=2))


if __name__ == "__main__":
    unittest.main()
