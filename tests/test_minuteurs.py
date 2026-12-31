"""Minuteurs (étape 4o, D-048 à D-050) : le service, ses routes et ce que la page envoie."""

from __future__ import annotations

import http.client
import json
import re
import threading
import unittest

from ecran.minuteurs import (
    AJOUTS_MIN,
    NOMBRE_MAXIMUM,
    REMETTRE_S,
    SECONDES_MAXIMUM,
    VEILLE_APRES_SONNERIE_S,
    ServiceMinuteurs,
    libelle_duree,
)
from ecran.reglages import RACINE
from ecran.serveur_web import ServeurEcran
from ecran.veille import Ecran, RetroeclairageSimule
from tests.test_serveur_web import FauxAgenda, FauxCourses, FauxRepas, FauxTransports, FausseMeteo

DEBUT = 1_800_000_000.0  # un moment quelconque, en secondes depuis 1970


class Pendule:
    """Horloge en secondes (comme time.time) que le test avance à la main."""

    def __init__(self, depart: float = DEBUT) -> None:
        self.moment = depart

    def __call__(self) -> float:
        return self.moment

    def avancer(self, secondes: float) -> None:
        self.moment += secondes


class FauxEveil:
    """Garde les demandes du service : True (empêcher la veille) ou False, et le fil."""

    def __init__(self) -> None:
        self.demandes: list[bool] = []
        self.fils: set[int] = set()

    def regler(self, actif: bool) -> None:
        self.demandes.append(actif)
        self.fils.add(threading.get_ident())


def ms(secondes: float) -> int:
    return round(secondes * 1000)


class TestLibelles(unittest.TestCase):
    def test_le_nom_est_la_duree(self):
        # D-050 : "45 s", "1 min 30", "12 min", "1 h 45". À partir d'une heure, les secondes
        # comptent mais ne s'écrivent pas.
        for secondes, nom in (
            (45, "45 s"), (60, "1 min"), (90, "1 min 30"), (405, "6 min 45"), (65, "1 min 05"),
            (750, "12 min 30"), (3600, "1 h"), (3660, "1 h 01"), (6300, "1 h 45"), (6330, "1 h 45"),
            (38439, "10 h 40"),
        ):
            with self.subTest(secondes=secondes):
                self.assertEqual(libelle_duree(secondes), nom.replace(" ", "\u00a0"))

    def test_limites_de_la_maquette(self):
        # Cinq chiffres au plus : 9 h 99 min 99 s, le plus grand nombre qu'on puisse taper.
        self.assertEqual(SECONDES_MAXIMUM, 9 * 3600 + 99 * 60 + 99)
        self.assertEqual(SECONDES_MAXIMUM, 38439)
        self.assertEqual(AJOUTS_MIN, (1, 5))
        self.assertEqual(NOMBRE_MAXIMUM, 4)
        self.assertEqual(REMETTRE_S, 10)
        # Le dernier rappel sonne à 15 minutes : la veille attend une minute de plus.
        self.assertEqual(VEILLE_APRES_SONNERIE_S, 16 * 60)


class TestService(unittest.TestCase):
    def setUp(self):
        self.pendule = Pendule()
        self.eveil = FauxEveil()
        self.sonneries: list[float] = []
        self.service = ServiceMinuteurs(self.eveil, [lambda: self.sonneries.append(self.pendule())], horloge=self.pendule)

    def lancer(self, secondes) -> dict:
        resultat = self.service.lancer(secondes)
        self.assertTrue(resultat["ok"], resultat)
        return max(resultat["minuteurs"], key=lambda m: m["id"])  # le dernier lancé

    def test_lancer_un_temps_saisi(self):
        resultat = self.service.lancer(90)
        self.assertTrue(resultat["ok"])
        self.assertEqual(resultat["maintenant"], ms(DEBUT))
        self.assertEqual(resultat["maximum"], 4)
        [minuteur] = resultat["minuteurs"]
        self.assertEqual(minuteur["nom"], "1\u00a0min\u00a030")
        self.assertEqual(minuteur["fin"], ms(DEBUT + 90))
        self.assertEqual(minuteur["debut"], ms(DEBUT))  # "Lancé à" à la sonnerie
        self.assertFalse(minuteur["sonne"])
        self.assertIsInstance(minuteur["id"], int)
        self.assertEqual(set(minuteur), {"id", "nom", "fin", "debut", "sonne"})

    def test_de_une_seconde_a_9_h_99_min_99_s(self):
        self.assertEqual(self.lancer(1)["fin"], ms(DEBUT + 1))
        self.assertEqual(self.lancer(SECONDES_MAXIMUM)["fin"], ms(DEBUT + 38439))

    def test_demandes_invalides(self):
        for secondes in (0, -5, SECONDES_MAXIMUM + 1, 90.0, 90.5, "90", True, False, None, [90]):
            with self.subTest(secondes=secondes), self.assertRaises(ValueError):
                self.service.lancer(secondes)
        self.assertEqual(self.service.etat()["minuteurs"], [])

    def test_quatre_au_plus(self):
        for _ in range(4):
            self.lancer(600)
        resultat = self.service.lancer(600)
        self.assertFalse(resultat["ok"])
        self.assertEqual(resultat["message"], "Quatre minuteurs au plus : arrêtes-en un d'abord.")
        self.assertEqual(len(resultat["minuteurs"]), 4)

    def test_le_premier_a_sonner_d_abord(self):
        self.lancer(25 * 60)
        self.lancer(11 * 60)
        self.lancer(18 * 60)
        noms = [m["nom"] for m in self.service.etat()["minuteurs"]]
        self.assertEqual(noms, ["11\u00a0min", "18\u00a0min", "25\u00a0min"])

    def test_deux_de_meme_duree_se_distinguent_par_le_lancement(self):
        premier = self.lancer(600)
        self.pendule.avancer(240)
        second = self.lancer(600)
        self.assertEqual((premier["nom"], second["nom"]), ("10\u00a0min", "10\u00a0min"))
        self.assertEqual(second["debut"] - premier["debut"], 240_000)

    def test_l_heure_de_fin_ne_bouge_pas_d_une_lecture_a_l_autre(self):
        # Recharger la page relit l'état : rien n'est perdu, la fin reste la même.
        self.lancer(1500)
        self.pendule.avancer(300)
        premiere = self.service.etat()["minuteurs"]
        self.pendule.avancer(7)
        self.assertEqual(self.service.etat()["minuteurs"], premiere)

    def test_sonne_a_l_heure_de_fin(self):
        self.lancer(660)
        self.pendule.avancer(11 * 60 - 1)
        self.assertFalse(self.service.etat()["minuteurs"][0]["sonne"])
        self.pendule.avancer(1)
        self.assertTrue(self.service.etat()["minuteurs"][0]["sonne"])
        # Il sonne jusqu'à ce qu'on l'arrête.
        self.pendule.avancer(3600)
        self.assertTrue(self.service.etat()["minuteurs"][0]["sonne"])

    def test_plus_une_minute_dans_le_panneau_s_ajoute_a_la_fin_et_au_nom(self):
        minuteur_a = self.lancer(600)
        self.pendule.avancer(120)
        resultat = self.service.ajouter(minuteur_a["id"], 1)
        self.assertTrue(resultat["ok"])
        [apres] = resultat["minuteurs"]
        self.assertEqual(apres["fin"], ms(DEBUT + 11 * 60))
        self.assertEqual(apres["nom"], "11\u00a0min")  # "10 min" devient "11 min"
        self.assertEqual(apres["debut"], ms(DEBUT))  # "Lancé à" ne change pas

    def test_a_la_sonnerie_l_ajout_repart_de_maintenant_et_change_le_nom(self):
        minuteur_a = self.lancer(600)
        self.pendule.avancer(600 + 90)  # sonne depuis 90 s
        resultat = self.service.ajouter(minuteur_a["id"], 5)
        [apres] = resultat["minuteurs"]
        self.assertEqual(apres["fin"], ms(self.pendule() + 5 * 60))
        self.assertEqual(apres["nom"], "15\u00a0min")
        self.assertEqual(apres["debut"], ms(DEBUT))
        self.assertFalse(apres["sonne"])

    def test_ajout_a_un_temps_avec_des_secondes(self):
        minuteur = self.lancer(405)
        self.assertEqual(self.service.ajouter(minuteur["id"], 1)["minuteurs"][0]["nom"], "7\u00a0min\u00a045")

    def test_ajouts_invalides(self):
        minuteur_a = self.lancer(660)
        for identifiant, minutes in ((minuteur_a["id"], 2), (minuteur_a["id"], "1"), ("1", 1), (True, 1)):
            with self.subTest(identifiant=identifiant, minutes=minutes), self.assertRaises(ValueError):
                self.service.ajouter(identifiant, minutes)
        resultat = self.service.ajouter(minuteur_a["id"] + 99, 1)
        self.assertFalse(resultat["ok"])
        self.assertEqual(resultat["message"], "Ce minuteur n'existe plus.")

    def test_arreter_puis_remettre_dans_les_10_secondes(self):
        minuteur_a = self.lancer(660)
        resultat = self.service.arreter_minuteur(minuteur_a["id"])
        self.assertTrue(resultat["ok"])
        self.assertEqual(resultat["minuteurs"], [])
        self.assertEqual(resultat["arretes"], [{"id": minuteur_a["id"], "nom": "11\u00a0min", "fin": minuteur_a["fin"], "jusqua": ms(DEBUT + REMETTRE_S)}])
        self.pendule.avancer(9)
        resultat = self.service.remettre(minuteur_a["id"])
        self.assertTrue(resultat["ok"])
        self.assertEqual(resultat["arretes"], [])
        self.assertEqual(resultat["minuteurs"], [minuteur_a])  # même heure de fin

    def test_trop_tard_pour_remettre(self):
        minuteur_a = self.lancer(660)
        self.service.arreter_minuteur(minuteur_a["id"])
        self.pendule.avancer(REMETTRE_S)
        resultat = self.service.remettre(minuteur_a["id"])
        self.assertFalse(resultat["ok"])
        self.assertEqual(resultat["arretes"], [])
        self.assertEqual(resultat["minuteurs"], [])

    def test_remettre_refuse_quand_quatre_tournent(self):
        minuteur_a = self.lancer(660)
        self.service.arreter_minuteur(minuteur_a["id"])
        for _ in range(4):
            self.lancer(600)
        resultat = self.service.remettre(minuteur_a["id"])
        self.assertFalse(resultat["ok"])
        self.assertEqual(len(resultat["minuteurs"]), 4)

    def test_arreter_la_sonnerie_sans_remettre(self):
        minuteur_a = self.lancer(660)
        minuteur_b = self.lancer(720)
        minuteur_c = self.lancer(1500)
        self.pendule.avancer(13 * 60)
        resultat = self.service.arreter_sonnerie([minuteur_a["id"], minuteur_b["id"], minuteur_c["id"]])
        self.assertTrue(resultat["ok"])
        # Seuls ceux qui sonnaient sont arrêtés, sans "Remettre".
        self.assertEqual([m["id"] for m in resultat["minuteurs"]], [minuteur_c["id"]])
        self.assertEqual(resultat["arretes"], [])
        with self.assertRaises(ValueError):
            self.service.arreter_sonnerie("1")

    def test_a_la_sonnerie_un_seul_appel(self):
        self.lancer(660)
        self.lancer(660)
        self.assertEqual(self.service.verifier(), 11 * 60)  # secondes jusqu'à la prochaine fin
        self.pendule.avancer(11 * 60)
        self.service.verifier()
        self.service.verifier()
        self.assertEqual(self.sonneries, [DEBUT + 11 * 60])

    def test_un_ajout_fait_sonner_de_nouveau(self):
        minuteur_a = self.lancer(660)
        self.pendule.avancer(11 * 60)
        self.service.verifier()
        self.service.ajouter(minuteur_a["id"], 1)
        self.pendule.avancer(60)
        self.service.verifier()
        self.assertEqual(len(self.sonneries), 2)

    def test_veille_bloquee_tant_qu_un_minuteur_tourne(self):
        self.service.verifier()
        self.assertEqual(self.eveil.demandes[-1], False)
        minuteur_a = self.lancer(60)
        self.service.verifier()
        self.assertEqual(self.eveil.demandes[-1], True)
        self.pendule.avancer(60 + 300)  # il sonne depuis 5 minutes
        self.service.verifier()
        self.assertEqual(self.eveil.demandes[-1], True)
        self.service.arreter_sonnerie([minuteur_a["id"]])
        self.service.verifier()
        self.assertEqual(self.eveil.demandes[-1], False)

    def test_veille_rendue_16_minutes_apres_la_sonnerie(self):
        # Personne n'est là : sur batterie, l'appareil ne doit pas rester allumé sans limite.
        minuteur_a = self.lancer(60)
        fin = DEBUT + 60
        self.pendule.moment = fin + VEILLE_APRES_SONNERIE_S - 1
        self.assertEqual(self.service.verifier(), 1)  # le fil se réveille à ce moment-là
        self.assertEqual(self.eveil.demandes[-1], True)
        self.pendule.moment = fin + VEILLE_APRES_SONNERIE_S
        self.assertIsNone(self.service.verifier())
        self.assertEqual(self.eveil.demandes[-1], False)
        # L'écran reste jaune : le minuteur sonne toujours, dans la liste.
        self.assertEqual([(m["id"], m["sonne"]) for m in self.service.etat()["minuteurs"]], [(minuteur_a["id"], True)])

    def test_le_fil_attend_la_fin_des_16_minutes(self):
        self.lancer(60)
        self.pendule.avancer(60)
        self.assertEqual(self.service.verifier(), VEILLE_APRES_SONNERIE_S)
        self.pendule.avancer(600)
        self.assertEqual(self.service.verifier(), VEILLE_APRES_SONNERIE_S - 600)

    def test_un_minuteur_qui_tourne_garde_la_veille_bloquee(self):
        self.lancer(60)
        self.pendule.avancer(60 + VEILLE_APRES_SONNERIE_S)  # le premier sonne depuis 16 minutes
        self.lancer(1500)
        self.service.verifier()
        self.assertEqual(self.eveil.demandes[-1], True)

    def test_compte_depuis_le_dernier_qui_sonne(self):
        self.lancer(60)
        self.lancer(600)
        self.pendule.avancer(10 * 60 + VEILLE_APRES_SONNERIE_S - 1)  # le premier sonne depuis 25 min, le second depuis 15 min 59
        self.service.verifier()
        self.assertEqual(self.eveil.demandes[-1], True)
        self.pendule.avancer(1)
        self.service.verifier()
        self.assertEqual(self.eveil.demandes[-1], False)

    def test_un_ajout_apres_les_16_minutes_bloque_de_nouveau(self):
        minuteur_a = self.lancer(60)
        self.pendule.avancer(60 + VEILLE_APRES_SONNERIE_S)
        self.service.verifier()
        self.assertEqual(self.eveil.demandes[-1], False)
        self.service.ajouter(minuteur_a["id"], 5)
        self.service.verifier()
        self.assertEqual(self.eveil.demandes[-1], True)

    def test_un_minuteur_arrete_ne_bloque_pas_la_veille(self):
        minuteur_a = self.lancer(60)
        self.service.arreter_minuteur(minuteur_a["id"])
        self.assertEqual(self.service.verifier(), REMETTRE_S)  # prochain réveil : fin de "Remettre"
        self.assertEqual(self.eveil.demandes[-1], False)

    def test_une_erreur_a_la_sonnerie_n_arrete_pas_le_reste(self):
        def en_panne():
            raise RuntimeError("panne")

        self.service.a_la_sonnerie.insert(0, en_panne)
        self.lancer(60)
        self.pendule.avancer(60)
        with self.assertLogs("ecran.minuteurs", level="ERROR"):
            self.service.verifier()
        self.assertEqual(len(self.sonneries), 1)


class TestFil(unittest.TestCase):
    """Le fil du service : il sonne seul, et toutes les demandes de veille partent de lui."""

    def test_sonne_sans_lecture_de_la_page(self):
        pendule = Pendule()
        eveil = FauxEveil()
        sonne = threading.Event()
        service = ServiceMinuteurs(eveil, [sonne.set], horloge=pendule)
        service.demarrer()
        self.addCleanup(service.arreter)
        service.lancer(180)
        pendule.avancer(3 * 60)
        service.lancer(600)  # un changement réveille le fil, qui voit le premier fini
        self.assertTrue(sonne.wait(5))
        service.arreter()
        self.assertEqual(eveil.demandes[-1], False)  # la veille revient à la normale
        # SetThreadExecutionState vaut pour le fil qui l'appelle : un seul fil, toujours le même.
        self.assertEqual(len(eveil.fils), 1)
        self.assertNotIn(threading.get_ident(), eveil.fils)

    def test_arret_rapide(self):
        service = ServiceMinuteurs(FauxEveil(), [])
        service.demarrer()
        service.arreter()
        service.arreter()  # un second arrêt ne fait rien


class TestRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pendule = Pendule()
        cls.minuteurs = ServiceMinuteurs(FauxEveil(), [], horloge=cls.pendule)
        cls.serveur = ServeurEcran(
            0, FausseMeteo(), FauxTransports(), FauxRepas(), FauxAgenda(), Ecran(RetroeclairageSimule(), []),
            FauxCourses(), minuteurs=cls.minuteurs,
        )
        threading.Thread(target=cls.serveur.serve_forever, daemon=True).start()
        cls.sans = ServeurEcran(0, FausseMeteo(), FauxTransports(), FauxRepas(), FauxAgenda(),
                                Ecran(RetroeclairageSimule(), []), FauxCourses())
        threading.Thread(target=cls.sans.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for serveur in (cls.serveur, cls.sans):
            serveur.shutdown()
            serveur.server_close()

    def setUp(self):
        for minuteur in self.minuteurs.etat()["minuteurs"]:
            self.minuteurs.arreter_minuteur(minuteur["id"])
        self.pendule.avancer(REMETTRE_S)

    def demander(self, chemin, donnees=None, origine=None, serveur=None):
        serveur = serveur or self.serveur
        connexion = http.client.HTTPConnection("127.0.0.1", serveur.port, timeout=5)
        entetes = {"Content-Type": "application/json"}
        if origine:
            entetes["Origin"] = origine
        if donnees is None:
            connexion.request("GET", chemin)
        else:
            connexion.request("POST", chemin, body=json.dumps(donnees).encode("utf-8"), headers=entetes)
        reponse = connexion.getresponse()
        resultat = reponse.status, json.loads(reponse.read() or b"null") if reponse.getheader("Content-Type", "").startswith("application/json") else None
        connexion.close()
        return resultat

    def test_lancer_lire_ajouter_arreter_remettre(self):
        statut, etat = self.demander("/api/minuteurs/lancer", {"secondes": 720})
        self.assertEqual(statut, 200)
        self.assertTrue(etat["ok"])
        [minuteur_b] = etat["minuteurs"]
        statut, lu = self.demander("/api/minuteurs")
        self.assertEqual((statut, lu["minuteurs"]), (200, [minuteur_b]))
        statut, etat = self.demander("/api/minuteurs/ajouter", {"id": minuteur_b["id"], "minutes": 1})
        self.assertEqual(etat["minuteurs"][0]["fin"], minuteur_b["fin"] + 60_000)
        self.assertEqual(etat["minuteurs"][0]["nom"], "13\u00a0min")
        statut, etat = self.demander("/api/minuteurs/arreter", {"id": minuteur_b["id"]})
        self.assertEqual((etat["minuteurs"], etat["arretes"][0]["nom"]), ([], "13\u00a0min"))
        statut, etat = self.demander("/api/minuteurs/remettre", {"id": minuteur_b["id"]})
        self.assertEqual(etat["minuteurs"][0]["nom"], "13\u00a0min")

    def test_arreter_la_sonnerie(self):
        _, etat = self.demander("/api/minuteurs/lancer", {"secondes": 45})
        identifiant = etat["minuteurs"][0]["id"]
        self.pendule.avancer(45)
        _, etat = self.demander("/api/minuteurs")
        self.assertTrue(etat["minuteurs"][0]["sonne"])
        statut, etat = self.demander("/api/minuteurs/arreter-sonnerie", {"ids": [identifiant]})
        self.assertEqual((statut, etat["minuteurs"], etat["arretes"]), (200, [], []))

    def test_demandes_invalides(self):
        for chemin, donnees in (
            ("/api/minuteurs/lancer", {"secondes": 0}),
            ("/api/minuteurs/lancer", {"secondes": 38440}),
            ("/api/minuteurs/lancer", {"secondes": "90"}),
            ("/api/minuteurs/lancer", {"secondes": 1.5}),
            ("/api/minuteurs/lancer", {"minutes": 10}),
            ("/api/minuteurs/ajouter", {"id": "1", "minutes": 1}),
            ("/api/minuteurs/arreter", {}),
            ("/api/minuteurs/remettre", {"id": None}),
            ("/api/minuteurs/arreter-sonnerie", {"ids": "tous"}),
        ):
            with self.subTest(chemin=chemin, donnees=donnees):
                statut, reponse = self.demander(chemin, donnees)
                self.assertEqual(statut, 400)
                self.assertEqual(reponse, {"erreur": "Demande de minuteur invalide."})

    def test_protegees_comme_les_autres_actions(self):
        statut, _ = self.demander("/api/minuteurs/lancer", {"secondes": 180}, origine="https://site-pirate.invalid")
        self.assertEqual(statut, 403)
        self.assertEqual(self.minuteurs.etat()["minuteurs"], [])

    def test_sans_service_de_minuteurs(self):
        self.assertEqual(self.demander("/api/minuteurs", serveur=self.sans)[0], 404)
        self.assertEqual(self.demander("/api/minuteurs/lancer", {"secondes": 180}, serveur=self.sans)[0], 404)


class TestPage(unittest.TestCase):
    """Ce que la page propose et envoie, face à ce que le serveur accepte."""

    @classmethod
    def setUpClass(cls):
        cls.app = (RACINE / "web" / "app.js").read_text(encoding="utf-8")
        cls.index = (RACINE / "web" / "index.html").read_text(encoding="utf-8")

    def liste_js(self, nom: str) -> str:
        trouve = re.search(rf"const {nom} = \[(.*?)\];", self.app, re.S)
        self.assertIsNotNone(trouve, nom)
        return trouve[1]

    def test_dix_durees_toutes_pretes(self):
        # D-050 : 1, 2, 3, 4, 5, 6 min, 6 min 45, 8, 10 et 15 min, en secondes.
        self.assertEqual([int(x) for x in re.findall(r"\d+", self.liste_js("DUREES_PRETES"))],
                         [60, 120, 180, 240, 300, 360, 405, 480, 600, 900])

    def test_saisie_au_plus_cinq_chiffres(self):
        # Cinq chiffres (H MM SS) : "99999" donne SECONDES_MAXIMUM, le plus grand temps que le
        # serveur accepte.
        self.assertIn("const CHIFFRES_AU_PLUS = 5;", self.app)

    def test_plus_aucun_nom(self):
        # D-050 : la partie "Pour quoi ?" et ses cinq noms sont retirés.
        for mot in ("NOMS_MINUTEUR", "Pour quoi", "Pâtes", "minuteur-noms"):
            with self.subTest(mot=mot):
                self.assertNotIn(mot, self.app)
                self.assertNotIn(mot, self.index)

    def test_cinq_cases_dans_la_barre(self):
        # D-051 : "Chercher" est retiré.
        cases = re.findall(r'data-case="([a-z]+)"', self.index)
        self.assertEqual(cases, ["accueil", "courses", "radio", "minuteur", "eteindre"])

    def test_plus_rien_de_chercher_dans_la_page(self):
        style = (RACINE / "web" / "style.css").read_text(encoding="utf-8")
        for mot in ("chercher", "duckduckgo", "duck.ai", "i-web", "i-question", "i-fenetre"):
            for nom, texte in (("app.js", self.app), ("index.html", self.index), ("style.css", style)):
                with self.subTest(mot=mot, fichier=nom):
                    self.assertNotIn(mot, texte.lower())

    def test_aucune_duree_lue_dans_les_recettes(self):
        # D-049 : les minuteurs sont séparés des recettes. La fiche et le pas à pas ne
        # lancent rien.
        for fonction in ("rendreFiche", "afficherEtape"):
            with self.subTest(fonction=fonction):
                corps = re.search(rf"function {fonction}\(.*?\n}}\n", self.app, re.S)[0]
                self.assertNotIn("minuteur", corps.lower())


if __name__ == "__main__":
    unittest.main()
