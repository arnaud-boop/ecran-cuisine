"""Tests du serveur local : fichiers servis, adresses refusées, route de la météo."""

from __future__ import annotations

import http.client
import json
import threading
import unittest

from ecran.serveur_web import ServeurEcran
from ecran.veille import Ecran, RetroeclairageSimule


class FausseMeteo:
    def etat_pour_la_page(self) -> dict:
        return {"etat": "ok", "message": "Prévision de 07:28.", "maintenant": None}


class FauxTransports:
    def etat_pour_la_page(self) -> dict:
        return {"etat": "ok", "message": "Mis à jour à 12:10.", "arrets": []}

    def parcours(self) -> dict:
        return {"etat": "ok", "lignes": [{"ligne": "12", "arrets": ["Nordby", "Sentrum"], "ici": 1, "trams": []}]}


class FauxAgenda:
    def etat_pour_la_page(self) -> dict:
        return {"etat": "ok", "message": "Mis à jour à 10:00.", "evenements": []}

    def mois(self, annee: int, mois: int) -> dict:
        if not 1 <= mois <= 12:
            raise ValueError(mois)
        return {"etat": "ok", "mois": f"{annee:04d}-{mois:02d}", "jours": []}


class FauxCourses:
    def __init__(self) -> None:
        self.articles: list[dict] = []
        self.relectures = 0

    def actualiser(self, forcer: bool = False) -> bool:
        self.relectures += 1
        return True

    def etat_pour_la_page(self) -> dict:
        return {"etat": "ok", "message": "Liste lue à 10:00.", "articles": list(self.articles)}

    def ajouter(self, texte: object) -> dict:
        from ecran.courses import nettoyer_article

        article = nettoyer_article(texte)
        self.articles.append({"texte": article, "date": "14/12/2026"})
        return {**self.etat_pour_la_page(), "ok": True, "annonce": f"Ajouté : {article}."}

    def retirer(self, texte: object, date: object) -> dict:
        self.articles = [a for a in self.articles if (a["texte"], a["date"]) != (texte, date)]
        return {**self.etat_pour_la_page(), "ok": True, "annonce": f"Retiré : {texte}."}


class FauxRepas:
    def etat_pour_la_page(self) -> dict:
        return {"etat": "ok", "message": "Menu lu à 12:40.", "ce_soir": None, "semaine": []}

    def recette(self, slug: str) -> dict | None:
        return {"titre": "Gratin d'essai", "temps": "1h10", "sections": []} if slug == "gratin-essai" else None


class FausseRecherche:
    def __init__(self) -> None:
        self.choix: list[object] = []

    def ouvrir(self, choix: object) -> dict:
        if choix not in ("web", "claude"):
            raise ValueError(choix)
        self.choix.append(choix)
        return {"ok": True, "etat": "ouvert", "fermeture_auto": True}


class TestServeurWeb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ecran = Ecran(RetroeclairageSimule(), [])
        cls.courses = FauxCourses()
        cls.recherche = FausseRecherche()
        cls.serveur = ServeurEcran(
            0, FausseMeteo(), FauxTransports(), FauxRepas(), FauxAgenda(), cls.ecran, cls.courses, recherche=cls.recherche
        )  # port 0 : un port libre au hasard
        cls.fil = threading.Thread(target=cls.serveur.serve_forever, daemon=True)
        cls.fil.start()

    @classmethod
    def tearDownClass(cls):
        cls.serveur.shutdown()
        cls.serveur.server_close()

    def get(
        self,
        chemin: str,
        hote: str | None = None,
        methode: str = "GET",
        origine: str | None = None,
        corps: bytes | None = None,
    ) -> tuple[int, dict, bytes]:
        connexion = http.client.HTTPConnection("127.0.0.1", self.serveur.port, timeout=5)
        entetes = {"Host": hote} if hote else {}
        if origine:
            entetes["Origin"] = origine
        if corps is not None:
            entetes["Content-Type"] = "application/json"
        connexion.request(methode, chemin, body=corps, headers=entetes)
        reponse = connexion.getresponse()
        resultat = (reponse.status, dict(reponse.getheaders()), reponse.read())
        connexion.close()
        return resultat

    def test_ecoute_seulement_sur_127_0_0_1(self):
        self.assertEqual(self.serveur.server_address[0], "127.0.0.1")

    def test_page_d_accueil(self):
        statut, entetes, corps = self.get("/")
        self.assertEqual(statut, 200)
        self.assertTrue(entetes["Content-Type"].startswith("text/html"))
        self.assertIn("Data from MET Norway", corps.decode("utf-8"))
        self.assertIn('lang="fr"', corps.decode("utf-8"))

    def test_style_et_script(self):
        self.assertEqual(self.get("/style.css")[0], 200)
        statut, entetes, _ = self.get("/app.js")
        self.assertEqual(statut, 200)
        self.assertTrue(entetes["Content-Type"].startswith("text/javascript"))

    def test_police_tid_ui(self):
        statut, entetes, corps = self.get("/polices/tid-ui/TIDUI-Regular.woff2")
        self.assertEqual(statut, 200)
        self.assertEqual(entetes["Content-Type"], "font/woff2")
        self.assertEqual(corps[:4], b"wOF2")
        # La licence reste à côté des fichiers, dans le dépôt ; elle n'a pas à être servie.
        self.assertEqual(self.get("/polices/tid-ui/LICENSE.txt")[0], 404)

    def test_route_soleil_sans_reglage(self):
        statut, entetes, corps = self.get("/api/soleil")
        self.assertEqual(statut, 200)
        self.assertEqual(entetes["Cache-Control"], "no-store")
        self.assertEqual(json.loads(corps), {"etat": "reglage", "au_debut": "jour", "passages": []})

    def test_route_meteo(self):
        statut, entetes, corps = self.get("/api/meteo")
        self.assertEqual(statut, 200)
        self.assertEqual(entetes["Cache-Control"], "no-store")
        self.assertEqual(json.loads(corps)["message"], "Prévision de 07:28.")

    def test_route_transports(self):
        statut, entetes, corps = self.get("/api/transports")
        self.assertEqual(statut, 200)
        self.assertEqual(entetes["Cache-Control"], "no-store")
        self.assertEqual(json.loads(corps)["message"], "Mis à jour à 12:10.")

    def test_route_agenda(self):
        statut, entetes, corps = self.get("/api/agenda")
        self.assertEqual(statut, 200)
        self.assertEqual(entetes["Cache-Control"], "no-store")
        self.assertEqual(json.loads(corps)["message"], "Mis à jour à 10:00.")

    def test_route_mois(self):
        statut, _, corps = self.get("/api/agenda/mois?mois=2027-04")
        self.assertEqual((statut, json.loads(corps)["mois"]), (200, "2027-04"))
        for adresse in ("/api/agenda/mois?mois=2027-13", "/api/agenda/mois?mois=avril", "/api/agenda/mois"):
            with self.subTest(adresse=adresse):
                self.assertEqual(self.get(adresse)[0], 400)

    def test_eteindre_et_rallumer(self):
        self.assertTrue(json.loads(self.get("/api/ecran")[2])["allume"])
        origine = f"http://127.0.0.1:{self.serveur.port}"
        statut, _, corps = self.get("/api/ecran/eteindre", methode="POST", origine=origine)
        self.assertEqual((statut, json.loads(corps)["allume"]), (200, False))
        self.assertFalse(json.loads(self.get("/api/ecran")[2])["allume"])
        statut, _, corps = self.get("/api/ecran/allumer", methode="POST")
        self.assertEqual((statut, json.loads(corps)["allume"]), (200, True))

    def test_extinction_refusee_depuis_un_autre_site(self):
        statut = self.get("/api/ecran/eteindre", methode="POST", origine="https://site-pirate.invalid")[0]
        self.assertEqual(statut, 403)
        self.assertTrue(self.ecran.etat()["allume"])
        self.assertEqual(self.get("/api/ecran/eteindre", hote="site-pirate.invalid", methode="POST")[0], 403)

    def test_action_inconnue(self):
        self.assertEqual(self.get("/api/ecran/exploser", methode="POST")[0], 404)
        self.assertEqual(self.get("/api/ecran/eteindre")[0], 404)  # GET : pas une action

    def test_courses_ajouter_puis_retirer(self):
        statut, _, reponse = self.get("/api/courses/ajouter", methode="POST", corps=json.dumps({"article": " lait "}).encode())
        resultat = json.loads(reponse)
        self.assertEqual((statut, resultat["ok"], resultat["annonce"]), (200, True, "Ajouté : lait."))
        self.assertEqual(json.loads(self.get("/api/courses")[2])["articles"], [{"texte": "lait", "date": "14/12/2026"}])
        corps = json.dumps({"texte": "lait", "date": "14/12/2026"}).encode()
        resultat = json.loads(self.get("/api/courses/retirer", methode="POST", corps=corps)[2])
        self.assertEqual(resultat["articles"], [])

    def test_courses_article_vide(self):
        resultat = json.loads(self.get("/api/courses/ajouter", methode="POST", corps=b'{"article": "  "}')[2])
        self.assertFalse(resultat["ok"])
        self.assertIn("vide", resultat["annonce"])

    def test_courses_relecture_demandee_par_la_page(self):
        avant = self.courses.relectures
        self.get("/api/courses?relire=1")
        self.get("/api/courses")
        self.assertEqual(self.courses.relectures, avant + 1)

    def test_courses_corps_refuse(self):
        self.assertEqual(self.get("/api/courses/ajouter", methode="POST", corps=b"pas du json")[0], 400)
        self.assertEqual(self.get("/api/courses/ajouter", methode="POST", corps=b"[1]")[0], 400)
        self.assertEqual(self.get("/api/courses/ajouter", methode="POST", corps=b"x" * 5000)[0], 413)
        origine = "https://site-pirate.invalid"
        self.assertEqual(self.get("/api/courses/ajouter", methode="POST", origine=origine, corps=b"{}")[0], 403)

    def test_route_chercher(self):
        # La page envoie seulement "web" ou "claude" ; une adresse n'est jamais acceptée.
        statut, entetes, corps = self.get("/api/chercher", methode="POST", corps=b'{"choix": "web"}')
        self.assertEqual((statut, entetes["Cache-Control"]), (200, "no-store"))
        self.assertTrue(json.loads(corps)["ok"])
        self.assertEqual(self.recherche.choix[-1], "web")
        for corps in (b'{"choix": "https://site-pirate.invalid/"}', b'{"choix": "autre"}', b"{}"):
            with self.subTest(corps=corps):
                statut, _, reponse = self.get("/api/chercher", methode="POST", corps=corps)
                self.assertEqual((statut, json.loads(reponse)["erreur"]), (400, "Choix inconnu."))
        origine = "https://duckduckgo.com"  # la fenêtre de recherche elle-même
        self.assertEqual(self.get("/api/chercher", methode="POST", origine=origine, corps=b'{"choix": "web"}')[0], 403)
        self.assertEqual(self.get("/api/chercher")[0], 404)
        self.assertEqual(self.recherche.choix, ["web"])

    def test_route_tram(self):
        statut, entetes, corps = self.get("/api/tram")
        self.assertEqual((statut, entetes["Cache-Control"]), (200, "no-store"))
        self.assertEqual(json.loads(corps)["lignes"][0]["ligne"], "12")

    def test_route_radio(self):
        statut, entetes, corps = self.get("/api/radio")
        self.assertEqual((statut, entetes["Cache-Control"]), (200, "no-store"))
        self.assertEqual([s["nom"] for s in json.loads(corps)["stations"]], ["France Inter", "FIP", "Mon petit France Inter"])

    def test_route_repas(self):
        statut, _, corps = self.get("/api/repas")
        self.assertEqual(statut, 200)
        self.assertEqual(json.loads(corps)["message"], "Menu lu à 12:40.")

    def test_route_fiche(self):
        statut, _, corps = self.get("/api/recette?slug=gratin-essai")
        self.assertEqual(statut, 200)
        self.assertEqual(json.loads(corps)["titre"], "Gratin d'essai")
        for adresse in ("/api/recette?slug=inconnue", "/api/recette?slug=../x", "/api/recette"):
            with self.subTest(adresse=adresse):
                self.assertEqual(self.get(adresse)[0], 404)

    def test_beaucoup_de_requetes_en_meme_temps(self):
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=60) as groupe:
            statuts = list(groupe.map(lambda _: self.get("/api/repas")[0], range(120)))
        self.assertEqual(statuts, [200] * 120)

    def test_rien_hors_du_dossier_web(self):
        for chemin in (
            "/../reglages.exemple.toml",
            "/%2e%2e/serveur.py",
            "/meteo/../../ecran/reglages.py",
            "/../local/reglages.toml",
            "//etc/passwd",
            # Chemins de Windows : autre dossier, lecteur, partage réseau, partie cachée.
            "/..%5Cserveur.py",
            "/meteo%5C..%5C..%5Cserveur.py",
            "/C:%5CWindows%5Cwin.ini",
            "/%5C%5Cmachine.invalid%5Cpartage%5Cx.js",
            "/app.js::$DATA",
            "/app.js:flux.js",
        ):
            with self.subTest(chemin=chemin):
                self.assertEqual(self.get(chemin)[0], 404)

    def test_un_seul_serveur_par_port(self):
        # Aussi sous Windows, où SO_REUSEADDR laisserait un second serveur prendre le port.
        try:
            second = ServeurEcran(
                self.serveur.port, FausseMeteo(), FauxTransports(), FauxRepas(), FauxAgenda(), self.ecran, self.courses
            )
        except OSError:
            return
        second.server_close()
        self.fail("Un second serveur écoute sur le même port.")

    def test_redemarrage_tout_de_suite_sur_le_meme_port(self):
        # Tavla arrêtée puis relancée aussitôt : le port se reprend, même après des
        # connexions que le serveur vient de fermer (point à voir sous Windows, avec
        # SO_EXCLUSIVEADDRUSE).
        def demarrer(port):
            serveur = ServeurEcran(port, FausseMeteo(), FauxTransports(), FauxRepas(), FauxAgenda(), self.ecran, self.courses)
            threading.Thread(target=serveur.serve_forever, daemon=True).start()
            return serveur

        premier = demarrer(0)
        port = premier.port
        for _ in range(5):
            connexion = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            connexion.request("GET", "/api/repas")
            self.assertEqual(connexion.getresponse().status, 200)
            connexion.close()
        premier.shutdown()
        premier.server_close()
        second = demarrer(port)
        try:
            self.assertEqual(second.port, port)
        finally:
            second.shutdown()
            second.server_close()

    def test_routes_de_l_application_absentes_sans_fenetre(self):
        # serveur.py : pas de fenêtre, donc ni "premier plan" ni "quitter".
        self.assertFalse(json.loads(self.get("/api/ecran")[2])["application"])
        for route in ("/api/premier-plan", "/api/quitter"):
            with self.subTest(route=route):
                self.assertEqual(self.get(route, methode="POST")[0], 404)

    def test_dossier_et_fichier_absent(self):
        self.assertEqual(self.get("/meteo")[0], 404)
        self.assertEqual(self.get("/absent.html")[0], 404)

    def test_hote_inconnu_refuse(self):
        self.assertEqual(self.get("/api/meteo", hote="site-pirate.invalid")[0], 403)
        self.assertEqual(self.get("/", hote=f"localhost:{self.serveur.port}")[0], 200)


if __name__ == "__main__":
    unittest.main()
