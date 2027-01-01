#!/usr/bin/env python3
"""Donne une fois à l'écran l'accès à l'agenda Google : lire, et ajouter des événements.

    python3.13 autoriser_agenda.py

À lancer dans l'application Terminal, après avoir rangé le fichier du client OAuth
dans local/google-client.json. Le navigateur s'ouvre sur la page de Google : choisir
le compte propriétaire de l'agenda, puis autoriser. Le jeton reçu est écrit dans
local/google-jeton.json. Rien n'est affiché à l'écran : ni le secret, ni le jeton.

Google n'a pas de permission pour ajouter seulement : celle que Tavla demande permet aussi
de modifier et de supprimer (D-053). Tavla n'a le code que pour lire et ajouter.
Si la permission d'ajouter n'est pas accordée, Tavla lit l'agenda sans proposer "Ajouter".
"""

import sys

if sys.version_info < (3, 13):
    sys.exit("Python 3.13 ou plus récent est nécessaire.")

import json
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from ecran.autorisation_google import (
    FICHIER_JETON,
    PERMISSIONS_AJOUT,
    PERMISSIONS_LECTURE,
    URL_JETON,
    ErreurAcces,
    champs_echange,
    enregistrer_jeton,
    lire_client,
    permissions_accordees,
    preparer_autorisation,
)
from ecran.reseau import requete_post_formulaire

ATTENTE_SECONDES = 300

PAGE_REPONSE = """<!doctype html><html lang="fr"><meta charset="utf-8">
<title>Écran de cuisine</title>
<body style="font-family: sans-serif; font-size: 20px; margin: 3em">
<p>{message}</p><p>Vous pouvez fermer cet onglet et revenir au Terminal.</p></body></html>"""


class Reception(BaseHTTPRequestHandler):
    """Reçoit la redirection de Google sur 127.0.0.1 et garde le code."""

    resultat: dict = {}

    def do_GET(self) -> None:
        parametres = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if "code" in parametres or "error" in parametres:
            Reception.resultat = {cle: valeurs[0] for cle, valeurs in parametres.items()}
            message = "Autorisation reçue." if "code" in parametres else "Autorisation refusée."
        else:
            message = "Adresse inattendue."
        corps = PAGE_REPONSE.format(message=message).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def log_message(self, format: str, *args: object) -> None:
        pass  # rien dans le Terminal : l'adresse contient le code


def main() -> int:
    try:
        client = lire_client()
    except ErreurAcces as erreur:
        print(erreur)
        return 1

    serveur = HTTPServer(("127.0.0.1", 0), Reception)
    demande = preparer_autorisation(client, serveur.server_address[1])

    print("Le navigateur va s'ouvrir sur la page de Google.")
    print("Choisis le compte propriétaire de l'agenda, puis autorise l'accès.")
    print("Google parle de voir, créer, modifier et supprimer des événements : chez Google,")
    print("c'est une seule permission. Tavla lit l'agenda et ajoute des événements, rien d'autre.")
    print("Si rien ne s'ouvre, copie cette adresse dans le navigateur :")
    print(demande.url, flush=True)
    webbrowser.open(demande.url)

    minuterie = threading.Timer(ATTENTE_SECONDES, serveur.shutdown)
    minuterie.start()
    fil = threading.Thread(target=serveur.serve_forever, daemon=True)
    fil.start()
    while fil.is_alive() and not Reception.resultat:
        fil.join(0.5)
    minuterie.cancel()
    serveur.shutdown()
    serveur.server_close()

    resultat = Reception.resultat
    if not resultat:
        print("Aucune réponse de Google après 5 minutes. Relance la commande.")
        return 1
    if resultat.get("state") != demande.etat:
        print("Réponse inattendue (état différent). Relance la commande.")
        return 1
    if "error" in resultat:
        print(f"Google a refusé l'autorisation : {resultat['error']}.")
        return 1

    try:
        reponse = requete_post_formulaire(URL_JETON, {}, champs_echange(client, demande, resultat["code"]))
    except OSError as erreur:
        print(f"Google injoignable : {erreur}. Relance la commande.")
        return 1
    try:
        donnees = json.loads(reponse.corps)
    except ValueError:
        donnees = {}
    if reponse.statut != 200 or "refresh_token" not in donnees:
        print(f"Échange refusé par Google (code {reponse.statut}, {donnees.get('error', 'sans détail')}).")
        return 1

    return garder_le_jeton(donnees)


def garder_le_jeton(donnees: dict, chemin: Path = FICHIER_JETON) -> int:
    """Enregistre le jeton reçu de Google et dit ce que Tavla pourra faire.

    Rend 0 si Tavla peut lire et ajouter, 2 si elle peut seulement lire, 1 si Google n'a rien
    accordé sur l'agenda : dans ce cas, le jeton d'avant est gardé.
    """
    accordees = permissions_accordees(donnees.get("scope"))
    if not accordees & PERMISSIONS_LECTURE:
        print("Google n'a accordé aucune permission sur l'agenda. Rien n'est changé.")
        print("Relance la commande et accepte la permission demandée.")
        return 1
    enregistrer_jeton(donnees["refresh_token"], donnees.get("scope", ""), chemin)
    print("Autorisation enregistrée dans local/google-jeton.json.")
    print("Permission accordée :", donnees.get("scope", "?"))
    if accordees & PERMISSIONS_AJOUT:
        print("Tavla peut lire l'agenda et y ajouter des événements.")
        return 0
    print("Attention : la permission d'ajouter des événements n'est pas accordée.")
    print("Tavla lira l'agenda comme avant, mais \"Ajouter\" n'apparaîtra pas.")
    print("Pour ajouter des événements, relance la commande et accepte la permission demandée.")
    return 2


if __name__ == "__main__":
    sys.exit(main())
