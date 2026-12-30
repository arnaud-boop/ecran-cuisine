"""Tests des transports : requête Entur, quota, sens par destination, pannes."""

from __future__ import annotations

import unittest
from datetime import timedelta

from ecran.reglages import Arret, ReglagesTransports
from ecran.reseau import Reponse
from ecran.transports import (
    NB_DEPARTS_PAR_SENS,
    URL,
    ServiceTransports,
    construire_requete,
    lire_fin_de_quota,
)
from tests.aide import FauxEntur, Horloge, appel_entur, arret_entur, reponse_entur, utc

# 11:00 UTC = 12:00 à Oslo. Les heures d'Entur sont en heure locale.
DEPART = utc("2026-12-14 11:00")
ARRET = Arret("NSR:StopPlace:1234", "", ("12",))
REGLAGES = ReglagesTransports("maison-ecrancuisine", (ARRET,), 30)


def heure(texte: str) -> str:
    return f"2026-12-14T{texte}:00+01:00"


def service(reseau: FauxEntur, horloge: Horloge, reglages: ReglagesTransports = REGLAGES):
    return ServiceTransports(reglages, requete=reseau, horloge=horloge)


def arret_type() -> dict:
    return arret_entur(
        "Arrêt d'essai",
        appel_entur("12", "Nordby", heure("12:03"), prevu=heure("12:01")),
        appel_entur("12", "Sentrum", heure("12:05")),
        appel_entur("2N", "Sentrum", heure("12:07"), mode="bus"),
        appel_entur("12", "Nordby", heure("12:13"), temps_reel=False),
        appel_entur("12", "Sentrum", heure("12:15"), annule=True),
    )


class TestRequete(unittest.TestCase):
    def test_un_alias_par_arret(self):
        arrets = (ARRET, Arret("NSR:StopPlace:99", "Autre", ()))
        requete = construire_requete(arrets)
        self.assertIn("$id0: String!, $id1: String!, $nombre: Int!, $fenetre: Int!", requete["query"])
        self.assertIn("a0: stopPlace(id: $id0)", requete["query"])
        self.assertIn("a1: stopPlace(id: $id1)", requete["query"])
        self.assertEqual(requete["variables"]["id0"], "NSR:StopPlace:1234")
        self.assertEqual(requete["variables"]["id1"], "NSR:StopPlace:99")
        self.assertIn("destinationDisplay { frontText }", requete["query"])

    def test_departs_annules_demandes(self):
        # Sans cette option, Entur écarte les trajets annulés (valeur par défaut : false)
        # et la page ne peut jamais afficher "Annulé".
        requete = construire_requete((ARRET,))["query"]
        self.assertIn(
            "estimatedCalls(numberOfDepartures: $nombre, timeRange: $fenetre, includeCancelledTrips: true)",
            requete,
        )

    def test_en_tete_et_client_name(self):
        reseau = FauxEntur(reponse_entur(arret_type()))
        service(reseau, Horloge(DEPART)).actualiser()
        url, entetes = reseau.appels[0]
        self.assertEqual(url, URL)
        self.assertEqual(entetes["ET-Client-Name"], "maison-ecrancuisine")
        self.assertEqual(reseau.corps[0], construire_requete(REGLAGES.arrets))

    def test_sans_reglage_aucune_requete(self):
        for reglages in (
            ReglagesTransports("exemple-ecrancuisine", (ARRET,), 30),
            ReglagesTransports("maison-ecrancuisine", (), 30),
            ReglagesTransports("", (ARRET,), 30),
        ):
            with self.subTest(reglages=reglages):
                reseau = FauxEntur()
                transports = service(reseau, Horloge(DEPART), reglages)
                self.assertFalse(transports.actualiser())
                self.assertEqual(reseau.appels, [])
                self.assertEqual(transports.etat_pour_la_page()["etat"], "reglage")


class TestSensEtDeparts(unittest.TestCase):
    def page(self, *reponses: Reponse, reglages: ReglagesTransports = REGLAGES, avance: float = 0):
        horloge = Horloge(DEPART)
        transports = service(FauxEntur(*reponses), horloge, reglages)
        transports.actualiser()
        horloge.avancer(seconds=avance)
        return transports.etat_pour_la_page()

    def test_sens_distingues_par_destination(self):
        etat = self.page(reponse_entur(arret_type()))
        self.assertEqual(etat["etat"], "ok")
        self.assertEqual(etat["message"], "Mis à jour à 12:00.")
        arret = etat["arrets"][0]
        self.assertEqual(arret["nom"], "Arrêt d'essai")
        self.assertFalse(arret["introuvable"])
        # Le 2N est écarté par le filtre lignes = ["12"].
        self.assertEqual(
            [(sens["ligne"], sens["destination"]) for sens in arret["sens"]],
            [("12", "Nordby"), ("12", "Sentrum")],
        )
        nordby, sentrum = arret["sens"]
        self.assertEqual(nordby["mode"], "tram")
        self.assertEqual(
            nordby["departs"],
            [
                {"heure": heure("12:03"), "temps_reel": True, "annule": False},
                {"heure": heure("12:13"), "temps_reel": False, "annule": False},
            ],
        )
        self.assertTrue(sentrum["departs"][1]["annule"])

    def test_heure_attendue_et_non_prevue(self):
        etat = self.page(reponse_entur(arret_type()))
        self.assertEqual(etat["arrets"][0]["sens"][0]["departs"][0]["heure"], heure("12:03"))

    def test_toutes_les_lignes_sans_filtre(self):
        reglages = ReglagesTransports("maison-ecrancuisine", (Arret("NSR:StopPlace:1234", "", ()),), 30)
        etat = self.page(reponse_entur(arret_type()), reglages=reglages)
        self.assertEqual(
            [(sens["ligne"], sens["destination"]) for sens in etat["arrets"][0]["sens"]],
            [("2N", "Sentrum"), ("12", "Nordby"), ("12", "Sentrum")],
        )

    def test_nom_des_reglages_prioritaire(self):
        reglages = ReglagesTransports(
            "maison-ecrancuisine", (Arret("NSR:StopPlace:1234", "Chez nous", ("12",)),), 30
        )
        self.assertEqual(self.page(reponse_entur(arret_type()), reglages=reglages)["arrets"][0]["nom"], "Chez nous")

    def test_depart_passe_retire(self):
        # 12:04 à Oslo : le départ de 12:03 vers Nordby est passé.
        etat = self.page(reponse_entur(arret_type()), avance=4 * 60)
        nordby = etat["arrets"][0]["sens"][0]
        self.assertEqual([d["heure"] for d in nordby["departs"]], [heure("12:13")])

    def test_nombre_de_departs_limite(self):
        appels = [
            appel_entur("12", "Nordby", heure(f"{12 + m // 60}:{m % 60:02d}")) for m in range(5, 125, 4)
        ]
        etat = self.page(reponse_entur(arret_entur("Arrêt", *appels)))
        self.assertEqual(len(etat["arrets"][0]["sens"][0]["departs"]), NB_DEPARTS_PAR_SENS)

    def test_arret_inconnu(self):
        with self.assertLogs("ecran.transports", "WARNING"):
            etat = self.page(reponse_entur(None))
        self.assertTrue(etat["arrets"][0]["introuvable"])
        self.assertEqual(etat["arrets"][0]["sens"], [])

    def test_depart_mal_forme_ignore(self):
        mauvais = appel_entur("12", "Nordby", "pas une heure")
        etat = self.page(reponse_entur(arret_entur("Arrêt", mauvais, appel_entur("12", "Nordby", heure("12:10")))))
        self.assertEqual(len(etat["arrets"][0]["sens"][0]["departs"]), 1)


class TestRythmeEtQuota(unittest.TestCase):
    def test_relecture_selon_l_intervalle(self):
        horloge = Horloge(DEPART)
        reseau = FauxEntur(reponse_entur(arret_type()), reponse_entur(arret_type()))
        transports = service(reseau, horloge)
        self.assertTrue(transports.actualiser())
        horloge.avancer(seconds=29)
        self.assertFalse(transports.actualiser())
        horloge.avancer(seconds=1)
        self.assertTrue(transports.actualiser())
        self.assertEqual(len(reseau.appels), 2)

    def test_quota_presque_epuise_attend_la_fin_de_la_fenetre(self):
        horloge = Horloge(DEPART)
        reponse = reponse_entur(
            arret_type(), disponible=3, fin_quota="Mon Dec 14 2026 11:01:45 GMT-0000 (GMT)"
        )
        transports = service(FauxEntur(reponse), horloge)
        with self.assertLogs("ecran.transports", "WARNING"):
            transports.actualiser()
        self.assertEqual(transports.prochaine_requete(), utc("2026-12-14 11:01:45"))
        self.assertEqual(transports.etat_pour_la_page()["etat"], "ok")

    def test_429_attend_la_fin_de_la_fenetre(self):
        horloge = Horloge(DEPART)
        reponse = Reponse(429, {"Rate-Limit-Expiry-Time": "Mon Dec 14 2026 11:01:30 GMT-0000 (GMT)"})
        transports = service(FauxEntur(reponse), horloge)
        with self.assertLogs("ecran.transports", "WARNING"):
            transports.actualiser()
        self.assertEqual(transports.prochaine_requete(), utc("2026-12-14 11:01:30"))
        self.assertEqual(transports.etat_pour_la_page()["etat"], "indisponible")

    def test_429_sans_fin_de_fenetre_attend_2_minutes(self):
        horloge = Horloge(DEPART)
        transports = service(FauxEntur(Reponse(429)), horloge)
        with self.assertLogs("ecran.transports", "WARNING"):
            transports.actualiser()
        self.assertEqual(transports.prochaine_requete(), DEPART + timedelta(minutes=2))

    def test_formats_de_fin_de_quota(self):
        attendu = utc("2026-12-14 11:10:45")
        for texte in (
            "Mon Dec 14 2026 11:10:45 GMT-0000 (GMT)",
            "Mon Dec 14 2026 12:10:45 GMT+0100 (Central European Standard Time)",
            "Mon, 14 Dec 2026 11:10:45 GMT",
            "2026-12-14T11:10:45Z",
        ):
            with self.subTest(texte=texte):
                self.assertEqual(lire_fin_de_quota(texte), attendu)
        self.assertIsNone(lire_fin_de_quota("bientôt"))
        self.assertIsNone(lire_fin_de_quota(None))


class TestPannes(unittest.TestCase):
    def apres_un_succes(self, *suite: Reponse | Exception) -> tuple[ServiceTransports, Horloge]:
        horloge = Horloge(DEPART)
        transports = service(FauxEntur(reponse_entur(arret_type()), *suite), horloge)
        transports.actualiser()
        horloge.avancer(seconds=30)
        return transports, horloge

    def test_panne_garde_les_derniers_departs(self):
        transports, horloge = self.apres_un_succes(OSError("réseau coupé"))
        with self.assertLogs("ecran.transports", "WARNING"):
            transports.actualiser()
        etat = transports.etat_pour_la_page()
        self.assertEqual(etat["etat"], "ancienne")
        self.assertEqual(etat["message"], "Entur ne répond pas. Départs lus à 12:00.")
        self.assertEqual(len(etat["arrets"][0]["sens"]), 2)

    def test_attente_croissante_apres_des_erreurs(self):
        pannes = [Reponse(500), Reponse(502), Reponse(503), Reponse(500)]
        transports, horloge = self.apres_un_succes(*pannes)
        attentes = []
        with self.assertLogs("ecran.transports", "WARNING"):
            for _ in pannes:
                self.assertTrue(transports.actualiser())
                attentes.append((transports.prochaine_requete() - horloge.moment) / timedelta(minutes=1))
                horloge.moment = transports.prochaine_requete()
        self.assertEqual(attentes, [1, 2, 5, 5])

    def test_erreur_graphql(self):
        reponse = Reponse(200, {}, b'{"errors": [{"message": "Validation error"}], "data": null}')
        transports, _ = self.apres_un_succes(reponse)
        with self.assertLogs("ecran.transports", "WARNING") as journal:
            transports.actualiser()
        self.assertIn("Validation error", "\n".join(journal.output))
        self.assertEqual(transports.etat_pour_la_page()["etat"], "ancienne")

    def test_retour_a_la_normale(self):
        transports, horloge = self.apres_un_succes(OSError("coupé"), reponse_entur(arret_type()))
        with self.assertLogs("ecran.transports", "WARNING"):
            transports.actualiser()
        horloge.avancer(minutes=1)
        transports.actualiser()
        self.assertEqual(transports.etat_pour_la_page()["etat"], "ok")

    def test_attente_avant_la_premiere_reponse(self):
        etat = service(FauxEntur(), Horloge(DEPART)).etat_pour_la_page()
        self.assertEqual((etat["etat"], etat["arrets"]), ("attente", []))


if __name__ == "__main__":
    unittest.main()
