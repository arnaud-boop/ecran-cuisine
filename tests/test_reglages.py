"""Tests de la lecture des réglages."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ecran.reglages import FICHIER_EXEMPLE, Arret, ErreurReglages, ReglagesMeteo, lire

MINIMUM = """
[meteo]
latitude = 59.5
longitude = 10.25
contact = "essai@exemple.org"
"""


class TestReglages(unittest.TestCase):
    def ecrire(self, texte: str) -> Path:
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        fichier = Path(dossier.name) / "reglages.toml"
        fichier.write_text(texte, encoding="utf-8")
        return fichier

    def test_exemple_du_depot_se_lit(self):
        reglages = lire(FICHIER_EXEMPLE)
        self.assertEqual(reglages.port, 8765)
        self.assertEqual((reglages.meteo.latitude, reglages.meteo.longitude), (60.1234, 11.5678))
        self.assertEqual(reglages.meteo.altitude, 100)

    def test_exemple_du_depot_n_a_que_des_valeurs_inventees(self):
        # Le dépôt est public : le contact de l'exemple doit rester une adresse invalide.
        self.assertTrue(lire(FICHIER_EXEMPLE).meteo.contact.endswith(".invalid"))
        self.assertFalse(lire(FICHIER_EXEMPLE).meteo.contact_valide)

    def test_valeurs_par_defaut(self):
        reglages = lire(self.ecrire(MINIMUM))
        self.assertEqual(reglages.port, 8765)
        self.assertIsNone(reglages.meteo.altitude)
        self.assertEqual(reglages.dossier_cache.name, "cache")

    def test_coordonnees_arrondies_a_4_decimales(self):
        texte = MINIMUM.replace("59.5", "59.123456").replace("10.25", "10.987654")
        meteo = lire(self.ecrire(texte)).meteo
        self.assertEqual((meteo.latitude, meteo.longitude), (59.1235, 10.9877))

    def test_fichier_absent(self):
        with self.assertRaisesRegex(ErreurReglages, "reglages.exemple.toml"):
            lire(Path(tempfile.gettempdir()) / "absent" / "reglages.toml")

    def test_fichier_illisible(self):
        with self.assertRaisesRegex(ErreurReglages, "illisible"):
            lire(self.ecrire("[meteo\nlatitude = "))

    def test_latitude_hors_limites(self):
        with self.assertRaisesRegex(ErreurReglages, "latitude"):
            lire(self.ecrire(MINIMUM.replace("59.5", "95")))

    def test_latitude_absente(self):
        with self.assertRaisesRegex(ErreurReglages, "latitude"):
            lire(self.ecrire(MINIMUM.replace("latitude = 59.5", "")))

    def test_section_meteo_absente(self):
        with self.assertRaisesRegex(ErreurReglages, r"\[meteo\]"):
            lire(self.ecrire("[serveur]\nport = 8765\n"))

    def test_port_invalide(self):
        with self.assertRaisesRegex(ErreurReglages, "port"):
            lire(self.ecrire("[serveur]\nport = 80\n" + MINIMUM))

    def test_exemple_sans_appel_a_entur(self):
        transports = lire(FICHIER_EXEMPLE).transports
        self.assertEqual(len(transports.arrets), 1)
        self.assertFalse(transports.client_valide)
        self.assertFalse(transports.configure)

    def test_transports_facultatif(self):
        transports = lire(self.ecrire(MINIMUM)).transports
        self.assertEqual(transports.arrets, ())
        self.assertFalse(transports.configure)

    def test_transports_un_arret_par_ligne(self):
        texte = MINIMUM + """
[transports]
client = "maison-ecrancuisine"
intervalle = 45
arrets = [
  { id = "NSR:StopPlace:1234", lignes = [12, "2N"] },
  { id = "NSR:StopPlace:99", nom = "Autre arrêt" },
]
"""
        transports = lire(self.ecrire(texte)).transports
        self.assertTrue(transports.configure)
        self.assertEqual(transports.intervalle, 45)
        self.assertEqual(
            transports.arrets,
            (Arret("NSR:StopPlace:1234", "", ("12", "2N")), Arret("NSR:StopPlace:99", "Autre arrêt", ())),
        )

    def test_transports_valeurs_refusees(self):
        cas = {
            "client": 'client = "Ma Maison"\narrets = []',
            "intervalle": 'client = "maison-ecran"\nintervalle = 10',
            "identifiant": 'client = "maison-ecran"\narrets = [{ id = "Rue des Lilas" }]',
            "lignes": 'client = "maison-ecran"\narrets = [{ id = "NSR:StopPlace:1", lignes = "12" }]',
        }
        for mot, section in cas.items():
            with self.subTest(mot=mot):
                with self.assertRaisesRegex(ErreurReglages, r"\[transports\]"):
                    lire(self.ecrire(MINIMUM + "\n[transports]\n" + section + "\n"))

    def test_repas(self):
        exemple = lire(FICHIER_EXEMPLE).repas
        self.assertFalse(exemple.configure)
        self.assertFalse(lire(self.ecrire(MINIMUM)).repas.configure)
        texte = MINIMUM + '\n[repas]\ndepot = "proprietaire-essai/cuisine"\nbranche = "v5"\nintervalle = 20\n'
        repas = lire(self.ecrire(texte)).repas
        self.assertTrue(repas.configure)
        self.assertEqual((repas.depot, repas.branche, repas.intervalle), ("proprietaire-essai/cuisine", "v5", 20))

    def test_repas_valeurs_refusees(self):
        for section in ('depot = "pas un dépôt"', 'depot = "a/b"\nbranche = "../x"', 'depot = "a/b"\nintervalle = 5'):
            with self.subTest(section=section):
                with self.assertRaisesRegex(ErreurReglages, r"\[repas\]"):
                    lire(self.ecrire(MINIMUM + "\n[repas]\n" + section + "\n"))

    def test_agenda(self):
        self.assertEqual(lire(FICHIER_EXEMPLE).agenda.agenda, "primary")
        self.assertFalse(lire(self.ecrire(MINIMUM)).agenda.configure)
        agenda = lire(self.ecrire(MINIMUM + "\n[agenda]\nintervalle = 10\n")).agenda
        self.assertTrue(agenda.configure)
        self.assertEqual((agenda.agenda, agenda.intervalle), ("primary", 10))

    def test_agenda_valeurs_refusees(self):
        for section in ('agenda = "un agenda"', "intervalle = 1"):
            with self.subTest(section=section):
                with self.assertRaisesRegex(ErreurReglages, r"\[agenda\]"):
                    lire(self.ecrire(MINIMUM + "\n[agenda]\n" + section + "\n"))

    def test_retroeclairage(self):
        self.assertIsNone(lire(FICHIER_EXEMPLE).retroeclairage)
        self.assertIsNone(lire(self.ecrire(MINIMUM)).retroeclairage)
        chemin = "/sys/class/backlight/ecran-essai/bl_power"
        reglages = lire(self.ecrire(MINIMUM + f'\n[ecran]\nretroeclairage = "{chemin}"\n'))
        self.assertEqual(reglages.retroeclairage, Path(chemin))  # Path : aussi sous Windows
        with self.assertRaisesRegex(ErreurReglages, r"\[ecran\]"):
            lire(self.ecrire(MINIMUM + '\n[ecran]\nretroeclairage = "/etc/passwd"\n'))

    def test_courses(self):
        exemple = lire(FICHIER_EXEMPLE).courses
        self.assertFalse(exemple.configure)
        self.assertFalse(lire(self.ecrire(MINIMUM)).courses.configure)
        courses = lire(self.ecrire(MINIMUM + '\n[courses]\ndepot = "proprietaire-essai/courses-essai"\n')).courses
        self.assertTrue(courses.configure)
        self.assertEqual((courses.fichier, courses.branche, courses.intervalle), ("courses.md", "", 5))

    def test_courses_valeurs_refusees(self):
        for section in ('depot = "pas un dépôt"', 'depot = "a/b"\nfichier = "../x.md"', 'depot = "a/b"\nfichier = "liste.exe"', 'depot = "a/b"\nintervalle = 0'):
            with self.subTest(section=section):
                with self.assertRaisesRegex(ErreurReglages, r"\[courses\]"):
                    lire(self.ecrire(MINIMUM + "\n[courses]\n" + section + "\n"))

    def test_contact_valide(self):
        def meteo(contact: str) -> ReglagesMeteo:
            return ReglagesMeteo(60.0, 11.0, None, contact)

        self.assertTrue(meteo("quelqu.un@exemple.org").contact_valide)
        self.assertTrue(meteo("https://exemple.org/contact").contact_valide)
        self.assertFalse(meteo("").contact_valide)
        self.assertFalse(meteo("adresse@exemple.invalid").contact_valide)
        self.assertFalse(meteo("pas un contact").contact_valide)


if __name__ == "__main__":
    unittest.main()
