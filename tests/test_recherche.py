"""Tests du bouton "Chercher" (D-043) : ouverture, une seule fenêtre, fermetures.

Aucun vrai navigateur : faux programme, faux processus, faux minuteur.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path, PurePosixPath

from ecran.recherche import ADRESSES, DUREE_MAXIMUM_S, ChromeMac, Navigateur, ServiceRecherche


class FauxProcessus:
    """Un processus lancé : code None tant qu'il tourne."""

    def __init__(self, pid: int, code: int | None = None, tetu: bool = False, code_arret: int = 0) -> None:
        self.pid = pid
        self.code = code
        self.tetu = tetu  # ignore la demande d'arrêt
        self.code_arret = code_arret  # code de sortie après la demande d'arrêt

    def poll(self) -> int | None:
        return self.code

    def wait(self, timeout: float | None = None) -> int | None:
        return self.code


class FauxNavigateur(Navigateur):
    nom = "faux navigateur"

    def __init__(self) -> None:
        self.processus: dict[int, FauxProcessus] = {}  # pid -> processus, vivants ou non
        self.restes: list[int] = []  # instances restées d'un ancien serveur
        self.demandes: list[int] = []
        self.forces: list[int] = []

    def commande(self, profil: Path, adresse: str) -> list[str]:
        return ["faux", str(profil), adresse]

    def instances(self, profil: Path) -> list[int]:
        return [pid for pid in self.restes if self.vivant(pid)]

    def vivant(self, pid: int) -> bool:
        p = self.processus.get(pid)
        return p is not None and p.code is None

    def demander_arret(self, pid: int) -> None:
        self.demandes.append(pid)
        p = self.processus.get(pid)
        if p is None:
            raise ProcessLookupError(pid)
        if not p.tetu:
            p.code = p.code_arret

    def forcer_arret(self, pid: int) -> None:
        self.forces.append(pid)
        self.processus[pid].code = -9


class FauxLanceur:
    """Rend les processus prévus, dans l'ordre, et garde les commandes."""

    def __init__(self, navigateur: FauxNavigateur, *prevus: FauxProcessus | Exception) -> None:
        self.navigateur = navigateur
        self.prevus = list(prevus)
        self.commandes: list[list[str]] = []
        self.options: list[dict] = []

    def __call__(self, commande: list[str], **options) -> FauxProcessus:
        self.commandes.append(commande)
        self.options.append(options)
        prevu = self.prevus.pop(0)
        if isinstance(prevu, Exception):
            raise prevu
        self.navigateur.processus[prevu.pid] = prevu
        return prevu


class FauxMinuteur:
    crees: list[FauxMinuteur] = []

    def __init__(self, delai: float, fonction, args=()) -> None:
        self.delai, self.fonction, self.args = delai, fonction, args
        self.lance = self.annule = False
        self.daemon = False
        FauxMinuteur.crees.append(self)

    def start(self) -> None:
        self.lance = True

    def cancel(self) -> None:
        self.annule = True

    def declencher(self) -> None:
        self.fonction(*self.args)


class Horloge:
    """Avance de 0,1 s à chaque lecture : les attentes finissent vite."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        self.t += 0.1
        return self.t


class TestRecherche(unittest.TestCase):
    def setUp(self):
        FauxMinuteur.crees = []
        self.dossier = tempfile.TemporaryDirectory()
        self.profil = Path(self.dossier.name) / "navigateur"
        self.navigateur = FauxNavigateur()

    def tearDown(self):
        self.dossier.cleanup()

    def service(self, *prevus, attendre=lambda s: None) -> tuple[ServiceRecherche, FauxLanceur]:
        lanceur = FauxLanceur(self.navigateur, *prevus)
        service = ServiceRecherche(
            self.profil, self.navigateur, lanceur=lanceur, minuteur=FauxMinuteur, attendre=attendre, horloge=Horloge()
        )
        return service, lanceur

    # -- Ce que la page peut demander --

    def test_choix_inconnu_refuse(self):
        service, lanceur = self.service(FauxProcessus(10))
        for choix in ("autre", "", None, 3, "https://exemple.invalid/", "WEB"):
            with self.subTest(choix=choix):
                with self.assertRaises(ValueError):
                    service.ouvrir(choix)
        self.assertEqual(lanceur.commandes, [])

    def test_adresses_du_serveur(self):
        service, lanceur = self.service(FauxProcessus(10), FauxProcessus(11))
        self.assertEqual(service.ouvrir("web"), {"ok": True, "etat": "ouvert", "fermeture_auto": True})
        service.ouvrir("claude")
        self.assertEqual([c[-1] for c in lanceur.commandes], [ADRESSES["web"], ADRESSES["claude"]])
        self.assertEqual(ADRESSES, {"web": "https://duckduckgo.com/", "claude": "https://duck.ai/"})
        # Le profil est créé ; le navigateur part dans sa propre session (pas tué par Ctrl+C).
        self.assertTrue(self.profil.is_dir())
        self.assertTrue(lanceur.options[0]["start_new_session"])

    def test_navigateur_introuvable(self):
        service, _ = self.service(FileNotFoundError("Google Chrome"))
        resultat = service.ouvrir("web")
        self.assertFalse(resultat["ok"])
        self.assertEqual(resultat["etat"], "echec")
        self.assertIn("introuvable", resultat["message"])
        self.assertEqual(service.etat(), {"ouverte": False})

    def test_depart_rate(self):
        service, _ = self.service(FauxProcessus(10, code=1))
        self.assertEqual(service.ouvrir("web")["etat"], "echec")
        self.assertEqual(FauxMinuteur.crees, [])

    def test_navigateur_non_pris_en_charge(self):
        service = ServiceRecherche(self.profil, None)
        self.assertEqual(service.ouvrir("web")["etat"], "echec")
        with self.assertRaises(ValueError):
            service.ouvrir("autre")
        service.arreter()  # rien à fermer

    def test_double_toucher(self):
        # Un deuxième toucher arrive pendant que le premier attend le départ du navigateur.
        deuxieme = []

        def attendre(secondes):
            if not deuxieme:
                deuxieme.append(service.ouvrir("claude"))

        service, lanceur = self.service(FauxProcessus(10), attendre=attendre)
        self.assertTrue(service.ouvrir("web")["ok"])
        self.assertEqual(deuxieme, [{"ok": False, "etat": "en-cours"}])
        self.assertEqual(len(lanceur.commandes), 1)

    # -- Une seule fenêtre --

    def test_une_seule_fenetre(self):
        service, lanceur = self.service(FauxProcessus(10), FauxProcessus(11))
        service.ouvrir("web")
        service.ouvrir("claude")
        self.assertEqual(self.navigateur.demandes, [10])
        self.assertFalse(self.navigateur.vivant(10))
        self.assertTrue(self.navigateur.vivant(11))
        self.assertEqual(service.etat(), {"ouverte": True})

    def test_instance_restee_arretee_avant_d_ouvrir(self):
        self.navigateur.processus[50] = FauxProcessus(50)
        self.navigateur.restes = [50]
        service, _ = self.service(FauxProcessus(10))
        service.ouvrir("web")
        self.assertEqual(self.navigateur.demandes, [50])
        self.assertTrue(self.navigateur.vivant(10))

    def test_passage_de_main_a_une_instance_restee(self):
        # L'instance restée n'a pas été vue avant (ou n'a pas voulu s'arrêter) : le
        # programme lancé lui passe la main et se termine aussitôt avec le code 0.
        reste = FauxProcessus(50, tetu=True)
        self.navigateur.processus[50] = reste
        self.navigateur.restes = [50]
        service, _ = self.service(FauxProcessus(10, code=0))
        self.assertEqual(service.ouvrir("web"), {"ok": True, "etat": "ouvert", "fermeture_auto": True})
        # La fermeture automatique vise l'instance reprise ; pas d'arrêt forcé (pas lancée ici).
        reste.tetu = False
        FauxMinuteur.crees[-1].declencher()
        self.assertFalse(self.navigateur.vivant(50))
        self.assertEqual(self.navigateur.forces, [])

    def test_passage_de_main_sans_instance_trouvee(self):
        service, _ = self.service(FauxProcessus(10, code=0))
        self.assertEqual(service.ouvrir("web"), {"ok": True, "etat": "ouvert", "fermeture_auto": False})
        self.assertEqual(FauxMinuteur.crees, [])

    # -- Fermetures --

    def test_fermeture_automatique_apres_60_minutes(self):
        service, _ = self.service(FauxProcessus(10))
        service.ouvrir("web")
        minuteur = FauxMinuteur.crees[-1]
        self.assertEqual(minuteur.delai, DUREE_MAXIMUM_S)
        self.assertTrue(minuteur.lance and minuteur.daemon)
        minuteur.declencher()
        self.assertFalse(self.navigateur.vivant(10))
        self.assertEqual(service.etat(), {"ouverte": False})

    def test_un_ancien_minuteur_ne_ferme_pas_une_fenetre_plus_recente(self):
        service, _ = self.service(FauxProcessus(10), FauxProcessus(11))
        service.ouvrir("web")
        ancien = FauxMinuteur.crees[-1]
        service.ouvrir("claude")
        nouveau = FauxMinuteur.crees[-1]
        self.assertTrue(ancien.annule)
        ancien.declencher()  # même s'il partait quand même
        self.assertTrue(self.navigateur.vivant(11))
        nouveau.declencher()
        self.assertFalse(self.navigateur.vivant(11))

    def test_ecran_eteint(self):
        service, _ = self.service(FauxProcessus(10))
        service.ouvrir("web")
        service.suspendre()
        self.assertFalse(self.navigateur.vivant(10))
        self.assertTrue(FauxMinuteur.crees[-1].annule)
        service.reprendre()  # rien ne se rouvre
        self.assertEqual(service.etat(), {"ouverte": False})

    def test_arret_du_serveur(self):
        service, _ = self.service(FauxProcessus(10))
        service.ouvrir("web")
        service.arreter()
        self.assertFalse(self.navigateur.vivant(10))

    def test_arret_force_seulement_pour_le_processus_lance(self):
        service, _ = self.service(FauxProcessus(10, tetu=True))
        service.ouvrir("web")
        service.arreter()
        self.assertEqual(self.navigateur.demandes, [10])
        self.assertEqual(self.navigateur.forces, [10])

    def test_demarrage_ferme_une_fenetre_restee(self):
        self.navigateur.processus[50] = FauxProcessus(50)
        self.navigateur.restes = [50]
        service, lanceur = self.service()
        service.demarrer()
        self.assertFalse(self.navigateur.vivant(50))
        self.assertEqual(lanceur.commandes, [])

    def test_fermeture_demandee_pendant_le_depart(self):
        # L'écran s'éteint, ou le serveur s'arrête, pendant l'attente de 1,5 s : la fenêtre
        # qui vient de s'ouvrir est refermée, sans afficher d'échec.
        for fermer in ("suspendre", "arreter"):
            with self.subTest(fermer=fermer):
                FauxMinuteur.crees = []
                self.navigateur = FauxNavigateur()
                fait = []

                def attendre(secondes):
                    if not fait:
                        fait.append(True)
                        getattr(service, fermer)()

                service, _ = self.service(FauxProcessus(10), attendre=attendre)
                self.assertEqual(service.ouvrir("web"), {"ok": True, "etat": "ferme", "fermeture_auto": True})
                self.assertFalse(self.navigateur.vivant(10))
                self.assertEqual(self.navigateur.demandes, [10])
                self.assertEqual(FauxMinuteur.crees, [])
                self.assertEqual(service.etat(), {"ouverte": False})

    def test_pid_repris_par_un_autre_programme(self):
        # Une instance reprise d'un ancien serveur : au bout de 60 minutes, son pid est
        # passé à un autre programme, qui n'utilise pas notre profil. Rien ne lui est envoyé.
        self.navigateur.processus[50] = FauxProcessus(50, tetu=True)
        self.navigateur.restes = [50]
        service, _ = self.service(FauxProcessus(10, code=0))
        self.assertTrue(service.ouvrir("web")["fermeture_auto"])
        self.navigateur.restes = []  # le pid 50 vit encore, mais ce n'est plus notre navigateur
        self.navigateur.demandes = []
        FauxMinuteur.crees[-1].declencher()
        self.assertEqual(self.navigateur.demandes, [])
        self.assertTrue(self.navigateur.vivant(50))
        self.assertEqual(self.navigateur.forces, [])

    def test_la_fermeture_arrete_elle_meme_la_fenetre_en_depart(self):
        # À l'arrêt du serveur, le programme se termine sans attendre le fil de la requête :
        # la fermeture arrête donc elle-même la fenêtre qui démarre. Le navigateur peut alors
        # sortir avec un code autre que 0 : la page ne voit pas d'échec.
        for fermer in ("arreter", "suspendre"):
            for code_arret in (0, -15, 1):
                with self.subTest(fermer=fermer, code_arret=code_arret):
                    FauxMinuteur.crees = []
                    self.navigateur = FauxNavigateur()
                    apres_la_fermeture = []

                    def attendre(secondes):
                        if not apres_la_fermeture:
                            getattr(service, fermer)()
                            apres_la_fermeture.append((list(self.navigateur.demandes), self.navigateur.vivant(10)))

                    service, _ = self.service(FauxProcessus(10, code_arret=code_arret), attendre=attendre)
                    self.assertEqual(service.ouvrir("web"), {"ok": True, "etat": "ferme", "fermeture_auto": True})
                    self.assertEqual(apres_la_fermeture, [([10], False)])
                    self.assertEqual(self.navigateur.demandes, [10])
                    self.assertEqual(FauxMinuteur.crees, [])

    def test_arret_du_serveur_pendant_un_passage_de_main(self):
        # Le programme lancé passe la main à une instance restée, qui n'avait pas voulu
        # s'arrêter : la fenêtre est la sienne. L'arrêt du serveur la ferme aussi.
        reste = FauxProcessus(50, tetu=True)
        self.navigateur.processus[50] = reste
        self.navigateur.restes = [50]
        lance = FauxProcessus(10)
        apres_l_arret = []

        def attendre(secondes):
            if 10 in self.navigateur.processus and not apres_l_arret:
                lance.code = 0  # il passe la main à l'instance restée
                reste.tetu = False
                service.arreter()
                apres_l_arret.append(self.navigateur.vivant(50))

        service, _ = self.service(lance, attendre=attendre)
        self.assertEqual(service.ouvrir("web"), {"ok": True, "etat": "ferme", "fermeture_auto": True})
        self.assertEqual(apres_l_arret, [False])
        self.assertEqual(FauxMinuteur.crees, [])

    def test_fermeture_avant_le_lancement(self):
        # L'écran s'éteint, ou le serveur s'arrête, pendant que l'ouverture ferme encore une
        # instance restée : rien n'est lancé.
        for fermer in ("suspendre", "arreter"):
            with self.subTest(fermer=fermer):
                self.navigateur = FauxNavigateur()
                self.navigateur.processus[50] = FauxProcessus(50, tetu=True)
                self.navigateur.restes = [50]
                fait = []

                def attendre(secondes):
                    if not fait:
                        fait.append(True)
                        getattr(service, fermer)()

                service, lanceur = self.service(FauxProcessus(10), attendre=attendre)
                self.assertEqual(service.ouvrir("web"), {"ok": True, "etat": "ferme", "fermeture_auto": True})
                self.assertEqual(lanceur.commandes, [])

    def test_plus_d_ouverture_apres_l_arret(self):
        service, lanceur = self.service(FauxProcessus(10))
        service.arreter()
        self.assertEqual(service.ouvrir("web")["etat"], "echec")
        self.assertEqual(lanceur.commandes, [])

    def test_fermer_sans_fenetre(self):
        service, _ = self.service()
        service.fermer("essai")
        service.arreter()
        self.assertEqual(self.navigateur.demandes, [])


class TestChromeMac(unittest.TestCase):
    # Des chemins du Mac, écrits comme tels : ces tests tournent aussi sous Windows.
    PROGRAMME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    PROFIL = PurePosixPath("/maison/local/navigateur")

    def test_commande(self):
        commande = ChromeMac().commande(self.PROFIL, ADRESSES["web"])
        self.assertEqual(commande[0], self.PROGRAMME)
        self.assertIn("--user-data-dir=/maison/local/navigateur", commande)
        self.assertEqual(commande[-2:], ["--new-window", "https://duckduckgo.com/"])
        # Fenêtre normale (bouton de retour) et aucun port de débogage.
        self.assertFalse(any(a.startswith(("--app", "--remote-debugging")) for a in commande))

    def test_instances_de_ce_profil_seulement(self):
        class Chrome(ChromeMac):
            def liste_des_processus(self):
                p = TestChromeMac.PROGRAMME
                return "\n".join([
                    f"  101 {p} --user-data-dir=/maison/local/navigateur --no-first-run --new-window https://duckduckgo.com/",
                    f"  102 {p.replace('MacOS/Google Chrome', 'Frameworks/Helper')} --type=renderer --user-data-dir=/maison/local/navigateur",
                    f"  103 {p} --type=gpu-process --user-data-dir=/maison/local/navigateur",
                    f"  104 {p} --user-data-dir=/maison/local/navigateur2",
                    f"  105 {p}",
                    "  106 /usr/bin/autre --user-data-dir=/maison/local/navigateur",
                ])

        self.assertEqual(Chrome().instances(self.PROFIL), [101])


if __name__ == "__main__":
    unittest.main()
