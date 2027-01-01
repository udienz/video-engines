# Scientific visual library

Pictures, 3D models, real terrain and parametric scenes for science videos. The library uses the
existing visual asset registry, renderers and Visual Asset Studio: no table, service, renderer or
setting page was added for it.

## What it holds

| Kind | Where it lives | What a render reads |
| --- | --- | --- |
| 2D pictures (photo, imagery, map, diagram) | an entry of `assets/science/catalogue.json` | PNG or JPEG, long edge at most 2560 px |
| 3D object models | the same catalogue (Poly Haven, NASA 3D Resources) | GLB, textures up to 4096 px |
| Planet globes, molecules, crystals | the catalogue names the map or the coordinates; `solids.py` builds the mesh | GLB |
| Real terrain | the catalogue names the elevation tiles; `terrain.py` builds the mesh and its relief map | GLB and PNG |
| Scene templates (2D, 2.5D and 3D) | `ve_contracts/science_templates.py` | an ordinary `compose@1` scene |

Git holds the reviewed list, the code and one small poster per template. The media are in artifact
storage.

## How an entry reaches the registry

`science.seed_one` runs in a coordinator pass that has no other work (`VE_VISUAL_SEED_SCIENCE`,
on by default). It adds one missing entry per pass:

1. it downloads the source the entry names and compares its SHA-256 with the reviewed one;
2. it builds the form a renderer reads, through the same import checks as any other asset;
3. it stores the untouched source as a file with role `source`, and a poster as `preview`;
4. it approves the version with an audit event, because the entry was reviewed in the pull request.

A source that is down or changed is logged as `science.source_changed` or a download code, and tried
again an hour later. The other entries do not wait, and no video waits for the library. An entry the
owner quarantines or deprecates is not added again. A running preview does not hold the import back.

Each 3D model also gets a turntable preview from the render worker. These previews start with LOW
priority, so a waiting video always goes first; ageing cannot lift them to NORMAL.

Several pictures come from Wikimedia Commons, which limits downloads of full-size originals. For
those the entry names a rendition at a size Commons publishes (1920 or 3840 px), and keeps the
address and the pixel size of the original in `source.original`, `width` and `height`.

## Provenance

The version's manifest has a `science` object: subject, dimension, type, accuracy (`measured`,
`computed` or `schematic`), limits in both languages, source page, digests of the originals and, for
terrain, the dataset, bounding box, zoom and vertical exaggeration. Creator, licence and attribution
are in the source row like for every asset. The version page shows all of it.

Terrain heights come from the Tilezen terrain tiles. The Indonesian areas use SRTM, GMTED2010 and
ETOPO1, which are in the public domain. A drawn landscape that is not a real place is a template and
carries the label "Skema, tidak berskala" (schematic, not to scale).

## Limits

- 50,000 triangles, 100 MiB, no compression or animation extensions: the contract in
  `ve_contracts/model.py`. There is no smaller size target. Textures are kept up to 4096 px and are
  not reduced to 1024 px.
- Most NASA spacecraft models use Draco compression or animation, so the contract refuses them.
- `sources.NASA_REVIEWED` lists the NASA models that may be acquired. The release's public-domain
  statement does not cover insignia, so a model joins the list after someone has looked at it.
- Sketchfab needs a login to download. Its models come in through manual import.

## How a video uses it

`studio/requests.py` matches the brief against the keywords, without an AI call, and gives the develop
task `library_pictures` (styles auto and full-3d). The same function serves a Studio request and a
schedule. The scene templates (`science_templates`, `runner/scripts/science_scene.py`) are drawn from
code, so no Studio Video shows them; they stay for bundles made before 26 December 2026.

The library page filters by subject, dimension and kind, and searches in Indonesian and English
(`GET /v1/owner/visual-assets?domain=&dimension=&kind=&q=`). The filter choices and the template list
come from `GET /v1/owner/visual-assets/choices`.

A 3D model reaches a scene through `local_visuals`. The offer gives its name, category and matched
words; the session copies the category and those features into `visual-requirements.json` and gives the
scenes `visual.type: model`. When several approved models are the same object, a detailed one wins over
a low-poly one. Packaging places the GLB itself ([Pictures and 3D models](studio.md#pictures-and-3d-models)).

## AI pictures Studio already made

`generated.adopt_one` runs in the same quiet passes, after the catalogue. It imports one AI picture per
pass from the Videos that are approved, handed off or on hold, also from every Video approved later.
It only imports files that exist and match their digest. It never asks a model for a picture.

The manifest has a `generated` object (model, prompt, date, Video, scene) and the kind is `ai_image`,
"Ilustrasi AI" in the library. The risks we decided to guard against:

| Risk | Guard |
| --- | --- |
| Unclear rights | `generated.RIGHTS` lists the models whose terms we have read: FLUX.1 [schnell] (Apache-2.0) and Stable Diffusion 1.5 (CreativeML OpenRAIL-M). A picture of any other model stays a draft without a licence and is not offered. Seedream comes through a reseller and its terms are not settled, so it is not listed. |
| Taken for evidence | They are never in `library_pictures`, never answer a visual requirement, and the credit stays "gambar buatan AI". |
| Wrong person, place or story | Only tags that name the Video's own subject become keywords. The session looks at the file before it uses it. |
| A channel that repeats itself | A picture seen in three stories is not offered again (`visuals.ILLUSTRATION_VIDEOS`; the languages and lengths of one Family count once), and the least used come first. |
| A picture that was rejected | One its Video does not show, or whose Video is on hold, stays a draft. |

A develop task in auto style receives up to eight as `library_illustrations`, with their files. The
session names one in `visual.library_picture`, and `runner/scripts/scene_images.py` uses that file
without an image request.

The package task has Studio look at each chosen illustration once, for words, broken subjects and
anything that could be taken for something indecent (`kind: library` of the `photo-looks` call). The
answer is kept by the picture's hash in `illustration_look`, so no later Video asks again. A refused
illustration is quarantined and leaves the library; its scene looks for another picture instead of
holding the Video. Without a picture reader nothing is kept and the illustration is used as before.

To clear a model, read its terms and add it to `RIGHTS`. Pictures imported before that keep their draft.

On 24 December 2026 we approved the 124 existing production pictures with unclear terms and accepted that
risk. Their source rows say `LicenseRef-owner-accepted-risk`: no licence was found. New pictures of those
models still arrive as drafts.

## Adding an entry

Add it to `assets/science/catalogue.json` with both names, keywords in both languages, the creator,
the licence as the source page states it, and the SHA-256 of the file you looked at. A new template
goes in `ve_contracts/science_templates.py`; copy that file to `runner/scripts/` and add its poster to
`apps/dashboard/public/science-templates/`. `tests/unit/test_science_templates.py` and
`tests/integration/test_science_library.py` check both.
