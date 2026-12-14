"""Tests de l'agenda : requête Google, jeton d'accès, heures d'Oslo, pannes, cache.

Les événements, le client et le jeton sont inventés.
"""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

from ecran.agenda import (
    ServiceAgenda,
    bornes_du_jour,
    bornes_du_mois,
    construire_url,
    lire_evenements,
    resumer,
    resumer_a_venir,
    texte_sans_balises,
)
from ecran.autorisation_google import URL_JETON
from ecran.reglages import ReglagesAgenda
from ecran.reseau import Reponse
from tests.aide import Horloge, utc

REGLAGES = ReglagesAgenda("primary", 5)
# 09:00 UTC = 10:00 à Oslo, le lundi 14/12/2026.
LUNDI = utc("2026-12-14 09:00")


def evenement(titre: str, debut: str, fin: str, statut: str = "confirmed", **autres: str) -> dict:
    """debut et fin : "2026-12-14" (toute la journée) ou "2026-12-14T08:30:00+01:00"."""
    cle = "dateTime" if "T" in debut else "date"
    return {"summary": titre, "status": statut, "start": {cle: debut}, "end": {cle: fin}, **autres}


def reponse_evenements(*items: dict, statut: int = 200) -> Reponse:
    corps = {"kind": "calendar#events", "summary": "Agenda d'essai", "items": list(items)}
    return Reponse(statut, {}, json.dumps(corps).encode("utf-8"))


def reponse_jeton(jeton: str = "acces-1", duree: int = 3600, statut: int = 200, erreur: str | None = None) -> Reponse:
    corps = {"error": erreur} if erreur else {"access_token": jeton, "expires_in": duree}
    return Reponse(statut, {}, json.dumps(corps).encode("utf-8"))


JOURNEE_TYPE = [
    evenement("Marché de Noël", "2026-12-14", "2026-12-15"),
    evenement("Piscine", "2026-12-14T17:00:00+01:00", "2026-12-14T18:00:00+01:00"),
    evenement("Dentiste", "2026-12-14T08:30:00+01:00", "2026-12-14T09:15:00+01:00"),
    evenement("Annulé", "2026-12-14T12:00:00+01:00", "2026-12-14T13:00:00+01:00", "cancelled"),
    evenement("Nuit dehors", "2026-12-13T20:00:00+01:00", "2026-12-14T07:00:00+01:00"),
]


class FauxGoogle:
    """Joue Google : les réponses du jeton et celles des événements, dans l'ordre."""

    def __init__(self, jetons: list[Reponse | Exception], evenements: list[Reponse | Exception]) -> None:
        self.jetons = list(jetons)
        self.evenements = list(evenements)
        self.appels_jeton: list[dict[str, str]] = []
        self.appels: list[tuple[str, dict[str, str]]] = []

    @staticmethod
    def _rendre(liste: list) -> Reponse:
        if not liste:
            raise AssertionError("requête inattendue vers Google")
        resultat = liste.pop(0)
        if isinstance(resultat, Exception):
            raise resultat
        return resultat

    def post(self, url: str, entetes: dict[str, str], champs: dict[str, str]) -> Reponse:
        assert url == URL_JETON
        self.appels_jeton.append(champs)
        return self._rendre(self.jetons)

    def get(self, url: str, entetes: dict[str, str]) -> Reponse:
        self.appels.append((url, entetes))
        return self._rendre(self.evenements)


class AvecFichiers(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = Path(dossier.name)
        self.client = self.dossier / "google-client.json"
        self.jeton = self.dossier / "google-jeton.json"
        self.client.write_text(
            json.dumps({"installed": {"client_id": "id-essai", "client_secret": "secret-essai"}}),
            encoding="utf-8",
        )
        self.jeton.write_text(json.dumps({"refresh_token": "rafraichir-essai"}), encoding="utf-8")

    def service(self, google: FauxGoogle, horloge: Horloge, **options) -> ServiceAgenda:
        return ServiceAgenda(
            options.pop("reglages", REGLAGES),
            fichier_client=self.client,
            fichier_jeton=self.jeton,
            requete_get=google.get,
            requete_post=google.post,
            horloge=horloge,
            **options,
        )


class TestRequete(unittest.TestCase):
    def test_occurrences_calculees_par_google_sur_8_jours_d_oslo(self):
        url = urllib.parse.urlsplit(construire_url("primary", date(2026, 12, 14)))
        parametres = dict(urllib.parse.parse_qsl(url.query))
        self.assertEqual(url.path, "/calendar/v3/calendars/primary/events")
        self.assertEqual(parametres["singleEvents"], "true")
        self.assertEqual(parametres["orderBy"], "startTime")
        self.assertEqual(parametres["timeMin"], "2026-12-14T00:00:00+01:00")
        # Aujourd'hui et les 7 jours suivants, en une seule requête.
        self.assertEqual(parametres["timeMax"], "2026-12-22T00:00:00+01:00")

    def test_journee_de_changement_d_heure(self):
        debut, fin = bornes_du_jour(date(2026, 3, 29))  # passage à l'heure d'été
        self.assertEqual(debut.isoformat(), "2026-03-29T00:00:00+01:00")
        self.assertEqual(fin.isoformat(), "2026-03-30T00:00:00+02:00")

    def test_identifiant_d_agenda_encode(self):
        url = construire_url("abc@group.calendar.google.com", date(2026, 12, 14))
        self.assertIn("/calendars/abc%40group.calendar.google.com/events", url)


class TestEvenements(unittest.TestCase):
    def test_ordre_heures_et_annules(self):
        evenements = resumer(lire_evenements({"items": JOURNEE_TYPE}), LUNDI)
        self.assertEqual(
            [(e["heure"], e["titre"]) for e in evenements],
            [
                ("Journée", "Marché de Noël"),
                ("jusqu'à 07:00", "Nuit dehors"),
                ("08:30 – 09:15", "Dentiste"),
                ("17:00 – 18:00", "Piscine"),
            ],
        )

    def test_evenements_termines(self):
        evenements = {e["titre"]: e["termine"] for e in resumer(lire_evenements({"items": JOURNEE_TYPE}), LUNDI)}
        self.assertEqual(
            evenements,
            {"Marché de Noël": False, "Nuit dehors": True, "Dentiste": True, "Piscine": False},
        )

    def test_heures_converties_en_heure_d_oslo(self):
        utc_seulement = evenement("Appel", "2026-12-14T15:00:00Z", "2026-12-14T15:30:00Z")
        self.assertEqual(resumer(lire_evenements({"items": [utc_seulement]}), LUNDI)[0]["heure"], "16:00 – 16:30")

    def test_evenement_qui_finit_demain(self):
        tard = evenement("Train de nuit", "2026-12-14T22:00:00+01:00", "2026-12-15T06:00:00+01:00")
        self.assertEqual(resumer(lire_evenements({"items": [tard]}), LUNDI)[0]["heure"], "22:00")

    def test_evenement_mal_forme_ignore(self):
        mauvais = {"summary": "Sans heure", "start": {}, "end": {}}
        sans_titre = evenement("", "2026-12-14T11:00:00+01:00", "2026-12-14T12:00:00+01:00")
        evenements = resumer(lire_evenements({"items": [mauvais, sans_titre]}), LUNDI)
        self.assertEqual([e["titre"] for e in evenements], ["(sans titre)"])

    def test_reponse_sans_liste(self):
        with self.assertRaises(ValueError):
            lire_evenements({"error": "x"})


SEMAINE = [
    evenement("Dentiste", "2026-12-14T08:30:00+01:00", "2026-12-14T09:15:00+01:00",
              location="Rue d'essai 1", description="Apporter la <b>carte</b>.<br>Arriver 10&nbsp;min avant."),
    evenement("Vacances", "2026-12-16", "2026-12-18"),  # mercredi et jeudi
    evenement("Train de nuit", "2026-12-17T22:00:00+01:00", "2026-12-18T06:00:00+01:00"),
    evenement("Concert", "2026-12-21T19:00:00+01:00", "2026-12-21T21:00:00+01:00"),
]


class TestAVenir(unittest.TestCase):
    def setUp(self):
        self.evenements = lire_evenements({"items": SEMAINE})

    def test_jours_suivants_seulement_ceux_qui_ont_des_evenements(self):
        jours = resumer_a_venir(self.evenements, LUNDI)
        self.assertEqual(
            [(j["jour"], [(e["heure"], e["titre"]) for e in j["evenements"]]) for j in jours],
            [
                ("Mercredi 16 décembre", [("Journée", "Vacances")]),
                ("Jeudi 17 décembre", [("Journée", "Vacances"), ("22:00", "Train de nuit")]),
                ("Vendredi 18 décembre", [("jusqu'à 06:00", "Train de nuit")]),
                ("Lundi 21 décembre", [("19:00 – 21:00", "Concert")]),
            ],
        )

    def test_demain_nomme(self):
        demain = lire_evenements({"items": [evenement("Piscine", "2026-12-15T17:00:00+01:00", "2026-12-15T18:00:00+01:00")]})
        self.assertEqual(resumer_a_venir(demain, LUNDI)[0]["jour"], "Demain, mardi 15 décembre")

    def test_aujourd_hui_seulement_sur_l_accueil(self):
        self.assertEqual([e["titre"] for e in resumer(self.evenements, LUNDI)], ["Dentiste"])

    def test_detail_d_un_evenement(self):
        dentiste = resumer(self.evenements, LUNDI)[0]
        self.assertEqual(dentiste["quand"], "Lundi 14 décembre, 08:30 – 09:15")
        self.assertEqual(dentiste["lieu"], "Rue d'essai 1")
        self.assertEqual(dentiste["description"], "Apporter la carte.\nArriver 10\xa0min avant.")

    def test_detail_des_evenements_sur_plusieurs_jours(self):
        jours = {j["jour"]: j["evenements"] for j in resumer_a_venir(self.evenements, LUNDI)}
        self.assertEqual(jours["Mercredi 16 décembre"][0]["quand"], "Du mercredi 16 décembre au jeudi 17 décembre")
        self.assertEqual(
            jours["Vendredi 18 décembre"][0]["quand"],
            "Du jeudi 17 décembre 22:00 au vendredi 18 décembre 06:00",
        )
        un_jour = lire_evenements({"items": [evenement("Fête", "2026-12-19", "2026-12-20")]})
        self.assertEqual(resumer_a_venir(un_jour, LUNDI)[0]["evenements"][0]["quand"], "Samedi 19 décembre, toute la journée")

    def test_description_html_en_texte(self):
        self.assertEqual(
            texte_sans_balises('<ul><li>Pain</li><li>Lait</li></ul><p>Voir <a href="https://a.invalid">ici</a></p>'),
            "• Pain\n• Lait\nVoir ici",
        )


class TestService(AvecFichiers):
    def test_lecture_du_jour(self):
        google = FauxGoogle([reponse_jeton()], [reponse_evenements(*JOURNEE_TYPE)])
        agenda = self.service(google, Horloge(LUNDI))
        self.assertTrue(agenda.actualiser())
        self.assertEqual(
            google.appels_jeton[0],
            {
                "client_id": "id-essai",
                "client_secret": "secret-essai",
                "refresh_token": "rafraichir-essai",
                "grant_type": "refresh_token",
            },
        )
        self.assertEqual(google.appels[0][1]["Authorization"], "Bearer acces-1")
        etat = agenda.etat_pour_la_page()
        self.assertEqual((etat["etat"], etat["message"]), ("ok", "Mis à jour à 10:00."))
        self.assertEqual(len(etat["evenements"]), 4)

    def test_a_venir_dans_la_meme_reponse(self):
        google = FauxGoogle([reponse_jeton()], [reponse_evenements(*SEMAINE)])
        agenda = self.service(google, Horloge(LUNDI))
        agenda.actualiser()
        etat = agenda.etat_pour_la_page()
        self.assertEqual(len(google.appels), 1)
        self.assertEqual([e["titre"] for e in etat["evenements"]], ["Dentiste"])
        self.assertEqual(len(etat["a_venir"]), 4)

    def test_nom_de_l_agenda_jamais_envoye_a_la_page(self):
        google = FauxGoogle([reponse_jeton()], [reponse_evenements(*JOURNEE_TYPE)])
        agenda = self.service(google, Horloge(LUNDI))
        agenda.actualiser()
        self.assertNotIn("Agenda d'essai", json.dumps(agenda.etat_pour_la_page(), ensure_ascii=False))

    def test_jeton_d_acces_reutilise_puis_renouvele(self):
        horloge = Horloge(LUNDI)
        google = FauxGoogle(
            [reponse_jeton("acces-1", 3600), reponse_jeton("acces-2", 3600)],
            [reponse_evenements(), reponse_evenements(), reponse_evenements()],
        )
        agenda = self.service(google, horloge)
        agenda.actualiser()
        horloge.avancer(minutes=5)
        agenda.actualiser()
        horloge.avancer(minutes=55)  # moins de 2 minutes avant la fin du jeton
        agenda.actualiser()
        self.assertEqual(len(google.appels_jeton), 2)
        self.assertEqual(
            [entetes["Authorization"] for _, entetes in google.appels],
            ["Bearer acces-1", "Bearer acces-1", "Bearer acces-2"],
        )

    def test_401_un_seul_nouvel_essai(self):
        google = FauxGoogle(
            [reponse_jeton("acces-1"), reponse_jeton("acces-2")],
            [Reponse(401), reponse_evenements(*JOURNEE_TYPE)],
        )
        agenda = self.service(google, Horloge(LUNDI))
        agenda.actualiser()
        self.assertEqual(agenda.etat_pour_la_page()["etat"], "ok")

    def test_autorisation_retiree(self):
        google = FauxGoogle([reponse_jeton(statut=400, erreur="invalid_grant")], [])
        agenda = self.service(google, Horloge(LUNDI))
        with self.assertLogs("ecran.agenda", "WARNING"):
            agenda.actualiser()
        etat = agenda.etat_pour_la_page()
        self.assertEqual(etat["etat"], "reglage")
        self.assertIn("autoriser_agenda.py", etat["message"])

    def test_fichiers_d_acces_absents(self):
        self.jeton.unlink()
        agenda = self.service(FauxGoogle([], []), Horloge(LUNDI))
        with self.assertLogs("ecran.agenda", "WARNING"):
            agenda.actualiser()
        etat = agenda.etat_pour_la_page()
        self.assertEqual(etat["etat"], "reglage")
        self.assertIn("autoriser_agenda.py", etat["message"])

    def test_sans_section_agenda(self):
        agenda = self.service(FauxGoogle([], []), Horloge(LUNDI), reglages=ReglagesAgenda("", 5))
        self.assertFalse(agenda.actualiser())
        self.assertEqual(agenda.etat_pour_la_page()["etat"], "reglage")

    def test_panne_garde_les_evenements(self):
        horloge = Horloge(LUNDI)
        google = FauxGoogle([reponse_jeton()], [reponse_evenements(*JOURNEE_TYPE), OSError("coupé"), Reponse(500)])
        agenda = self.service(google, horloge)
        agenda.actualiser()
        attentes = []
        with self.assertLogs("ecran.agenda", "WARNING"):
            for _ in range(2):
                horloge.moment = agenda.prochaine_requete()
                agenda.actualiser()
                attentes.append((agenda.prochaine_requete() - horloge.moment) / timedelta(minutes=1))
        etat = agenda.etat_pour_la_page()
        self.assertEqual(etat["etat"], "ancienne")
        self.assertEqual(etat["message"], "Google ne répond pas. Agenda lu à 10:00.")
        self.assertEqual(len(etat["evenements"]), 4)
        self.assertEqual(attentes, [1, 2])

    def test_relecture_selon_l_intervalle(self):
        horloge = Horloge(LUNDI)
        google = FauxGoogle([reponse_jeton()], [reponse_evenements(), reponse_evenements()])
        agenda = self.service(google, horloge)
        agenda.actualiser()
        horloge.avancer(minutes=4)
        self.assertFalse(agenda.actualiser())
        horloge.avancer(minutes=1)
        self.assertTrue(agenda.actualiser())

    def test_nouveau_jour_lu_tout_de_suite(self):
        horloge = Horloge(utc("2026-12-14 22:58"))  # 23:58 à Oslo
        google = FauxGoogle([reponse_jeton()], [reponse_evenements(*JOURNEE_TYPE), reponse_evenements()])
        agenda = self.service(google, horloge)
        agenda.actualiser()
        horloge.avancer(minutes=3)  # 00:01 le mardi, avant la fin de l'intervalle
        self.assertEqual(agenda.etat_pour_la_page()["etat"], "attente")  # pas les événements d'hier
        self.assertTrue(agenda.actualiser())
        self.assertIn("timeMin=2026-12-15T00%3A00%3A00%2B01%3A00", google.appels[1][0])
        self.assertEqual(agenda.etat_pour_la_page()["evenements"], [])

    def test_cache_sur_le_disque(self):
        fichier = self.dossier / "cache" / "agenda.json"
        horloge = Horloge(LUNDI)
        self.service(
            FauxGoogle([reponse_jeton()], [reponse_evenements(*JOURNEE_TYPE)]), horloge, fichier_cache=fichier
        ).actualiser()
        relance = self.service(FauxGoogle([], []), horloge, fichier_cache=fichier)
        self.assertEqual(len(relance.etat_pour_la_page()["evenements"]), 4)
        # Lieu, description et dates de toute la journée passent par le cache.
        avec_details = self.service(
            FauxGoogle([reponse_jeton()], [reponse_evenements(*SEMAINE)]), horloge, fichier_cache=fichier
        )
        avec_details.actualiser()
        relu = self.service(FauxGoogle([], []), horloge, fichier_cache=fichier).etat_pour_la_page()
        self.assertEqual(relu["evenements"][0]["lieu"], "Rue d'essai 1")
        self.assertEqual(len(relu["a_venir"]), 4)
        # Le lendemain, le cache de la veille n'est pas montré.
        demain = self.service(FauxGoogle([], []), Horloge(LUNDI + timedelta(days=1)), fichier_cache=fichier)
        self.assertEqual(demain.etat_pour_la_page()["evenements"], [])


AVRIL_2027 = [
    evenement("Anniversaire", "2027-04-04T15:00:00+02:00", "2027-04-04T18:00:00+02:00"),
    evenement("Vacances de Pâques", "2027-03-29", "2027-04-03"),  # du 29 mars au 2 avril
    evenement("Cours", "2027-04-30T20:00:00+02:00", "2027-05-01T08:00:00+02:00"),
]


class TestMois(AvecFichiers):
    def test_bornes_du_mois_a_oslo(self):
        debut, fin = bornes_du_mois(2027, 4)
        self.assertEqual((debut.isoformat(), fin.isoformat()), ("2027-04-01T00:00:00+02:00", "2027-05-01T00:00:00+02:00"))
        debut, fin = bornes_du_mois(2026, 12)
        self.assertEqual((debut.isoformat(), fin.isoformat()), ("2026-12-01T00:00:00+01:00", "2027-01-01T00:00:00+01:00"))

    def test_mois_lu_a_la_demande(self):
        google = FauxGoogle([reponse_jeton()], [reponse_evenements(*AVRIL_2027)])
        page = self.service(google, Horloge(LUNDI)).mois(2027, 4)
        parametres = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(google.appels[0][0]).query))
        self.assertEqual(parametres["singleEvents"], "true")
        self.assertEqual(parametres["timeMin"], "2027-04-01T00:00:00+02:00")
        self.assertEqual(parametres["timeMax"], "2027-05-01T00:00:00+02:00")
        self.assertEqual((page["etat"], page["titre"], page["mois"]), ("ok", "Avril 2027", "2027-04"))
        self.assertEqual(page["decalage"], 3)  # le 1er avril 2027 est un jeudi
        self.assertEqual(len(page["jours"]), 30)
        jours = {j["numero"]: j for j in page["jours"]}
        self.assertEqual(jours[4]["titre"], "Dimanche 4 avril")
        self.assertEqual([(e["heure"], e["titre"]) for e in jours[4]["evenements"]], [("15:00 – 18:00", "Anniversaire")])
        self.assertEqual([e["titre"] for e in jours[2]["evenements"]], ["Vacances de Pâques"])
        self.assertEqual(jours[3]["evenements"], [])
        self.assertEqual([e["heure"] for e in jours[30]["evenements"]], ["20:00"])
        self.assertNotIn("Agenda d'essai", json.dumps(page, ensure_ascii=False))

    def test_mois_passe(self):
        google = FauxGoogle([reponse_jeton()], [reponse_evenements()])
        page = self.service(google, Horloge(LUNDI)).mois(2019, 2)
        self.assertEqual((page["titre"], len(page["jours"])), ("Février 2019", 28))

    def test_mois_garde_5_minutes(self):
        horloge = Horloge(LUNDI)
        google = FauxGoogle([reponse_jeton()], [reponse_evenements(*AVRIL_2027), reponse_evenements()])
        agenda = self.service(google, horloge)
        agenda.mois(2027, 4)
        horloge.avancer(minutes=4)
        agenda.mois(2027, 4)
        self.assertEqual(len(google.appels), 1)
        horloge.avancer(minutes=1)
        agenda.mois(2027, 4)
        self.assertEqual(len(google.appels), 2)

    def test_panne_garde_le_mois_deja_lu(self):
        horloge = Horloge(LUNDI)
        google = FauxGoogle([reponse_jeton()], [reponse_evenements(*AVRIL_2027), OSError("coupé")])
        agenda = self.service(google, horloge)
        agenda.mois(2027, 4)
        horloge.avancer(minutes=10)
        with self.assertLogs("ecran.agenda", "WARNING"):
            page = agenda.mois(2027, 4)
        self.assertEqual(page["etat"], "ancienne")
        self.assertEqual(page["message"], "Google ne répond pas. Mois lu à 10:00.")
        # Le 1er et le 2 (vacances), le 4 (anniversaire), le 30 (cours).
        self.assertEqual([j["numero"] for j in page["jours"] if j["evenements"]], [1, 2, 4, 30])

    def test_panne_sans_mois_deja_lu(self):
        google = FauxGoogle([reponse_jeton()], [OSError("coupé")])
        with self.assertLogs("ecran.agenda", "WARNING"):
            page = self.service(google, Horloge(LUNDI)).mois(2027, 4)
        self.assertEqual((page["etat"], len(page["jours"])), ("indisponible", 30))

    def test_autorisation_absente(self):
        self.jeton.unlink()
        with self.assertLogs("ecran.agenda", "WARNING"):
            page = self.service(FauxGoogle([], []), Horloge(LUNDI)).mois(2027, 4)
        self.assertEqual(page["etat"], "reglage")

    def test_mois_inexistant(self):
        with self.assertRaises(ValueError):
            self.service(FauxGoogle([], []), Horloge(LUNDI)).mois(2027, 13)

    def test_mois_du_jour_marque(self):
        google = FauxGoogle([reponse_jeton()], [reponse_evenements()])
        page = self.service(google, Horloge(LUNDI)).mois(2026, 12)
        self.assertEqual([j["numero"] for j in page["jours"] if j["aujourdhui"]], [14])


if __name__ == "__main__":
    unittest.main()
