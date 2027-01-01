"""La page de l'ajout d'un événement (4q, D-053) et le son de la sonnerie (D-052).

Garde-fous sur les fichiers de web/ : ce qui doit y être et ce qui ne doit plus y être. Le
comportement au toucher est essayé dans Chrome et WebKit (compte rendu de la 4q).
"""

from __future__ import annotations

import re
import unittest

from ecran.reglages import RACINE

WEB = RACINE / "web"


def lire(nom: str) -> str:
    return (RACINE / nom).read_text(encoding="utf-8")


class TestPageAjout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = lire("web/index.html")
        cls.app = lire("web/app.js")
        cls.style = lire("web/style.css")

    def test_ajouter_cache_tant_que_le_serveur_ne_le_permet_pas(self):
        # Avec l'ancien jeton (lecture seule), "Ajouter" n'apparaît pas.
        self.assertRegex(self.index, r'<button[^>]*id="agenda-ajouter"[^>]*\bhidden\b')
        self.assertIn('$("agenda-ajouter").hidden = agenda.ajout !== true;', self.app)

    def test_sous_vue_cachee_au_depart(self):
        self.assertRegex(self.index, r'<div class="vue-ajout" id="ajout" hidden>')

    def test_trois_blocs_et_le_bouton(self):
        for identifiant in ("ajout-bloc-quand", "ajout-bloc-titre", "ajout-bloc-lieu", "ajout-envoyer", "ajout-quitter", "ajout-vider"):
            with self.subTest(identifiant=identifiant):
                self.assertIn(f'id="{identifiant}"', self.index)

    def test_champ_en_lecture_seule(self):
        # Le clavier de l'écran seulement : celui du système ne s'ouvre pas.
        self.assertRegex(self.index, r'<input type="text" id="ajout-champ" readonly')

    def test_une_seule_adresse_pour_ecrire_dans_l_agenda(self):
        self.assertEqual(re.findall(r'"/api/agenda/[a-z-]+"', self.app), ['"/api/agenda/ajouter"'])

    def test_un_seul_clavier_dans_le_code(self):
        # Le clavier des Courses et celui de l'Agenda : la même fonction, appelée deux fois.
        self.assertEqual(len(re.findall(r"\bconst TOUCHES = \[", self.app)), 1)
        self.assertEqual(self.app.count("function construireClavier("), 1)
        self.assertEqual(len(re.findall(r"construireClavier\(\$\(", self.app)), 2)

    def test_maj_pas_active_au_debut_dans_les_courses(self):
        appel = re.search(r'construireClavier\(\$\("clavier"\).*?\n  \}, (true|false)\);', self.app, re.S)
        self.assertEqual(appel[1], "false")

    def test_derniere_rangee_du_clavier(self):
        corps = re.search(r"function construireClavier\(.*?\n}\n", self.app, re.S)[0]
        for morceau in ('element("div", "clavier-bas")', 'bouton("deux", "Maj"', 'bouton(null, ","', 'bouton("cinq", "Espace"', 'bouton("deux", "Effacer"'):
            with self.subTest(morceau=morceau):
                self.assertIn(morceau, corps)
        self.assertNotIn('"large"', self.app)
        self.assertNotIn(".large", self.style)

    def test_maj_ne_reconstruit_pas_le_clavier(self):
        # "Maj" change seulement le texte des touches, jamais les touches elles-mêmes.
        montrer = re.search(r"const montrer = \(\) => \{.*?\n  \};", self.app, re.S)[0]
        self.assertIn("textContent", montrer)
        self.assertNotIn("replaceChildren", montrer)
        self.assertNotIn("innerHTML", montrer)

    def test_pas_de_html_construit_avec_du_texte(self):
        # Un titre ou un lieu tapé n'est jamais lu comme du HTML.
        self.assertNotIn("innerHTML", self.app)

    def test_styles_de_la_maquette(self):
        for regle in (".recap-bloc {", ".recap[data-cran=\"3\"]", ".bande-ajout {", ".heures-ajout,", ".clavier .clavier-bas {",
                      ".evenements li.ajoute {", ".paysage .vue-agenda:has(> .vue-ajout:not([hidden]))",
                      ".partie-quand, .partie-heures, .partie-autre-date, .partie-texte { display: contents; }"):
            with self.subTest(regle=regle):
                self.assertIn(regle, self.style)


class TestSonCloche(unittest.TestCase):
    """D-052 : il ne reste que "Cloche"."""

    def test_page_des_sons_retiree(self):
        self.assertFalse((WEB / "sons.html").exists())

    def test_un_seul_son(self):
        sons = lire("web/sons.js")
        self.assertIn('nom: "Cloche"', sons)
        for mot in ("Bips", "Trois notes", "SONS_MINUTEUR", "numero"):
            with self.subTest(mot=mot):
                self.assertNotIn(mot, sons)

    def test_plus_d_option_son(self):
        for nom in ("web/app.js", "web/index.html", "README.md"):
            texte = lire(nom)
            with self.subTest(fichier=nom):
                self.assertNotIn("son=", texte)
                self.assertNotIn("sons.html", texte)
                self.assertNotIn("SON_CHOISI", texte)
                self.assertNotIn("Trois notes", texte)

    def test_la_cloche_ne_change_pas(self):
        # Les nombres de la cloche sont ceux d'avant (4o) : le son du Legion Go ne change pas.
        sons = lire("web/sons.js")
        self.assertIn("{ debut: 0, duree: 1.4, frequence: 1318.5, decroissance: 0.45, partiels: [[1, 1], [2, 0.45], [3, 0.2], [4.2, 0.12]] }", sons)
        self.assertIn("{ debut: 0.55, duree: 1.3, frequence: 1046.5, decroissance: 0.45, partiels: [[1, 1], [2, 0.45], [3, 0.2], [4.2, 0.12]] }", sons)
        self.assertIn("motif: 2.0,", sons)
        self.assertIn("rappel: 1.9,", sons)
        self.assertIn("const CRETE = 0.9;", sons)


if __name__ == "__main__":
    unittest.main()
