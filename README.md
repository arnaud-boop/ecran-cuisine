# ecran-cuisine

Écran tactile de comptoir pour la cuisine : agenda du jour, météo, prochains départs des
transports en commun, repas du soir et sa recette.

Ce dépôt est public. Il ne contient aucune donnée personnelle, aucune clé et aucun
jeton. Les réglages de la maison vont dans `local/`, ignoré par Git. Le carnet de bord
du projet est dans un dépôt privé séparé.

État : la page affiche l'heure, la météo, les prochains départs des transports en
commun et le dîner du soir. Un toucher sur le plat ouvre sa fiche, et le bouton "Menu
de la semaine" ouvre le menu. L'agenda arrive dans une étape suivante.

## Lancer sur le Mac

Il faut Python 3.13 ou plus récent (python.org). Aucun paquet à installer.

1. Double-clic sur `lancer.command` dans le Finder.
2. Au premier lancement, le script crée `local/reglages.toml` à partir de
   `reglages.exemple.toml` et l'ouvre dans TextEdit. Remplace les valeurs inventées,
   enregistre, puis relance `lancer.command`.
3. La page s'ouvre dans Chrome : http://127.0.0.1:8765

Pour arrêter : Ctrl+C dans la fenêtre du Terminal.

Sans le lanceur : `python3 serveur.py`, puis ouvrir l'adresse affichée.

## Tests

    python3 -m unittest

## Organisation

- `serveur.py` : point d'entrée.
- `ecran/` : réglages, serveur local, lecture des services.
- `web/` : la page (HTML, CSS et JavaScript, sans compilation).
- `tests/` : tests `unittest`, sans accès au réseau.
- `local/` : réglages et cache de cette machine, ignorés par Git.

Le serveur écoute seulement sur 127.0.0.1 et garde la dernière prévision reçue, qui
reste affichée si un service ne répond pas.

## Sources et licences

- Météo : Locationforecast 2.0 de MET Norway (https://api.met.no), données sous
  licence NLOD 2.0 et CC BY 4.0. Data from MET Norway.
- Départs : Journey Planner v3 d'Entur (https://developer.entur.no), données sous
  licence NLOD. Les arrêts se règlent dans `local/reglages.toml`, section
  `[transports]` : un arrêt par ligne.
- Repas : menu de la semaine (`content/index.md`) et fiches
  (`content/recettes/<slug>.md`) d'un dépôt GitHub public, lus en lecture seule sur
  raw.githubusercontent.com. Le dépôt et sa branche se règlent dans
  `local/reglages.toml`, section `[repas]`.
- Pictogrammes météo : https://github.com/metno/weathericons, licence MIT, copyright
  (c) 2015-2017 Yr. Texte de la licence dans `web/meteo/LICENSE`.
