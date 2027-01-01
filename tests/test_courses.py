"""Tests des courses : format du fichier, API GitHub (sha, 409), ajout et retrait.

Le dépôt, le jeton et les articles sont inventés.
"""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from ecran.courses import (
    ENTETE_FICHIER,
    Article,
    ErreurCourses,
    ServiceCourses,
    ecrire_articles,
    enregistrer_jeton,
    lire_articles,
    nettoyer_article,
)
from ecran.reglages import ReglagesCourses
from ecran.reseau import Reponse
from tests.aide import Horloge, utc, verifier_droits_du_jeton

REGLAGES = ReglagesCourses("proprietaire-essai/courses-essai", "courses.md", "", 5)
URL = "https://api.github.com/repos/proprietaire-essai/courses-essai/contents/courses.md"
LUNDI = utc("2026-12-14 09:00")  # 10:00 à Oslo


def fichier_github(contenu: str, sha: str = "sha-1") -> Reponse:
    corps = {"sha": sha, "content": base64.b64encode(contenu.encode("utf-8")).decode("ascii"), "encoding": "base64"}
    return Reponse(200, {}, json.dumps(corps).encode("utf-8"))


class FauxGitHub:
    """Joue l'API GitHub : un fichier en mémoire, avec son sha, et des réponses forcées."""

    def __init__(self, contenu: str | None = None) -> None:
        self.contenu = contenu  # None : le fichier n'existe pas
        self.version = 1
        self.lectures = 0
        self.ecritures: list[dict] = []
        self.entetes: list[dict[str, str]] = []
        self.conflits_a_venir = 0  # nombre de 409 à renvoyer avant d'accepter
        self.contenu_apres_conflit = ENTETE_FICHIER  # contenu changé par quelqu'un d'autre
        self.panne = False
        self.refus = False

    @property
    def sha(self) -> str:
        return f"sha-{self.version}"

    def get(self, url: str, entetes: dict[str, str]) -> Reponse:
        self.entetes.append(entetes)
        if self.panne:
            raise OSError("réseau coupé")
        if self.refus:
            return Reponse(401)
        if url.endswith("/courses-essai"):
            return Reponse(200, {}, json.dumps({"private": True}).encode())
        assert url.startswith(URL)
        self.lectures += 1
        if self.contenu is None:
            return Reponse(404)
        return fichier_github(self.contenu, self.sha)

    def json(self, methode: str, url: str, entetes: dict[str, str], corps: dict) -> Reponse:
        assert (methode, url) == ("PUT", URL)
        self.entetes.append(entetes)
        self.ecritures.append(corps)
        if self.conflits_a_venir:
            self.conflits_a_venir -= 1
            # Quelqu'un d'autre a changé le fichier entre-temps.
            self.contenu = self.contenu_apres_conflit
            self.version += 1
            return Reponse(409)
        if self.contenu is not None and corps.get("sha") != self.sha:
            return Reponse(409)
        self.contenu = base64.b64decode(corps["content"]).decode("utf-8")
        self.version += 1
        return Reponse(201 if corps.get("sha") is None else 200)


class AvecJeton(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.jeton = Path(dossier.name) / "github-jeton.txt"
        self.jeton.write_text("github_pat_essai\n", encoding="utf-8")

    def service(self, github: FauxGitHub, horloge: Horloge | None = None) -> ServiceCourses:
        return ServiceCourses(
            REGLAGES, self.jeton, requete_get=github.get, requete_json=github.json, horloge=horloge or Horloge(LUNDI)
        )


class TestFormat(unittest.TestCase):
    def test_une_ligne_par_article_avec_sa_date(self):
        contenu = ecrire_articles([Article("lait", "14/12/2026"), Article("papier toilette", "15/12/2026")])
        self.assertTrue(contenu.startswith("# Courses à ajouter\n"))
        self.assertTrue(contenu.endswith("- 14/12/2026 : lait\n- 15/12/2026 : papier toilette\n"))
        self.assertEqual(lire_articles(contenu), [Article("lait", "14/12/2026"), Article("papier toilette", "15/12/2026")])

    def test_ligne_ecrite_a_la_main_sans_date(self):
        articles = lire_articles(ENTETE_FICHIER + "\n- beurre\n* œufs\nUne phrase.\n- 16/12/2026 : sel : gros\n")
        self.assertEqual(articles, [Article("beurre", ""), Article("œufs", ""), Article("sel : gros", "16/12/2026")])
        self.assertIn("- beurre\n", ecrire_articles(articles))

    def test_liste_vide(self):
        self.assertEqual(ecrire_articles([]), ENTETE_FICHIER)
        self.assertEqual(lire_articles(ENTETE_FICHIER), [])
        self.assertEqual(lire_articles(""), [])

    def test_article_nettoye(self):
        self.assertEqual(nettoyer_article("  pâte   à  pizza \n"), "pâte à pizza")
        for mauvais in ("", "   ", None, 12, "x" * 81):
            with self.subTest(mauvais=mauvais), self.assertRaises(ErreurCourses):
                nettoyer_article(mauvais)

    def test_jeton_lisible_par_le_seul_utilisateur(self):
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier) / "local" / "github-jeton.txt"
            enregistrer_jeton(" github_pat_essai \n", fichier)
            self.assertEqual(fichier.read_text(encoding="utf-8"), "github_pat_essai\n")
            verifier_droits_du_jeton(self, fichier)
            # Un nouveau jeton remplace l'ancien, avec les mêmes droits.
            enregistrer_jeton("github_pat_autre", fichier)
            self.assertEqual(fichier.read_text(encoding="utf-8"), "github_pat_autre\n")
            verifier_droits_du_jeton(self, fichier)


class TestAjout(AvecJeton):
    def test_premier_article_cree_le_fichier(self):
        github = FauxGitHub(contenu=None)
        resultat = self.service(github).ajouter("lait")
        self.assertTrue(resultat["ok"])
        self.assertEqual(resultat["annonce"], "Ajouté : lait.")
        self.assertNotIn("sha", github.ecritures[0])  # création : pas de sha
        self.assertEqual(github.ecritures[0]["message"], 'Écran de cuisine : ajout de "lait"')
        self.assertTrue(github.contenu.endswith("- 14/12/2026 : lait\n"))
        self.assertEqual(resultat["articles"], [{"texte": "lait", "date": "14/12/2026"}])

    def test_ajout_relit_le_sha_juste_avant(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("beurre", "13/12/2026")]))
        self.service(github).ajouter("pain")
        self.assertEqual(github.ecritures[0]["sha"], "sha-1")
        self.assertEqual(lire_articles(github.contenu), [Article("beurre", "13/12/2026"), Article("pain", "14/12/2026")])

    def test_nouvel_essai_apres_un_conflit(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("beurre", "13/12/2026")]))
        github.conflits_a_venir = 1  # la liste est vidée pendant l'ajout
        with self.assertLogs("ecran.courses", "INFO"):
            resultat = self.service(github).ajouter("pain")
        self.assertTrue(resultat["ok"])
        self.assertEqual(len(github.ecritures), 2)
        self.assertEqual(github.ecritures[1]["sha"], "sha-2")
        # Le nouvel essai part de la liste vidée : "beurre" n'est pas remis.
        self.assertEqual(lire_articles(github.contenu), [Article("pain", "14/12/2026")])

    def test_trop_de_conflits(self):
        github = FauxGitHub(contenu=ENTETE_FICHIER)
        github.conflits_a_venir = 5
        with self.assertLogs("ecran.courses", "INFO"), self.assertRaisesRegex(ErreurCourses, "Réessaie"):
            self.service(github).ajouter("pain")
        self.assertEqual(len(github.ecritures), 3)

    def test_article_deja_dans_la_liste(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("Lait", "13/12/2026")]))
        resultat = self.service(github).ajouter("lait")
        self.assertEqual(resultat["annonce"], "lait est déjà dans la liste.")
        self.assertEqual(github.ecritures, [])

    def test_en_tetes_github(self):
        github = FauxGitHub(contenu=None)
        self.service(github).ajouter("lait")
        entetes = github.entetes[-1]
        self.assertEqual(entetes["Authorization"], "Bearer github_pat_essai")
        self.assertEqual(entetes["Accept"], "application/vnd.github+json")

    def test_panne_rien_ne_change(self):
        github = FauxGitHub(contenu=ENTETE_FICHIER)
        github.panne = True
        with self.assertLogs("ecran.courses", "WARNING"), self.assertRaisesRegex(ErreurCourses, "GitHub ne répond pas"):
            self.service(github).ajouter("lait")

    def test_jeton_absent(self):
        self.jeton.unlink()
        with self.assertRaisesRegex(ErreurCourses, "ranger_jeton_github.py"):
            self.service(FauxGitHub()).ajouter("lait")


class TestRetrait(AvecJeton):
    def test_retirer_un_article(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026"), Article("pain", "14/12/2026")]))
        resultat = self.service(github).retirer("lait", "13/12/2026")
        self.assertEqual(resultat["annonce"], "Retiré : lait.")
        self.assertEqual(github.ecritures[0]["message"], 'Écran de cuisine : retrait de "lait"')
        self.assertEqual(lire_articles(github.contenu), [Article("pain", "14/12/2026")])

    def test_dernier_article_retire_laisse_l_entete(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026")]))
        self.service(github).retirer("lait", "13/12/2026")
        self.assertEqual(github.contenu, ENTETE_FICHIER)

    def test_article_deja_retire(self):
        github = FauxGitHub(contenu=ENTETE_FICHIER)
        resultat = self.service(github).retirer("lait", "13/12/2026")
        self.assertTrue(resultat["ok"])
        self.assertEqual(github.ecritures, [])


class TestLecture(AvecJeton):
    def test_liste_lue(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026")]))
        courses = self.service(github)
        self.assertEqual(courses.etat_pour_la_page()["etat"], "attente")
        courses.actualiser()
        etat = courses.etat_pour_la_page()
        self.assertEqual((etat["etat"], etat["message"]), ("ok", "Liste lue à 10:00."))
        self.assertEqual(etat["articles"], [{"texte": "lait", "date": "13/12/2026"}])

    def test_relecture_reguliere_et_forcee(self):
        horloge = Horloge(LUNDI)
        github = FauxGitHub(contenu=ENTETE_FICHIER)
        courses = self.service(github, horloge)
        courses.actualiser()
        horloge.avancer(seconds=10)
        self.assertFalse(courses.actualiser(forcer=True), "relecture forcée trop proche")
        horloge.avancer(seconds=15)
        self.assertTrue(courses.actualiser(forcer=True))
        self.assertFalse(courses.actualiser())
        horloge.avancer(minutes=5)
        self.assertTrue(courses.actualiser())
        self.assertEqual(github.lectures, 3)

    def test_jeton_refuse(self):
        github = FauxGitHub(contenu=ENTETE_FICHIER)
        github.refus = True
        courses = self.service(github)
        with self.assertLogs("ecran.courses", "WARNING"):
            courses.actualiser()
        etat = courses.etat_pour_la_page()
        self.assertEqual(etat["etat"], "reglage")
        self.assertIn("ranger_jeton_github.py", etat["message"])

    def test_verifier_acces(self):
        self.assertEqual(self.service(FauxGitHub()).verifier_acces(), "privé")

    def test_sans_reglage(self):
        courses = ServiceCourses(ReglagesCourses("exemple/cuisine-courses", "courses.md", "", 5), self.jeton)
        self.assertFalse(courses.actualiser())
        self.assertEqual(courses.etat_pour_la_page()["etat"], "reglage")

    def test_branche_choisie(self):
        github = FauxGitHub(contenu=None)
        reglages = ReglagesCourses("proprietaire-essai/courses-essai", "courses.md", "liste", 5)
        courses = ServiceCourses(reglages, self.jeton, requete_get=github.get, requete_json=github.json)
        self.assertTrue(courses.url().endswith("?ref=liste"))
        courses.ajouter("lait")
        self.assertEqual(github.ecritures[0]["branch"], "liste")


class TestCommandeMenus(AvecJeton):
    """La commande courses_menus.py : lire, puis retirer seulement ce qui a été lu."""

    def setUp(self):
        super().setUp()
        self.lus = self.jeton.parent / "cache" / "courses-lues.json"

    def lancer(self, action: str, github: FauxGitHub, maintenant=LUNDI) -> tuple[int, str, str]:
        import contextlib
        import io

        import courses_menus

        sortie, erreurs = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreurs):
            code = courses_menus.main([action], self.service(github), self.lus, maintenant)
        return code, sortie.getvalue(), erreurs.getvalue()

    def test_lire_affiche_un_article_par_ligne(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026"), Article("pain", "14/12/2026")]))
        code, sortie, erreurs = self.lancer("lire", github)
        self.assertEqual((code, sortie), (0, "lait\npain\n"))
        self.assertIn("2 article(s) lu(s)", erreurs)
        self.assertNotIn("github_pat_essai", sortie + erreurs)
        self.assertEqual(github.ecritures, [])  # lire n'écrit rien

    def test_retirer_garde_les_articles_ajoutes_entre_temps(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026")]))
        self.lancer("lire", github)
        # Pendant la préparation, quelqu'un ajoute du pain depuis l'écran.
        self.service(github).ajouter("pain")
        code, sortie, erreurs = self.lancer("retirer", github)
        self.assertEqual(code, 0)
        self.assertEqual(lire_articles(github.contenu), [Article("pain", "14/12/2026")])
        self.assertEqual(github.ecritures[-1]["message"], "Préparation des menus : 1 article(s) repris")
        self.assertIn("1 article(s) retiré(s)", erreurs)
        self.assertFalse(self.lus.exists(), "la lecture notée sert une seule fois")

    def test_article_ajoute_pendant_le_retrait(self):
        lait, sel, pain = Article("lait", "13/12/2026"), Article("sel", "13/12/2026"), Article("pain", "14/12/2026")
        github = FauxGitHub(contenu=ecrire_articles([lait, sel]))
        self.lancer("lire", github)
        # L'écran ajoute du pain pendant le retrait : GitHub répond 409.
        github.conflits_a_venir = 1
        github.contenu_apres_conflit = ecrire_articles([lait, sel, pain])
        with self.assertLogs("ecran.courses", "INFO"):
            code, _, _ = self.lancer("retirer", github)
        self.assertEqual((code, len(github.ecritures)), (0, 2))
        self.assertEqual(github.ecritures[1]["sha"], "sha-2")
        self.assertEqual(lire_articles(github.contenu), [pain])

    def test_liste_videe_pendant_le_retrait(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026")]))
        self.lancer("lire", github)
        github.conflits_a_venir = 1  # la liste est vidée pendant le retrait
        with self.assertLogs("ecran.courses", "INFO"):
            code, _, _ = self.lancer("retirer", github)
        self.assertEqual((code, len(github.ecritures)), (0, 1))
        self.assertEqual(github.contenu, ENTETE_FICHIER)

    def test_retirer_sans_lecture(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026")]))
        code, _, erreurs = self.lancer("retirer", github)
        self.assertEqual(code, 1)
        self.assertIn("lancer d'abord", erreurs)
        self.assertEqual(github.ecritures, [])

    def test_lecture_trop_ancienne(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026")]))
        self.lancer("lire", github)
        code, _, erreurs = self.lancer("retirer", github, maintenant=LUNDI + timedelta(days=3))
        self.assertEqual(code, 1)
        self.assertIn("trop ancienne", erreurs)
        self.assertEqual(github.ecritures, [])

    def test_un_article_lu_une_fois_est_retire_une_fois(self):
        # Deux lignes identiques : une seule a été lue, l'autre a été ajoutée à la main ensuite.
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026")]))
        self.lancer("lire", github)
        github.contenu = ecrire_articles([Article("lait", "13/12/2026"), Article("lait", "13/12/2026")])
        self.lancer("retirer", github)
        self.assertEqual(lire_articles(github.contenu), [Article("lait", "13/12/2026")])

    def test_liste_deja_videe(self):
        github = FauxGitHub(contenu=ecrire_articles([Article("lait", "13/12/2026")]))
        self.lancer("lire", github)
        github.contenu = ENTETE_FICHIER  # quelqu'un a déjà retiré le lait
        code, _, _ = self.lancer("retirer", github)
        self.assertEqual(code, 0)
        self.assertEqual(github.ecritures, [])

    def test_action_inconnue(self):
        import contextlib
        import io

        import courses_menus

        erreurs = io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            self.assertEqual(courses_menus.main(["vider"], self.service(FauxGitHub())), 2)
        self.assertIn("Usage", erreurs.getvalue())



class TestVirguleEtMajuscules(unittest.TestCase):
    """4q : le clavier des Courses a "Maj" et la virgule."""

    def test_une_virgule_ne_separe_pas_deux_articles(self):
        article = nettoyer_article("beurre, farine")
        self.assertEqual(article, "beurre, farine")
        relus = lire_articles(ecrire_articles([Article(article, "01/01/2027")]))
        self.assertEqual(relus, [Article("beurre, farine", "01/01/2027")])

    def test_une_majuscule_ne_cree_pas_de_doublon(self):
        self.assertTrue(Article("beurre", "01/01/2027").meme_article("Beurre"))


if __name__ == "__main__":
    unittest.main()
