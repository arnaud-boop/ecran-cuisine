"""Minuteurs de Tavla (étape 4o, D-048 à D-050).

Lancés depuis la case "Minuteur" de la barre, jamais depuis une recette : un temps saisi à
la main, avec les secondes, ou une durée toute prête. Sans nom : un minuteur s'appelle par
sa durée ("1 min 30"), et "+ 1 min" change aussi son nom. Quatre au plus, sans pause. Le
serveur garde l'heure de fin de chacun, pas un compteur : recharger la page ne perd rien et
ne décale pas la sonnerie. Il garde aussi l'heure du lancement ("Lancé à" à la sonnerie).

Un minuteur sonne quand son heure de fin est passée, et jusqu'à ce qu'on l'arrête. Un fil
surveille les heures de fin : à la sonnerie, il appelle a_la_sonnerie (rallumer l'écran,
ramener Tavla devant la fenêtre de Chercher), même si la page est cachée ou ralentie. Il
empêche aussi la veille automatique (eveil.py) tant qu'un minuteur tourne, et jusqu'à 16
minutes après la fin du dernier qui sonne : le dernier rappel sonne à 15 minutes. Ensuite,
si personne n'est venu, la veille revient à la normale (sur batterie, l'appareil ne reste
pas allumé sans limite). L'écran reste jaune et le minuteur reste dans la liste.

Quitter Tavla arrête les minuteurs : rien n'est écrit sur le disque.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .eveil import EveilSans

# Cinq chiffres au plus dans la saisie (H MM SS) : 9 h 99 min 99 s, le plus grand temps qu'on
# puisse taper. "90" se lit 90 secondes : 1 min 30.
SECONDES_MAXIMUM = 9 * 3600 + 99 * 60 + 99
AJOUTS_MIN = (1, 5)  # "+ 1 min" dans le panneau et à la sonnerie, "+ 5 min" à la sonnerie
NOMBRE_MAXIMUM = 4
REMETTRE_S = 10  # "Remettre" reste ce temps après "Arrêter"
VEILLE_APRES_SONNERIE_S = 16 * 60  # veille encore bloquée ce temps après une heure de fin
ATTENTE_MAXIMUM_S = 30.0  # le fil revérifie au moins ce souvent (heure de la machine changée)

MESSAGE_PLEIN = "Quatre minuteurs au plus : arrêtes-en un d'abord."
MESSAGE_DISPARU = "Ce minuteur n'existe plus."
MESSAGE_TROP_TARD = "Trop tard pour le remettre."

journal = logging.getLogger(__name__)


def libelle_duree(secondes: int) -> str:
    """Le nom d'un minuteur, avec des espaces insécables : "45 s", "1 min 30", "12 min",
    "1 h 45". À partir d'une heure, les secondes comptent mais ne s'écrivent pas."""
    heures, reste = divmod(secondes, 3600)
    minutes, secondes = divmod(reste, 60)
    if heures:
        return f"{heures}\u00a0h" + (f"\u00a0{minutes:02d}" if minutes else "")
    if minutes:
        return f"{minutes}\u00a0min" + (f"\u00a0{secondes:02d}" if secondes else "")
    return f"{secondes}\u00a0s"


def _entier(valeur: object, permis: Iterable[int] | None = None) -> int:
    if not isinstance(valeur, int) or isinstance(valeur, bool):
        raise ValueError(valeur)
    if permis is not None and valeur not in permis:
        raise ValueError(valeur)
    return valeur


@dataclass
class Minuteur:
    id: int
    secondes: int  # sa durée, qui fait son nom : le temps lancé, plus les ajouts
    debut: float  # heure du lancement, en secondes depuis 1970 comme time.time()
    fin: float
    signale: bool = False  # a_la_sonnerie déjà appelé pour cette heure de fin


@dataclass
class Arrete:
    minuteur: Minuteur
    jusqua: float


class ServiceMinuteurs:
    def __init__(
        self,
        eveil=None,
        a_la_sonnerie: Iterable[Callable[[], object]] = (),
        horloge: Callable[[], float] = time.time,
    ) -> None:
        self._eveil = eveil or EveilSans()
        self.a_la_sonnerie: list[Callable[[], object]] = list(a_la_sonnerie)
        self._horloge = horloge
        self._condition = threading.Condition()
        self._minuteurs: list[Minuteur] = []
        self._arretes: list[Arrete] = []
        self._numeros = itertools.count(1)
        self._change = False
        self._fin_du_fil = False
        self._fil: threading.Thread | None = None

    # -- Pour la page --

    def etat(self) -> dict:
        with self._condition:
            return self._etat(self._horloge())

    def lancer(self, secondes: object) -> dict:
        """Lève ValueError pour autre chose qu'un nombre entier de 1 à SECONDES_MAXIMUM."""
        secondes = _entier(secondes, range(1, SECONDES_MAXIMUM + 1))
        with self._condition:
            maintenant = self._horloge()
            self._purger(maintenant)
            if len(self._minuteurs) >= NOMBRE_MAXIMUM:
                return self._refus(maintenant, MESSAGE_PLEIN)
            self._minuteurs.append(Minuteur(next(self._numeros), secondes, maintenant, maintenant + secondes))
            journal.info("Minuteur lancé : %d s.", secondes)
            return self._changement(maintenant)

    def ajouter(self, identifiant: object, minutes: object) -> dict:
        """Dans le panneau, l'ajout s'ajoute à l'heure de fin. À la sonnerie (heure de fin
        passée), il repart de maintenant. Dans les deux cas, il s'ajoute au nom ("10 min"
        devient "11 min") ; l'heure du lancement ne change pas."""
        identifiant = _entier(identifiant)
        minutes = _entier(minutes, AJOUTS_MIN)
        with self._condition:
            maintenant = self._horloge()
            minuteur = self._trouver(identifiant)
            if minuteur is None:
                return self._refus(maintenant, MESSAGE_DISPARU)
            minuteur.fin = max(minuteur.fin, maintenant) + minutes * 60
            minuteur.secondes += minutes * 60
            minuteur.signale = False
            return self._changement(maintenant)

    def arreter_minuteur(self, identifiant: object) -> dict:
        """"Arrêter" du panneau : "Remettre" reste possible pendant REMETTRE_S secondes."""
        identifiant = _entier(identifiant)
        with self._condition:
            maintenant = self._horloge()
            minuteur = self._trouver(identifiant)
            if minuteur is None:
                return self._refus(maintenant, MESSAGE_DISPARU)
            self._minuteurs.remove(minuteur)
            self._arretes.append(Arrete(minuteur, maintenant + REMETTRE_S))
            return self._changement(maintenant)

    def remettre(self, identifiant: object) -> dict:
        identifiant = _entier(identifiant)
        with self._condition:
            maintenant = self._horloge()
            self._purger(maintenant)
            arrete = next((a for a in self._arretes if a.minuteur.id == identifiant), None)
            if arrete is None:
                return self._refus(maintenant, MESSAGE_TROP_TARD)
            if len(self._minuteurs) >= NOMBRE_MAXIMUM:
                return self._refus(maintenant, MESSAGE_PLEIN)
            self._arretes.remove(arrete)
            arrete.minuteur.signale = False
            self._minuteurs.append(arrete.minuteur)
            return self._changement(maintenant)

    def arreter_sonnerie(self, identifiants: object) -> dict:
        """"Arrêter" de la sonnerie : arrête ceux de la liste qui sonnent, sans "Remettre".
        La page envoie ceux qu'elle montre : rien d'autre ne s'arrête."""
        if not isinstance(identifiants, list) or len(identifiants) > 2 * NOMBRE_MAXIMUM:
            raise ValueError(identifiants)
        choisis = {_entier(i) for i in identifiants}
        with self._condition:
            maintenant = self._horloge()
            self._minuteurs = [m for m in self._minuteurs if not (m.id in choisis and m.fin <= maintenant)]
            return self._changement(maintenant)

    # -- Le fil --

    def demarrer(self) -> None:
        with self._condition:
            if self._fil is not None:
                return
            self._fin_du_fil = False
            self._fil = threading.Thread(target=self._boucle, name="minuteurs", daemon=True)
            self._fil.start()

    def arreter(self) -> None:
        """Arrête le fil, qui remet la veille à la normale avant de finir."""
        with self._condition:
            fil, self._fil = self._fil, None
            self._fin_du_fil = True
            self._condition.notify_all()
        if fil is not None:
            fil.join(timeout=5)

    def verifier(self) -> float | None:
        """Un passage du fil : sonnerie, fin des "Remettre", veille. Rend le nombre de
        secondes jusqu'au prochain changement attendu (une heure de fin, la fin d'un
        "Remettre", la fin des 16 minutes après une sonnerie), ou None s'il n'y en a pas : le
        fil se réveille à ce moment-là."""
        with self._condition:
            maintenant = self._horloge()
            self._purger(maintenant)
            nouveaux = [m for m in self._minuteurs if m.fin <= maintenant and not m.signale]
            for minuteur in nouveaux:
                minuteur.signale = True
                journal.info("Minuteur fini : %d s.", minuteur.secondes)
            # Bloquée tant qu'un minuteur tourne, puis 16 minutes après sa fin.
            actif = any(maintenant < m.fin + VEILLE_APRES_SONNERIE_S for m in self._minuteurs)
            prochains = [m.fin if m.fin > maintenant else m.fin + VEILLE_APRES_SONNERIE_S
                         for m in self._minuteurs if maintenant < m.fin + VEILLE_APRES_SONNERIE_S]
            prochains += [a.jusqua for a in self._arretes]
            delai = min(prochains) - maintenant if prochains else None
        self._eveil.regler(actif)
        if nouveaux:
            for appel in self.a_la_sonnerie:
                try:
                    appel()
                except Exception:  # une fenêtre absente ne doit pas arrêter le fil
                    journal.exception("Erreur à la sonnerie d'un minuteur.")
        return delai

    def _boucle(self) -> None:
        try:
            while True:
                delai = self.verifier()
                with self._condition:
                    if self._fin_du_fil:
                        return
                    if not self._change:
                        attente = ATTENTE_MAXIMUM_S if delai is None else min(max(delai, 0.05), ATTENTE_MAXIMUM_S)
                        self._condition.wait(attente)
                    self._change = False
                    if self._fin_du_fil:
                        return
        finally:
            self._eveil.regler(False)

    # -- Le détail (verrou pris) --

    def _trouver(self, identifiant: int) -> Minuteur | None:
        return next((m for m in self._minuteurs if m.id == identifiant), None)

    def _purger(self, maintenant: float) -> None:
        self._arretes = [a for a in self._arretes if a.jusqua > maintenant]

    def _changement(self, maintenant: float) -> dict:
        self._change = True
        self._condition.notify_all()
        return {**self._etat(maintenant), "ok": True}

    def _refus(self, maintenant: float, message: str) -> dict:
        return {**self._etat(maintenant), "ok": False, "message": message}

    def _etat(self, maintenant: float) -> dict:
        self._purger(maintenant)
        en_ordre = sorted(self._minuteurs, key=lambda m: (m.fin, m.id))
        return {
            "maintenant": round(maintenant * 1000),
            "maximum": NOMBRE_MAXIMUM,
            "minuteurs": [
                {
                    "id": m.id,
                    "nom": libelle_duree(m.secondes),
                    "fin": round(m.fin * 1000),
                    "debut": round(m.debut * 1000),
                    "sonne": m.fin <= maintenant,
                }
                for m in en_ordre
            ],
            # "fin" : la ligne arrêtée reste à sa place dans la liste du panneau.
            "arretes": [
                {"id": a.minuteur.id, "nom": libelle_duree(a.minuteur.secondes), "fin": round(a.minuteur.fin * 1000),
                 "jusqua": round(a.jusqua * 1000)}
                for a in self._arretes
            ],
        }
