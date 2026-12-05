# Character inbox

Easiest: use the **Cartoon Studio** app (see `android/README.md`).

From a computer: drop a model here and push. The file name is the character id:

* `ruby.zip`: replaces Ruby's model (any of: leo, ruby, maya, grandpa_joe)
* `tom.glb`: adds a new character "Tom"
* `tom.json` (optional, next to it): `{"name": "Tom", "role": "Leo's best friend", "voice": "boy", "age": 9, "height": 1.35}`
* `tom.url`: a text file holding a Google Drive / Dropbox link, for files too big for git

Accepted: .zip .rar .7z (with a model inside), .blend .glb .gltf .fbx .obj .dae.
The "Add character" workflow rigs it, adds the face, checks it, puts it in
`assets/ANIMATION_LIBRARY/Characters/<id>/` and adds it to `config/cast.json`.
