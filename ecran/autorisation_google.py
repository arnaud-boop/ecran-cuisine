"""Accès à l'agenda Google : fichiers locaux, autorisation et jeton d'accès.

Documentation Google suivie (lue le 14/12/2026) :
- OAuth 2.0 pour les applications installées, avec redirection vers 127.0.0.1 et
  PKCE : https://developers.google.com/identity/protocols/oauth2/native-app
- Permissions de l'API Calendar :
  https://developers.google.com/workspace/calendar/api/auth

L'écran demande une seule permission, la plus réduite pour lire un agenda dont le
compte est propriétaire : "See the events on Google calendars you own".

Deux fichiers, dans local/ (ignoré par Git), jamais affichés ni recopiés :
- google-client.json : le fichier téléchargé dans la console Google ("Download JSON")
  à la création du client OAuth, de type "Desktop app" ;
- google-jeton.json : le jeton de rafraîchissement, écrit par autoriser_agenda.py.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from .reglages import DOSSIER_LOCAL

PERMISSION = "https://www.googleapis.com/auth/calendar.events.owned.readonly"
URL_AUTORISATION = "https://accounts.google.com/o/oauth2/v2/auth"
URL_JETON = "https://oauth2.googleapis.com/token"

FICHIER_CLIENT = DOSSIER_LOCAL / "google-client.json"
FICHIER_JETON = DOSSIER_LOCAL / "google-jeton.json"


class ErreurAcces(Exception):
    """Accès Google absent ou invalide. Le message dit quoi faire."""


@dataclass(frozen=True)
class Client:
    identifiant: str
    secret: str


def lire_client(chemin: Path = FICHIER_CLIENT) -> Client:
    """Lit le fichier du client OAuth téléchargé dans la console Google."""
    if not chemin.is_file():
        raise ErreurAcces(
            f"Fichier {chemin.name} absent de local/ : télécharger le client OAuth "
            "(type Desktop app) dans la console Google."
        )
    try:
        donnees = json.loads(chemin.read_text(encoding="utf-8"))
        bloc = donnees["installed"]
        return Client(str(bloc["client_id"]), str(bloc["client_secret"]))
    except (OSError, ValueError, KeyError, TypeError) as erreur:
        raise ErreurAcces(
            f"Fichier {chemin.name} illisible : il faut le fichier d'un client de type "
            "Desktop app."
        ) from erreur


def lire_jeton(chemin: Path = FICHIER_JETON) -> str:
    """Lit le jeton de rafraîchissement écrit par autoriser_agenda.py."""
    if not chemin.is_file():
        raise ErreurAcces("Autorisation Google absente : lancer python3.13 autoriser_agenda.py.")
    try:
        jeton = json.loads(chemin.read_text(encoding="utf-8"))["refresh_token"]
    except (OSError, ValueError, KeyError, TypeError) as erreur:
        raise ErreurAcces(
            f"Fichier {chemin.name} illisible : relancer python3.13 autoriser_agenda.py."
        ) from erreur
    if not isinstance(jeton, str) or not jeton:
        raise ErreurAcces("Autorisation Google vide : relancer python3.13 autoriser_agenda.py.")
    return jeton


def enregistrer_jeton(jeton: str, permissions: str, chemin: Path = FICHIER_JETON) -> None:
    """Écrit le jeton de rafraîchissement, lisible par le seul utilisateur du Mac (0600)."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = chemin.with_name(chemin.name + ".tmp")
    descripteur = os.open(temporaire, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descripteur, "w", encoding="utf-8") as fichier:
        json.dump({"refresh_token": jeton, "scope": permissions}, fichier)
    os.replace(temporaire, chemin)
    os.chmod(chemin, 0o600)


# --- Autorisation (PKCE, redirection vers 127.0.0.1) ----------------------------------


@dataclass(frozen=True)
class Demande:
    url: str
    verificateur: str  # code_verifier, gardé pour l'échange du code
    etat: str  # state, comparé à la réponse
    redirection: str


def preparer_autorisation(client: Client, port: int) -> Demande:
    """Adresse à ouvrir dans le navigateur pour donner l'autorisation."""
    verificateur = secrets.token_urlsafe(64)  # 86 caractères, entre 43 et 128
    defi = base64.urlsafe_b64encode(hashlib.sha256(verificateur.encode("ascii")).digest())
    etat = secrets.token_urlsafe(24)
    redirection = f"http://127.0.0.1:{port}"
    parametres = {
        "client_id": client.identifiant,
        "redirect_uri": redirection,
        "response_type": "code",
        "scope": PERMISSION,
        "code_challenge": defi.decode("ascii").rstrip("="),
        "code_challenge_method": "S256",
        "state": etat,
    }
    url = f"{URL_AUTORISATION}?{urllib.parse.urlencode(parametres)}"
    return Demande(url, verificateur, etat, redirection)


def champs_echange(client: Client, demande: Demande, code: str) -> dict[str, str]:
    """Corps de la requête qui échange le code reçu contre les jetons."""
    return {
        "client_id": client.identifiant,
        "client_secret": client.secret,
        "code": code,
        "code_verifier": demande.verificateur,
        "grant_type": "authorization_code",
        "redirect_uri": demande.redirection,
    }


def champs_rafraichissement(client: Client, jeton: str) -> dict[str, str]:
    """Corps de la requête qui demande un nouveau jeton d'accès."""
    return {
        "client_id": client.identifiant,
        "client_secret": client.secret,
        "refresh_token": jeton,
        "grant_type": "refresh_token",
    }
