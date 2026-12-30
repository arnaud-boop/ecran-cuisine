"""Essai réel de la classe Edge, sur la machine Windows de GitHub (workflow essai-windows).

Lancement avec un profil neuf, instance retrouvée, arrêt propre (sans arrêt forcé), profil
gardé, puis relance avec le même profil. Affiche un résumé ; code 1 si un point manque.

    python essais/essai_edge.py
"""

import json
import logging
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ecran.recherche import EdgeWindows, ServiceRecherche, navigateur_du_systeme  # noqa: E402

OUVERT = {"ok": True, "etat": "ouvert", "fermeture_auto": True}


class Retenue(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, enregistrement: logging.LogRecord) -> None:
        self.messages.append(enregistrement.getMessage())


def main() -> int:
    retenue = Retenue()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger().addHandler(retenue)
    navigateur = navigateur_du_systeme()
    resume: dict = {"programme": str(getattr(navigateur, "programme", None))}
    if not isinstance(navigateur, EdgeWindows):
        print(json.dumps(resume, ensure_ascii=False, indent=1))
        print("Edge introuvable.")
        return 1

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as dossier:
        profil = Path(dossier) / "navigateur"
        service = ServiceRecherche(profil, navigateur, duree_s=600)

        debut = time.monotonic()
        resume["ouverture"] = service.ouvrir("web")
        resume["ouverture_s"] = round(time.monotonic() - debut, 1)
        time.sleep(6)
        instances = navigateur.instances(profil)
        resume["instances"] = instances
        resume["vivant"] = bool(instances) and navigateur.vivant(instances[0])

        service.fermer("essai")
        time.sleep(3)
        resume["arrete"] = bool(instances) and not navigateur.vivant(instances[0])
        resume["arret_force"] = any("arrêt forcé" in m or "ne s'est pas arrêté" in m for m in retenue.messages)
        resume["instances_apres"] = navigateur.instances(profil)

        preferences = profil / "Default" / "Preferences"
        resume["profil_garde"] = (profil / "Local State").is_file() and preferences.is_file()
        try:
            resume["exit_type"] = json.loads(preferences.read_text(encoding="utf-8")).get("profile", {}).get("exit_type")
        except (OSError, ValueError) as erreur:
            resume["exit_type"] = f"illisible : {erreur}"

        # Relance avec le même profil : Duck.ai, comme le second choix de "Chercher".
        resume["relance"] = service.ouvrir("claude")
        time.sleep(5)
        resume["instances_relance"] = navigateur.instances(profil)
        service.fermer("essai")
        time.sleep(3)
        resume["instances_fin"] = navigateur.instances(profil)

    points = {
        "ouverture": resume["ouverture"] == OUVERT,
        "instance retrouvée": len(instances) == 1 and resume["vivant"],
        "arrêt propre": resume["arrete"] and not resume["arret_force"] and not resume["instances_apres"],
        "profil gardé": resume["profil_garde"] and resume["exit_type"] in ("Normal", "SessionEnded"),
        "relance": resume["relance"] == OUVERT and len(resume["instances_relance"]) == 1 and not resume["instances_fin"],
    }
    resume["points"] = points
    print(json.dumps(resume, ensure_ascii=False, indent=1))
    return 0 if all(points.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
