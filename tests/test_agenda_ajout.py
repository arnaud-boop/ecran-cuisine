"""Tests de l'ajout d'un événement dans l'agenda (4q, D-053).

Un faux serveur Google, lancé par les tests sur 127.0.0.1 (un port libre au hasard), joue
l'API Calendar et le renouvellement du jeton : Tavla passe par ses vraies requêtes HTTP.
Rien n'est envoyé à Google. Les événements, les lieux, le client et les jetons sont inventés.
"""

from __future__ import annotations

import http.client
import json
import logging
import re
import threading
import time
import unittest
import urllib.parse
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ecran import agenda as module_agenda
from ecran.agenda import (
    DUREE_RECENTS,
    SaisieInvalide,
    ServiceAgenda,
    corps_pour_google,
    lire_saisie,
)
from ecran.autorisation_google import PERMISSION, PERMISSION_LECTURE_SEULE, enregistrer_jeton
from ecran.reglages import RACINE, ReglagesAgenda
from ecran.reseau import requete_get, requete_post_formulaire, requete_post_json
from ecran.serveur_web import ServeurEcran
from ecran.veille import Ecran, RetroeclairageSimule
from tests.aide import Horloge, utc
from tests.test_agenda import AvecFichiers
from tests.test_serveur_web import FausseMeteo, FauxCourses, FauxRepas, FauxTransports

# Lundi 04/01/2027, 18:42 à Oslo (17:42 UTC).
LUNDI = utc("2027-01-04 17:42")
AGENDA = "famille.essai@exemple.org"  # un identifiant d'agenda inventé, à encoder dans l'adresse
REGLAGES = ReglagesAgenda(AGENDA, 5)
TITRE = "Rendez-vous chez le dentiste"
LIEU = "Cabinet des Tilleuls, 12 rue du Port"
ID_1 = "a" * 20 + "0123456789uv"  # 32 caractères : lettres a à v et chiffres
ID_2 = "b" * 32


def demande(**autres) -> dict:
    """Demain, mardi 05/01/2027, de 17:00 à 18:00, comme la page l'envoie."""
    return {"id": ID_1, "titre": TITRE, "lieu": "", "jour": "2027-01-05", "debut": 17 * 60, "duree": 60, "reprise": False, **autres}


# --- Le faux serveur Google ----------------------------------------------------------------


class FauxServeurGoogle(ThreadingHTTPServer):
    """L'API Calendar réduite à ce que Tavla utilise, et le renouvellement du jeton.

    comportement : ce que fait la prochaine création d'événement. "normal" ; "perdre" : créer
    l'événement puis couper la connexion sans répondre ; "lent" : créer l'événement puis
    répondre trop tard ; "panne" : 503 sans rien créer ; un nombre : ce code, sans rien créer.
    """

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), GestionnaireGoogle)
        self.verrou = threading.Lock()
        self.evenements: dict[str, dict] = {}
        self.requetes: list[tuple[str, str, object]] = []  # (méthode, chemin, corps)
        self.comportements: list[object] = []
        self.jetons_donnes = 0
        self.attente_creation = 0.0  # secondes, pour voir deux demandes en même temps
        self.liste_sans: set[str] = set()  # identifiants que la liste ne renvoie pas encore

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def creations(self) -> list[dict]:
        return [c for m, chemin, c in self.requetes if m == "POST" and chemin.endswith("/events")]


class GestionnaireGoogle(BaseHTTPRequestHandler):
    server: FauxServeurGoogle

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _repondre(self, statut: int, donnees: object) -> None:
        corps = json.dumps(donnees).encode("utf-8")
        self.send_response(statut)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def _corps(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def _autorise(self) -> bool:
        if not re.fullmatch(r"Bearer acces-\d+", self.headers.get("Authorization") or ""):
            self._repondre(401, {"error": {"code": 401}})
            return False
        return True

    def do_POST(self) -> None:
        brut = self._corps()
        adresse = urllib.parse.urlsplit(self.path)
        if adresse.path == "/token":
            with self.server.verrou:
                self.server.jetons_donnes += 1
                numero = self.server.jetons_donnes
            self._repondre(200, {"access_token": f"acces-{numero}", "expires_in": 3600})
            return
        corps = json.loads(brut)
        with self.server.verrou:
            self.server.requetes.append(("POST", adresse.path, corps))
            comportement = self.server.comportements.pop(0) if self.server.comportements else "normal"
        if not self._autorise():
            return
        if isinstance(comportement, int) or comportement == "panne":
            self._repondre(503 if comportement == "panne" else comportement, {"error": {"code": comportement}})
            return
        time.sleep(self.server.attente_creation)
        with self.server.verrou:
            if corps["id"] in self.server.evenements:
                existe = True
            else:
                existe = False
                self.server.evenements[corps["id"]] = {**corps, "status": "confirmed", "htmlLink": "https://exemple.org"}
        if existe:
            self._repondre(409, {"error": {"code": 409, "message": "The requested identifier already exists."}})
        elif comportement == "perdre":
            self.connection.shutdown(2)  # la réponse se perd
            self.close_connection = True
        elif comportement == "lent":
            time.sleep(1.5)
            self._repondre(200, self.server.evenements[corps["id"]])
        else:
            self._repondre(200, self.server.evenements[corps["id"]])

    def do_GET(self) -> None:
        adresse = urllib.parse.urlsplit(self.path)
        with self.server.verrou:
            self.server.requetes.append(("GET", adresse.path, None))
        if not self._autorise():
            return
        morceaux = adresse.path.split("/")
        # /calendar/v3/calendars/{agenda}/events[/{id}]
        if morceaux[-1] == "events":
            with self.server.verrou:
                items = [e for i, e in self.server.evenements.items() if i not in self.server.liste_sans]
            self._repondre(200, {"kind": "calendar#events", "summary": "Agenda d'essai", "items": items})
            return
        with self.server.verrou:
            evenement = self.server.evenements.get(morceaux[-1])
        if evenement is None:
            self._repondre(404, {"error": {"code": 404}})
        else:
            self._repondre(200, evenement)

    def do_PUT(self) -> None:  # Tavla ne doit jamais modifier
        self.server.requetes.append(("PUT", self.path, None))
        self._repondre(405, {})

    do_PATCH = do_PUT
    do_DELETE = do_PUT


def requetes_vers(faux: FauxServeurGoogle, delai: float = 1.0) -> dict:
    """Les vraies requêtes de Tavla (ecran/reseau.py), envoyées au faux serveur."""

    def adresse(url: str) -> str:
        return url.replace("https://www.googleapis.com", faux.base).replace("https://oauth2.googleapis.com", faux.base)

    return {
        "requete_get": lambda url, entetes: requete_get(adresse(url), entetes, delai),
        "requete_post": lambda url, entetes, champs: requete_post_formulaire(adresse(url), entetes, champs, delai),
        "requete_json": lambda url, entetes, donnees: requete_post_json(adresse(url), entetes, donnees, delai),
    }


class AvecFauxGoogle(AvecFichiers):
    def setUp(self):
        super().setUp()
        enregistrer_jeton("rafraichir-essai", PERMISSION, self.jeton)
        self.google = FauxServeurGoogle()
        threading.Thread(target=self.google.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.google.server_close)
        self.addCleanup(self.google.shutdown)
        self.horloge = Horloge(LUNDI)

    def nouveau_service(self, delai: float = 1.0) -> ServiceAgenda:
        return ServiceAgenda(
            REGLAGES,
            fichier_client=self.client,
            fichier_jeton=self.jeton,
            horloge=self.horloge,
            **requetes_vers(self.google, delai),
        )


# --- Ce que la page envoie, vérifié par le serveur -------------------------------------


class TestSaisie(unittest.TestCase):
    def test_demande_normale(self):
        saisie = lire_saisie(demande(lieu=LIEU))
        self.assertEqual(saisie.titre, TITRE)
        self.assertEqual(saisie.lieu, LIEU)
        self.assertEqual(saisie.debut.isoformat(), "2027-01-05T17:00:00+01:00")
        self.assertEqual(saisie.fin.isoformat(), "2027-01-05T18:00:00+01:00")
        self.assertFalse(saisie.reprise)

    def test_titre_de_1_a_80_caracteres(self):
        self.assertEqual(lire_saisie(demande(titre="A")).titre, "A")
        self.assertEqual(len(lire_saisie(demande(titre="é" * 80)).titre), 80)
        for titre in ("", "   ", "a" * 81, None, 12, ["a"]):
            with self.subTest(titre=titre), self.assertRaises(SaisieInvalide):
                lire_saisie(demande(titre=titre))

    def test_espaces_en_trop_retires(self):
        saisie = lire_saisie(demande(titre="  Piscine   du  soir ", lieu="   "))
        self.assertEqual(saisie.titre, "Piscine du soir")
        self.assertEqual(saisie.lieu, "")

    def test_lieu_facultatif_80_caracteres_au_plus(self):
        sans = dict(demande())
        del sans["lieu"]
        self.assertEqual(lire_saisie(sans).lieu, "")
        self.assertEqual(len(lire_saisie(demande(lieu="m" * 80)).lieu), 80)
        with self.assertRaises(SaisieInvalide):
            lire_saisie(demande(lieu="m" * 81))

    def test_caracteres_de_controle_refuses(self):
        for texte in ("Piscine\x00", "a\x1bb", "a\x9bb", "a\x7fb"):
            with self.subTest(texte=texte), self.assertRaises(SaisieInvalide):
                lire_saisie(demande(titre=texte))
        # Un retour à la ligne devient une espace, comme pour un article des Courses.
        self.assertEqual(lire_saisie(demande(titre="a\nb")).titre, "a b")
        self.assertEqual(lire_saisie(demande(titre="a\x85b")).titre, "a b")

    def test_identifiant_choisi_par_la_page(self):
        for identifiant in ("court", "A" * 32, "w" * 32, "a" * 25, "a" * 65, "a-b" * 11, 123, None):
            with self.subTest(identifiant=identifiant), self.assertRaises(SaisieInvalide):
                lire_saisie(demande(id=identifiant))
        self.assertEqual(lire_saisie(demande(id="0" * 26)).identifiant, "0" * 26)

    def test_date_qui_existe(self):
        for jour in ("2027-02-30", "2027-13-01", "5/1/2027", "2027-1-5", "", None, "1999-12-31", "2100-01-01"):
            with self.subTest(jour=jour), self.assertRaises(SaisieInvalide):
                lire_saisie(demande(jour=jour))
        self.assertEqual(lire_saisie(demande(jour="2028-02-29")).jour, date(2028, 2, 29))

    def test_heures_entieres_et_fin_apres_le_debut(self):
        for autres in ({"debut": True}, {"debut": 17.5}, {"debut": "1020"}, {"debut": -1}, {"debut": 1440},
                       {"duree": 0}, {"duree": 1440}, {"duree": None}, {"debut": None}):
            with self.subTest(autres=autres), self.assertRaises(SaisieInvalide):
                lire_saisie(demande(**autres))

    def test_reprise_seulement_si_vrai(self):
        self.assertTrue(lire_saisie(demande(reprise=True)).reprise)
        self.assertFalse(lire_saisie(demande(reprise="oui")).reprise)


class TestDemandeAGoogle(unittest.TestCase):
    """Ce qui arrive chez Google est exactement ce qui était écrit."""

    def test_seulement_ces_champs(self):
        corps = corps_pour_google(lire_saisie(demande(lieu=LIEU, invites=["x@exemple.org"], attendees=[{"email": "x"}])))
        self.assertEqual(set(corps), {"id", "summary", "location", "start", "end", "reminders"})
        self.assertEqual(corps["id"], ID_1)
        self.assertEqual(corps["summary"], TITRE)
        self.assertEqual(corps["location"], LIEU)
        self.assertEqual(corps["reminders"], {"useDefault": True})

    def test_lieu_vide_pas_envoye(self):
        self.assertNotIn("location", corps_pour_google(lire_saisie(demande(lieu="  "))))

    def test_heure_d_oslo_avec_le_fuseau(self):
        corps = corps_pour_google(lire_saisie(demande()))
        self.assertEqual(corps["start"], {"dateTime": "2027-01-05T17:00:00+01:00", "timeZone": "Europe/Oslo"})
        self.assertEqual(corps["end"], {"dateTime": "2027-01-05T18:00:00+01:00", "timeZone": "Europe/Oslo"})
        ete = corps_pour_google(lire_saisie(demande(jour="2027-07-14", debut=8 * 60 + 30, duree=45)))
        self.assertEqual(ete["start"]["dateTime"], "2027-07-14T08:30:00+02:00")
        self.assertEqual(ete["end"]["dateTime"], "2027-07-14T09:15:00+02:00")

    def test_fin_le_lendemain(self):
        corps = corps_pour_google(lire_saisie(demande(jour="2027-01-09", debut=22 * 60, duree=180)))
        self.assertEqual(corps["start"]["dateTime"], "2027-01-09T22:00:00+01:00")
        self.assertEqual(corps["end"]["dateTime"], "2027-01-10T01:00:00+01:00")

    def test_journee_entiere_finit_le_lendemain(self):
        # La fin est exclue chez Google : toute la journée le 9 finit le 10.
        corps = corps_pour_google(lire_saisie(demande(jour="2027-01-09", journee=True, debut=None, duree=None)))
        self.assertEqual(corps["start"], {"date": "2027-01-09"})
        self.assertEqual(corps["end"], {"date": "2027-01-10"})
        fin_de_mois = corps_pour_google(lire_saisie(demande(jour="2027-12-31", journee=True)))
        self.assertEqual(fin_de_mois["end"], {"date": "2028-01-01"})

    def test_passage_a_l_heure_d_ete(self):
        # La nuit du 28/03/2027, de 02:00 à 03:00 n'existe pas à Oslo.
        with self.assertRaisesRegex(SaisieInvalide, "02:30 n'existe pas"):
            lire_saisie(demande(jour="2027-03-28", debut=2 * 60 + 30))
        with self.assertRaisesRegex(SaisieInvalide, "n'existe pas"):
            lire_saisie(demande(jour="2027-03-28", debut=90, duree=60))  # fin à 02:30
        corps = corps_pour_google(lire_saisie(demande(jour="2027-03-28", debut=60, duree=180)))
        self.assertEqual(corps["start"]["dateTime"], "2027-03-28T01:00:00+01:00")
        self.assertEqual(corps["end"]["dateTime"], "2027-03-28T04:00:00+02:00")  # 04:00 écrit, 04:00 chez Google

    def test_retour_a_l_heure_d_hiver(self):
        # La nuit du 31/10/2027, de 02:00 à 03:00 existe deux fois : la première est prise.
        corps = corps_pour_google(lire_saisie(demande(jour="2027-10-31", debut=2 * 60 + 30, duree=60)))
        self.assertEqual(corps["start"]["dateTime"], "2027-10-31T02:30:00+02:00")
        self.assertEqual(corps["end"]["dateTime"], "2027-10-31T03:30:00+01:00")
        veille = corps_pour_google(lire_saisie(demande(jour="2027-10-30", debut=23 * 60, duree=300)))
        self.assertEqual(veille["end"]["dateTime"], "2027-10-31T04:00:00+01:00")


# --- Le service, avec le faux serveur Google ---------------------------------------------


class TestAjout(AvecFauxGoogle):
    def test_ajout_puis_visible_tout_de_suite(self):
        service = self.nouveau_service()
        service.actualiser()
        self.assertEqual(service.mois(2027, 1)["etat"], "ok")  # un mois gardé 5 minutes
        resultat = service.ajouter(demande(lieu=LIEU))
        self.assertEqual(resultat, {"ok": True, "id": ID_1, "jour": "2027-01-05"})
        # Un seul événement, avec exactement ce qui était écrit.
        self.assertEqual(list(self.google.evenements), [ID_1])
        (envoye,) = self.google.creations()
        self.assertEqual(envoye["summary"], TITRE)
        self.assertEqual(envoye["location"], LIEU)
        self.assertEqual(envoye["start"]["dateTime"], "2027-01-05T17:00:00+01:00")
        # L'adresse : l'agenda des réglages, encodé.
        chemins = [c for m, c, _ in self.google.requetes if m == "POST"]
        self.assertEqual(chemins, ["/calendar/v3/calendars/famille.essai%40exemple.org/events"])
        # Dans "7 jours" (demain), avec l'identifiant pour marquer "Ajouté".
        page = service.etat_pour_la_page()
        (demain,) = page["a_venir"]
        self.assertEqual(demain["date"], "2027-01-05")
        self.assertEqual(demain["evenements"][0]["id"], ID_1)
        self.assertEqual(demain["evenements"][0]["heure"], "17:00 – 18:00")
        self.assertEqual(demain["evenements"][0]["lieu"], LIEU)
        # Dans "Mois" : le mois gardé est oublié, et relu.
        mois = service.mois(2027, 1)
        self.assertEqual([e["id"] for e in mois["jours"][4]["evenements"]], [ID_1])

    def test_aujourd_hui_sur_l_accueil(self):
        service = self.nouveau_service()
        service.actualiser()
        service.ajouter(demande(jour="2027-01-04", debut=20 * 60))
        page = service.etat_pour_la_page()
        self.assertEqual(page["aujourdhui"], "2027-01-04")
        self.assertEqual([e["id"] for e in page["evenements"]], [ID_1])

    def test_journee_entiere_et_fin_le_lendemain(self):
        service = self.nouveau_service()
        service.actualiser()
        service.ajouter(demande(id=ID_1, jour="2027-01-09", journee=True))
        service.ajouter(demande(id=ID_2, jour="2027-01-06", debut=22 * 60, duree=180))
        jours = {j["date"]: j["evenements"] for j in service.etat_pour_la_page()["a_venir"]}
        self.assertEqual([(e["heure"], e["id"]) for e in jours["2027-01-09"]], [("Journée", ID_1)])
        self.assertEqual([(e["heure"], e["id"]) for e in jours["2027-01-06"]], [("22:00", ID_2)])
        self.assertEqual([(e["heure"], e["id"]) for e in jours["2027-01-07"]], [("jusqu'à 01:00", ID_2)])

    def test_deux_touchers_un_seul_evenement(self):
        service = self.nouveau_service()
        self.assertTrue(service.ajouter(demande())["ok"])
        self.assertTrue(service.ajouter(demande())["ok"])
        self.assertTrue(service.ajouter(demande(reprise=True))["ok"])
        self.assertEqual(len(self.google.creations()), 1)

    def test_deux_demandes_en_meme_temps(self):
        self.google.attente_creation = 0.3
        service = self.nouveau_service()
        resultats = []
        fils = [threading.Thread(target=lambda: resultats.append(service.ajouter(demande()))) for _ in range(2)]
        for fil in fils:
            fil.start()
        for fil in fils:
            fil.join(5)
        self.assertEqual([r["ok"] for r in resultats], [True, True])
        self.assertEqual(len(self.google.creations()), 1)
        self.assertEqual(len(self.google.evenements), 1)

    def test_reponse_perdue_puis_reessayer(self):
        self.google.comportements = ["perdre"]
        service = self.nouveau_service()
        self.assertEqual(service.ajouter(demande())["erreur"], "panne")
        self.assertEqual(len(self.google.evenements), 1)  # créé chez Google, mais Tavla ne le sait pas
        # "Réessayer" : Tavla demande d'abord si l'événement existe.
        self.assertEqual(service.ajouter(demande(reprise=True)), {"ok": True, "id": ID_1, "jour": "2027-01-05"})
        self.assertEqual(len(self.google.creations()), 1)
        self.assertEqual(len(self.google.evenements), 1)

    def test_reponse_trop_lente_puis_reessayer(self):
        self.google.comportements = ["lent"]
        service = self.nouveau_service(delai=0.5)
        self.assertEqual(service.ajouter(demande())["erreur"], "panne")
        time.sleep(1.2)  # la création a eu lieu chez Google
        self.assertTrue(service.ajouter(demande(reprise=True))["ok"])
        self.assertEqual(len(self.google.creations()), 1)

    def test_tavla_relancee_entre_deux_essais(self):
        # La page garde l'identifiant et dit "reprise" : le nouveau serveur vérifie d'abord.
        self.google.comportements = ["perdre"]
        self.assertEqual(self.nouveau_service().ajouter(demande())["erreur"], "panne")
        self.assertTrue(self.nouveau_service().ajouter(demande(reprise=True))["ok"])
        self.assertEqual(len(self.google.creations()), 1)

    def test_409_sans_verifier_d_abord(self):
        # Même sans "reprise", Google répond 409 : l'événement déjà là est montré.
        self.google.comportements = ["perdre"]
        self.assertEqual(self.nouveau_service().ajouter(demande())["erreur"], "panne")
        resultat = self.nouveau_service().ajouter(demande(reprise=False))
        self.assertEqual(resultat, {"ok": True, "id": ID_1, "jour": "2027-01-05"})
        self.assertEqual(len(self.google.evenements), 1)

    def test_saisie_corrigee_apres_un_echec_premier_envoi_arrive(self):
        self.google.comportements = ["perdre"]
        service = self.nouveau_service()
        service.actualiser()
        self.assertEqual(service.ajouter(demande())["erreur"], "panne")
        # Le jour est corrigé, puis "Ajouter" : le premier envoi existe, rien n'est ajouté.
        resultat = service.ajouter(demande(jour="2027-01-07", reprise=True))
        self.assertEqual(resultat, {"ok": True, "id": ID_1, "jour": "2027-01-05"})
        self.assertEqual(len(self.google.creations()), 1)
        self.assertEqual(self.google.evenements[ID_1]["start"]["dateTime"], "2027-01-05T17:00:00+01:00")

    def test_saisie_corrigee_apres_un_echec_premier_envoi_perdu(self):
        self.google.comportements = ["panne"]
        service = self.nouveau_service()
        self.assertEqual(service.ajouter(demande())["erreur"], "panne")
        self.assertEqual(self.google.evenements, {})
        resultat = service.ajouter(demande(jour="2027-01-07", reprise=True))
        self.assertEqual(resultat["jour"], "2027-01-07")
        self.assertEqual(self.google.evenements[ID_1]["start"]["dateTime"], "2027-01-07T17:00:00+01:00")

    def test_google_refuse(self):
        for code in (400, 403, 404):
            with self.subTest(code=code):
                self.google.comportements = [code]
                resultat = self.nouveau_service().ajouter(demande(id=f"{code}".ljust(32, "c")))
                self.assertEqual(resultat["erreur"], "refus")
        self.assertEqual(self.google.evenements, {})

    def test_google_ne_repond_pas(self):
        for comportement in ("panne", 500, 429):
            with self.subTest(comportement=comportement):
                self.google.comportements = [comportement]
                self.assertEqual(self.nouveau_service().ajouter(demande())["erreur"], "panne")
        self.google.server_close()
        self.google.shutdown()
        self.assertEqual(self.nouveau_service().ajouter(demande())["erreur"], "panne")

    def test_trop_de_requetes_en_403_est_une_panne(self):
        reponse = module_agenda.Reponse(403, {}, b'{"error": {"errors": [{"reason": "rateLimitExceeded"}]}}')
        self.assertIsInstance(module_agenda.erreur_de_google(reponse, "l'ajout"), ValueError)
        reponse = module_agenda.Reponse(403, {}, b'{"error": {"errors": [{"reason": "forbidden"}]}}')
        self.assertIsInstance(module_agenda.erreur_de_google(reponse, "l'ajout"), module_agenda.ErreurAcces)

    def test_jeton_d_acces_refuse_un_nouveau_puis_ajout(self):
        self.google.comportements = [401]
        self.assertTrue(self.nouveau_service().ajouter(demande())["ok"])
        self.assertEqual(self.google.jetons_donnes, 2)

    def test_saisie_invalide_rien_chez_google(self):
        with self.assertRaises(SaisieInvalide):
            self.nouveau_service().ajouter(demande(titre=""))
        self.assertEqual(self.google.requetes, [])

    def test_jamais_de_modification_ni_de_suppression(self):
        service = self.nouveau_service()
        service.actualiser()
        service.ajouter(demande())
        service.ajouter(demande(reprise=True))
        self.assertEqual({m for m, _, _ in self.google.requetes}, {"GET", "POST"})


class TestPermission(AvecFauxGoogle):
    def test_ancien_jeton_en_lecture_seule(self):
        enregistrer_jeton("rafraichir-essai", PERMISSION_LECTURE_SEULE, self.jeton)
        service = self.nouveau_service()
        service.actualiser()
        page = service.etat_pour_la_page()
        self.assertEqual(page["etat"], "ok")  # la lecture marche comme avant
        self.assertFalse(page["ajout"])  # et "Ajouter" n'apparaît pas
        self.assertEqual(service.ajouter(demande())["erreur"], "refus")
        self.assertEqual(self.google.creations(), [])

    def test_nouveau_jeton(self):
        service = self.nouveau_service()
        self.assertTrue(service.etat_pour_la_page()["ajout"])

    def test_sans_section_agenda(self):
        service = ServiceAgenda(ReglagesAgenda("", 5), fichier_client=self.client, fichier_jeton=self.jeton)
        self.assertFalse(service.etat_pour_la_page()["ajout"])

    def test_nouvelle_autorisation_pendant_que_tavla_tourne(self):
        # Le jeton d'accès reçu avec l'ancienne autorisation n'est pas gardé.
        enregistrer_jeton("rafraichir-essai", PERMISSION_LECTURE_SEULE, self.jeton)
        service = self.nouveau_service()
        service.actualiser()
        self.assertEqual(self.google.jetons_donnes, 1)
        enregistrer_jeton("rafraichir-nouveau", PERMISSION, self.jeton)
        self.assertTrue(service.etat_pour_la_page()["ajout"])
        self.assertTrue(service.ajouter(demande())["ok"])
        self.assertEqual(self.google.jetons_donnes, 2)


class TestAffichageApresAjout(AvecFauxGoogle):
    def test_montre_meme_si_google_ne_le_renvoie_pas_encore(self):
        service = self.nouveau_service()
        service.actualiser()
        service.ajouter(demande())
        self.google.liste_sans = {ID_1}  # la liste de Google est en retard
        self.horloge.avancer(minutes=4)
        service.actualiser(), service.mois(2027, 1)
        self.horloge.avancer(minutes=1)
        self.assertTrue(service.actualiser())
        self.assertEqual(service.etat_pour_la_page()["a_venir"][0]["evenements"][0]["id"], ID_1)
        self.assertEqual(service.mois(2027, 1)["jours"][4]["evenements"][0]["id"], ID_1)
        # Plus tard, c'est Google qui fait foi.
        self.horloge.avancer(seconds=DUREE_RECENTS.total_seconds())
        self.assertTrue(service.actualiser())
        self.assertEqual(service.etat_pour_la_page()["a_venir"], [])

    def test_oublie_des_que_google_l_a_renvoye(self):
        # Supprimé sur le téléphone après que Google l'a renvoyé une fois : il ne revient pas.
        service = self.nouveau_service()
        service.ajouter(demande())
        (ajoute,) = module_agenda.lire_evenements({"items": [self.google.evenements[ID_1]]})
        self.horloge.avancer(minutes=1)
        self.assertEqual(len(service._avec_recents([ajoute], self.horloge())), 1)
        self.horloge.avancer(minutes=1)
        self.assertEqual(service._avec_recents([], self.horloge()), [])

    def test_garde_tant_que_google_ne_l_a_pas_renvoye(self):
        service = self.nouveau_service()
        service.ajouter(demande())
        self.horloge.avancer(minutes=4)
        self.assertEqual([e.identifiant for e in service._avec_recents([], self.horloge())], [ID_1])
        self.horloge.avancer(minutes=2)
        self.assertEqual(service._avec_recents([], self.horloge()), [])

    def test_cache_sur_le_disque_garde_l_identifiant(self):
        cache = self.dossier / "cache" / "agenda.json"
        service = ServiceAgenda(REGLAGES, self.client, self.jeton, cache, horloge=self.horloge, **requetes_vers(self.google))
        service.actualiser()
        service.ajouter(demande(jour="2027-01-04", debut=20 * 60))
        relu = ServiceAgenda(REGLAGES, self.client, self.jeton, cache, horloge=self.horloge, **requetes_vers(self.google))
        self.assertEqual(relu.etat_pour_la_page()["evenements"][0]["id"], ID_1)
        # Un ancien cache, sans identifiant, se lit encore.
        contenu = json.loads(cache.read_text(encoding="utf-8"))
        for evenement in contenu["evenements"]:
            del evenement["identifiant"]
        cache.write_text(json.dumps(contenu), encoding="utf-8")
        ancien = ServiceAgenda(REGLAGES, self.client, self.jeton, cache, horloge=self.horloge)
        self.assertEqual(ancien.etat_pour_la_page()["evenements"][0]["id"], "")


class TestJournal(AvecFauxGoogle):
    """Ni titre, ni lieu, ni jeton dans le journal (tavla.log), même au niveau "debug"."""

    def test_rien_de_prive_dans_le_journal(self):
        journal = logging.getLogger("ecran")
        with self.assertLogs(journal, logging.DEBUG) as capture:
            journal.debug("début du test")
            service = self.nouveau_service()
            service.actualiser()
            self.google.comportements = ["perdre", 403, 500, 401]
            for essai in range(5):
                service.ajouter(demande(lieu=LIEU, reprise=essai > 0))
            service.ajouter(demande(id=ID_2, lieu=LIEU))
            try:
                service.ajouter(demande(titre=TITRE + "\x00", lieu=LIEU))
            except SaisieInvalide:
                pass
        texte = "\n".join(capture.output)
        for prive in (TITRE, "dentiste", LIEU, "Tilleuls", "rafraichir-essai", "acces-", "secret-essai", AGENDA):
            self.assertNotIn(prive, texte)


# --- Par le serveur de Tavla, comme la page --------------------------------------------------


class TestRouteAjouter(AvecFauxGoogle):
    def setUp(self):
        super().setUp()
        self.agenda = self.nouveau_service()
        self.serveur = ServeurEcran(
            0, FausseMeteo(), FauxTransports(), FauxRepas(), self.agenda, Ecran(RetroeclairageSimule(), []), FauxCourses()
        )
        threading.Thread(target=self.serveur.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.serveur.server_close)
        self.addCleanup(self.serveur.shutdown)
        self.assertNotEqual(self.serveur.port, 8765)

    def envoyer(self, chemin: str, donnees: object = None, methode: str = "POST", origine: str | None = "page",
                corps: bytes | None = None) -> tuple[int, dict]:
        connexion = http.client.HTTPConnection("127.0.0.1", self.serveur.port, timeout=10)
        entetes = {"Content-Type": "application/json"}
        if origine == "page":
            entetes["Origin"] = f"http://127.0.0.1:{self.serveur.port}"
        elif origine:
            entetes["Origin"] = origine
        if corps is None and donnees is not None:
            corps = json.dumps(donnees).encode("utf-8")
        connexion.request(methode, chemin, body=corps, headers=entetes)
        reponse = connexion.getresponse()
        brut = reponse.read()
        connexion.close()
        try:
            return reponse.status, json.loads(brut)
        except ValueError:
            return reponse.status, {"texte": brut.decode("utf-8", "replace")}

    def test_ajout_par_la_page(self):
        self.agenda.actualiser()
        statut, resultat = self.envoyer("/api/agenda/ajouter", demande(lieu=LIEU))
        self.assertEqual((statut, resultat), (200, {"ok": True, "id": ID_1, "jour": "2027-01-05"}))
        statut, page = self.envoyer("/api/agenda", methode="GET", origine=None)
        self.assertTrue(page["ajout"])
        self.assertEqual(page["a_venir"][0]["evenements"][0]["id"], ID_1)

    def test_deux_touchers_en_meme_temps(self):
        self.google.attente_creation = 0.3
        resultats = []
        fils = [threading.Thread(target=lambda: resultats.append(self.envoyer("/api/agenda/ajouter", demande())))
                for _ in range(3)]
        for fil in fils:
            fil.start()
        for fil in fils:
            fil.join(10)
        self.assertEqual([r[1]["ok"] for r in resultats], [True, True, True])
        self.assertEqual(len(self.google.creations()), 1)

    def test_protegee_comme_les_autres_actions(self):
        statut, _ = self.envoyer("/api/agenda/ajouter", demande(), origine="https://site-pirate.invalid")
        self.assertEqual(statut, 403)
        statut, _ = self.envoyer("/api/agenda/ajouter", corps=b'{"titre": "' + b"a" * 5000 + b'"}')
        self.assertEqual(statut, 413)
        statut, _ = self.envoyer("/api/agenda/ajouter", corps=b"pas du json")
        self.assertEqual(statut, 400)
        self.assertEqual(self.google.requetes, [])

    def test_saisie_invalide(self):
        statut, resultat = self.envoyer("/api/agenda/ajouter", demande(jour="2027-03-28", debut=150))
        self.assertEqual(statut, 400)
        self.assertEqual(resultat["erreur"], "saisie")
        self.assertIn("n'existe pas", resultat["message"])
        self.assertEqual(self.google.requetes, [])

    def test_aucune_route_pour_modifier_ou_supprimer(self):
        for chemin in ("/api/agenda/modifier", "/api/agenda/supprimer", "/api/agenda/evenement", "/api/agenda/ajouter/x"):
            with self.subTest(chemin=chemin):
                self.assertEqual(self.envoyer(chemin, demande())[0], 404)
        for methode in ("PUT", "PATCH", "DELETE"):
            with self.subTest(methode=methode):
                self.assertEqual(self.envoyer("/api/agenda/ajouter", demande(), methode=methode)[0], 501)
        self.assertEqual(self.google.requetes, [])


class TestRienPourModifier(unittest.TestCase):
    """Garde-fou : le code ne contient rien pour modifier ou supprimer un événement."""

    def test_pas_de_code_pour_modifier_ni_supprimer(self):
        for fichier in ("ecran/agenda.py", "ecran/serveur_web.py", "web/app.js"):
            texte = (RACINE / fichier).read_text(encoding="utf-8")
            with self.subTest(fichier=fichier):
                self.assertIsNone(re.search(r'["\'](PUT|PATCH|DELETE)["\']', texte))
                self.assertNotIn("/move", texte)
                self.assertNotIn("quickAdd", texte)
                self.assertNotIn("attendees", texte)
                self.assertNotIn("/api/agenda/modifier", texte)
                self.assertNotIn("/api/agenda/supprimer", texte)

    def test_une_seule_requete_qui_ecrit(self):
        texte = Path(module_agenda.__file__).read_text(encoding="utf-8")
        self.assertEqual(texte.count("self._post_json("), 1)


if __name__ == "__main__":
    unittest.main()
