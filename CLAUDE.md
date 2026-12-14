# Écran de cuisine : règles pour Claude

Le projet : un écran tactile posé sur le comptoir de la cuisine. Il montre l'agenda du
jour de la famille, la météo, les prochains départs des transports en commun, et le
repas du soir avec sa recette. Depuis la recette, on ajoute les ingrédients manquants à
la liste de courses. D'abord un logiciel qui marche dans le navigateur du Mac, ensuite
le matériel.

## Organisation du projet

- Le projet a quatre fils de travail : Pilotage, Recherche logiciel, Logiciel et
  Matériel. Un autre fil ne s'ouvre que sur décision du Pilotage.
- Tout est piloté par le fil Pilotage. Il décide avec Arnaud, tient le carnet de bord
  et rédige les consignes des autres fils. Il ne code pas.
- Si tu n'es pas le fil Pilotage :
  - tu ne prends aucune décision et tu ne lances jamais l'étape suivante toi-même ;
  - tu fais seulement la tâche que le Pilotage t'a confiée ;
  - tes idées, questions et choix à faire vont au Pilotage, sous forme de suggestion ;
  - à la fin de ta tâche, tu rends compte au Pilotage, puis tu attends sa consigne.
- Si Arnaud te demande directement une décision ou l'étape suivante, rappelle-lui en
  une phrase que ça passe par le Pilotage, et propose de transmettre.
- Carnet de bord (dépôt privé, hors de ce dépôt) :
  `~/Documents/GitHub/ecran-cuisine-data/notes/` avec `decisions.md`, `plan.md` et
  `fonctionnalites.md`. Lis-le au début de chaque session. Seul le Pilotage le modifie.

## Règles du dépôt

- Ce dépôt est public : jamais de prénom, de photo, d'adresse, de lieu, de donnée
  personnelle, de clé, de jeton ni de lien secret (par exemple l'adresse privée d'un
  agenda). Tout fichier propre à la maison ou à la machine va dans `local/`, ignoré
  par Git.
- Une branche et une pull request par étape. Pas de commit sans la validation du
  Pilotage. Arnaud envoie sur GitHub et fusionne lui-même, avec GitHub Desktop.
- Le fil Logiciel modifie le code. Le fil Matériel ne modifie le dépôt que si le
  Pilotage le lui demande.
- Le moins de maintenance possible : pas d'abonnement payant à un service tiers sans
  décision du Pilotage.
- Code, commentaires et messages de commit en français. Pas de tiret long (em-dash).

## Travailler avec Arnaud

- Il répond en français. Quand il doit agir : petites étapes numérotées, l'application
  à utiliser, le texte exact à coller, le résultat attendu. Un petit groupe d'étapes
  à la fois, puis il dit ce qu'il voit.
- Ne jamais lui faire taper un secret (clé API, mot de passe) dans une commande ou dans
  le chat. Les commandes interactives se lancent dans l'application Terminal.
- Un exemple qu'il donne ("par exemple...") n'est pas une décision.

## Liens avec les autres projets

- Le repas du soir, les recettes et la liste de courses viennent du dépôt `cuisine`
  (site Quartz public, `~/Documents/GitHub/cuisine`) et de son dépôt privé
  `cuisine-data`. Ce projet lit ces dépôts. Il ne les modifie jamais sans décision du
  Pilotage et accord d'Arnaud.
