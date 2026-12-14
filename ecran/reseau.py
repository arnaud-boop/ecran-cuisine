"""Requêtes HTTP vers les services, avec la seule bibliothèque standard."""

from __future__ import annotations

import gzip
import json
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field

DELAI_SECONDES = 15


@dataclass
class Reponse:
    statut: int
    entetes: dict[str, str] = field(default_factory=dict)
    corps: bytes = b""

    def entete(self, nom: str) -> str | None:
        """Valeur d'un en-tête, sans tenir compte des majuscules."""
        nom = nom.lower()
        for cle, valeur in self.entetes.items():
            if cle.lower() == nom:
                return valeur
        return None


def requete_get(url: str, entetes: dict[str, str], delai: float = DELAI_SECONDES) -> Reponse:
    """Envoie un GET et rend la réponse, même pour un code 3xx, 4xx ou 5xx.

    Les erreurs de réseau (pas de connexion, délai dépassé) lèvent OSError.
    Les redirections sont suivies par urllib. Le corps est décompressé s'il arrive en gzip.
    """
    return _envoyer(urllib.request.Request(url, headers=entetes, method="GET"), delai)


def requete_post_json(
    url: str, entetes: dict[str, str], donnees: object, delai: float = DELAI_SECONDES
) -> Reponse:
    """Envoie un POST avec un corps JSON. Mêmes règles que requete_get."""
    return requete_json("POST", url, entetes, donnees, delai)


def requete_json(
    methode: str, url: str, entetes: dict[str, str], donnees: object, delai: float = DELAI_SECONDES
) -> Reponse:
    """Envoie une requête (POST, PUT...) avec un corps JSON. Mêmes règles que requete_get."""
    corps = json.dumps(donnees).encode("utf-8")
    entetes = {**entetes, "Content-Type": "application/json"}
    return _envoyer(urllib.request.Request(url, data=corps, headers=entetes, method=methode), delai)


def requete_post_formulaire(
    url: str, entetes: dict[str, str], champs: dict[str, str], delai: float = DELAI_SECONDES
) -> Reponse:
    """Envoie un POST avec un corps de formulaire (application/x-www-form-urlencoded)."""
    corps = urllib.parse.urlencode(champs).encode("ascii")
    entetes = {**entetes, "Content-Type": "application/x-www-form-urlencoded"}
    return _envoyer(urllib.request.Request(url, data=corps, headers=entetes, method="POST"), delai)


def _envoyer(demande: urllib.request.Request, delai: float) -> Reponse:
    try:
        with urllib.request.urlopen(demande, timeout=delai) as reponse:
            statut = reponse.status
            brut = dict(reponse.headers.items())
            corps = reponse.read()
    except urllib.error.HTTPError as erreur:
        statut = erreur.code
        brut = dict(erreur.headers.items()) if erreur.headers else {}
        corps = erreur.read() or b""
    resultat = Reponse(statut, brut, corps)
    resultat.corps = decompresser(corps, resultat.entete("Content-Encoding"))
    return resultat


def decompresser(corps: bytes, encodage: str | None) -> bytes:
    """Décompresse un corps gzip ou deflate. Rend le corps tel quel sinon.

    Lève ValueError si le corps compressé est abîmé.
    """
    encodage = (encodage or "").strip().lower()
    if not corps:
        return corps
    try:
        if encodage == "gzip":
            return gzip.decompress(corps)
        if encodage == "deflate":
            return zlib.decompress(corps)
    except (OSError, EOFError, zlib.error) as erreur:
        raise ValueError(f"corps {encodage} illisible : {erreur}") from erreur
    return corps
