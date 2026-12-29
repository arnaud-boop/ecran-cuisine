"""Radio en direct : France Inter, FIP et Mon petit France Inter (D-032).

La page lit elle-même le flux avec une balise audio ; le serveur donne seulement la
liste des stations. Flux MP3 à 128 kbit/s du serveur icecast de Radio France, lus
partout sans bibliothèque. En secours, si le MP3 ne répond pas, la liste HLS que
Radio France publie pour les enceintes connectées. Adresses relevées et essayées
depuis Oslo le 14/12/2026 (recherche-2.md, section 2.1). Elles ne sont pas secrètes,
mais Radio France peut les changer sans préavis : elles sont toutes ici.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Station:
    identifiant: str
    nom: str
    genre: str  # sous le nom, dans le panneau Radio
    flux: str  # MP3, 128 kbit/s
    secours: str  # HLS (.m3u8), publié par Radio France


STATIONS = (
    Station(
        "franceinter",
        "France Inter",
        "Information, magazines",
        "https://icecast.radiofrance.fr/franceinter-midfi.mp3?id=radiofrance",
        "https://stream.radiofrance.fr/franceinter/franceinter.m3u8?id=radiofranceBose",
    ),
    Station(
        "fip",
        "FIP",
        "Musique",
        "https://icecast.radiofrance.fr/fip-midfi.mp3?id=radiofrance",
        "https://stream.radiofrance.fr/fip/fip.m3u8?id=radiofranceBose",
    ),
    Station(
        "monpetitfranceinter",
        "Mon petit France Inter",
        "Pour les enfants",
        "https://icecast.radiofrance.fr/monpetitfranceinter-midfi.mp3?id=radiofrance",
        "https://stream.radiofrance.fr/monpetitfranceinter/monpetitfranceinter.m3u8?id=radiofranceBose",
    ),
)


def stations_pour_la_page() -> dict:
    return {"stations": [asdict(station) for station in STATIONS]}
