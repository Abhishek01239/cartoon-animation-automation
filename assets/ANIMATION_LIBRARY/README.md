# Animation Library

Place production assets here. The pipeline scans this folder recursively and writes metadata to `temp/asset_catalog.json` during a run.

Expected sections:

- `Characters/Boys`, `Characters/Girls`, `Characters/Villains`, `Characters/Monsters`, `Characters/Ghosts`, `Characters/Animals`
- `Character_Animations/Walking`, `Running`, `Jumping`, `Talking`, `Fighting`, `Sitting`, `Sleeping`
- `Expressions/Happy`, `Sad`, `Angry`, `Scared`, `Surprised`
- `Backgrounds/Houses`, `Schools`, `Cities`, `Forests`, `Bedrooms`, `Fantasy`
- `Objects`, `Vehicles`, `Effects`, `Audio`, `OUTPUT`

Transparent PNGs are required for characters, animations, expressions, objects, vehicles and effects. Layered characters should include a `character.json` sidecar with part pivots and anchors; see the project README for the schema. If no character sidecar exists, `scripts/generate_starter_assets.py --if-empty` creates replaceable starter assets for smoke tests.
