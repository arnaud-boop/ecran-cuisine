"""Bouton "Chercher" (D-043, étape 4m) : une seconde fenêtre de navigateur par-dessus Tavla.

Le serveur lance lui-même le navigateur, avec un profil à lui (local/navigateur, ignoré par
Git : il contiendra des cookies). C'est une instance séparée de tout autre navigateur
ouvert sur la machine : elle ne reçoit rien d'eux, et on n'arrête qu'elle.

- Une seule fenêtre à la fois : avant d'en ouvrir une, le serveur arrête celle qu'il avait
  lancée, et une instance restée d'un serveur arrêté brutalement.
- Fenêtre normale (--new-window) : elle garde le bouton de retour et les onglets.
- Elle se ferme d'elle-même 60 minutes après son ouverture, quand l'écran s'éteint (D-026)
  et quand le serveur s'arrête, même pendant son ouverture. Une nouvelle ouverture remet les
  60 minutes à zéro.
- La page envoie seulement "web" ou "claude" : les adresses sont ici, jamais reçues.

Ce qui dépend du système (chemin du programme, façon d'arrêter, instance restée ouverte)
est dans la classe Navigateur et ses variantes : Chrome sur le Mac (4m), Edge sous Windows
(4l). Voir navigateur_du_systeme.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

ADRESSES = {
    "web": "https://duckduckgo.com/",
    "claude": "https://duck.ai/",
}
DUREE_MAXIMUM_S = 60 * 60  # D-043 : une fenêtre oubliée se ferme au bout de 60 minutes
ATTENTE_DEPART_S = 1.5  # le programme doit tenir ce temps, ou passer la main (code 0)
ATTENTE_ARRET_S = 5.0  # après la demande d'arrêt, avant de forcer

MESSAGE_ECHEC = "La fenêtre ne s'est pas ouverte."

journal = logging.getLogger(__name__)


# --- Ce qui dépend du système ------------------------------------------------------------


class Navigateur:
    """Le programme à lancer et la façon de l'arrêter, pour un système."""

    nom = "navigateur"

    def commande(self, profil: Path, adresse: str) -> list[str]:
        raise NotImplementedError

    def instances(self, profil: Path) -> list[int]:
        """Processus principaux du navigateur qui utilisent ce profil."""
        raise NotImplementedError

    def vivant(self, pid: int) -> bool:
        raise NotImplementedError

    def demander_arret(self, pid: int) -> None:
        """Arrêt propre : le navigateur enregistre son profil (cookies, réglages)."""
        raise NotImplementedError

    def forcer_arret(self, pid: int) -> None:
        raise NotImplementedError


class ChromeMac(Navigateur):
    """Google Chrome sur le Mac. SIGTERM l'arrête proprement : les réglages sont gardés
    et les anciens onglets ne reviennent pas (essayé à la 4m)."""

    nom = "Google Chrome"

    # Un chemin du Mac (PurePosixPath) : ses tests tournent aussi sous Windows.
    PROGRAMME = PurePosixPath("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

    def __init__(self, programme: PurePath = PROGRAMME) -> None:
        self.programme = programme

    def commande(self, profil: Path, adresse: str) -> list[str]:
        return [
            str(self.programme),
            f"--user-data-dir={profil}",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            adresse,
        ]

    def liste_des_processus(self) -> str:
        """Une ligne par processus : "pid commande"."""
        try:
            return subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    def instances(self, profil: Path) -> list[int]:
        sortie = self.liste_des_processus()
        repere = re.compile(re.escape(f"--user-data-dir={profil}") + r"(\s|$)")
        pids = []
        for ligne in sortie.splitlines():
            pid, _, commande = ligne.strip().partition(" ")
            # Le processus principal : notre programme, notre profil, pas un auxiliaire.
            if commande.startswith(str(self.programme)) and repere.search(commande) and "--type=" not in commande:
                if pid.isdigit():
                    pids.append(int(pid))
        return pids

    def vivant(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def demander_arret(self, pid: int) -> None:
        os.kill(pid, signal.SIGTERM)

    def forcer_arret(self, pid: int) -> None:
        os.kill(pid, signal.SIGKILL)


# Sans fenêtre de console : sous pythonw, un programme en console en ouvrirait une.
SANS_CONSOLE = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PROCESSUS_INTROUVABLE = 128  # code de taskkill


class EdgeWindows(Navigateur):
    """Microsoft Edge sous Windows (4l). Pas de ps ni de signaux : PowerShell pour retrouver
    les instances, taskkill pour arrêter, l'API de Windows pour savoir si un processus vit.
    Jamais os.kill(pid, 0) : sous Windows, il arrête le processus.

    Arrêt propre : taskkill sans /F demande aux fenêtres de se fermer ; Edge enregistre
    alors son profil. Arrêt forcé : taskkill /F, seulement pour le processus lancé par le
    serveur (voir ServiceRecherche._arreter)."""

    nom = "Microsoft Edge"

    def __init__(self, programme: PurePath, executer: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
        self.programme = programme
        self._executer = executer

    def commande(self, profil: Path, adresse: str) -> list[str]:
        return [
            str(self.programme),
            f"--user-data-dir={profil}",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            adresse,
        ]

    def liste_des_processus(self) -> str:
        """Une ligne par processus msedge.exe : "pid ligne de commande"."""
        script = (
            "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
            "Get-CimInstance Win32_Process -Filter \"Name = 'msedge.exe'\" | "
            "ForEach-Object { \"$($_.ProcessId) $($_.CommandLine)\" }"
        )
        # Encodé : aucun guillemet à protéger sur la ligne de commande de Windows.
        encode = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        try:
            resultat = self._executer(
                ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encode],
                capture_output=True, timeout=30, creationflags=SANS_CONSOLE,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return resultat.stdout.decode("utf-8", "replace") if isinstance(resultat.stdout, bytes) else (resultat.stdout or "")

    def instances(self, profil: Path) -> list[int]:
        # Les chemins de Windows ignorent la casse ; la ligne de commande peut mettre
        # l'argument entre guillemets s'il contient une espace.
        repere = re.compile(re.escape(f"--user-data-dir={profil}") + r'("|\s|$)', re.IGNORECASE)
        pids = []
        for ligne in self.liste_des_processus().splitlines():
            pid, _, commande = ligne.strip().partition(" ")
            # Le programme : jusqu'au premier ".exe", avec ou sans guillemets.
            programme = re.match(r'"?(.*?\.exe)"?(\s|$)', commande, re.IGNORECASE)
            est_edge = programme is not None and programme.group(1).lower().endswith("msedge.exe")
            if est_edge and repere.search(commande) and "--type=" not in commande:
                if pid.isdigit():
                    pids.append(int(pid))
        return pids

    def vivant(self, pid: int) -> bool:
        import ctypes

        noyau = ctypes.WinDLL("kernel32", use_last_error=True)
        noyau.OpenProcess.restype = ctypes.c_void_p
        poignee = noyau.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        if not poignee:
            return ctypes.get_last_error() == 5  # accès refusé : il existe
        try:
            return noyau.WaitForSingleObject(ctypes.c_void_p(poignee), 0) == 0x102  # WAIT_TIMEOUT : il tourne
        finally:
            noyau.CloseHandle(ctypes.c_void_p(poignee))

    def _taskkill(self, *options: str, pid: int) -> None:
        resultat = self._executer(["taskkill", *options, "/PID", str(pid)], capture_output=True, creationflags=SANS_CONSOLE)
        if resultat.returncode == PROCESSUS_INTROUVABLE:
            raise ProcessLookupError(pid)
        if resultat.returncode != 0:
            raise PermissionError(f"taskkill a répondu {resultat.returncode}")

    def demander_arret(self, pid: int) -> None:
        self._taskkill(pid=pid)

    def forcer_arret(self, pid: int) -> None:
        self._taskkill("/F", "/T", pid=pid)


def trouver_edge() -> PureWindowsPath | None:
    """msedge.exe : d'après le registre (App Paths), sinon aux emplacements habituels."""
    try:
        import winreg
    except ImportError:
        return None
    cles = (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe")
    for racine in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for cle in cles:
            try:
                with winreg.OpenKey(racine, cle) as ouverte:
                    valeur, _ = winreg.QueryValueEx(ouverte, None)
            except OSError:
                continue
            if valeur and Path(valeur).is_file():
                return PureWindowsPath(valeur)
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        dossier = os.environ.get(variable)
        if dossier:
            candidat = Path(dossier) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if candidat.is_file():
                return PureWindowsPath(candidat)
    return None


def navigateur_du_systeme() -> Navigateur | None:
    """Le navigateur de cette machine, ou None s'il n'est pas pris en charge ou introuvable."""
    if sys.platform == "darwin":
        return ChromeMac()
    if sys.platform == "win32":
        programme = trouver_edge()
        return EdgeWindows(programme) if programme else None
    return None


# --- Le service ----------------------------------------------------------------------------


class ServiceRecherche:
    """Ouvre et ferme la fenêtre de recherche. Utilisé par la page, l'écran et le serveur."""

    def __init__(
        self,
        profil: Path,
        navigateur: Navigateur | None,
        lanceur: Callable[..., subprocess.Popen] = subprocess.Popen,
        minuteur: Callable[..., threading.Timer] = threading.Timer,
        duree_s: float = DUREE_MAXIMUM_S,
        attendre: Callable[[float], None] = time.sleep,
        horloge: Callable[[], float] = time.monotonic,
    ) -> None:
        self.profil = profil
        self.navigateur = navigateur
        self._lanceur = lanceur
        self._minuteur_type = minuteur
        self._duree_s = duree_s
        self._attendre = attendre
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._processus: subprocess.Popen | None = None  # lancé par ce serveur
        self._pid: int | None = None  # la fenêtre suivie (lancée, ou reprise d'un ancien serveur)
        self._generation = 0  # change à chaque ouverture et fermeture
        self._minuteur: threading.Timer | None = None
        self._ouverture_en_cours = False
        self._arrete = False  # le serveur s'arrête : plus aucune ouverture

    # -- Pour la page --

    def ouvrir(self, choix: object) -> dict:
        """Ouvre la fenêtre sur "web" ou "claude". Lève ValueError pour un autre choix.

        Ne répond qu'après avoir vérifié le lancement (au plus ATTENTE_DEPART_S) : la
        requête de la page attend, les autres requêtes non (un fil par requête).
        """
        if not isinstance(choix, str) or choix not in ADRESSES:
            raise ValueError(choix)
        if self.navigateur is None:
            return {"ok": False, "etat": "echec", "message": f"{MESSAGE_ECHEC} Navigateur non pris en charge ici."}
        with self._verrou:
            if self._arrete:
                return {"ok": False, "etat": "echec", "message": f"{MESSAGE_ECHEC} Le serveur s'arrête."}
            if self._ouverture_en_cours:
                # Deuxième toucher pendant l'ouverture : la première suffit.
                return {"ok": False, "etat": "en-cours"}
            self._ouverture_en_cours = True
        try:
            return self._ouvrir(ADRESSES[choix])
        finally:
            with self._verrou:
                self._ouverture_en_cours = False

    # -- Pour l'écran (D-026) et le serveur --

    def suspendre(self) -> None:
        """L'écran s'éteint : la fenêtre se ferme."""
        self.fermer("écran éteint")

    def reprendre(self) -> None:
        """L'écran se rallume : rien à rouvrir."""

    def demarrer(self) -> None:
        """Au démarrage du serveur : une fenêtre restée d'un serveur arrêté brutalement est
        fermée, car plus rien ne la fermerait."""
        if self.navigateur is not None:
            for pid in self.navigateur.instances(self.profil):
                journal.info("Recherche : fenêtre restée d'un ancien serveur (pid %s), fermée.", pid)
                self._arreter(pid, None)

    def arreter(self) -> None:
        """Le serveur s'arrête : la fenêtre se ferme aussi, même pendant son ouverture.

        Tout se fait ici : le programme se termine sans attendre le fil d'une requête (fils
        "daemon"), qui n'irait donc pas jusqu'au bout de l'ouverture.
        """
        with self._verrou:
            self._arrete = True
            ouverture_en_cours = self._ouverture_en_cours
        self.fermer("arrêt du serveur")
        if ouverture_en_cours and self.navigateur is not None:
            # La fenêtre peut venir d'une instance déjà lancée, à qui le programme a passé la
            # main : elle n'est pas encore suivie. Toute instance de notre profil est fermée.
            for pid in self.navigateur.instances(self.profil):
                self._arreter(pid, None)

    def fermer(self, raison: str) -> int:
        """Ferme la fenêtre suivie. Rend le nouveau numéro de génération."""
        with self._verrou:
            pid, processus = self._pid, self._processus
            self._pid = self._processus = None
            self._generation += 1
            generation = self._generation
            self._annuler_minuteur()
        if pid is not None:
            journal.info("Recherche : fenêtre fermée (%s).", raison)
            self._arreter(pid, processus)
        return generation

    def etat(self) -> dict:
        with self._verrou:
            pid, processus = self._pid, self._processus
        ouverte = pid is not None and self._vivant(pid, processus)
        return {"ouverte": ouverte}

    # -- Le détail --

    def _ouvrir(self, adresse: str) -> dict:
        assert self.navigateur is not None
        # Une seule fenêtre : celle d'avant, puis une éventuelle instance restée ouverte.
        # Toute fermeture demandée après ceci (écran éteint, arrêt du serveur) change le
        # numéro de génération : la nouvelle fenêtre ne s'ouvre pas, ou se referme.
        generation = self.fermer("nouvelle ouverture")
        for pid in self.navigateur.instances(self.profil):
            self._arreter(pid, None)

        commande = self.navigateur.commande(self.profil, adresse)
        with self._verrou:
            # Lancé et noté sous le verrou : une fermeture passe avant le lancement, qui n'a
            # alors pas lieu, ou après, et c'est elle qui arrête le processus.
            if self._generation != generation:
                journal.info("Recherche : fenêtre pas ouverte, une fermeture a été demandée avant.")
                return {"ok": True, "etat": "ferme", "fermeture_auto": True}
            try:
                self.profil.mkdir(parents=True, exist_ok=True)
                processus = self._lanceur(
                    commande,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,  # Ctrl+C dans le Terminal ne la tue pas : le serveur la ferme proprement
                )
            except OSError as erreur:
                journal.warning("Recherche : %s introuvable ou refusé (%s).", self.navigateur.nom, erreur)
                return {"ok": False, "etat": "echec", "message": f"{MESSAGE_ECHEC} Navigateur introuvable."}
            self._pid, self._processus = processus.pid, processus
            self._generation += 1
            generation = self._generation

        fin = self._horloge() + ATTENTE_DEPART_S
        while processus.poll() is None and self._horloge() < fin and self._suivie(generation):
            self._attendre(0.1)
        code = processus.poll()

        pid, propre = processus.pid, processus
        if code == 0:
            # Il a passé la main à une instance déjà lancée avec ce profil, qui a ouvert la
            # fenêtre. On la reprend pour pouvoir la fermer.
            trouves = self.navigateur.instances(self.profil)
            pid, propre = (trouves[0] if trouves else None), None

        with self._verrou:
            fermeture_demandee = self._generation != generation
            if not fermeture_demandee:
                if code is None or code == 0:
                    self._pid, self._processus = pid, propre
                    self._annuler_minuteur()
                    if pid is not None:
                        self._minuteur = self._minuteur_type(self._duree_s, self._fin_du_delai, args=(generation,))
                        self._minuteur.daemon = True
                        self._minuteur.start()
                else:
                    self._pid = self._processus = None

        if fermeture_demandee:
            # Fermée pendant son départ : ce n'est pas un échec pour la page, quel que soit le
            # code de sortie. La fermeture a arrêté le processus lancé, mais pas une instance
            # reprise, qu'elle ne connaissait pas.
            journal.info("Recherche : fenêtre refermée, une fermeture a été demandée pendant son départ.")
            if propre is None and pid is not None:
                self._arreter(pid, None)
            return {"ok": True, "etat": "ferme", "fermeture_auto": True}
        if code is not None and code != 0:
            journal.warning("Recherche : %s s'est arrêté au départ (code %s).", self.navigateur.nom, code)
            return {"ok": False, "etat": "echec", "message": MESSAGE_ECHEC}
        if code == 0:
            journal.info("Recherche : fenêtre ouverte par une instance déjà lancée (pid %s).", pid)
        journal.info("Recherche : fenêtre ouverte sur %s (pid %s).", adresse, pid)
        return {"ok": True, "etat": "ouvert", "fermeture_auto": pid is not None}

    def _suivie(self, generation: int) -> bool:
        """Vrai tant qu'aucune fermeture n'a été demandée depuis ce numéro de génération."""
        with self._verrou:
            return self._generation == generation

    def _fin_du_delai(self, generation: int) -> None:
        with self._verrou:
            if generation != self._generation:
                return  # un ancien minuteur : une fenêtre plus récente a été ouverte depuis
        self.fermer("60 minutes passées")

    def _annuler_minuteur(self) -> None:
        if self._minuteur is not None:
            self._minuteur.cancel()
            self._minuteur = None

    def _vivant(self, pid: int, processus: subprocess.Popen | None) -> bool:
        if processus is not None:
            return processus.poll() is None
        return self.navigateur is not None and self.navigateur.vivant(pid)

    def _arreter(self, pid: int, processus: subprocess.Popen | None) -> None:
        """Arrêt propre, puis forcé au bout de ATTENTE_ARRET_S, seulement pour un processus
        lancé par ce serveur."""
        assert self.navigateur is not None
        if not self._vivant(pid, processus):
            return
        if processus is None and pid not in self.navigateur.instances(self.profil):
            # Instance reprise d'un ancien serveur : son pid peut être passé à un autre
            # programme depuis. Rien n'est envoyé s'il n'utilise plus notre profil.
            journal.info("Recherche : le pid %s n'est plus notre navigateur, rien n'est arrêté.", pid)
            return
        try:
            self.navigateur.demander_arret(pid)
        except ProcessLookupError:
            return
        except PermissionError as erreur:
            journal.warning("Recherche : arrêt refusé pour le pid %s (%s).", pid, erreur)
            return
        fin = self._horloge() + ATTENTE_ARRET_S
        while self._vivant(pid, processus) and self._horloge() < fin:
            self._attendre(0.1)
        if not self._vivant(pid, processus):
            return
        if processus is None:
            journal.warning("Recherche : le pid %s ne s'est pas arrêté (non lancé par ce serveur, laissé).", pid)
            return
        journal.warning("Recherche : arrêt forcé du pid %s.", pid)
        try:
            self.navigateur.forcer_arret(pid)
            processus.wait(timeout=2)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
