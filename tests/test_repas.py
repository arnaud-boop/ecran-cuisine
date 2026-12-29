"""Tests des repas : menu de la semaine, fiches recettes, lecture sur GitHub, cache.

Le menu et les fiches sont inventés, avec la forme du dépôt cuisine (14/12/2026).
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from ecran.reglages import ReglagesRepas
from ecran.repas import (
    ServiceRepas,
    decouper_ligne_tableau,
    lire_entete,
    lire_menu,
    lire_recette,
    segments,
)
from ecran.reseau import Reponse
from tests.aide import Horloge, utc

REGLAGES = ReglagesRepas("proprietaire-essai/cuisine", "v5", 15)
BASE = "https://raw.githubusercontent.com/proprietaire-essai/cuisine/v5/"
URL_MENU = BASE + "content/index.md"

MENU = """---
title: Menu de la semaine
date: 2026-12-12
---

# 🍽️ Semaine du 12 au 18 décembre 2026

3 personnes tous les soirs.

| Jour | Plat | Temps |
| --- | --- | --- |
| **Sam 12** | [[recettes/soupe-essai\\|Soupe d'essai, pain]] | 30 min |
| **Dim 13** | Restes | |
| **Lun 14** | [[recettes/gratin-essai\\|Gratin d'essai]] | 1h10 |
| **Mar 15** | [[recettes/soupe-essai\\|Soupe d'essai, pain]] | 30 min |

## Autre section

| A | B |
| --- | --- |
| x | y |
"""

RECETTE = """---
title: Gratin d'essai
date: 2026-11-01
tags: [recette, essai]
temps: 1h10
---

⏱️ **1h10** · 🧀 Fromage

## ⚠️ À savoir

- Le four doit être **bien chaud**.
- Acheter du *ost* râpé.

## Ingrédients

**Pour le gratin**
- 500 g de pommes de terre (*poteter*)
- 20 cl de crème

## Étapes

1. **Minute 0.** Préchauffer le four.
2. Cuire 1 h.

## Timing

| Minute | Action |
| --- | --- |
| 0 | Four |
| 60 | Service |

---

⭐ [Mettre en favori](https://exemple.invalid/?text=Favori)
"""

SOUPE = RECETTE.replace("Gratin d'essai", "Soupe d'essai")


def reponse(texte: str, etag: str = '"v1"', statut: int = 200) -> Reponse:
    return Reponse(statut, {"ETag": etag}, texte.encode("utf-8"))


class FauxGitHub:
    """Réponses par adresse. Une liste de réponses par adresse, rendues dans l'ordre."""

    def __init__(self, reponses: dict[str, list[Reponse | Exception]]) -> None:
        self.reponses = {url: list(liste) for url, liste in reponses.items()}
        self.appels: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, entetes: dict[str, str]) -> Reponse:
        self.appels.append((url, dict(entetes)))
        liste = self.reponses.get(url)
        if not liste:
            raise AssertionError(f"requête inattendue : {url}")
        resultat = liste.pop(0) if len(liste) > 1 else liste[0]
        if isinstance(resultat, Exception):
            raise resultat
        return resultat


def github_normal(**remplacements: list) -> FauxGitHub:
    reponses = {
        URL_MENU: [reponse(MENU)],
        BASE + "content/recettes/soupe-essai.md": [reponse(SOUPE)],
        BASE + "content/recettes/gratin-essai.md": [reponse(RECETTE)],
    }
    reponses.update(remplacements)
    return FauxGitHub(reponses)


# 10:00 UTC le lundi 14/12/2026.
LUNDI = utc("2026-12-14 10:00")


class TestMarkdown(unittest.TestCase):
    def test_barre_echappee_dans_un_tableau(self):
        self.assertEqual(
            decouper_ligne_tableau("| **Lun 14** | [[recettes/a-b\\|Titre]] | 28 min |"),
            ["**Lun 14**", "[[recettes/a-b|Titre]]", "28 min"],
        )

    def test_entete_yaml_plat(self):
        entete, corps = lire_entete("---\ntitle: Un titre\ntemps: 28 min\n---\nCorps\n")
        self.assertEqual(entete, {"title": "Un titre", "temps": "28 min"})
        self.assertEqual(corps.strip(), "Corps")
        self.assertEqual(lire_entete("Pas d'en-tête")[0], {})

    def test_gras_italique_et_liens(self):
        self.assertEqual(
            segments("**Minute 0.** Sortir le *poteter*, voir [[recettes/x\\|la fiche]] et [ce site](https://a.invalid)."),
            [
                {"texte": "Minute 0.", "gras": True},
                {"texte": " Sortir le "},
                {"texte": "poteter", "italique": True},
                {"texte": ", voir la fiche et ce site."},
            ],
        )

    def test_texte_simple(self):
        self.assertEqual(segments("5 * 3 = 15"), [{"texte": "5 * 3 = 15"}])


class TestMenu(unittest.TestCase):
    def test_plats_de_la_semaine(self):
        menu = lire_menu(MENU)
        self.assertEqual(menu.titre, "Semaine du 12 au 18 décembre 2026")
        self.assertEqual(menu.debut, date(2026, 12, 12))
        self.assertEqual(
            [(p.jour, p.date, p.slug, p.titre, p.temps) for p in menu.plats],
            [
                ("Sam 12", date(2026, 12, 12), "soupe-essai", "Soupe d'essai, pain", "30 min"),
                ("Dim 13", date(2026, 12, 13), None, "Restes", ""),
                ("Lun 14", date(2026, 12, 14), "gratin-essai", "Gratin d'essai", "1h10"),
                ("Mar 15", date(2026, 12, 15), "soupe-essai", "Soupe d'essai, pain", "30 min"),
            ],
        )

    def test_semaine_a_cheval_sur_deux_mois(self):
        texte = MENU.replace("date: 2026-12-12", "date: 2026-12-26").replace(
            "**Lun 14**", "**Ven 1**"
        )
        plats = {p.jour: p.date for p in lire_menu(texte).plats}
        self.assertEqual(plats["Ven 1"], date(2027, 1, 1))

    def test_slug_bizarre_ignore(self):
        texte = MENU.replace("recettes/gratin-essai", "recettes/../../local/x")
        plat = lire_menu(texte).plats[2]
        self.assertIsNone(plat.slug)

    def test_sans_tableau(self):
        with self.assertRaises(ValueError):
            lire_menu("---\ndate: 2026-12-12\n---\n\nPas encore de menu.\n")


class TestFiche(unittest.TestCase):
    def setUp(self):
        self.fiche = lire_recette(RECETTE)
        self.sections = {s["titre"]: s for s in self.fiche["sections"]}

    def test_titre_et_temps(self):
        self.assertEqual((self.fiche["titre"], self.fiche["temps"]), ("Gratin d'essai", "1h10"))

    def test_sections_dans_l_ordre(self):
        self.assertEqual(
            [s["titre"] for s in self.fiche["sections"]],
            [None, "⚠️ À savoir", "Ingrédients", "Étapes", "Timing"],
        )

    def test_liste_des_ingredients(self):
        blocs = self.sections["Ingrédients"]["blocs"]
        self.assertEqual(blocs[0], {"type": "paragraphe", "texte": [{"texte": "Pour le gratin", "gras": True}]})
        self.assertEqual(blocs[1]["type"], "liste")
        self.assertEqual(
            blocs[1]["elements"][0],
            [{"texte": "500 g de pommes de terre ("}, {"texte": "poteter", "italique": True}, {"texte": ")"}],
        )

    def test_etapes_numerotees(self):
        bloc = self.sections["Étapes"]["blocs"][0]
        self.assertEqual(bloc["type"], "etapes")
        self.assertEqual(len(bloc["elements"]), 2)

    def test_etapes_separees_par_une_ligne_vide(self):
        fiche = lire_recette("## Étapes\n\n1. Couper.\n\n2. Cuire.\n\n3. Servir.\n\nBon appétit.\n\n1. Ranger.\n")
        blocs = fiche["sections"][0]["blocs"]
        self.assertEqual([b["type"] for b in blocs], ["etapes", "paragraphe", "etapes"])
        self.assertEqual(len(blocs[0]["elements"]), 3)

    def test_tableau(self):
        bloc = self.sections["Timing"]["blocs"][0]
        self.assertEqual(bloc["type"], "tableau")
        self.assertEqual(bloc["entete"], [[{"texte": "Minute"}], [{"texte": "Action"}]])
        self.assertEqual(bloc["lignes"][1], [[{"texte": "60"}], [{"texte": "Service"}]])

    def test_lien_pour_le_telephone_retire(self):
        # Le "Mettre en favori" final et la ligne "---" disparaissent.
        self.assertEqual(len(self.sections["Timing"]["blocs"]), 1)
        self.assertNotIn("favori", str(self.fiche))


class TestService(unittest.TestCase):
    def test_sans_reglage_aucune_requete(self):
        github = FauxGitHub({})
        repas = ServiceRepas(ReglagesRepas("exemple/cuisine", "main", 15), requete=github, horloge=Horloge(LUNDI))
        self.assertFalse(repas.actualiser())
        self.assertEqual(github.appels, [])
        self.assertEqual(repas.etat_pour_la_page()["etat"], "reglage")

    def test_diner_du_soir_et_semaine(self):
        github = github_normal()
        repas = ServiceRepas(REGLAGES, requete=github, horloge=Horloge(LUNDI))
        self.assertTrue(repas.actualiser())
        # Le menu, puis une seule fois chaque fiche (la soupe revient deux fois).
        self.assertEqual(
            [url for url, _ in github.appels],
            [URL_MENU, BASE + "content/recettes/soupe-essai.md", BASE + "content/recettes/gratin-essai.md"],
        )
        etat = repas.etat_pour_la_page()
        self.assertEqual(etat["etat"], "ok")
        self.assertEqual(etat["titre"], "Semaine du 12 au 18 décembre 2026")
        self.assertEqual(etat["ce_soir"]["titre"], "Gratin d'essai")
        self.assertEqual(etat["ce_soir"]["slug"], "gratin-essai")
        self.assertTrue(etat["ce_soir"]["fiche"])
        self.assertEqual([p["passe"] for p in etat["semaine"]], [True, True, False, False])
        self.assertFalse(etat["semaine"][1]["fiche"])  # "Restes" n'a pas de fiche
        # La date de chaque plat sert à la bande des 7 jours de la vue Repas.
        self.assertEqual(etat["ce_soir"]["date"], "2026-12-14")
        self.assertEqual(repas.recette("gratin-essai")["titre"], "Gratin d'essai")
        self.assertIsNone(repas.recette("inconnue"))

    def test_pas_de_plat_ce_soir(self):
        repas = ServiceRepas(REGLAGES, requete=github_normal(), horloge=Horloge(LUNDI + timedelta(days=5)))
        repas.actualiser()
        self.assertIsNone(repas.etat_pour_la_page()["ce_soir"])

    def test_jour_selon_l_heure_d_oslo(self):
        # 23:30 UTC le dimanche 13 = 00:30 le lundi 14 à Oslo.
        repas = ServiceRepas(REGLAGES, requete=github_normal(), horloge=Horloge(utc("2026-12-13 23:30")))
        repas.actualiser()
        self.assertEqual(repas.etat_pour_la_page()["ce_soir"]["jour"], "Lun 14")

    def test_relecture_avec_if_none_match(self):
        horloge = Horloge(LUNDI)
        github = github_normal(
            **{URL_MENU: [reponse(MENU), Reponse(304, {"ETag": '"v1"'})]},
        )
        github.reponses[BASE + "content/recettes/gratin-essai.md"] = [reponse(RECETTE), Reponse(304)]
        github.reponses[BASE + "content/recettes/soupe-essai.md"] = [reponse(SOUPE), Reponse(304)]
        repas = ServiceRepas(REGLAGES, requete=github, horloge=horloge)
        repas.actualiser()
        horloge.avancer(minutes=14)
        self.assertFalse(repas.actualiser(), "relecture avant l'intervalle")
        horloge.avancer(minutes=1)
        self.assertTrue(repas.actualiser())
        relecture = github.appels[3:]
        self.assertEqual(len(relecture), 3)
        self.assertTrue(all(entetes.get("If-None-Match") == '"v1"' for _, entetes in relecture))
        self.assertEqual(repas.etat_pour_la_page()["ce_soir"]["titre"], "Gratin d'essai")

    def test_panne_garde_le_menu(self):
        horloge = Horloge(LUNDI)
        github = github_normal(**{URL_MENU: [reponse(MENU), OSError("coupé")]})
        repas = ServiceRepas(REGLAGES, requete=github, horloge=horloge)
        repas.actualiser()
        horloge.avancer(minutes=15)
        with self.assertLogs("ecran.repas", "WARNING"):
            repas.actualiser()
        etat = repas.etat_pour_la_page()
        self.assertEqual(etat["etat"], "ancienne")
        self.assertEqual(etat["message"], "GitHub ne répond pas. Menu lu à 11:00.")
        self.assertEqual(etat["ce_soir"]["titre"], "Gratin d'essai")
        attentes = []
        with self.assertLogs("ecran.repas", "WARNING"):
            for _ in range(4):
                attentes.append((repas.prochaine_requete() - horloge.moment) / timedelta(minutes=1))
                horloge.moment = repas.prochaine_requete()
                repas.actualiser()
        self.assertEqual(attentes, [5, 10, 15, 15])

    def test_fiche_absente(self):
        github = github_normal(**{BASE + "content/recettes/gratin-essai.md": [Reponse(404)]})
        repas = ServiceRepas(REGLAGES, requete=github, horloge=Horloge(LUNDI))
        with self.assertLogs("ecran.repas", "WARNING"):
            repas.actualiser()
        etat = repas.etat_pour_la_page()
        self.assertEqual(etat["etat"], "ok")
        self.assertFalse(etat["ce_soir"]["fiche"])

    def test_menu_absent(self):
        github = FauxGitHub({URL_MENU: [Reponse(404)]})
        repas = ServiceRepas(REGLAGES, requete=github, horloge=Horloge(LUNDI))
        with self.assertLogs("ecran.repas", "WARNING"):
            repas.actualiser()
        etat = repas.etat_pour_la_page()
        self.assertEqual((etat["etat"], etat["message"]), ("indisponible", "Menu introuvable sur GitHub."))

    def test_nouvelle_semaine_oublie_les_anciennes_fiches(self):
        horloge = Horloge(LUNDI)
        nouveau_menu = MENU.replace("recettes/soupe-essai", "recettes/gratin-essai")
        github = github_normal(**{URL_MENU: [reponse(MENU), reponse(nouveau_menu, '"v2"')]})
        repas = ServiceRepas(REGLAGES, requete=github, horloge=horloge)
        repas.actualiser()
        horloge.avancer(minutes=15)
        repas.actualiser()
        self.assertIsNone(repas.recette("soupe-essai"))
        self.assertIsNotNone(repas.recette("gratin-essai"))

    def test_cache_sur_le_disque(self):
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier) / "repas.json"
            ServiceRepas(REGLAGES, fichier, requete=github_normal(), horloge=Horloge(LUNDI)).actualiser()
            # Redémarrage : le menu et les fiches sont là avant toute requête.
            github = FauxGitHub({})
            repas = ServiceRepas(REGLAGES, fichier, requete=github, horloge=Horloge(LUNDI))
            self.assertEqual(repas.etat_pour_la_page()["ce_soir"]["titre"], "Gratin d'essai")
            self.assertEqual(repas.recette("gratin-essai")["temps"], "1h10")
            self.assertEqual(github.appels, [])
            # Un autre dépôt ne reprend pas ce cache.
            autre = ServiceRepas(ReglagesRepas("autre-essai/cuisine", "v5", 15), fichier, requete=github)
            self.assertEqual(autre.etat_pour_la_page()["etat"], "attente")


if __name__ == "__main__":
    unittest.main()
