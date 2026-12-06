#!/usr/bin/env python3
"""Give every new character a name, role and personality that fit its 3D model.

The Add character workflow builds an uploaded model and adds it to the cast. When
nobody typed a name or role it gets placeholders (name from the id, role "a friend of
the family"). Before the next story is written this step looks at the character as
built (its 4-view check sheet in the private assets repo, plus the facts in its build
report) and asks a Groq vision model who this character is: an original name, age,
role in the family series, personality, voice and height that match how it looks.
The answer is saved in config/cast.json once, so the character keeps its name in
every episode.

Props and backgrounds from the Inbox (config/library.json) are profiled the same way: a short
name and description, and for props their real height and whether a child can carry one.

Run: python3 scripts/character_profile.py   (needs GROQ_API_KEY; private_assets/ checked out)
"""
from __future__ import annotations
import base64, json, os, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAST_PATH = Path(os.environ.get("CAST_FILE") or ROOT / "config" / "cast.json")
PRIVATE = Path(os.environ.get("PRIVATE_ASSETS_DIR", ROOT / "private_assets"))
ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
MODELS_ENDPOINT = "https://api.groq.com/openai/v1/models"
# Tried when the account's model list can't be read. Groq retires models often, so the list the
# key can actually use (GET /models) is read first and vision models are picked from it.
VISION_MODELS = ["meta-llama/llama-4-scout-17b-16e-instruct", "meta-llama/llama-4-maverick-17b-128e-instruct"]
VISION_HINTS = ("vision", "llama-4", "scout", "maverick", "-vl", "vl-", "llava", "pixtral", "gemma-3")
NOT_CHAT = ("whisper", "tts", "guard", "playai", "orpheus", "distil", "embed", "safeguard", "compound")
_MODELS: list[str] | None = None
VOICES = ["boy", "boy2", "little_boy", "girl", "girl2", "elder", "narrator", "villain", "monster", "ghost", "animal"]
PLACEHOLDER_ROLE = "a friend of the family"      # what the build writes when no role was typed


def log(msg: str) -> None:
    print(f"[profile] {msg}", flush=True)


def needs_profile(c: dict) -> bool:
    """True for a character the build added with placeholder name and role."""
    if c.get("profiled_from"):
        return False
    if c.get("auto_profile"):
        return True
    return c.get("role") == PLACEHOLDER_ROLE and c.get("name") == c["id"].replace("_", " ").title()


def model_facts(cid: str) -> tuple[dict, Path | None]:
    """Build report facts and the check sheet image for a character, if present."""
    folder = PRIVATE / "Characters" / cid
    facts: dict = {"id": cid}
    rep_path = folder / f"{cid}_report.json"
    if rep_path.is_file():
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        checks = rep.get("checks", {})
        facts.update({
            "uploaded_file_name": rep.get("source"),
            "rig": rep.get("pipeline"),
            "face": rep.get("face"),
            "face_channels": len(checks.get("face_channels", [])),
            "body_parts": checks.get("parts"),
            # Rig units: legs are scaled to the reference rig, so a large value means a big head/body
            # relative to the legs (cartoon child proportions), a small one an adult build.
            "height_over_leg_ratio": round(float(checks.get("rig_height", 0)) / 0.70, 2) if checks.get("rig_height") else None,
        })
    sheet = folder / f"{cid}_check.png"
    return facts, (sheet if sheet.is_file() else None)


def _image_data_url(png: Path) -> str | None:
    """Check sheet as a JPEG data URL small enough for the vision API (<4 MB)."""
    with tempfile.TemporaryDirectory() as td:
        jpg = Path(td) / "sheet.jpg"
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(png), "-vf", "scale='min(1280,iw)':-2",
                            "-q:v", "4", str(jpg)], check=True, timeout=60)
            data = jpg.read_bytes()
        except Exception as exc:  # no ffmpeg: send the PNG if it is small enough
            log(f"jpeg conversion failed ({exc}); trying the PNG")
            data = png.read_bytes()
            if len(data) > 3_000_000:
                return None
            return "data:image/png;base64," + base64.b64encode(data).decode()
    return "data:image/jpeg;base64," + base64.b64encode(data).decode()


def _prompt(facts: dict, cast: dict) -> str:
    pet = cast.get("pet")
    taken = [c["name"] for c in cast["characters"] if c["id"] != facts["id"]] + ([pet["name"]] if pet else [])
    series = cast["series"]
    family = "\n".join(f"- {c['name']} ({c['role']}, age {c['age']})" for c in cast["characters"]
                       if c["id"] != facts["id"] and not needs_profile(c))
    return (
        f"You are the casting director of the original family 3D cartoon series '{series['title']}' "
        f"({series['audience']}). A new 3D character model has joined the show. The image shows it from four "
        "sides. Decide who this character is from how it LOOKS and its body structure: apparent age (child, "
        "teen, adult, elderly), body build, clothes, hair, colours, accessories, and the facts below.\n"
        f"Model facts: {json.dumps(facts)}\n"
        f"Existing cast:\n{family or '- (nobody yet: this is the first character)'}\n"
        + (f"- {pet['name']} ({pet['role']})\n" if pet else "") +
        "Give the character an ORIGINAL first name (short, easy for kids in the US/UK/Canada/Australia; never a "
        f"famous cartoon or film character's name; not one of: {', '.join(taken)}), a role that connects them to "
        "the existing cast (a friend, neighbour, classmate, relative, teacher, shopkeeper...), and a kid-friendly "
        "personality in one or two sentences that suits their look. Choose the voice from: "
        f"{', '.join(VOICES[:6])} (boy = young male, girl = young female, girl2 = teen/young woman, "
        "elder = older adult, narrator = adult). Height in metres matching the apparent age.\n"
        'Return JSON only: {"name": str, "age": int, "role": str, "personality": str, "voice": str, '
        '"height_m": float, "looks": "one sentence describing what you see"}'
    )


def available_models() -> list[str] | None:
    """Model ids this GROQ_API_KEY can use (None when the list can't be read)."""
    global _MODELS
    if _MODELS is None:
        try:
            import requests
            r = requests.get(MODELS_ENDPOINT, timeout=30,
                             headers={"Authorization": f"Bearer {os.environ.get('GROQ_API_KEY', '')}"})
            r.raise_for_status()
            _MODELS = sorted(m["id"] for m in r.json().get("data", []) if m.get("active", True))
            log(f"Groq models for this key: {', '.join(_MODELS)}")
        except Exception as exc:
            log(f"could not list Groq models ({exc}); using the built-in names")
            _MODELS = []
    return _MODELS or None


def vision_models() -> list[str]:
    """Models that can look at the check sheet: GROQ_VISION_MODEL, else the account's vision models."""
    own = [os.environ["GROQ_VISION_MODEL"]] if os.environ.get("GROQ_VISION_MODEL") else []
    have = available_models()
    if have is None:
        return own + VISION_MODELS
    return own + [m for m in have if any(h in m.lower() for h in VISION_HINTS) and not any(x in m.lower() for x in NOT_CHAT)]


def text_model() -> str:
    """The story model (GROQ_MODEL or config/settings.json), or any chat model the key has."""
    want = os.environ.get("GROQ_MODEL") or ""
    if not want:
        try:
            want = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8")).get("groq", {}).get("model", "")
        except Exception:
            want = ""
    want = want or "openai/gpt-oss-120b"
    have = available_models()
    if have is None or want in have:
        return want
    chat = [m for m in have if not any(x in m.lower() for x in NOT_CHAT)]
    return next((m for m in chat if "gpt-oss-120b" in m), next((m for m in chat if "llama" in m or "gpt" in m), chat[0] if chat else want))


def _groq(messages: list, model: str) -> dict:
    import requests
    key = os.environ.get("GROQ_API_KEY", "")
    if not key:
        raise RuntimeError("GROQ_API_KEY is not set")
    r = requests.post(ENDPOINT, timeout=120, headers={"Authorization": f"Bearer {key}"},
                      json={"model": model, "messages": messages, "temperature": 0.7, "max_tokens": 600,
                            "response_format": {"type": "json_object"}})
    if r.status_code >= 400:
        raise RuntimeError(f"Groq {model} HTTP {r.status_code}: {r.text[:300]}")
    text = r.json()["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


def asset_prompt(kind: str, entry: dict, report: dict) -> str:
    facts = {"id": entry["id"], "uploaded_file_name": report.get("source"), **{
        k: v for k, v in report.get("checks", {}).items() if k in ("interior", "size_m")}}
    dims = report.get("checks", {}).get("dimensions_m")
    if dims:
        facts["measured_size_m"] = {"width": dims[0], "length": dims[1], "height": dims[2]}
    if report.get("checks", {}).get("vehicle"):
        facts["structure"] = f"a vehicle with {len(report['checks'].get('wheels', []))} separate wheels"
    if kind == "props":
        return ("You catalogue 3D props for a family cartoon. The image shows one prop from three sides "
                f"(its model units may be wrong, so judge size from what it is). Facts: {json.dumps(facts)}\n"
                "Return JSON only: {\"name\": short everyday name (2-3 words, lowercase), \"description\": one "
                "sentence a story writer can use, \"height_m\": its real height in metres, \"pickable\": true if a "
                "child can carry it in one hand}")
    return ("You catalogue 3D sets for a family cartoon. The image shows a set from the story camera (a grey "
            f"1.2 m figure stands where characters walk), a closer view and a top view. Facts: {json.dumps(facts)}\n"
            "Return JSON only: {\"name\": short place name (2-4 words, lowercase), \"description\": one sentence "
            "describing the place for a story writer, \"outdoor\": true or false}")


def ask_asset(prompt: str, sheet: Path | None) -> dict:
    url = _image_data_url(sheet) if sheet else None
    if url:
        for model in vision_models():
            try:
                out = _groq([{"role": "user", "content": [{"type": "text", "text": prompt},
                                                          {"type": "image_url", "image_url": {"url": url}}]}], model)
                out["_from"] = f"check sheet ({model})"
                return out
            except Exception as exc:
                log(f"vision model failed: {exc}")
    out = _groq([{"role": "user", "content": prompt + "\n(No image is available: decide from the facts and file "
                   "name only. Never mention colours or details you cannot know.)"}], text_model())
    out["_from"] = "file name and measurements"
    return out


def clean_asset(kind: str, ans: dict, entry: dict) -> dict:
    name = re.sub(r"[^a-z0-9' -]", "", str(ans.get("name") or "").lower()).strip()[:40] or entry["id"].replace("_", " ")
    out = {"name": name, "description": str(ans.get("description") or name).strip()[:200],
           "profiled_from": ans.get("_from", "")}
    if kind == "props":
        h = float(ans.get("height_m") or 0) or 0.5
        built = float(entry.get("built_height") or 0)
        if not str(ans.get("_from", "")).startswith("check sheet") and 0.05 <= built <= 12:
            h = built                         # nobody looked at it: trust the model's own measured size
        out["height_m"] = round(max(0.03, min(12.0, h)), 2)
        out["pickable"] = bool(ans.get("pickable")) and out["height_m"] <= 0.6
    else:
        out["outdoor"] = bool(ans.get("outdoor")) if "outdoor" in ans else not entry.get("interior", False)
        # the story writer reads this to know which places are rooms (stories move between them)
        desc = re.sub(r"^(INDOORS|OUTDOORS):\s*", "", out["description"])
        out["description"] = ("OUTDOORS: " if out["outdoor"] else "INDOORS: ") + desc
    return out


def profile_library() -> list[str]:
    """Name and describe new props / backgrounds; returns the ids changed."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import library
    data = library.load()
    changed = []
    for kind, folder in (("props", "Props"), ("backgrounds", "Backgrounds")):
        for aid, entry in library.available(kind, data=data).items():
            if entry.get("profiled_from"):
                continue
            base = PRIVATE / folder / aid
            rep = base / f"{aid}_report.json"
            report = json.loads(rep.read_text(encoding="utf-8")) if rep.is_file() else {}
            sheet = base / f"{aid}_check.png"
            try:
                p = clean_asset(kind, ask_asset(asset_prompt(kind, entry, report), sheet if sheet.is_file() else None), entry)
            except Exception as exc:
                log(f"{aid}: could not profile ({exc}); keeping the placeholder for now")
                continue
            entry.update(p)
            changed.append(aid)
            log(f"{kind[:-1]} {aid} -> {p['name']}: {p['description']}"
                + (f" ({p['height_m']} m{', pickable' if p['pickable'] else ''})" if kind == "props" else
                   f" ({'outdoor' if p['outdoor'] else 'indoor'})"))
    if changed:
        library.save(data)
    return changed


def ask(facts: dict, sheet: Path | None, cast: dict) -> dict:
    prompt = _prompt(facts, cast)
    url = _image_data_url(sheet) if sheet else None
    if url:
        for model in vision_models():
            try:
                out = _groq([{"role": "user", "content": [{"type": "text", "text": prompt},
                                                          {"type": "image_url", "image_url": {"url": url}}]}], model)
                out["_from"] = f"check sheet + structure ({model})"
                return out
            except Exception as exc:
                log(f"vision model failed: {exc}")
    out = _groq([{"role": "user", "content": prompt + "\n(No image available: decide from the facts, "
                  "especially the uploaded file name.)"}], text_model())
    out["_from"] = "structure only"
    return out


def clean(ans: dict, cid: str, cast: dict) -> dict:
    """Keep only safe, valid values."""
    taken = {c["name"].lower() for c in cast["characters"] if c["id"] != cid} | (
        {cast["pet"]["name"].lower()} if cast.get("pet") else set())
    name = re.sub(r"[^A-Za-z' -]", "", str(ans.get("name") or "")).strip().title()[:20]
    if not name or name.lower() in taken:
        name = cid.replace("_", " ").title()
    age = max(3, min(90, int(float(ans.get("age") or 9))))
    voice = ans.get("voice") if ans.get("voice") in VOICES else ("boy" if age < 13 else "narrator" if age < 60 else "elder")
    height = float(ans.get("height_m") or 0) or (0.75 + 0.06 * age if age < 16 else 1.7)
    height = round(max(0.9, min(1.95, height)), 2)
    role = str(ans.get("role") or PLACEHOLDER_ROLE).strip()[:80]
    personality = str(ans.get("personality") or "").strip()[:240] or "Friendly, curious and brave."
    return {"name": name, "age": age, "role": role, "personality": personality, "voice": voice,
            "height": height, "looks": str(ans.get("looks") or "")[:200], "from": ans.get("_from", "")}


def apply(entry: dict, p: dict) -> None:
    entry.update({k: p[k] for k in ("name", "age", "role", "personality", "voice")})
    entry["look"]["height"] = p["height"]
    entry["profiled_from"] = p["from"]
    if p["looks"]:
        entry["looks"] = p["looks"]
    entry.pop("auto_profile", None)


def main() -> int:
    cast = json.loads(CAST_PATH.read_text(encoding="utf-8"))
    todo = [c for c in cast["characters"] if needs_profile(c)
            and (PRIVATE.parent / c["look"].get("model", "_none_")).is_file()]
    assets = profile_library()
    if not todo:
        log("every character with a model already has a name and role")
        return 0
    changed = []
    for entry in todo:
        cid = entry["id"]
        facts, sheet = model_facts(cid)
        try:
            p = clean(ask(facts, sheet, cast), cid, cast)
        except Exception as exc:
            log(f"{cid}: could not profile ({exc}); keeping the placeholder for now")
            continue
        apply(entry, p)
        changed.append(cid)
        log(f"{cid} -> {p['name']}, age {p['age']}, {p['role']}; voice {p['voice']}, {p['height']} m "
            f"[{p['from']}] {p['looks']}")
    if changed:
        CAST_PATH.write_text(json.dumps(cast, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as f:
                f.write("## New characters cast from their models\n\n")
                for c in cast["characters"]:
                    if c["id"] in changed:
                        f.write(f"* **{c['name']}** (`{c['id']}`), age {c['age']}: {c['role']}. {c['personality']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
