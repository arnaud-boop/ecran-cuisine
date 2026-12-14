"""Schéma de la ligne : où sont les trams qui arrivent à l'arrêt (D-033).

Ruter ne publie pas la position GPS de ses trams chez Entur (recherche-2.md, section
3.2). Mais pour chaque départ, Journey Planner donne la liste des arrêts du trajet,
avec l'heure réelle de départ (actualDepartureTime) des arrêts déjà passés. Le tram
est donc entre le dernier arrêt passé et le suivant. Un départ sans temps réel, ou
qui n'a pas encore quitté son terminus, n'a pas de position.

Le schéma suit l'ordre des arrêts du plus long trajet de la ligne. Un tram qui va
dans l'autre sens est placé entre les mêmes arrêts, avec une flèche vers le haut.

Quand le prochain tram d'un sens n'a pas encore quitté son terminus, il n'a pas de
position : le schéma affiche alors, au niveau du terminus, "Prochain départ de
<terminus> : HH:MM", avec l'heure de départ que donne Entur (D-033, complétée le
14/12/2026). C'est le cas presque toujours dans le sens où l'arrêt de l'écran est
juste après le terminus : ces trams n'ont de position qu'une minute ou deux.

L'arrêt de l'écran se reconnaît dans le trajet par son quai : l'identifiant de
l'arrêt réglé (par exemple l'arrêt qui regroupe tram et bus) peut différer de celui
de l'arrêt du tram dans le trajet (vu le 14/12/2026).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .reglages import Arret

FUSEAU = ZoneInfo("Europe/Oslo")
NB_DEPARTS_PARCOURS = 12  # environ une heure de départs dans chaque sens
DUREE_PARCOURS = timedelta(seconds=25)  # la vue Tram relit toutes les 30 secondes
DEPART_PASSE = timedelta(seconds=30)

CHAMPS_PARCOURS = """
    id
    name
    estimatedCalls(numberOfDepartures: $nombre, timeRange: 7200) {
      realtime
      expectedDepartureTime
      destinationDisplay { frontText }
      quay { id }
      serviceJourney {
        line { publicCode }
        estimatedCalls { quay { id stopPlace { id name } } expectedDepartureTime actualDepartureTime }
      }
    }"""


def construire_requete_parcours(arrets: tuple[Arret, ...]) -> dict:
    declarations = "".join(f"$id{i}: String!, " for i in range(len(arrets)))
    blocs = "".join(
        f"\n  a{i}: stopPlace(id: $id{i}) {{{CHAMPS_PARCOURS}\n  }}" for i in range(len(arrets))
    )
    requete = f"query Parcours({declarations}$nombre: Int!) {{{blocs}\n}}"
    variables: dict[str, object] = {f"id{i}": arret.id for i, arret in enumerate(arrets)}
    variables["nombre"] = NB_DEPARTS_PARCOURS
    return {"query": requete, "variables": variables}


@dataclass(frozen=True)
class Trajet:
    arret_id: str  # l'arrêt de l'écran
    arret_nom: str
    ligne: str
    destination: str
    attendu: datetime  # heure attendue à l'arrêt de l'écran
    temps_reel: bool
    quai: str  # quai de départ à l'arrêt de l'écran
    appels: tuple[tuple[str, str, bool, str], ...]  # (id de l'arrêt, nom, déjà quitté, quai)
    depart_terminus: datetime | None = None  # heure de départ attendue du premier arrêt


def lire_parcours(donnees: dict, arrets: tuple[Arret, ...]) -> list[Trajet]:
    """Trajets des prochains départs, avec leurs arrêts. Lève ValueError sans données."""
    data = donnees.get("data") if isinstance(donnees, dict) else None
    if not isinstance(data, dict):
        raise ValueError("réponse sans données")
    trajets = []
    for i, arret in enumerate(arrets):
        lieu = data.get(f"a{i}")
        if not isinstance(lieu, dict):
            continue
        nom = arret.nom or str(lieu.get("name") or arret.id)
        for appel in lieu.get("estimatedCalls") or []:
            try:
                voyage = appel["serviceJourney"]
                ligne = str(voyage["line"]["publicCode"])
                attendu = datetime.fromisoformat(appel["expectedDepartureTime"])
                quai = str(appel["quay"]["id"])
                appels = tuple(
                    (
                        str(etape["quay"]["stopPlace"]["id"]),
                        str(etape["quay"]["stopPlace"]["name"]),
                        bool(etape.get("actualDepartureTime")),
                        str(etape["quay"]["id"]),
                    )
                    for etape in voyage["estimatedCalls"]
                )
                destination = str((appel.get("destinationDisplay") or {}).get("frontText") or "?")
                premier = voyage["estimatedCalls"][0].get("expectedDepartureTime") if voyage["estimatedCalls"] else None
                depart_terminus = datetime.fromisoformat(premier) if isinstance(premier, str) else None
            except (KeyError, TypeError, ValueError):
                continue
            if attendu.tzinfo is None or (arret.lignes and ligne not in arret.lignes):
                continue
            trajets.append(
                Trajet(
                    arret.id, nom, ligne, destination, attendu, appel.get("realtime") is True, quai, appels,
                    depart_terminus if depart_terminus and depart_terminus.tzinfo else None,
                )
            )
    return trajets


def resumer_parcours(trajets: list[Trajet], maintenant: datetime) -> list[dict]:
    """Un schéma par arrêt et par ligne : les arrêts dans l'ordre, et les trams entre eux."""
    groupes: dict[tuple[str, str], list[Trajet]] = {}
    for trajet in trajets:
        if trajet.attendu >= maintenant - DEPART_PASSE:
            groupes.setdefault((trajet.arret_id, trajet.ligne), []).append(trajet)

    schemas = []
    for (arret_id, ligne), liste in groupes.items():
        modele = max(liste, key=lambda t: len(t.appels))  # le plus long trajet de la ligne
        rang = {}
        for position, (identifiant, _, _, _) in enumerate(modele.appels):
            rang.setdefault(identifiant, position)
        ici = None
        for trajet in liste:
            position = _position_ici(trajet)
            if position is not None and trajet.appels[position][0] in rang:
                ici = rang[trajet.appels[position][0]]
                break
        trams = []
        for trajet in sorted(liste, key=lambda t: t.attendu):
            place = _placer(trajet, rang)
            if place is None:
                continue
            avant, apres = place
            trams.append(
                {
                    "destination": trajet.destination,
                    "entre": sorted([avant, apres]),
                    "monte": apres < avant,  # le tram va vers le haut du schéma
                    "heure": trajet.attendu.astimezone(FUSEAU).isoformat(),
                }
            )
        schemas.append(
            {
                "arret": liste[0].arret_nom,
                "ligne": ligne,
                "arrets": [nom for _, nom, _, _ in modele.appels],
                "ici": ici,
                "trams": trams,
                "attentes": _attentes_au_terminus(liste, rang),
            }
        )
    return schemas


def _attentes_au_terminus(liste: list[Trajet], rang: dict[str, int]) -> list[dict]:
    """Pour chaque sens dont le prochain tram n'a pas quitté son terminus : son heure de départ."""
    prochains: dict[str, Trajet] = {}
    for trajet in sorted(liste, key=lambda t: t.attendu):
        prochains.setdefault(trajet.destination, trajet)
    attentes = []
    for trajet in prochains.values():
        if not trajet.appels or any(quitte for _, _, quitte, _ in trajet.appels) or trajet.depart_terminus is None:
            continue  # déjà parti (il a une position), ou heure de départ inconnue
        terminus_id, terminus_nom, _, _ = trajet.appels[0]
        if terminus_id not in rang:
            continue
        attentes.append(
            {
                "destination": trajet.destination,
                "terminus": terminus_nom,
                "rang": rang[terminus_id],
                "heure": trajet.depart_terminus.astimezone(FUSEAU).isoformat(),
            }
        )
    return attentes


def _position_ici(trajet: Trajet) -> int | None:
    """Place de l'arrêt de l'écran dans le trajet, reconnu par son quai."""
    return next((p for p, (_, _, _, quai) in enumerate(trajet.appels) if quai == trajet.quai), None)


def _placer(trajet: Trajet, rang: dict[str, int]) -> tuple[int, int] | None:
    """Rangs, dans le schéma, du dernier arrêt quitté et de l'arrêt suivant."""
    if not trajet.temps_reel:
        return None
    quittes = [position for position, (_, _, quitte, _) in enumerate(trajet.appels) if quitte]
    ici = _position_ici(trajet)
    if not quittes or ici is None:
        return None  # pas encore parti de son terminus, ou trajet sans l'arrêt de l'écran
    dernier = quittes[-1]
    if dernier >= ici:
        return None  # déjà passé à l'arrêt de l'écran
    avant = rang.get(trajet.appels[dernier][0])
    apres = rang.get(trajet.appels[dernier + 1][0])
    if avant is None or apres is None or avant == apres:
        return None
    return avant, apres
