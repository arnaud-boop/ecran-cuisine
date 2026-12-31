#!/usr/bin/env python3
"""Tavla, l'application : le serveur et sa fenêtre dans un seul programme (D-045).

    python3 tavla.py               ouvre Tavla, en paysage
    python3 tavla.py --sans-bord   pour essayer, sur le Mac : sans bord, à la taille de l'écran
    python3 tavla.py --essai 8     essai (machine de GitHub) : Tavla se quitte 8 s après
                                   l'affichage, par la même route que le bouton "Quitter"
    python3 tavla.py --apparence passage   pour voir le fondu jour et nuit (fondus d'une
                                   minute) ; aussi "jour" ou "nuit"

Sous Windows : plein écran sans bord, lancé par le raccourci "Tavla" (installer-windows.cmd).
Sur le Mac : une fenêtre normale en 16:10, lancée par tavla.command.

Il faut pywebview (dependances-application.txt) ; serveur.py et lancer.command s'en passent.
Le journal va dans local/tavla.log : sans console, c'est là qu'on lit ce qui s'est passé.
"""

import sys

if sys.version_info < (3, 13):
    sys.exit("Python 3.13 ou plus récent est nécessaire.")

import argparse
import html
import json
import logging
import logging.handlers
import platform
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from ecran import IDENTIFIANT_WINDOWS, NOM_APPLICATION, TITRE, VERSION
from ecran.application import Application
from ecran.reglages import DOSSIER_LOCAL, RACINE, ErreurReglages, lire

FICHIER_JOURNAL = DOSSIER_LOCAL / "tavla.log"
TAILLE_DU_JOURNAL = 1_000_000  # octets ; l'ancien journal est gardé une fois (tavla.log.1)
DOSSIER_WEBVIEW = DOSSIER_LOCAL / "webview"  # réglages de la page (volume de la radio)
DOSSIER_ICONE = RACINE / "icone"
BARRE_DE_TITRE_MAC = 28  # points : la hauteur d'une fenêtre du Mac compte sa barre de titre
ATTENTE_REPONSE_S = 3.0
ATTENTE_AFFICHAGE_S = 90.0  # essai : la page doit s'afficher dans ce délai

journal = logging.getLogger("tavla")

# Les requêtes vers 127.0.0.1 ne passent jamais par un proxy.
_ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# --- Journal ------------------------------------------------------------------------------


class VersLeJournal:
    """Remplace sys.stdout ou sys.stderr quand ils manquent (pythonw sous Windows) : un
    message ou une erreur imprévue va dans le journal au lieu de se perdre."""

    def __init__(self, niveau: int) -> None:
        self.niveau = niveau
        self._reste = ""

    def write(self, texte: str) -> int:
        self._reste += texte
        *lignes, self._reste = self._reste.split("\n")
        for ligne in lignes:
            if ligne.strip():
                logging.getLogger("tavla.sortie").log(self.niveau, ligne)
        return len(texte)

    def flush(self) -> None:
        pass


def configurer_journal(fichier: Path = FICHIER_JOURNAL) -> logging.Handler:
    """Journal dans un fichier, de taille limitée. Aussi à l'écran s'il y a une console
    (tavla.command). Les services n'y écrivent ni jeton, ni adresse privée, ni titre
    d'événement."""
    fichier.parent.mkdir(parents=True, exist_ok=True)
    dans_le_fichier = logging.handlers.RotatingFileHandler(
        fichier, maxBytes=TAILLE_DU_JOURNAL, backupCount=1, encoding="utf-8"
    )
    dans_le_fichier.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s : %(message)s", "%Y-%m-%d %H:%M:%S"))
    racine = logging.getLogger()
    racine.setLevel(logging.INFO)
    racine.addHandler(dans_le_fichier)
    if sys.stderr is not None:
        a_l_ecran = logging.StreamHandler(sys.stderr)
        a_l_ecran.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
        racine.addHandler(a_l_ecran)
    if sys.stdout is None:
        sys.stdout = VersLeJournal(logging.INFO)
    if sys.stderr is None:
        sys.stderr = VersLeJournal(logging.ERROR)
    # pywebview ajoute sinon son propre affichage à la console ; ses messages vont au journal.
    logging.getLogger("pywebview").addHandler(logging.NullHandler())
    return dans_le_fichier


# --- La fenêtre ---------------------------------------------------------------------------


def adresse(port: int, apparence: str | None = None) -> str:
    suite = f"&apparence={apparence}" if apparence else ""
    return f"http://127.0.0.1:{port}/?sens=paysage{suite}"


def options_de_fenetre(systeme: str, ecran: tuple[int, int] | None, sans_bord: bool = False) -> dict:
    """Windows : plein écran sans bord, jamais au-dessus des autres fenêtres, pour qu'une
    autre application puisse passer devant (D-045). Ailleurs : une fenêtre normale, avec sa
    croix, en 16:10 comme la page (1920 x 1200) ; ou, pour essayer, sans bord à la taille de
    l'écran. Sans bord, la fenêtre ne se déplace pas au doigt (easy_drag)."""
    if systeme == "win32":
        return {"fullscreen": True, "frameless": True, "easy_drag": False, "on_top": False}
    largeur_ecran, hauteur_ecran = ecran or (1440, 900)
    if sans_bord:
        return {"frameless": True, "easy_drag": False, "on_top": False, "x": 0, "y": 0,
                "width": largeur_ecran, "height": hauteur_ecran}
    largeur = min(int(largeur_ecran * 0.9), int((hauteur_ecran * 0.9 - BARRE_DE_TITRE_MAC) * 16 / 10))
    hauteur = round(largeur * 10 / 16) + BARRE_DE_TITRE_MAC
    return {"width": largeur, "height": hauteur, "min_size": (640, 400 + BARRE_DE_TITRE_MAC)}


def icone_du_systeme(systeme: str = sys.platform) -> str | None:
    fichier = DOSSIER_ICONE / ("tavla.ico" if systeme == "win32" else "tavla-512.png")
    return str(fichier) if fichier.is_file() else None


def taille_de_l_ecran(webview) -> tuple[int, int] | None:
    try:
        ecran = webview.screens[0]
        return ecran.width, ecran.height
    except (IndexError, AttributeError, OSError):
        return None


def identifiant_windows() -> None:
    """Le même identifiant que le raccourci : la barre des tâches montre l'icône de Tavla,
    et l'icône épinglée relance Tavla."""
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(IDENTIFIANT_WINDOWS)
    except (OSError, AttributeError) as erreur:
        journal.warning("Identifiant d'application non réglé : %s", erreur)


def revenir_devant(window, par_dessus: bool = False) -> None:
    """Un second lancement : la fenêtre déjà ouverte revient devant.

    Avec par_dessus (un minuteur sonne) : elle passe aussi devant une autre application
    ouverte par-dessus Tavla (par exemple un programme de Lenovo).
    Windows ne laisse pas un programme qui n'est pas au premier plan y passer : il fait
    seulement clignoter son icône. Une fenêtre mise un instant "au-dessus de tout" (TopMost),
    puis remise à la normale, reste quand même devant les autres."""
    if sys.platform == "win32":
        from System import Func, Type  # pythonnet, installé avec pywebview sous Windows
        from System.Windows.Forms import FormWindowState

        forme = window.native

        def faire():
            if forme.WindowState == FormWindowState.Minimized:
                forme.WindowState = FormWindowState.Maximized  # le plein écran de pywebview
            forme.Show()
            if par_dessus:
                forme.TopMost = True
                forme.TopMost = False
            forme.Activate()

        forme.Invoke(Func[Type](faire))
    else:
        window.restore()
        window.show()
        if par_dessus:
            window.on_top = True
            window.on_top = False


def couper_le_zoom(window) -> bool:
    """Sous Windows, WebView2 permet le zoom à deux doigts : coupé (la page ne doit pas
    grossir sous les doigts)."""
    from System import Func, Type

    forme = window.native
    resultat = {}

    def faire():
        reglages = forme.browser.webview.CoreWebView2.Settings
        reglages.IsPinchZoomEnabled = False
        resultat["coupe"] = not reglages.IsPinchZoomEnabled

    forme.Invoke(Func[Type](faire))
    return resultat.get("coupe", False)


def moteur() -> str:
    """Le moteur de la page, pour le journal : edgechromium sous Windows, webkit sur le Mac."""
    windows = sys.modules.get("webview.platforms.winforms")
    if windows is not None:
        return str(getattr(windows, "renderer", "?"))
    return "webkit" if "webview.platforms.cocoa" in sys.modules else "?"


# --- Second lancement et messages -------------------------------------------------------


def demander_le_premier_plan(port: int, delai: float = ATTENTE_REPONSE_S) -> str:
    """Le port est déjà pris. Rend "tavla" (la fenêtre de Tavla déjà ouverte revient
    devant), "serveur" (le serveur de Tavla tourne, sans fenêtre) ou "autre" (un autre
    programme, ou rien qui réponde)."""
    if sys.platform == "win32":
        # Ce programme, que l'on vient de lancer, est au premier plan : il permet au premier
        # Tavla d'y passer (ASFW_ANY). Sinon Windows ne ferait que faire clignoter son icône.
        try:
            import ctypes

            ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_uint32(0xFFFFFFFF))
        except (OSError, AttributeError):
            pass
    requete = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/premier-plan", data=b"{}", method="POST",
        headers={"Content-Type": "application/json"},
    )
    marque = f"{NOM_APPLICATION}/"
    try:
        with _ouvreur.open(requete, timeout=delai) as reponse:
            serveur = reponse.headers.get("Server", "")
            corps = json.loads(reponse.read() or b"{}")
    except urllib.error.HTTPError as erreur:
        return "serveur" if (erreur.headers.get("Server") or "").startswith(marque) else "autre"
    except (OSError, ValueError):
        return "autre"
    return "tavla" if serveur.startswith(marque) and isinstance(corps, dict) and corps.get("ok") is True else "autre"


def message_au_lancement(etat: str, port: int) -> str:
    if etat == "serveur":
        return ("Le serveur de Tavla tourne déjà, sans fenêtre (serveur.py ou lancer.command). "
                "Arrête-le (Ctrl+C dans sa fenêtre du Terminal), puis relance Tavla.")
    return (f"Le port {port} est pris par un autre programme : Tavla ne peut pas démarrer. "
            "Ferme cet autre programme, ou choisis un autre port dans local/reglages.toml "
            "(section [serveur]).")


def page_de_message(texte: str) -> str:
    texte = html.escape(texte).replace("\n", "<br>")
    return (
        '<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>Tavla</title></head>'
        '<body style="margin:0;min-height:100vh;display:flex;align-items:center;background:#f6f6f9;'
        "color:#25103a;font:17px/1.45 -apple-system,'Segoe UI',sans-serif\">"
        f'<p style="margin:24px 30px">{texte}</p></body></html>'
    )


def montrer_un_message(webview, texte: str, icone: str | None) -> None:
    """Sans console, un message écrit ne se voit pas : une petite fenêtre le montre."""
    journal.warning("Message : %s", texte)
    webview.create_window(TITRE, html=page_de_message(texte), width=560, height=260, resizable=False)
    webview.start(private_mode=False, storage_path=str(DOSSIER_WEBVIEW), debug=False, icon=icone)


# --- Le programme -------------------------------------------------------------------------


def lire_les_arguments(argv: list[str] | None) -> argparse.Namespace:
    analyse = argparse.ArgumentParser(description="Tavla, l'écran de cuisine, dans sa fenêtre.")
    analyse.add_argument("--sans-bord", action="store_true", help="sur le Mac : fenêtre sans bord à la taille de l'écran")
    analyse.add_argument("--essai", type=float, metavar="SECONDES", help="se quitter seul après l'affichage (essai)")
    analyse.add_argument("--apparence", choices=["jour", "nuit", "passage"], help="apparence fixe, ou fondus d'une minute (essai)")
    return analyse.parse_args(argv)


def quitter_par_la_route(port: int) -> None:
    requete = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/quitter", data=b"{}", method="POST",
        headers={"Content-Type": "application/json"},
    )
    with _ouvreur.open(requete, timeout=ATTENTE_REPONSE_S) as reponse:
        reponse.read()


def main(argv: list[str] | None = None) -> int:
    arguments = lire_les_arguments(argv)
    configurer_journal()
    journal.info("Tavla %s démarre (Python %s, %s).", VERSION, platform.python_version(), sys.platform)
    try:
        import webview
    except ImportError:
        journal.error("pywebview manque : lancer tavla.command (Mac) ou installer-windows.cmd (Windows).")
        return 1
    if sys.platform == "win32":
        identifiant_windows()
    icone = icone_du_systeme()

    try:
        reglages = lire()
    except ErreurReglages as erreur:
        montrer_un_message(webview, str(erreur), icone)
        return 1

    fenetre = []

    def premier_plan() -> None:
        if fenetre:
            revenir_devant(fenetre[0])

    def quitter() -> None:
        # "Quitter" dans la page : le même arrêt que la croix (la fenêtre se ferme).
        if fenetre:
            fenetre[0].destroy()

    def a_la_sonnerie() -> None:
        # Un minuteur sonne : Tavla passe devant les autres fenêtres (4o).
        if fenetre:
            revenir_devant(fenetre[0], par_dessus=True)
            journal.info("Un minuteur sonne : Tavla passe devant.")

    try:
        application = Application(reglages, premier_plan=premier_plan, quitter=quitter, sonnerie=a_la_sonnerie)
    except OSError:
        etat = demander_le_premier_plan(reglages.port)
        if etat == "tavla":
            journal.info("Tavla est déjà ouverte : sa fenêtre revient devant.")
            return 0
        montrer_un_message(webview, message_au_lancement(etat, reglages.port), icone)
        return 1

    application.demarrer(en_fond=True)
    options = options_de_fenetre(sys.platform, taille_de_l_ecran(webview), arguments.sans_bord)
    window = webview.create_window(TITRE, adresse(application.port, arguments.apparence), text_select=False, background_color="#f6f6f9", **options)
    fenetre.append(window)

    def fermer() -> None:
        # Avant que la fenêtre ne se ferme (closing) : sur le Mac, Cmd+Q termine le programme
        # juste après. "closed" suit une fermeture demandée par le programme ("Quitter").
        application.arreter()

    window.events.closing += fermer
    window.events.closed += fermer

    affichee = threading.Event()
    resultat = {"code": 0}

    def a_l_affichage() -> None:
        if not affichee.is_set():
            journal.info("Page affichée (moteur %s).", moteur())
        affichee.set()
        if sys.platform == "win32":
            try:
                journal.info("Zoom à deux doigts coupé : %s.", "oui" if couper_le_zoom(window) else "non")
            except Exception as erreur:  # un réglage manqué ne doit pas fermer Tavla
                journal.warning("Zoom à deux doigts non réglé : %s", erreur)

    window.events.loaded += a_l_affichage

    if arguments.essai is not None:
        def essai() -> None:
            if not affichee.wait(ATTENTE_AFFICHAGE_S):
                journal.error("Essai : la page ne s'est pas affichée en %d s.", ATTENTE_AFFICHAGE_S)
                resultat["code"] = 2
                window.destroy()
                return
            time.sleep(arguments.essai)
            journal.info("Essai : Tavla se quitte par la route du bouton \"Quitter\".")
            try:
                quitter_par_la_route(application.port)
            except OSError as erreur:
                journal.error("Essai : la route pour quitter ne répond pas (%s).", erreur)
                resultat["code"] = 3
                window.destroy()

        threading.Thread(target=essai, name="essai", daemon=True).start()

    webview.start(private_mode=False, storage_path=str(DOSSIER_WEBVIEW), debug=False, icon=icone)
    application.arreter()
    journal.info("Tavla est fermée.")
    return resultat["code"]


if __name__ == "__main__":
    sys.exit(main())
