"""Outils communs aux tests : fausses réponses de Met.no, fausse horloge et droits d'un jeton.

Les prévisions sont fabriquées ici, avec la forme de Locationforecast 2.0 compact
(observée le 14/12/2026) et des valeurs inventées.
"""

from __future__ import annotations

import json
import os
import stat
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ecran.reglages import ReglagesMeteo
from ecran.reseau import Reponse

REGLAGES_ESSAI = ReglagesMeteo(
    latitude=60.1234, longitude=11.5678, altitude=100, contact="essai@exemple.org"
)


def verifier_droits_du_jeton(test: unittest.TestCase, fichier: Path) -> None:
    """Le fichier d'un jeton n'est lisible que par son utilisateur.

    Sur le Mac et sous Linux : droits 0600. Windows ne garde de ces droits que "lecture
    seule" : là, le fichier doit rester modifiable, pour que le jeton suivant le remplace.
    Sous Windows, ce sont les droits du dossier, dont le fichier hérite, qui le protègent.
    """
    mode = stat.S_IMODE(os.stat(fichier).st_mode)
    if os.name == "nt":
        test.assertTrue(mode & stat.S_IWRITE, "le fichier du jeton est en lecture seule")
    else:
        test.assertEqual(mode, 0o600)


def utc(texte: str) -> datetime:
    """utc("2026-12-14 07:20") donne cette heure en UTC."""
    return datetime.fromisoformat(texte).replace(tzinfo=timezone.utc)


def date_http(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")


def point(
    moment: datetime,
    temperature: float,
    symbole: str = "cloudy",
    pluie_1h: float | None = 0.0,
    pluie_6h: float = 0.0,
    vent: float = 3.4,
) -> dict:
    """Un pas de temps. pluie_1h=None donne un point sans next_1_hours (partie 6-horaire)."""
    donnees: dict = {
        "instant": {"details": {"air_temperature": temperature, "wind_speed": vent}},
        "next_6_hours": {
            "summary": {"symbol_code": symbole},
            "details": {"precipitation_amount": pluie_6h},
        },
        "next_12_hours": {"summary": {"symbol_code": symbole}, "details": {}},
    }
    if pluie_1h is not None:
        donnees["next_1_hours"] = {
            "summary": {"symbol_code": symbole},
            "details": {"precipitation_amount": pluie_1h},
        }
    return {"time": moment.strftime("%Y-%m-%dT%H:%M:%SZ"), "data": donnees}


def prevision(points: list[dict], mise_a_jour: datetime | None = None) -> dict:
    meta: dict = {"units": {"air_temperature": "celsius", "precipitation_amount": "mm"}}
    if mise_a_jour is not None:
        meta["updated_at"] = mise_a_jour.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [11.5678, 60.1234, 100]},
        "properties": {"meta": meta, "timeseries": points},
    }


def prevision_type(debut: datetime, mise_a_jour: datetime | None = None) -> dict:
    """48 points horaires à partir de debut, puis deux points 6-horaires.

    Température : -10 °C au début, +0,5 °C par heure. Pluie : 0,5 mm par heure
    (3 mm par 6 heures). Pictogramme : clearsky_day aux heures paires, cloudy sinon.
    """
    points = [
        point(
            debut + timedelta(hours=i),
            temperature=-10 + i * 0.5,
            symbole="clearsky_day" if i % 2 == 0 else "cloudy",
            pluie_1h=0.5,
            pluie_6h=3.0,
        )
        for i in range(48)
    ]
    fin_horaire = debut + timedelta(hours=47)
    for heures in (5, 11):
        points.append(point(fin_horaire + timedelta(hours=heures), 0.0, "rain", None, 3.0))
    return prevision(points, mise_a_jour or debut)


def reponse_json(
    donnees: dict, statut: int = 200, expires: datetime | None = None, last_modified: str | None = None
) -> Reponse:
    entetes = {"Content-Type": "application/json"}
    if expires is not None:
        entetes["Expires"] = date_http(expires)
    if last_modified is not None:
        entetes["Last-Modified"] = last_modified
    return Reponse(statut, entetes, json.dumps(donnees).encode("utf-8"))


class Horloge:
    """Horloge que le test avance à la main."""

    def __init__(self, depart: datetime) -> None:
        self.moment = depart

    def __call__(self) -> datetime:
        return self.moment

    def avancer(self, **duree: float) -> None:
        self.moment += timedelta(**duree)


class FauxReseau:
    """Remplace requete_get : rend les réponses prévues, dans l'ordre, et garde les appels."""

    def __init__(self, *reponses: Reponse | Exception) -> None:
        self.reponses = list(reponses)
        self.appels: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, entetes: dict[str, str]) -> Reponse:
        self.appels.append((url, dict(entetes)))
        if not self.reponses:
            raise AssertionError("requête inattendue vers Met.no")
        reponse = self.reponses.pop(0)
        if isinstance(reponse, Exception):
            raise reponse
        return reponse


# --- Entur -----------------------------------------------------------------------------


def appel_entur(
    ligne: str,
    destination: str,
    attendu: str,
    prevu: str | None = None,
    temps_reel: bool = True,
    annule: bool = False,
    mode: str = "tram",
) -> dict:
    """Un départ (estimatedCall) comme Journey Planner v3 le renvoie (heures locales)."""
    return {
        "realtime": temps_reel,
        "cancellation": annule,
        "aimedDepartureTime": prevu or attendu,
        "expectedDepartureTime": attendu,
        "destinationDisplay": {"frontText": destination},
        "quay": {"id": "NSR:Quay:1"},
        "serviceJourney": {"line": {"publicCode": ligne, "transportMode": mode}},
    }


def reponse_entur(
    *arrets: dict | None, statut: int = 200, disponible: int = 1999, fin_quota: str | None = None
) -> Reponse:
    """Réponse avec un alias a0, a1... par arrêt. None : arrêt inconnu d'Entur."""
    donnees = {"data": {f"a{i}": arret for i, arret in enumerate(arrets)}}
    entetes = {
        "Content-Type": "application/json",
        "Rate-Limit-Allowed": "2000",
        "Rate-Limit-Available": str(disponible),
        "Rate-Limit-Range": "PT2M",
    }
    if fin_quota is not None:
        entetes["Rate-Limit-Expiry-Time"] = fin_quota
    return Reponse(statut, entetes, json.dumps(donnees).encode("utf-8"))


def arret_entur(nom: str, *appels: dict, identifiant: str = "NSR:StopPlace:1234") -> dict:
    return {"id": identifiant, "name": nom, "estimatedCalls": list(appels)}


class FauxEntur(FauxReseau):
    """Remplace requete_post_json : garde aussi le corps de chaque requête."""

    def __init__(self, *reponses: Reponse | Exception) -> None:
        super().__init__(*reponses)
        self.corps: list[object] = []

    def __call__(self, url: str, entetes: dict[str, str], donnees: object) -> Reponse:  # type: ignore[override]
        self.corps.append(donnees)
        return super().__call__(url, entetes)
