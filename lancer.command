#!/bin/bash
# Lance l'écran de cuisine sur le Mac et ouvre la page dans Chrome.
# Double-clic dans le Finder, ou ./lancer.command dans l'application Terminal.
# Pour arrêter : Ctrl+C dans la fenêtre du Terminal, ou fermer la fenêtre.

cd "$(dirname "$0")" || exit 1

# Python 3.13 en priorité (la version du Raspberry Pi), sinon un python3 plus récent.
PYTHON=""
for candidat in python3.13 python3; do
  if command -v "$candidat" >/dev/null 2>&1 \
    && "$candidat" -c 'import sys; sys.exit(sys.version_info < (3, 13))' 2>/dev/null; then
    PYTHON="$candidat"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  echo "Python 3.13 ou plus récent est introuvable. Il s'installe depuis python.org."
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

exec "$PYTHON" serveur.py --ouvrir
