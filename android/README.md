# Cartoon Studio (Android app)

Send a 3D character from your phone straight into the cartoon's animation library.

## Install
1. On the phone, open `android/CartoonStudio.apk` on GitHub → **Download** (or get it from the
   latest "Build Cartoon Studio app" run → Artifacts).
2. Open it and allow "Install unknown apps" for your browser/Files app when Android asks.

## Connect (once)
Create a **fine-grained token**: GitHub → Settings → Developer settings → Personal access tokens →
Fine-grained tokens → Generate new token
* Repository access: *Only select repositories* → `cartoon-animation-automation`
* Permissions: **Contents: Read and write**, **Actions: Read and write**

Open the app, paste the token, keep the repository and branch (`master`). The token stays on the phone.

## Use
1. **Choose file** (or *Share* a zip/model to Cartoon Studio from Files, Downloads or Drive).
   zip / rar / 7z, or .blend .glb .gltf .fbx .obj — up to 2 GB.
2. Pick **New character** (type a name, role, voice, age, height) or **Replace Leo/Ruby/…**.
3. **Send to animation library**. The app uploads the file, starts the *Add character* workflow and
   shows each step live. When it finishes you see the check sheet (front, side, wave pose, blink +
   talk close-up) and any warnings.

What the workflow does automatically: unpack → find the model → keep the model's own rig and face
shapes when it has them (Character Creator, Mixamo, Auto-Rig Pro…) or measure and rig it → lower T-pose
arms → blinking / talking / smiling face → clean materials, shrink textures, flag logos → checks →
`assets/ANIMATION_LIBRARY/Characters/<id>/` + `config/cast.json` + registry → commit. From the next
episode on, the story writer uses the character.

Best results: a rigged character in T-pose or A-pose with face shape keys (ARKit names like
`eyeBlinkLeft`, `jawOpen`, `mouthSmileLeft`). Unrigged models work too; send them in T-pose.
