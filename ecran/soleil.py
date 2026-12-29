"""Lever et coucher du soleil, calculés sur place, sans service en ligne (D-038).

La page passe à l'apparence "jour" au lever et à "nuit" au coucher. Le calcul suit les
formules de la NOAA (National Oceanic and Atmospheric Administration), "General Solar
Position Calculations" : déclinaison du soleil et équation du temps, puis l'angle
horaire où le centre du soleil est à 0,833° sous l'horizon (réfraction de l'air et
demi-diamètre du soleil). C'est la définition du lever et du coucher de MET Norway.
Précision attendue : environ une minute aux latitudes de la Norvège habitée.

Le point de calcul est celui de la météo (local/reglages.toml, section [meteo]).
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

FUSEAU = ZoneInfo("Europe/Oslo")
HAUTEUR_LEVER = -0.833  # degrés : hauteur du centre du soleil au lever et au coucher
AVANT = timedelta(hours=36)  # passages envoyés à la page : de 36 h avant...
APRES = timedelta(hours=48)  # ... à 48 h après maintenant


def _sin(degres: float) -> float:
    return math.sin(math.radians(degres))


def _cos(degres: float) -> float:
    return math.cos(math.radians(degres))


def _siecles_depuis_2000(moment: datetime) -> float:
    """Temps en siècles juliens depuis le 1er janvier 2000 à 12 h UTC."""
    jour_julien = moment.timestamp() / 86400 + 2440587.5
    return (jour_julien - 2451545.0) / 36525


def _declinaison_et_equation(moment: datetime) -> tuple[float, float]:
    """Déclinaison du soleil (degrés) et équation du temps (minutes) à un moment."""
    t = _siecles_depuis_2000(moment)
    longitude_moyenne = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360
    anomalie = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    excentricite = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    centre = (
        _sin(anomalie) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + _sin(2 * anomalie) * (0.019993 - 0.000101 * t)
        + _sin(3 * anomalie) * 0.000289
    )
    omega = 125.04 - 1934.136 * t
    longitude_apparente = longitude_moyenne + centre - 0.00569 - 0.00478 * _sin(omega)
    obliquite_moyenne = 23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
    obliquite = obliquite_moyenne + 0.00256 * _cos(omega)
    declinaison = math.degrees(math.asin(_sin(obliquite) * _sin(longitude_apparente)))
    y = math.tan(math.radians(obliquite / 2)) ** 2
    l0 = math.radians(longitude_moyenne)
    m = math.radians(anomalie)
    equation = 4 * math.degrees(
        y * math.sin(2 * l0)
        - 2 * excentricite * math.sin(m)
        + 4 * excentricite * y * math.sin(m) * math.cos(2 * l0)
        - 0.5 * y * y * math.sin(4 * l0)
        - 1.25 * excentricite * excentricite * math.sin(2 * m)
    )
    return declinaison, equation


def hauteur(moment: datetime, latitude: float, longitude: float) -> float:
    """Hauteur du centre du soleil au-dessus de l'horizon, en degrés, sans réfraction."""
    declinaison, equation = _declinaison_et_equation(moment)
    utc = moment.astimezone(timezone.utc)
    minutes = utc.hour * 60 + utc.minute + utc.second / 60
    temps_solaire = (minutes + equation + 4 * longitude) % 1440
    angle_horaire = temps_solaire / 4 - 180
    cosinus = _sin(latitude) * _sin(declinaison) + _cos(latitude) * _cos(declinaison) * _cos(angle_horaire)
    return 90 - math.degrees(math.acos(max(-1.0, min(1.0, cosinus))))


def _demi_arc(moment: datetime, latitude: float) -> float | None:
    """Angle horaire du lever (degrés) au moment donné ; None si le soleil ne passe
    pas l'horizon ce jour-là (nuit polaire ou soleil de minuit)."""
    declinaison, _ = _declinaison_et_equation(moment)
    cosinus = (_sin(HAUTEUR_LEVER) - _sin(latitude) * _sin(declinaison)) / (_cos(latitude) * _cos(declinaison))
    if not -1 <= cosinus <= 1:
        return None
    return math.degrees(math.acos(cosinus))


def lever_et_coucher(jour: date, latitude: float, longitude: float) -> tuple[datetime | None, datetime | None]:
    """Lever et coucher du soleil (UTC) pour le jour solaire de cette date.

    (None, None) si le soleil ne se lève pas ou ne se couche pas ce jour-là.
    """
    minuit = datetime(jour.year, jour.month, jour.day, tzinfo=timezone.utc)
    # Midi solaire : premier calcul à midi UTC, puis un second au midi trouvé.
    midi = minuit + timedelta(hours=12)
    for _ in range(2):
        _, equation = _declinaison_et_equation(midi)
        midi = minuit + timedelta(minutes=720 - 4 * longitude - equation)

    moments = []
    for signe in (-1, 1):
        # Premier calcul avec le soleil de midi, second avec celui du moment trouvé.
        moment = midi
        for _ in range(2):
            arc = _demi_arc(moment, latitude)
            if arc is None:
                return None, None
            _, equation = _declinaison_et_equation(moment)
            midi_local = minuit + timedelta(minutes=720 - 4 * longitude - equation)
            moment = midi_local + timedelta(minutes=signe * 4 * arc)
        moments.append(moment)
    return moments[0], moments[1]


def passages(maintenant: datetime, latitude: float, longitude: float) -> dict:
    """Pour la page : l'apparence au début de la fenêtre et les passages qui suivent.

    Chaque passage dit vers quelle apparence il va : "jour" au lever, "nuit" au
    coucher. La fenêtre va de 36 h avant à 48 h après maintenant.
    """
    debut = maintenant - AVANT
    fin = maintenant + APRES
    aujourd_hui = maintenant.astimezone(FUSEAU).date()
    trouves = []
    for ecart in range(-3, 4):
        lever, coucher = lever_et_coucher(aujourd_hui + timedelta(days=ecart), latitude, longitude)
        for moment, vers in ((lever, "jour"), (coucher, "nuit")):
            if moment is not None and debut <= moment <= fin:
                trouves.append((moment, vers))
    trouves.sort()
    au_debut = "jour" if hauteur(debut, latitude, longitude) > HAUTEUR_LEVER else "nuit"
    return {
        "etat": "ok",
        "au_debut": au_debut,
        "passages": [{"moment": moment.astimezone(FUSEAU).isoformat(), "vers": vers} for moment, vers in trouves],
    }


class Soleil:
    """Donne à la page les passages du jour à la nuit, pour le point de la météo."""

    def __init__(self, latitude: float, longitude: float, horloge: Callable[[], datetime] | None = None) -> None:
        self.latitude = latitude
        self.longitude = longitude
        self._horloge = horloge or (lambda: datetime.now(timezone.utc))

    def etat_pour_la_page(self) -> dict:
        return passages(self._horloge(), self.latitude, self.longitude)
