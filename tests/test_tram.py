"""Tests du tram : messages de perturbation, état du trafic, schéma de la ligne (D-033).

Arrêts, lignes et messages inventés.
"""

from __future__ import annotations

import json
import unittest
from datetime import timedelta

from ecran.reglages import Arret, ReglagesTransports
from ecran.reseau import Reponse
from ecran.transports import ServiceTransports, construire_requete, etat_du_trafic, lire_messages, lire_reponse, resumer
from ecran.tram import construire_requete_parcours, lire_parcours, resumer_parcours
from ecran.veille import Ecran, RetroeclairageSimule
from tests.aide import FauxEntur, Horloge, appel_entur, arret_entur, reponse_entur, utc

DEPART = utc("2026-12-14 11:00")  # 12:00 à Oslo
ARRET = Arret("NSR:StopPlace:1000", "", ("12",))
REGLAGES = ReglagesTransports("maison-ecrancuisine", (ARRET,), 30)


def heure(texte: str) -> str:
    return f"2026-12-14T{texte}:00+01:00"


def situation(identifiant: str, titre_en: str, titre_nb: str = "", texte_en: str = "", fin: str | None = None) -> dict:
    resume = [{"value": titre_nb, "language": "nb"}] if titre_nb else []
    if titre_en:
        resume.append({"value": titre_en, "language": "en"})
    return {
        "id": identifiant,
        "summary": resume,
        "description": [{"value": texte_en, "language": "en"}] if texte_en else [],
        "validityPeriod": {"startTime": "2026-12-14T08:00:00+01:00", "endTime": fin},
    }


def appel_avec_messages(ligne: str, destination: str, attendu: str, depart=(), ligne_msg=()) -> dict:
    appel = appel_entur(ligne, destination, attendu)
    appel["situations"] = list(depart)
    appel["serviceJourney"]["line"]["situations"] = list(ligne_msg)
    return appel


class TestMessages(unittest.TestCase):
    def test_anglais_d_abord_puis_norvegien(self):
        messages = lire_messages(
            [situation("A", "Tram replaced by bus", "Buss for trikk"), situation("B", "", "Kun norsk")]
        )
        self.assertEqual([m.titre for m in messages], ["Tram replaced by bus", "Kun norsk"])

    def test_requete_avec_les_messages(self):
        requete = construire_requete((ARRET,))["query"]
        self.assertEqual(requete.count("situations {"), 3)  # arrêt, départ, ligne

    def test_messages_de_l_arret_du_depart_et_de_la_ligne_sans_doublon(self):
        travaux = situation("RUT:SX:1", "Works at Nordby", texte_en="No trams between A and B.")
        lieu = arret_entur(
            "Arrêt",
            appel_avec_messages("12", "Nordby", heure("12:05"), depart=[travaux]),
            appel_avec_messages("12", "Sentrum", heure("12:07"), ligne_msg=[travaux, situation("RUT:SX:2", "Delays")]),
            appel_avec_messages("2N", "Sentrum", heure("12:09"), depart=[situation("RUT:SX:3", "Night bus only")]),
        )
        lieu["situations"] = [situation("RUT:SX:4", "Stop moved")]
        arret = lire_reponse({"data": {"a0": lieu}}, (ARRET,))[0]
        # Le message du bus de nuit (ligne écartée par le filtre) n'est pas gardé.
        self.assertEqual(sorted(m.id for m in arret.messages), ["RUT:SX:1", "RUT:SX:2", "RUT:SX:4"])
        resume = resumer([arret], DEPART)[0]
        self.assertIn({"titre": "Works at Nordby", "texte": "No trams between A and B."}, resume["messages"])

    def test_message_termine_ignore(self):
        lieu = arret_entur("Arrêt", appel_avec_messages("12", "Nordby", heure("12:05")))
        lieu["situations"] = [situation("X", "Old works", fin="2026-12-14T09:00:00+01:00")]
        arret = lire_reponse({"data": {"a0": lieu}}, (ARRET,))[0]
        self.assertEqual(resumer([arret], DEPART)[0]["messages"], [])

    def test_etat_du_trafic(self):
        self.assertEqual(etat_du_trafic([{"messages": []}]), {"normal": True, "titres": []})
        arrets = [{"messages": [{"titre": "Works", "texte": ""}, {"titre": "Works", "texte": ""}, {"titre": "Delays", "texte": ""}]}]
        self.assertEqual(etat_du_trafic(arrets), {"normal": False, "titres": ["Works", "Delays"]})

    def test_etat_pour_la_page(self):
        lieu = arret_entur("Arrêt", appel_avec_messages("12", "Nordby", heure("12:05"), depart=[situation("A", "Works")]))
        reponse = Reponse(200, {}, json.dumps({"data": {"a0": lieu}}).encode())
        transports = ServiceTransports(REGLAGES, requete=FauxEntur(reponse), horloge=Horloge(DEPART))
        transports.actualiser()
        self.assertEqual(transports.etat_pour_la_page()["trafic"], {"normal": False, "titres": ["Works"]})


# --- Schéma de la ligne ------------------------------------------------------------------

LIGNE = ["Nordby", "Bakken", "Torget", "Parken", "Kirken", "Sentrum"]  # ordre vers Sentrum
NOTRE_ARRET_DANS_LE_TRAJET = "NSR:StopPlace:9005"  # "Kirken" : autre id que l'arrêt réglé
ID = {nom: f"NSR:StopPlace:900{rang}" for rang, nom in enumerate(LIGNE)}


def trajet(
    destination: str, attendu: str, quittes: int, temps_reel: bool = True, ligne: str = "12", terminus: str = "11:55"
) -> dict:
    """Un départ à l'arrêt de l'écran ("Kirken"), avec son trajet complet.

    quittes : nombre d'arrêts du trajet déjà quittés.
    """
    noms = LIGNE if destination == "Sentrum" else list(reversed(LIGNE))
    quai_ici = "NSR:Quay:2" if destination == "Sentrum" else "NSR:Quay:3"
    etapes = [
        {
            "quay": {"id": quai_ici if nom == "Kirken" else f"NSR:Quay:{nom}", "stopPlace": {"id": ID[nom], "name": nom}},
            "actualDepartureTime": "2026-12-14T11:50:00+01:00" if rang < quittes else None,
            "expectedDepartureTime": heure(terminus) if rang == 0 else heure(attendu),
        }
        for rang, nom in enumerate(noms)
    ]
    return {
        "realtime": temps_reel,
        "expectedDepartureTime": heure(attendu),
        "destinationDisplay": {"frontText": destination},
        "quay": {"id": quai_ici},
        "serviceJourney": {"line": {"publicCode": ligne}, "estimatedCalls": etapes},
    }


def reponse_parcours(*departs: dict) -> dict:
    return {"data": {"a0": {"id": ARRET.id, "name": "Kirken", "estimatedCalls": list(departs)}}}


class TestSchema(unittest.TestCase):
    def schema(self, *departs: dict) -> dict:
        return resumer_parcours(lire_parcours(reponse_parcours(*departs), (ARRET,)), DEPART)[0]

    def test_requete_lue_a_la_demande(self):
        requete = construire_requete_parcours((ARRET,))
        self.assertIn("actualDepartureTime", requete["query"])
        self.assertIn("expectedDepartureTime actualDepartureTime", requete["query"])
        self.assertIn("quay { id }", requete["query"])
        self.assertEqual(requete["variables"]["id0"], ARRET.id)

    def test_trams_annules_absents_du_schema(self):
        # Un tram annulé ne roule pas : la requête du schéma garde la valeur par défaut
        # d'Entur, qui écarte les trajets annulés. Seule la liste des départs les demande.
        self.assertNotIn("includeCancelledTrips", construire_requete_parcours((ARRET,))["query"])
        self.assertIn("includeCancelledTrips: true", construire_requete((ARRET,))["query"])

    def test_arrets_dans_l_ordre_et_arret_de_l_ecran(self):
        schema = self.schema(trajet("Sentrum", "12:06", quittes=2))
        self.assertEqual(schema["arrets"], LIGNE)
        self.assertEqual(schema["arrets"][schema["ici"]], "Kirken")
        self.assertEqual(schema["ligne"], "12")

    def test_tram_entre_deux_arrets_dans_les_deux_sens(self):
        schema = self.schema(
            trajet("Sentrum", "12:06", quittes=2),  # a quitté Bakken, va vers Torget
            trajet("Nordby", "12:03", quittes=1),  # a quitté Sentrum, va vers Kirken
        )
        trams = {t["destination"]: t for t in schema["trams"]}
        self.assertEqual((trams["Sentrum"]["entre"], trams["Sentrum"]["monte"]), ([1, 2], False))
        self.assertEqual((trams["Nordby"]["entre"], trams["Nordby"]["monte"]), ([4, 5], True))
        self.assertEqual(trams["Nordby"]["heure"], heure("12:03"))

    def test_trams_sans_position(self):
        schema = self.schema(
            trajet("Sentrum", "12:06", quittes=2, temps_reel=False),  # pas de temps réel
            trajet("Sentrum", "12:16", quittes=0),  # pas encore parti
            trajet("Sentrum", "12:20", quittes=5),  # déjà passé à l'arrêt de l'écran
        )
        self.assertEqual(schema["trams"], [])

    def test_prochain_depart_au_terminus(self):
        schema = self.schema(
            trajet("Nordby", "12:08", quittes=0, temps_reel=False, terminus="12:06"),  # encore à Sentrum
            trajet("Nordby", "12:28", quittes=0, terminus="12:26"),  # le suivant : pas affiché
        )
        attente = schema["attentes"]
        self.assertEqual(len(attente), 1)
        self.assertEqual(
            (attente[0]["destination"], attente[0]["terminus"], attente[0]["heure"]),
            ("Nordby", "Sentrum", heure("12:06")),
        )
        # Placée au niveau de son terminus dans le schéma.
        self.assertEqual(schema["arrets"][attente[0]["rang"]], "Sentrum")
        self.assertEqual(schema["trams"], [])

    def test_pas_d_attente_si_le_prochain_tram_est_parti(self):
        schema = self.schema(
            trajet("Nordby", "12:03", quittes=1),  # a quitté Sentrum : il a une position
            trajet("Nordby", "12:23", quittes=0, terminus="12:21"),
        )
        self.assertEqual(schema["attentes"], [])
        self.assertEqual(len(schema["trams"]), 1)

    def test_une_attente_par_sens(self):
        schema = self.schema(
            trajet("Nordby", "12:08", quittes=0, terminus="12:06"),
            trajet("Sentrum", "12:12", quittes=0, terminus="12:00"),
        )
        self.assertEqual(sorted(a["terminus"] for a in schema["attentes"]), ["Nordby", "Sentrum"])
        for attente in schema["attentes"]:
            self.assertEqual(schema["arrets"][attente["rang"]], attente["terminus"])

    def test_depart_passe_ignore(self):
        schema = resumer_parcours(
            lire_parcours(reponse_parcours(trajet("Sentrum", "12:06", quittes=2)), (ARRET,)),
            DEPART + timedelta(minutes=10),
        )
        self.assertEqual(schema, [])

    def test_lignes_filtrees(self):
        trajets = lire_parcours(reponse_parcours(trajet("Sentrum", "12:06", quittes=2, ligne="2N")), (ARRET,))
        self.assertEqual(trajets, [])


class TestParcoursDuService(unittest.TestCase):
    def test_lu_a_la_demande_et_garde_25_secondes(self):
        horloge = Horloge(DEPART)
        corps = json.dumps(reponse_parcours(trajet("Sentrum", "12:06", quittes=2))).encode()
        reseau = FauxEntur(Reponse(200, {}, corps), Reponse(200, {}, corps))
        transports = ServiceTransports(REGLAGES, requete=reseau, horloge=horloge)
        self.assertEqual(transports.parcours()["etat"], "ok")
        horloge.avancer(seconds=20)
        transports.parcours()
        self.assertEqual(len(reseau.appels), 1)
        horloge.avancer(seconds=10)
        transports.parcours()
        self.assertEqual(len(reseau.appels), 2)
        self.assertIn("actualDepartureTime", reseau.corps[0]["query"])

    def test_aucune_lecture_ecran_eteint(self):
        reseau = FauxEntur()
        transports = ServiceTransports(REGLAGES, requete=reseau, horloge=Horloge(DEPART))
        Ecran(RetroeclairageSimule(), [transports]).eteindre()
        self.assertEqual(transports.parcours(), {"etat": "pause", "lignes": []})
        self.assertEqual(reseau.appels, [])

    def test_panne_garde_le_dernier_schema(self):
        horloge = Horloge(DEPART)
        corps = json.dumps(reponse_parcours(trajet("Sentrum", "12:06", quittes=2))).encode()
        transports = ServiceTransports(REGLAGES, requete=FauxEntur(Reponse(200, {}, corps), OSError("coupé")), horloge=horloge)
        transports.parcours()
        horloge.avancer(seconds=30)
        with self.assertLogs("ecran.transports", "WARNING"):
            resultat = transports.parcours()
        self.assertEqual(resultat["etat"], "ancienne")
        self.assertEqual(len(resultat["lignes"][0]["trams"]), 1)


if __name__ == "__main__":
    unittest.main()
