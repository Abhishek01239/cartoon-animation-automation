#!/usr/bin/env bash
# Unlock the models in assets/encrypted/ into private_assets/ with the ASSETS_KEY password.
# A model already there (from a working private repo checkout) is kept as it is.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ASSETS_KEY:?ASSETS_KEY secret not set}"
DEST="${1:-private_assets}"
mkdir -p "$DEST"
n=0
while IFS=$'\t' read -r rel name; do
  if [ -f "$DEST/$rel" ]; then continue; fi
  if ! openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:ASSETS_KEY -in "assets/encrypted/$name" | tar -C "$DEST" -xzf -; then
    echo "::error::could not unlock $name: is the ASSETS_KEY secret the right password?"; exit 1
  fi
  echo "unlocked $rel"; n=$((n + 1))
done < <(python3 -c "
import json
for rel, e in json.load(open('assets/encrypted/index.json')).items(): print(rel + '\t' + e['file'])")
echo "$n model(s) unlocked into $DEST/"
