#!/bin/bash
# Ouvre Tavla, l'application (D-045), sur le Mac. Double-clic dans le Finder.
# Au premier lancement, crée l'environnement Python dans local/python-tavla et y installe
# pywebview (dependances-application.txt) : rien ne change dans le Python du Mac.
# Pour fermer Tavla : sa croix, Cmd+Q, ou un appui long sur "Éteindre", puis "Quitter".

cd "$(dirname "$0")" || exit 1

# Python 3.13, comme pour lancer.command (les empreintes des paquets sont celles de 3.13).
PYTHON=""
for candidat in python3.13 python3; do
  if command -v "$candidat" >/dev/null 2>&1 \
    && "$candidat" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 13))' 2>/dev/null; then
    PYTHON="$candidat"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  echo "Python 3.13 est introuvable. Il s'installe depuis python.org."
  exit 1
fi

# Premier lancement : copie de l'exemple de réglages, à compléter.
if [ ! -f local/reglages.toml ]; then
  mkdir -p local
  cp reglages.exemple.toml local/reglages.toml
  echo "J'ai créé local/reglages.toml à partir de l'exemple."
  echo "Remplace les valeurs inventées (coordonnées, contact), enregistre, puis relance."
  open -e local/reglages.toml
  exit 0
fi

# L'environnement de l'application : créé une fois, mis à jour si la liste des paquets change.
ENVIRONNEMENT=local/python-tavla
if [ ! -x "$ENVIRONNEMENT/bin/python" ] \
  || [ dependances-application.txt -nt "$ENVIRONNEMENT/.installe" ] \
  || [ dependances.txt -nt "$ENVIRONNEMENT/.installe" ]; then
  echo "Préparation de Tavla : environnement Python dans $ENVIRONNEMENT (une minute environ)."
  if [ ! -x "$ENVIRONNEMENT/bin/python" ]; then
    "$PYTHON" -m venv "$ENVIRONNEMENT" || exit 1
  fi
  if ! "$ENVIRONNEMENT/bin/python" -m pip install --disable-pip-version-check --require-hashes \
    -r dependances.txt -r dependances-application.txt; then
    echo "L'installation de pywebview a échoué : le message ci-dessus dit pourquoi."
    exit 1
  fi
  touch "$ENVIRONNEMENT/.installe"
fi

exec "$ENVIRONNEMENT/bin/python" tavla.py "$@"
