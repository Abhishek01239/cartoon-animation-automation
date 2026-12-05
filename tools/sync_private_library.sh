#!/usr/bin/env bash
# Build everything waiting in the private repo's Inbox, name it from its look, and save:
#   models, check sheets, reports  -> the PRIVATE assets repo (private_assets/, a checkout)
#   names, roles, sizes (no models) -> this repo (config/cast.json, config/library.json, registry)
# Used by the private repo's "Build models" workflow (on every upload) and by the daily episode.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d private_assets/.git ] || { echo "::warning::private assets repo not checked out; nothing to import"; exit 0; }

export IMPORT_FAILED_FILE="$(mktemp -u)"
python3 tools/import_private_models.py
python3 scripts/character_profile.py || echo "::warning::naming from the models failed; placeholders kept for now"

push() {   # push with retries, rebasing on anything pushed meanwhile
  for i in 1 2 3 4; do git pull --rebase -q && git push -q && return 0; sleep $((i * 5)); done
  echo "::error::push failed"; return 1
}

# 1. private repo: finished models, check sheets, sources, Inbox (emptied, .error.txt notes)
(
  cd private_assets
  git config user.name "cartoon-studio-bot"; git config user.email "actions@users.noreply.github.com"
  for d in Characters Props Backgrounds Inbox; do [ -e "$d" ] && git add -A "$d"; done
  if ! git diff --cached --quiet; then
    git commit -q -m "Built models from the Inbox (automatic import)"; push
  fi
)

# 2. this public repo: names / roles / sizes only, never a model file
git config user.name "cartoon-automation"; git config user.email "automation@users.noreply.github.com"
git add config/cast.json config/library.json assets/metadata/registry.json
if git diff --cached --name-only | grep -iE '\.(blend[0-9]*|glb|gltf|fbx|obj|dae|zip|rar|7z|png)$'; then
  echo "::error::refusing to commit model files to the public repo"; exit 1
fi
if ! git diff --cached --quiet; then
  git commit -q -m "Library: new characters, props and backgrounds (models in the private repo)"; push
fi

# A model that failed to build stays in the Inbox with <name>.error.txt; with STRICT=1 (the private
# repo's Build models workflow) the run turns red so it is noticed.
if [ -s "$IMPORT_FAILED_FILE" ]; then
  echo "::error::$(cat "$IMPORT_FAILED_FILE") model(s) failed to build: see the .error.txt next to each in the private repo's Inbox"
  [ "${STRICT:-0}" = "1" ] && exit 1
fi
exit 0
