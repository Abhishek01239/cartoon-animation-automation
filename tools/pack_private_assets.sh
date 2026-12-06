#!/usr/bin/env bash
# Lock the finished models from the private assets checkout (private_assets/) into
# assets/encrypted/ of this PUBLIC repo, one file per model, AES-256 with the ASSETS_KEY
# password. Nobody without the password can open them; the daily run unlocks them with
# tools/unpack_private_assets.sh. Only finished .blend files are packed (no sources, no sheets).
# A model is re-locked only when it changed (index.json keeps each one's sha256).
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ASSETS_KEY:?set ASSETS_KEY (the password, also saved as the ASSETS_KEY secret)}"
SRC="${1:-private_assets}"
OUT=assets/encrypted
mkdir -p "$OUT"
[ -f "$OUT/index.json" ] || echo '{}' > "$OUT/index.json"
changed=0
for f in "$SRC"/Characters/*/*.blend "$SRC"/Props/*/*.blend "$SRC"/Backgrounds/*/*.blend; do
  [ -f "$f" ] || continue
  rel="${f#"$SRC"/}"                                   # e.g. Characters/rosie/rosie.blend
  name="$(echo "$rel" | cut -d/ -f1-2 | tr / _).enc"   # e.g. Characters_rosie.enc
  sum=$(sha256sum "$f" | cut -d' ' -f1)
  old=$(python3 -c "import json,sys;print(json.load(open('$OUT/index.json')).get('$rel',{}).get('sha256',''))")
  if [ "$sum" = "$old" ] && [ -f "$OUT/$name" ]; then continue; fi
  tar -C "$SRC" -czf - "$rel" | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass env:ASSETS_KEY -out "$OUT/$name"
  python3 - "$OUT/index.json" "$rel" "$name" "$sum" <<'PY'
import json, sys
p, rel, name, s = sys.argv[1:]
d = json.load(open(p)); d[rel] = {"file": name, "sha256": s}
json.dump(dict(sorted(d.items())), open(p, "w"), indent=2); open(p, "a").write("\n")
PY
  echo "locked $rel -> $OUT/$name"; changed=$((changed + 1))
done
echo "$changed model(s) locked"
