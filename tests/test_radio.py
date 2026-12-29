"""Tests de la radio : liste des stations envoyée à la page (D-032)."""

from __future__ import annotations

import json
import unittest
import urllib.parse

from ecran.radio import STATIONS, stations_pour_la_page


class TestStations(unittest.TestCase):
    def test_trois_stations_en_direct(self):
        self.assertEqual(
            [station.nom for station in STATIONS], ["France Inter", "FIP", "Mon petit France Inter"]
        )

    def test_chaque_station_a_un_genre(self):
        for station in STATIONS:
            with self.subTest(station=station.nom):
                self.assertTrue(station.genre)

    def test_identifiants_uniques(self):
        identifiants = [station.identifiant for station in STATIONS]
        self.assertEqual(len(identifiants), len(set(identifiants)))

    def test_flux_mp3_de_radio_france(self):
        for station in STATIONS:
            with self.subTest(station=station.nom):
                adresse = urllib.parse.urlsplit(station.flux)
                self.assertEqual((adresse.scheme, adresse.hostname), ("https", "icecast.radiofrance.fr"))
                self.assertTrue(adresse.path.endswith("-midfi.mp3"))

    def test_secours_hls_publie_par_radio_france(self):
        for station in STATIONS:
            with self.subTest(station=station.nom):
                adresse = urllib.parse.urlsplit(station.secours)
                self.assertEqual((adresse.scheme, adresse.hostname), ("https", "stream.radiofrance.fr"))
                self.assertTrue(adresse.path.endswith(".m3u8"))

    def test_liste_pour_la_page(self):
        stations = json.loads(json.dumps(stations_pour_la_page()))["stations"]
        self.assertEqual(len(stations), 3)
        self.assertEqual(set(stations[0]), {"identifiant", "nom", "genre", "flux", "secours"})


if __name__ == "__main__":
    unittest.main()
