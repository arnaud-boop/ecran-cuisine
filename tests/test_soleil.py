"""Tests du lever et du coucher du soleil calculés sur place (D-038), sans réseau."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone

from ecran.soleil import FUSEAU, HAUTEUR_LEVER, Soleil, hauteur, lever_et_coucher, passages
from tests.aide import Horloge, utc

# Un point public du centre d'Oslo.
LATITUDE = 59.9139
LONGITUDE = 10.7522

# Heures de l'API Sunrise 3.0 de MET Norway pour ce point, relevées le 14/12/2026
# (heure d'Oslo, à la minute).
REFERENCE_MET = {
    "2026-12-14": ("09:12", "15:10"),
    "2026-12-21": ("09:18", "15:11"),
    "2027-03-20": ("06:19", "18:30"),
    "2026-06-21": ("03:53", "22:43"),
    "2026-09-23": ("07:03", "19:14"),
}


def minutes_a_oslo(moment: datetime) -> float:
    local = moment.astimezone(FUSEAU)
    return local.hour * 60 + local.minute + local.second / 60


def minutes(texte: str) -> int:
    heures, mins = texte.split(":")
    return int(heures) * 60 + int(mins)


class TestLeverEtCoucher(unittest.TestCase):
    def test_meme_minute_que_met_norway(self):
        for jour, (lever_met, coucher_met) in REFERENCE_MET.items():
            with self.subTest(jour=jour):
                lever, coucher = lever_et_coucher(date.fromisoformat(jour), LATITUDE, LONGITUDE)
                # MET donne la minute sans les secondes : on accepte jusqu'à 2 minutes.
                self.assertLess(abs(minutes_a_oslo(lever) - minutes(lever_met)), 2)
                self.assertLess(abs(minutes_a_oslo(coucher) - minutes(coucher_met)), 2)

    def test_nuit_polaire_et_soleil_de_minuit(self):
        # À 70° de latitude nord, le soleil ne se lève pas fin décembre
        # et ne se couche pas fin juin.
        self.assertEqual(lever_et_coucher(date(2026, 12, 21), 70.0, 20.0), (None, None))
        self.assertEqual(lever_et_coucher(date(2026, 6, 21), 70.0, 20.0), (None, None))

    def test_hauteur_au_lever_et_a_midi(self):
        lever, coucher = lever_et_coucher(date(2026, 12, 14), LATITUDE, LONGITUDE)
        self.assertAlmostEqual(hauteur(lever, LATITUDE, LONGITUDE), HAUTEUR_LEVER, delta=0.05)
        self.assertAlmostEqual(hauteur(coucher, LATITUDE, LONGITUDE), HAUTEUR_LEVER, delta=0.05)
        midi = lever + (coucher - lever) / 2
        # Le 14 décembre, le soleil monte à environ 6,6° à midi.
        self.assertAlmostEqual(hauteur(midi, LATITUDE, LONGITUDE), 6.6, delta=0.3)
        self.assertLess(hauteur(utc("2026-12-14T23:00:00"), LATITUDE, LONGITUDE), -40)


class TestPassages(unittest.TestCase):
    def test_passages_autour_de_maintenant(self):
        maintenant = utc("2026-12-14T11:00:00")  # 12:00 à Oslo, en plein jour
        resultat = passages(maintenant, LATITUDE, LONGITUDE)
        self.assertEqual(resultat["etat"], "ok")
        # 36 h avant : le 12/12 à 23:00 UTC, la nuit.
        self.assertEqual(resultat["au_debut"], "nuit")
        # Lever et coucher du 13, du 14 et du 15, puis le lever du 16 (avant 11:00 UTC).
        vers = [p["vers"] for p in resultat["passages"]]
        self.assertEqual(vers, ["jour", "nuit", "jour", "nuit", "jour", "nuit", "jour"])
        moments = [datetime.fromisoformat(p["moment"]) for p in resultat["passages"]]
        self.assertEqual(moments, sorted(moments))
        for moment in moments:
            self.assertTrue(maintenant - timedelta(hours=36) <= moment <= maintenant + timedelta(hours=48))
        # Heure d'Oslo, avec son décalage, pour la page.
        self.assertTrue(resultat["passages"][0]["moment"].endswith("+01:00"))

    def test_nuit_polaire_sans_passage(self):
        resultat = passages(utc("2026-12-21T11:00:00"), 78.0, 15.0)
        self.assertEqual(resultat, {"etat": "ok", "au_debut": "nuit", "passages": []})

    def test_soleil_de_minuit_sans_passage(self):
        resultat = passages(utc("2026-06-21T23:00:00"), 78.0, 15.0)
        self.assertEqual(resultat, {"etat": "ok", "au_debut": "jour", "passages": []})

    def test_service_avec_horloge(self):
        horloge = Horloge(utc("2026-12-14T11:00:00"))
        soleil = Soleil(LATITUDE, LONGITUDE, horloge=horloge)
        premier = soleil.etat_pour_la_page()["passages"][0]["moment"]
        horloge.avancer(hours=24)
        self.assertNotEqual(soleil.etat_pour_la_page()["passages"][0]["moment"], premier)


if __name__ == "__main__":
    unittest.main()
