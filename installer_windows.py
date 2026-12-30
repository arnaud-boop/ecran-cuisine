#!/usr/bin/env python3
"""Installe Tavla sous Windows, une fois, sans droits d'administrateur (D-045, 4l).

    installer-windows.cmd                       double-clic : la même chose que la ligne suivante
    py -3.13 installer_windows.py               environnement Python dans local/python-tavla,
                                                raccourci "Tavla" dans le menu Démarrer
    py -3.13 installer_windows.py --demarrage   en plus : Tavla s'ouvre à l'ouverture de session
    py -3.13 installer_windows.py --verifier    relit le raccourci : cible, icône, identifiant

Le raccourci lance pythonw (sans fenêtre noire) sur tavla.py, avec l'icône de Tavla et le
même identifiant d'application que le programme : la barre des tâches montre Tavla, et
l'icône épinglée la relance. Le script ne change aucun réglage de Windows. Le relancer met à
jour l'environnement et le raccourci.
"""

import sys

if sys.version_info < (3, 13):
    sys.exit("Python 3.13 ou plus récent est nécessaire.")

import argparse
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from ecran import IDENTIFIANT_WINDOWS, TITRE

RACINE = Path(__file__).resolve().parent
ENVIRONNEMENT = RACINE / "local" / "python-tavla"
PROGRAMME = RACINE / "tavla.py"
ICONE = RACINE / "icone" / "tavla.ico"
DESCRIPTION = "Tavla, l'écran de cuisine"


def dossier_des_programmes() -> Path:
    """Le menu Démarrer de l'utilisateur (pas besoin des droits d'administrateur)."""
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def raccourcis(demarrage: bool) -> list[Path]:
    programmes = dossier_des_programmes()
    chemins = [programmes / f"{TITRE}.lnk"]
    if demarrage:
        chemins.append(programmes / "Startup" / f"{TITRE}.lnk")
    return chemins


def attendu() -> dict:
    return {
        "cible": str(ENVIRONNEMENT / "Scripts" / "pythonw.exe"),
        "arguments": f'"{PROGRAMME}"',
        "dossier": str(RACINE),
        "icone": str(ICONE),
        "identifiant": IDENTIFIANT_WINDOWS,
    }


# --- L'environnement Python ---------------------------------------------------------------


def creer_environnement() -> None:
    python = ENVIRONNEMENT / "Scripts" / "python.exe"
    if not python.exists():
        print(f"Création de l'environnement Python : {ENVIRONNEMENT}")
        subprocess.run([sys.executable, "-m", "venv", str(ENVIRONNEMENT)], check=True)
    print("Installation de pywebview et de ses paquets (versions et empreintes fixées)…")
    subprocess.run(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--require-hashes",
         "-r", "dependances.txt", "-r", "dependances-application.txt"],
        check=True, cwd=RACINE,
    )


def preparer_les_reglages() -> bool:
    """Comme lancer.command : au premier lancement, une copie de l'exemple, à compléter."""
    reglages = RACINE / "local" / "reglages.toml"
    if reglages.exists():
        return True
    reglages.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(RACINE / "reglages.exemple.toml", reglages)
    print(f"J'ai créé {reglages} à partir de l'exemple. Remplace les valeurs inventées")
    print("(coordonnées, contact) avec le Bloc-notes, puis ouvre Tavla.")
    return False


# --- Le raccourci (COM de Windows, par ctypes) --------------------------------------------

CLSID_SHELL_LINK = "00021401-0000-0000-C000-000000000046"
IID_SHELL_LINK = "000214F9-0000-0000-C000-000000000046"  # IShellLinkW
IID_PERSIST_FILE = "0000010B-0000-0000-C000-000000000046"
IID_PROPERTY_STORE = "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"
CLE_IDENTIFIANT = ("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3", 5)  # PKEY_AppUserModel_ID
VT_LPWSTR = 31

# Rang des fonctions dans chaque interface (après QueryInterface 0, AddRef 1, Release 2).
GET_PATH, GET_DESCRIPTION, SET_DESCRIPTION, GET_WORKING_DIRECTORY, SET_WORKING_DIRECTORY = 3, 6, 7, 8, 9
GET_ARGUMENTS, SET_ARGUMENTS, GET_ICON_LOCATION, SET_ICON_LOCATION, SET_PATH = 10, 11, 16, 17, 20
PERSIST_LOAD, PERSIST_SAVE = 5, 6
STORE_GET_VALUE, STORE_SET_VALUE, STORE_COMMIT = 5, 6, 7


class _Com:
    """Le strict nécessaire pour écrire et relire un raccourci avec son identifiant."""

    def __init__(self) -> None:
        import ctypes

        self.ctypes = ctypes

        class Guid(ctypes.Structure):
            _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]

        class Cle(ctypes.Structure):  # PROPERTYKEY
            _fields_ = [("fmtid", Guid), ("pid", ctypes.c_uint32)]

        class Valeur(ctypes.Structure):  # PROPVARIANT, réduit au texte (VT_LPWSTR)
            _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                        ("r3", ctypes.c_ushort), ("texte", ctypes.c_void_p), ("reste", ctypes.c_void_p)]

        self.Guid, self.Cle, self.Valeur = Guid, Cle, Valeur
        self.ole32 = ctypes.OleDLL("ole32")
        self.ole32.CoInitialize(None)

    def guid(self, texte: str):
        u = uuid.UUID(texte)
        g = self.Guid(u.time_low, u.time_mid, u.time_hi_version)
        for i, octet in enumerate(u.bytes[8:]):
            g.d4[i] = octet
        return g

    def appel(self, objet, rang: int, *arguments, types=()):
        ctypes = self.ctypes
        table = ctypes.cast(objet, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[rang])(objet, *arguments)

    def liberer(self, objet) -> None:
        ctypes = self.ctypes
        table = ctypes.cast(objet, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(objet)

    def interface(self, objet, iid: str):
        ctypes = self.ctypes
        resultat = ctypes.c_void_p()
        self.appel(objet, 0, ctypes.byref(self.guid(iid)), ctypes.byref(resultat),
                   types=(ctypes.POINTER(self.Guid), ctypes.POINTER(ctypes.c_void_p)))
        return resultat

    def lien(self):
        ctypes = self.ctypes
        lien = ctypes.c_void_p()
        self.ole32.CoCreateInstance(ctypes.byref(self.guid(CLSID_SHELL_LINK)), None, 1,
                                    ctypes.byref(self.guid(IID_SHELL_LINK)), ctypes.byref(lien))
        return lien

    def cle(self):
        return self.Cle(self.guid(CLE_IDENTIFIANT[0]), CLE_IDENTIFIANT[1])


def creer_raccourci(chemin: Path, cible: str, arguments: str, dossier: str, icone: str, identifiant: str) -> None:
    com = _Com()
    ctypes = com.ctypes
    texte = ctypes.c_wchar_p
    lien = com.lien()
    proprietes = fichier = None
    try:
        com.appel(lien, SET_PATH, cible, types=(texte,))
        com.appel(lien, SET_ARGUMENTS, arguments, types=(texte,))
        com.appel(lien, SET_WORKING_DIRECTORY, dossier, types=(texte,))
        com.appel(lien, SET_ICON_LOCATION, icone, 0, types=(texte, ctypes.c_int))
        com.appel(lien, SET_DESCRIPTION, DESCRIPTION, types=(texte,))
        proprietes = com.interface(lien, IID_PROPERTY_STORE)
        tampon = ctypes.create_unicode_buffer(identifiant)
        valeur = com.Valeur(vt=VT_LPWSTR, texte=ctypes.cast(tampon, ctypes.c_void_p))
        com.appel(proprietes, STORE_SET_VALUE, ctypes.byref(com.cle()), ctypes.byref(valeur),
                  types=(ctypes.POINTER(com.Cle), ctypes.POINTER(com.Valeur)))
        com.appel(proprietes, STORE_COMMIT)
        fichier = com.interface(lien, IID_PERSIST_FILE)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        com.appel(fichier, PERSIST_SAVE, str(chemin), True, types=(texte, ctypes.c_int))
    finally:
        for objet in (fichier, proprietes, lien):
            if objet:
                com.liberer(objet)


def lire_raccourci(chemin: Path) -> dict:
    com = _Com()
    ctypes = com.ctypes
    lien = com.lien()
    proprietes = fichier = None
    try:
        fichier = com.interface(lien, IID_PERSIST_FILE)
        com.appel(fichier, PERSIST_LOAD, str(chemin), 0, types=(ctypes.c_wchar_p, ctypes.c_uint32))

        def lire(rang: int, *suite, types=()):
            tampon = ctypes.create_unicode_buffer(1024)
            com.appel(lien, rang, ctypes.cast(tampon, ctypes.c_void_p), 1024, *suite, types=(ctypes.c_void_p, ctypes.c_int, *types))
            return tampon.value

        rang_icone = ctypes.c_int()
        resultat = {
            "cible": lire(GET_PATH, None, 4, types=(ctypes.c_void_p, ctypes.c_uint32)),  # SLGP_RAWPATH
            "arguments": lire(GET_ARGUMENTS),
            "dossier": lire(GET_WORKING_DIRECTORY),
            "icone": lire(GET_ICON_LOCATION, ctypes.byref(rang_icone), types=(ctypes.POINTER(ctypes.c_int),)),
            "description": lire(GET_DESCRIPTION),
        }
        proprietes = com.interface(lien, IID_PROPERTY_STORE)
        valeur = com.Valeur()
        com.appel(proprietes, STORE_GET_VALUE, ctypes.byref(com.cle()), ctypes.byref(valeur),
                  types=(ctypes.POINTER(com.Cle), ctypes.POINTER(com.Valeur)))
        resultat["identifiant"] = ctypes.wstring_at(valeur.texte) if valeur.vt == VT_LPWSTR and valeur.texte else None
        com.ole32.PropVariantClear(ctypes.byref(valeur))
        return resultat
    finally:
        for objet in (fichier, proprietes, lien):
            if objet:
                com.liberer(objet)


def comparer(lu: dict, voulu: dict) -> list[str]:
    """Les écarts entre un raccourci relu et ce qu'il doit être (chemins sans casse)."""
    ecarts = []
    for nom, valeur in voulu.items():
        trouve = lu.get(nom)
        if nom in ("cible", "dossier", "icone", "arguments"):
            egal = trouve is not None and os.path.normcase(trouve) == os.path.normcase(valeur)
        else:
            egal = trouve == valeur
        if not egal:
            ecarts.append(f"{nom} : {trouve!r} au lieu de {valeur!r}")
    return ecarts


def verifier() -> int:
    voulu = attendu()
    code = 0
    for chemin in raccourcis(demarrage=True):
        if not chemin.exists():
            print(f"{chemin} : absent")
            continue
        lu = lire_raccourci(chemin)
        ecarts = comparer(lu, voulu)
        print(json.dumps({"raccourci": str(chemin), **lu, "ecarts": ecarts}, ensure_ascii=False, indent=1))
        code = code or (1 if ecarts else 0)
    if not raccourcis(demarrage=False)[0].exists():
        code = 1
    return code


def main(argv: list[str] | None = None) -> int:
    analyse = argparse.ArgumentParser(description="Installe Tavla sous Windows.")
    analyse.add_argument("--demarrage", action="store_true", help="ouvrir aussi Tavla à l'ouverture de session")
    analyse.add_argument("--verifier", action="store_true", help="relire le raccourci, sans rien installer")
    arguments = analyse.parse_args(argv)
    if sys.platform != "win32":
        print("Ce script est pour Windows. Sur le Mac : tavla.command.")
        return 1
    if arguments.verifier:
        return verifier()
    creer_environnement()
    voulu = attendu()
    for chemin in raccourcis(arguments.demarrage):
        creer_raccourci(chemin, voulu["cible"], voulu["arguments"], voulu["dossier"], voulu["icone"], voulu["identifiant"])
        print(f"Raccourci : {chemin}")
    preparer_les_reglages()
    print("Tavla est installée. Menu Démarrer > Tavla. Pour l'épingler : clic droit > Épingler à la barre des tâches.")
    if not arguments.demarrage:
        print("Pour que Tavla s'ouvre à l'ouverture de session : installer-windows.cmd --demarrage")
    return 0


if __name__ == "__main__":
    sys.exit(main())
