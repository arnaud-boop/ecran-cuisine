# ecran-cuisine

Écran tactile de comptoir pour la cuisine : agenda du jour, météo, prochains départs des
transports en commun, repas du soir et sa recette.

Ce dépôt est public. Il ne contient aucune donnée personnelle, aucune clé et aucun
jeton. Les réglages de la maison vont dans `local/`, ignoré par Git. Le carnet de bord
du projet est dans un dépôt privé séparé.

État : la page affiche l'heure, la météo, les prochains départs des transports en
commun avec l'état du trafic, le dîner du soir et l'agenda du jour. Un toucher sur la
météo ouvre son détail, un toucher sur les départs ouvre la vue Tram (5 départs par
sens, messages de perturbation, schéma de la ligne), un toucher sur le plat ouvre sa fiche, et le bouton "Menu de la
semaine" ouvre le menu. Le bouton "Ajouter aux courses" ajoute un article à la
prochaine liste de courses, "Radio" joue France Inter, FIP ou Mon petit France Inter
en direct, "Minuteur" lance jusqu'à quatre minuteurs (voir "Minuteurs"), "Chercher" ouvre
DuckDuckGo ou Duck.ai dans une seconde fenêtre, et "Éteindre l'écran" met l'écran en
veille (et arrête la radio). Tavla s'ouvre aussi comme une application, dans sa propre
fenêtre (voir "L'application Tavla").

## Lancer sur le Mac

Il faut Python 3.13 ou plus récent (python.org). Aucun paquet à installer.

1. Double-clic sur `lancer.command` dans le Finder.
2. Au premier lancement, le script crée `local/reglages.toml` à partir de
   `reglages.exemple.toml` et l'ouvre dans TextEdit. Remplace les valeurs inventées,
   enregistre, puis relance `lancer.command`.
3. La page s'ouvre dans Chrome : http://127.0.0.1:8765

Pour arrêter : Ctrl+C dans la fenêtre du Terminal.

Sans le lanceur : `python3 serveur.py`, puis ouvrir l'adresse affichée.

La page est en portrait et suit le soleil : apparence "jour" quand il est levé,
"nuit" quand il est couché, avec un fondu de 30 minutes. Les heures du lever et du
coucher sont calculées au point de la météo, sans service en ligne. Pour essayer,
ajouter à l'adresse :

- `?apparence=jour` ou `?apparence=nuit` : une apparence fixe ;
- `?apparence=passage` : des fondus d'une minute, en boucle ;
- `?sens=paysage` : la mise en page en paysage.

## L'application Tavla

`tavla.py` ouvre Tavla dans sa propre fenêtre, en paysage, et démarre le serveur avec elle
(D-045). La page est dessinée par WebKit sur le Mac et par WebView2, le moteur d'Edge,
sous Windows. Il faut le paquet pywebview, installé à part dans `local/python-tavla`
(versions et empreintes fixées dans `dependances-application.txt`). `serveur.py` et
`lancer.command` marchent toujours sans lui.

- Mac : double-clic sur `tavla.command`. Au premier lancement, il crée l'environnement
  Python dans `local/python-tavla` (une minute environ), puis ouvre Tavla dans une
  fenêtre normale, en 16:10. Pour essayer, dans le Terminal : `./tavla.command --sans-bord`
  (fenêtre sans bord), `./tavla.command --apparence passage` (fondus jour et nuit d'une
  minute).
- Windows : installer Python 3.13 depuis python.org, puis double-clic sur
  `installer-windows.cmd`, une fois. Il crée l'environnement dans `local\python-tavla`
  et le raccourci "Tavla" (menu Démarrer), avec son icône. Tavla s'ouvre alors en plein
  écran, sans bord. `installer-windows.cmd --demarrage` l'ouvre aussi à l'ouverture de
  session. Ni droits d'administrateur, ni réglage de Windows.
- Pour quitter : la croix (Mac), Alt+F4 (Windows), ou un appui long de 2 secondes sur
  "Éteindre", puis "Quitter". Un toucher court éteint l'écran, comme avant. Tout
  s'arrête : radio, recherche, minuteurs, serveur, fenêtre.
- Un second lancement remet devant la fenêtre déjà ouverte. Si un autre programme tient
  le port, une petite fenêtre le dit.
- Le journal est dans `local/tavla.log` (1 Mo au plus, l'ancien gardé une fois), et les
  réglages de la page (volume de la radio) dans `local/webview`.

## Minuteurs

La case "Minuteur" ouvre le panneau. Une durée toute prête (1, 2, 3, 4, 5, 6 min, 6 min 45,
8, 10 ou 15 min) lance le minuteur en un toucher. Ou bien on saisit le temps sur les
touches, avec les secondes, puis "Lancer" : les chiffres se rangent par la droite (1, 3, 0
donne 1 min 30 ; 9, 0 donne 90 secondes), jusqu'à 9 h 59 min 59 s. Un minuteur s'appelle
par sa durée ("1 min 30"), et "+ 1 min" change aussi son nom. Quatre minuteurs au plus, sans
pause. La barre montre le temps qui reste. À la fin, tout l'écran devient jaune et sonne,
avec l'heure du lancement : 3 minutes, puis un rappel chaque minute jusqu'à 15 minutes ;
l'écran reste jaune jusqu'au toucher. La radio se tait pendant la sonnerie, l'écran éteint
se rallume.

- Le serveur garde l'heure de fin : recharger la page ne perd rien. Quitter Tavla arrête
  les minuteurs.
- Tant qu'un minuteur tourne, la veille automatique est bloquée (Windows : écran et
  système ; Mac : `caffeinate`), et encore 16 minutes après la fin du dernier qui sonne.
  Ensuite, si personne n'est venu, la veille revient à la normale : l'écran reste jaune
  jusqu'au toucher. La veille demandée par le bouton d'alimentation n'est pas bloquée.
- Le son est fabriqué dans la page (`web/sons.js`), sans fichier. Trois sons sont
  proposés : les écouter sur `http://127.0.0.1:8765/sons.html`, et en choisir un autre
  que le premier avec `?son=2` ou `?son=3` dans l'adresse de la page.

## Chercher : le web et Claude (une fois)

La case "Chercher" ouvre une seconde fenêtre de Google Chrome par-dessus Tavla, sur
DuckDuckGo ("Le web") ou sur Duck.ai ("Claude"). Le serveur lance lui-même Chrome
(`/Applications/Google Chrome.app`), avec un profil à part dans `local/navigateur`,
ignoré par Git : il contient les cookies et les réglages des deux sites.

- La fenêtre se ferme avec sa croix. Elle se ferme aussi seule 60 minutes après son
  ouverture, quand on éteint l'écran, et quand le serveur s'arrête.
- Sur le Mac, garder Tavla dans une fenêtre normale : en plein écran, macOS ouvre la
  recherche sur un autre bureau.
- Une fois, pour que "Claude" ouvre bien Claude : toucher "Chercher", puis "Claude", et
  dans Duck.ai choisir "Settings & More > Settings > Default AI Model > Claude Haiku 5.5"
  et désactiver "Chat History". Le réglage reste dans le profil.
- Sous Windows, c'est Microsoft Edge, avec le même profil à part dans `local\navigateur`.

## Agenda Google (une fois)

1. Créer un client OAuth de type "Desktop app" en mode "Personal", avec le compte
   propriétaire de l'agenda, et activer l'API Google Calendar.
2. Ranger le fichier téléchargé ("Download JSON") sous `local/google-client.json`.
3. Dans l'application Terminal : `python3.13 autoriser_agenda.py`, puis autoriser
   l'accès dans le navigateur. Le jeton est écrit dans `local/google-jeton.json`.

L'écran demande une seule permission : voir les événements des agendas dont le compte
est propriétaire.

## Liste de courses (une fois)

1. Créer sur GitHub un dépôt privé pour la liste, puis un jeton "fine-grained" limité
   à ce seul dépôt (Contents en lecture et écriture).
2. Régler le dépôt dans `local/reglages.toml`, section `[courses]`.
3. Dans l'application Terminal : `python3.13 ranger_jeton_github.py`, puis coller le
   jeton dans la question posée. Il est écrit dans `local/github-jeton.txt`.

Le fichier de la liste a une ligne par article : `- 14/12/2026 : lait`.

Pour la préparation des menus, dans le Terminal :
`python3.13 courses_menus.py lire` affiche les articles, puis
`python3.13 courses_menus.py retirer` retire seulement les articles lus.

## Tests

    python3 -m unittest

Sous Windows, installer d'abord `tzdata`, la base des fuseaux horaires, que Windows n'a
pas (le Mac a la sienne) :

    python -m pip install --require-hashes -r dependances.txt

GitHub lance aussi tous les tests sous Windows, à chaque pull request et à chaque
fusion dans main (`.github/workflows/tests-windows.yml`).

## Organisation

- `serveur.py` : le serveur seul ; `tavla.py` : l'application, avec sa fenêtre.
- `ecran/` : réglages, serveur local, lecture des services.
- `web/` : la page (HTML, CSS et JavaScript, sans compilation).
- `icone/` : l'icône de Tavla (ICO pour Windows, PNG pour le Mac).
- `tests/` : tests `unittest`, sans accès au réseau et sans pywebview.
- `essais/` : essais réels sous Windows, lancés par GitHub (`essai-windows.yml`).
- `local/` : réglages, cache, journal, profil du navigateur et environnement Python de
  l'application, propres à cette machine et ignorés par Git.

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
- Agenda : API Google Calendar (événements du jour, occurrences des événements qui se
  répètent calculées par Google).
- Courses : API GitHub (contenu d'un fichier), avec relecture du `sha` avant chaque
  écriture.
- Radio : flux en direct de Radio France (MP3 du serveur icecast, HLS publié par
  Radio France en secours), pour une écoute privée.
- Pictogrammes météo : https://github.com/metno/weathericons, licence MIT, copyright
  (c) 2015-2017 Yr. Texte de la licence dans `web/meteo/LICENSE`.
- Police TID UI 1.2.0 (Ruter, Bakken & Bæck, 2020), dérivée d'Inter, téléchargée sur
  https://brand.ruter.no. Licence SIL Open Font License 1.1 : texte dans
  `web/polices/tid-ui/LICENSE.txt`, origine dans `web/polices/tid-ui/SOURCE.txt`.
