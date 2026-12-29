"""Tests de la météo : règles de Met.no, cache, heures d'Oslo et résumé pour la page."""

from __future__ import annotations

import gzip
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from ecran import meteo
from ecran.meteo import LIBELLES, ServiceMeteo, arrondir, construire_url, resumer
from ecran.reseau import Reponse, decompresser
from ecran.serveur_web import DOSSIER_WEB
from tests.aide import (
    REGLAGES_ESSAI,
    FauxReseau,
    Horloge,
    point,
    prevision,
    prevision_type,
    reponse_json,
    utc,
)

DEPART = utc("2026-12-14 07:20")
DEBUT_PREVISION = utc("2026-12-14 07:00")


def service(reseau: FauxReseau, horloge: Horloge, **options) -> ServiceMeteo:
    return ServiceMeteo(
        options.pop("reglages", REGLAGES_ESSAI), requete=reseau, horloge=horloge, **options
    )


class TestRequete(unittest.TestCase):
    def test_url_a_quatre_decimales_au_plus(self):
        reglages = replace(REGLAGES_ESSAI, latitude=60.12345678, longitude=11.5, altitude=None)
        self.assertEqual(
            construire_url(reglages),
            "https://api.met.no/weatherapi/locationforecast/2.0/compact?lat=60.1235&lon=11.5",
        )

    def test_url_avec_altitude(self):
        self.assertTrue(construire_url(REGLAGES_ESSAI).endswith("lat=60.1234&lon=11.5678&altitude=100"))

    def test_user_agent_nomme_l_application_et_donne_le_contact(self):
        reseau = FauxReseau(reponse_json(prevision_type(DEBUT_PREVISION)))
        service(reseau, Horloge(DEPART)).actualiser()
        entetes = reseau.appels[0][1]
        self.assertRegex(entetes["User-Agent"], r"^ecran-cuisine/\S+ essai@exemple\.org$")
        self.assertEqual(entetes["Accept-Encoding"], "gzip")
        self.assertNotIn("If-Modified-Since", entetes)

    def test_sans_contact_aucune_requete(self):
        reseau = FauxReseau()
        sans_contact = replace(REGLAGES_ESSAI, contact="adresse@exemple.invalid")
        service_meteo = service(reseau, Horloge(DEPART), reglages=sans_contact)
        self.assertFalse(service_meteo.actualiser())
        self.assertEqual(reseau.appels, [])
        self.assertEqual(service_meteo.etat_pour_la_page()["etat"], "reglage")

    def test_corps_gzip_decompresse(self):
        corps = b'{"a": 1}'
        self.assertEqual(decompresser(gzip.compress(corps), "gzip"), corps)
        self.assertEqual(decompresser(corps, None), corps)
        with self.assertRaises(ValueError):
            decompresser(b"pas du gzip", "gzip")


class TestCache(unittest.TestCase):
    def test_respecte_expires_puis_envoie_if_modified_since(self):
        horloge = Horloge(DEPART)
        reseau = FauxReseau(
            reponse_json(
                prevision_type(DEBUT_PREVISION),
                expires=DEPART + timedelta(minutes=30),
                last_modified="Mon, 14 Dec 2026 07:07:27 GMT",
            ),
            Reponse(304, {"Expires": "Mon, 14 Dec 2026 08:20:00 GMT"}),
        )
        service_meteo = service(reseau, horloge)

        self.assertTrue(service_meteo.actualiser())
        horloge.avancer(minutes=29)
        self.assertFalse(service_meteo.actualiser(), "requête avant l'heure Expires")
        self.assertEqual(len(reseau.appels), 1)

        horloge.avancer(minutes=2)
        self.assertTrue(service_meteo.actualiser())
        self.assertEqual(
            reseau.appels[1][1]["If-Modified-Since"], "Mon, 14 Dec 2026 07:07:27 GMT"
        )
        # Le 304 garde la prévision et donne la nouvelle heure Expires.
        self.assertEqual(service_meteo.etat_pour_la_page()["etat"], "ok")
        self.assertEqual(service_meteo.prochaine_requete(), utc("2026-12-14 08:20"))

    def test_sans_expires_attend_30_minutes(self):
        horloge = Horloge(DEPART)
        service_meteo = service(FauxReseau(reponse_json(prevision_type(DEBUT_PREVISION))), horloge)
        service_meteo.actualiser()
        self.assertEqual(service_meteo.prochaine_requete(), DEPART + timedelta(minutes=30))

    def test_expires_deja_passe_attend_quand_meme_5_minutes(self):
        horloge = Horloge(DEPART)
        reponse = reponse_json(prevision_type(DEBUT_PREVISION), expires=DEPART - timedelta(hours=1))
        service_meteo = service(FauxReseau(reponse), horloge)
        service_meteo.actualiser()
        self.assertEqual(service_meteo.prochaine_requete(), DEPART + timedelta(minutes=5))

    def test_cache_sur_le_disque_survit_a_un_redemarrage(self):
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier) / "cache" / "meteo.json"
            horloge = Horloge(DEPART)
            premier = service(
                FauxReseau(
                    reponse_json(
                        prevision_type(DEBUT_PREVISION), expires=DEPART + timedelta(minutes=30)
                    )
                ),
                horloge,
                fichier_cache=fichier,
            )
            premier.actualiser()
            self.assertTrue(fichier.is_file())

            # Redémarrage 10 minutes plus tard : la prévision est là, sans requête.
            horloge.avancer(minutes=10)
            reseau = FauxReseau()
            second = service(reseau, horloge, fichier_cache=fichier)
            self.assertFalse(second.actualiser())
            self.assertEqual(reseau.appels, [])
            self.assertIsNotNone(second.etat_pour_la_page()["maintenant"])

    def test_cache_d_autres_coordonnees_ignore(self):
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier) / "meteo.json"
            horloge = Horloge(DEPART)
            service(
                FauxReseau(reponse_json(prevision_type(DEBUT_PREVISION))),
                horloge,
                fichier_cache=fichier,
            ).actualiser()
            ailleurs = replace(REGLAGES_ESSAI, latitude=61.0)
            autre = service(FauxReseau(), horloge, fichier_cache=fichier, reglages=ailleurs)
            self.assertIsNone(autre.etat_pour_la_page()["maintenant"])

    def test_cache_abime_ignore(self):
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier) / "meteo.json"
            fichier.write_text("{pas du json", encoding="utf-8")
            with self.assertLogs("ecran.meteo", "WARNING"):
                service_meteo = service(FauxReseau(), Horloge(DEPART), fichier_cache=fichier)
            self.assertEqual(service_meteo.etat_pour_la_page()["etat"], "attente")


class TestPannes(unittest.TestCase):
    def premiere_prevision(self, horloge: Horloge, *suite: Reponse | Exception) -> ServiceMeteo:
        reseau = FauxReseau(
            reponse_json(
                prevision_type(DEBUT_PREVISION, mise_a_jour=utc("2026-12-14 06:28")),
                expires=DEPART + timedelta(minutes=30),
            ),
            *suite,
        )
        service_meteo = service(reseau, horloge)
        service_meteo.actualiser()
        horloge.avancer(minutes=31)
        return service_meteo

    def test_panne_garde_la_derniere_prevision(self):
        horloge = Horloge(DEPART)
        service_meteo = self.premiere_prevision(horloge, OSError("réseau coupé"))
        with self.assertLogs("ecran.meteo", "WARNING"):
            service_meteo.actualiser()
        etat = service_meteo.etat_pour_la_page()
        self.assertEqual(etat["etat"], "ancienne")
        self.assertIn("Met.no ne répond pas.", etat["message"])
        self.assertIn("de 07:28", etat["message"])  # 06:28 UTC = 07:28 à Oslo
        self.assertIsNotNone(etat["maintenant"])
        # Nouvel essai dans 5 minutes, puis 10, 20 et 30.
        self.assertEqual(service_meteo.prochaine_requete(), horloge.moment + timedelta(minutes=5))

    def test_attente_croissante_apres_des_erreurs(self):
        horloge = Horloge(DEPART)
        pannes = [Reponse(500), Reponse(502), Reponse(503), Reponse(500), Reponse(500)]
        service_meteo = self.premiere_prevision(horloge, *pannes)
        attentes = []
        with self.assertLogs("ecran.meteo", "WARNING"):
            for _ in pannes:
                self.assertTrue(service_meteo.actualiser())
                attente = service_meteo.prochaine_requete() - horloge.moment
                attentes.append(attente / timedelta(minutes=1))
                horloge.moment = service_meteo.prochaine_requete()
        self.assertEqual(attentes, [5, 10, 20, 30, 30])

    def test_403_attend_une_heure(self):
        horloge = Horloge(DEPART)
        service_meteo = self.premiere_prevision(horloge, Reponse(403))
        with self.assertLogs("ecran.meteo", "ERROR"):
            service_meteo.actualiser()
        self.assertEqual(service_meteo.prochaine_requete(), horloge.moment + timedelta(hours=1))

    def test_429_respecte_retry_after(self):
        horloge = Horloge(DEPART)
        service_meteo = self.premiere_prevision(horloge, Reponse(429, {"Retry-After": "900"}))
        with self.assertLogs("ecran.meteo", "WARNING"):
            service_meteo.actualiser()
        self.assertEqual(service_meteo.prochaine_requete(), horloge.moment + timedelta(minutes=15))

    def test_reponse_illisible_garde_la_prevision(self):
        horloge = Horloge(DEPART)
        service_meteo = self.premiere_prevision(horloge, Reponse(200, {}, b"<html>panne</html>"))
        with self.assertLogs("ecran.meteo", "WARNING"):
            service_meteo.actualiser()
        self.assertEqual(service_meteo.etat_pour_la_page()["etat"], "ancienne")

    def test_code_203_accepte_et_note(self):
        horloge = Horloge(DEPART)
        donnees = prevision_type(DEBUT_PREVISION)
        service_meteo = service(FauxReseau(reponse_json(donnees, statut=203)), horloge)
        with self.assertLogs("ecran.meteo", "WARNING") as journal:
            service_meteo.actualiser()
        self.assertIn("dépréciée", "\n".join(journal.output))
        self.assertEqual(service_meteo.etat_pour_la_page()["etat"], "ok")

    def test_retour_a_la_normale_apres_une_panne(self):
        horloge = Horloge(DEPART)
        service_meteo = self.premiere_prevision(
            horloge, OSError("coupé"), reponse_json(prevision_type(DEBUT_PREVISION))
        )
        with self.assertLogs("ecran.meteo", "WARNING"):
            service_meteo.actualiser()
        horloge.avancer(minutes=5)
        service_meteo.actualiser()
        self.assertEqual(service_meteo.etat_pour_la_page()["etat"], "ok")


class TestResume(unittest.TestCase):
    def test_heures_utc_converties_en_heure_d_oslo(self):
        hiver = resumer(prevision([point(utc("2026-12-14 07:00"), 1.0)]), utc("2026-12-14 07:10"))
        self.assertEqual(hiver["maintenant"]["heure"], "8 h")  # UTC+1 en hiver
        ete = resumer(prevision([point(utc("2026-07-01 10:00"), 1.0)]), utc("2026-07-01 10:10"))
        self.assertEqual(ete["maintenant"]["heure"], "12 h")  # UTC+2 en été

    def test_heure_en_cours_et_heures_suivantes(self):
        resume = resumer(prevision_type(DEBUT_PREVISION), DEPART)
        maintenant = resume["maintenant"]
        self.assertEqual(maintenant["heure"], "8 h")
        self.assertEqual(maintenant["temperature"], -10)
        self.assertEqual(maintenant["vent"], 3)
        self.assertEqual(maintenant["pluie"], 0.5)
        self.assertEqual(maintenant["symbole"], "clearsky_day")
        self.assertEqual(maintenant["icone"], "/meteo/clearsky_day.svg")
        self.assertEqual(maintenant["libelle"], "Ciel dégagé")
        self.assertEqual(
            [heure["heure"] for heure in resume["heures"][:6]],
            ["9 h", "10 h", "11 h", "12 h", "13 h", "14 h"],
        )
        self.assertEqual(len(resume["heures"]), 24)
        self.assertEqual(resume["heures"][0]["vent"], 3)

    def test_trois_jours(self):
        jours = resumer(prevision_type(DEBUT_PREVISION), DEPART)["jours"]
        self.assertEqual([jour["nom"] for jour in jours], ["Aujourd'hui", "Demain", "Mercredi"])
        aujourd_hui, demain, mercredi = jours
        # Aujourd'hui : les heures qui restent, de 8 h à 23 h à Oslo (16 points).
        self.assertEqual((aujourd_hui["min"], aujourd_hui["max"]), (-10, -3))
        self.assertEqual(aujourd_hui["pluie"], 8.0)
        self.assertEqual(aujourd_hui["symbole"], "clearsky_day")
        self.assertEqual((demain["min"], demain["max"]), (-2, 10))
        self.assertEqual(demain["pluie"], 12.0)
        # Mercredi : 8 points horaires, puis deux périodes de 6 heures, comptées une fois.
        self.assertEqual(mercredi["pluie"], 10.0)
        self.assertEqual(mercredi["symbole"], "rain")
        self.assertEqual((mercredi["min"], mercredi["max"]), (0, 14))

    def test_quatre_periodes_par_jour(self):
        # Pictogramme selon la période de l'heure d'Oslo (UTC+1 en hiver).
        symboles = ["clearsky_night", "cloudy", "rain", "snow"]
        points = [
            point(DEBUT_PREVISION + timedelta(hours=i), 1.0, symbole=symboles[((i + 8) % 24) // 6])
            for i in range(30)
        ]
        aujourd_hui, demain = resumer(prevision(points), DEPART)["jours"]
        # Aujourd'hui : la nuit est passée ; le matin commence au point de 8 h.
        self.assertEqual(
            [periode and periode["symbole"] for periode in aujourd_hui["periodes"]],
            [None, "cloudy", "rain", "snow"],
        )
        self.assertEqual(demain["periodes"][0]["icone"], "/meteo/clearsky_night.svg")
        self.assertEqual(demain["periodes"][0]["libelle"], "Ciel dégagé")

    def test_debut_de_la_neige(self):
        # Sec jusqu'à 19:00 UTC (20 h à Oslo), puis de la neige.
        points = [
            point(DEBUT_PREVISION + timedelta(hours=i), -2.0, "lightsnow" if i >= 12 else "cloudy", 0.3 if i >= 12 else 0.0)
            for i in range(24)
        ]
        resume = resumer(prevision(points), DEPART)
        self.assertEqual(resume["precipitation"], {"sorte": "neige", "heure": "20 h", "demain": False})

    def test_pas_de_debut_s_il_pleut_deja(self):
        self.assertIsNone(resumer(prevision_type(DEBUT_PREVISION), DEPART)["precipitation"])

    def test_pas_de_debut_au_dela_de_12_heures(self):
        points = [point(DEBUT_PREVISION + timedelta(hours=i), 5.0, "rain" if i >= 13 else "cloudy", 1.0 if i >= 13 else 0.0) for i in range(24)]
        self.assertIsNone(resumer(prevision(points), DEPART)["precipitation"])

    def test_trace_de_pluie_ignoree(self):
        points = [point(DEBUT_PREVISION + timedelta(hours=i), 5.0, "cloudy", 0.05) for i in range(24)]
        self.assertIsNone(resumer(prevision(points), DEPART)["precipitation"])

    def test_debut_apres_minuit_et_sortes(self):
        soir = utc("2026-12-14 20:00")
        points = [point(soir + timedelta(hours=i), 1.0, "sleet" if i >= 3 else "cloudy", 0.4 if i >= 3 else 0.0) for i in range(12)]
        self.assertEqual(
            resumer(prevision(points), soir + timedelta(minutes=20))["precipitation"],
            {"sorte": "neige fondue", "heure": "0 h", "demain": True},
        )
        # Sans pictogramme de pluie ni de neige : la température décide.
        points = [point(DEBUT_PREVISION + timedelta(hours=i), -1.0, "cloudy", 0.5 if i >= 2 else 0.0) for i in range(12)]
        self.assertEqual(resumer(prevision(points), DEPART)["precipitation"]["sorte"], "neige")
        points = [point(DEBUT_PREVISION + timedelta(hours=i), 3.0, "cloudy", 0.5 if i >= 2 else 0.0) for i in range(12)]
        self.assertEqual(resumer(prevision(points), DEPART)["precipitation"]["sorte"], "pluie")

    def test_prevision_entierement_passee(self):
        resume = resumer(prevision_type(DEBUT_PREVISION), DEPART + timedelta(days=5))
        self.assertIsNone(resume["maintenant"])
        self.assertEqual(resume["heures"], [])

    def test_code_de_pictogramme_bizarre_ignore(self):
        resume = resumer(
            prevision([point(DEBUT_PREVISION, 1.0, symbole="../../local/x")]), DEPART
        )
        self.assertIsNone(resume["maintenant"]["icone"])

    def test_arrondi_classique(self):
        self.assertEqual([arrondir(x) for x in (-2.5, -0.4, 0.5, 2.5, 9.49)], [-3, 0, 1, 3, 9])

    def test_message_prevision_d_un_autre_jour(self):
        horloge = Horloge(DEPART)
        donnees = prevision_type(DEBUT_PREVISION, mise_a_jour=utc("2026-12-13 22:10"))
        service_meteo = service(FauxReseau(reponse_json(donnees)), horloge)
        service_meteo.actualiser()
        self.assertEqual(
            service_meteo.etat_pour_la_page()["message"], "Prévision du 13/12 à 23:10."
        )


class TestPictogrammes(unittest.TestCase):
    """Les pictogrammes officiels de Met.no sont dans web/meteo/ (licence MIT)."""

    def setUp(self):
        self.fichiers = sorted((DOSSIER_WEB / "meteo").glob("*.svg"))
        if not self.fichiers:
            self.skipTest("pictogrammes pas encore copiés dans web/meteo/")

    def test_chaque_pictogramme_a_un_libelle(self):
        sans_libelle = [f.name for f in self.fichiers if f.stem.split("_")[0] not in LIBELLES]
        self.assertEqual(sans_libelle, [])

    def test_chaque_libelle_a_un_pictogramme(self):
        bases = {f.stem.split("_")[0] for f in self.fichiers}
        self.assertEqual(sorted(set(LIBELLES) - bases), [])

    def test_licence_presente(self):
        self.assertTrue((DOSSIER_WEB / "meteo" / "LICENSE").is_file())


class TestEtatPourLaPage(unittest.TestCase):
    def test_attente_avant_la_premiere_reponse(self):
        etat = service(FauxReseau(), Horloge(DEPART)).etat_pour_la_page()
        self.assertEqual(etat["etat"], "attente")
        self.assertIsNone(etat["maintenant"])

    def test_json_serialisable(self):
        horloge = Horloge(DEPART)
        service_meteo = service(FauxReseau(reponse_json(prevision_type(DEBUT_PREVISION))), horloge)
        service_meteo.actualiser()
        json.dumps(service_meteo.etat_pour_la_page())

    def test_constantes_raisonnables(self):
        # Garde-fous : Met.no demande de ne pas répéter une requête trop souvent.
        self.assertGreaterEqual(meteo.INTERVALLE_MINIMUM, timedelta(minutes=5))
        self.assertGreaterEqual(meteo.DECALAGE_SECONDES[0], 1)


if __name__ == "__main__":
    unittest.main()
