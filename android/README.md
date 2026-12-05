# Cartoon Studio (Android app)

Send a 3D character from your phone straight into the cartoon's animation library.

## Privacy: models never go into the public repository
* The app uploads models only to your **private** assets repo (`cartoon-private-assets`), and refuses
  if that repo is public.
* The *Add character* workflow builds the character there: the finished model, check sheet and report
  are committed to the private repo (`Characters/<id>/`).
* This public repo only gets the cast entry (name, role, voice) and a registry line. A test fails if
  a model file is ever tracked here, and `.gitignore` blocks them.
* The video workflow checks out the private repo at render time with the `ASSETS_TOKEN` secret.

## One-time setup
1. **Create the private repo**: GitHub → New repository → name `cartoon-private-assets`,
   **Private**, tick **Add a README**.
2. **Create a fine-grained token**: GitHub → Settings → Developer settings → Personal access tokens →
   Fine-grained tokens → Generate new token
   * Repository access: *Only select repositories* → `cartoon-animation-automation` **and** `cartoon-private-assets`
   * Permissions: **Contents: Read and write**, **Actions: Read and write**
3. **Save it as a secret** in `cartoon-animation-automation`: Settings → Secrets and variables →
   Actions → New repository secret → name `ASSETS_TOKEN`, value = the token.
4. **Install the app** (`android/CartoonStudio.apk`, or the latest "Build Cartoon Studio app" run →
   Artifacts), open it and paste the same token. The token stays on the phone.

## Use
1. **Choose file** (or *Share* a zip/model to Cartoon Studio from Files, Downloads or Drive).
   zip / rar / 7z, or .blend .glb .gltf .fbx .obj — up to 2 GB.
2. Pick **New character** or **Replace Leo/Ruby/…**. Name, role and the rest are optional: leave
   them blank and, before the next episode is written, Groq looks at the built model (its 4-view
   check sheet) and gives the character a name, age, role, personality, voice and height that fit
   how it looks (`scripts/character_profile.py`). Stories then cast only characters that have models.
3. **Send to animation library**: upload (private) → automatic import → you see each step live, then
   the check sheet (front, side, wave pose, blink + talk close-up) and any warnings.

What the workflow does: unpack → find the model → keep its own rig and face shapes when it has them
(Character Creator, Mixamo, Auto-Rig Pro…) or measure and rig it → lower T-pose arms → blinking /
talking / smiling face → clean materials, shrink textures, flag logos → checks → private repo +
cast entry. From the next episode on, the story writer uses the character.

Best results: a rigged character in T-pose or A-pose with face shape keys (ARKit names like
`eyeBlinkLeft`, `jawOpen`, `mouthSmileLeft`). Unrigged models work too; send them in T-pose.
