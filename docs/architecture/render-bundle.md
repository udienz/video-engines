# Render Bundle

- Status: Implemented, contract `render.bundle` version 1, for issue [#158](https://github.com/udienz/video-engines/issues/158). Version 2 is implemented in the consumer and the Remotion composition ([#177](https://github.com/udienz/video-engines/issues/177)) and was rendered once from the command line on a development host, but not through the worker and not on the target host; see [Version 2](#version-2). A second renderer ([#175](https://github.com/udienz/video-engines/issues/175)) is proposed below
- Code: [`ve_worker_render.bundle`](../../workers/render/src/ve_worker_render/bundle.py) (consumer), `runner/scripts/build_bundle.py` (producer)
- Tests: [`tests/unit/test_render_bundle.py`](../../tests/unit/test_render_bundle.py)
- Related: [Editorial Intake](editorial-intake.md), [Workflow Instance Asset Inputs](workflow-instance-assets.md), [render worker](../../workers/render/README.md)

The engine renders inside the platform (decision of 2026-12-03). A package for rendering therefore carries what the renderer needs, not a finished video. All of it travels as one asset, so a workflow reads one input and never has to match several assets of a package.

## Why one bundle

We chose one `render.bundle` asset over several separate assets (script, scene plan, one asset per picture) because the pieces only make sense together: a scene's narration, its on-screen text, and its pictures are one unit, and the producer already knows which pictures belong to which scene. One asset means one checksum, one `artifact_type`, one workflow input (`render-bundle`, selected by role `render-bundle` in [`production-render`](../../config/workflows/production-render.json)), and one place to bound size. A new kind of input becomes a new bundle version, not a new workflow input.

## Format

A zip file with `bundle.json` at the top and the image files it names.

| Field | Rule |
|---|---|
| `schema_version` | `1`. Any other value is refused |
| `title` | Text, 1 to 1000 characters |
| `fps` | `24`, `25`, or `30` |
| `width`, `height` | 1080x1920 or even 16:9 dimensions up to 2560x1440 (for example, 1920x1080). The version 5 chase preview remains 1080x1920 |
| `scenes` | 1 to 40 scenes, in play order |
| `scenes[].narration` | Text, 1 to 1000 characters. The voice reads it and decides how long the scene lasts |
| `scenes[].screen_text` | Text, 1 to 1000 characters |
| `scenes[].images` | 1 to 12 paths of files in the zip, ending in `.svg`, `.png`, or `.jpg`. The images share the scene's time and cross-fade |

Fields the renderer does not read (the editorial producer adds `handoff_id`, `revision`, `language`, and a scene `id`) are ignored. They do not change the contract, but a renderer must not depend on them.

One optional top-level field is read in every version:

| Field | Rule |
|---|---|
| `model_triangles` | Integer from 50000 to 500000, default 50000: the face budget for registered static 3D models, from the managed setting `visual.model3d.max_render_triangles`. The producer writes it only when Studio's task carries a value above the default, so other bundles are byte-identical to before. The worker validates static models against it; rigged figures keep their 60000-face contract. Any other type or value fails as `render.bundle_invalid` |

## Limits and trust

The bundle is data from outside the platform. Nothing in it is executed.

- Only files named by `scenes[].images` and `bundle.json` are read. Everything else in the zip is ignored.
- Each file is at most 8 MiB, except a 3D model under `models/`, which is at most 100 MiB.
- Images are written under generated names (`image0.svg`, `image1.png`, ...), never under the path the bundle gives, so a path such as `../x` cannot write outside the working folder. An image used by several scenes is written once.
- SVG images are drawn by the browser as images, so scripts inside them do not run.

Any breach makes the task fail with `render.bundle_invalid`, a fatal error: the same bundle would fail again, so it is not retried.

## Changing the contract

Adding an optional field that the renderer ignores keeps version 1. A change that a version 1 bundle would fail, or that a version 1 renderer would misread (word timings, another canvas size, audio supplied by the producer), needs `schema_version` 2 and a new `contract_version` on the workflow input, and the producer and the renderer must support both until old packages are gone. The runner builds the bundle (`runner/scripts/build_bundle.py`), so change producer and renderer together.

## Version 2

- Status: **Implemented and rendered once on a development host; not run through the worker, not measured on the target host.** The consumer (`ve_worker_render.bundle`) and the Remotion composition read version 2; unit tests cover validation and timing, and a 33-shot bundle rendered from the command line and passed the QC checks (see [Implementation status](#implementation-status), step 2). We confirmed the choices in the table below on 2026-12-05. Issue [#177](https://github.com/udienz/video-engines/issues/177). The producer side is the Visual Plan (`visual-plan.v1`), which decides shot count, kind, duration, and transitions.

### Why

Version 1 has one list of images per scene that share the scene's time evenly. A producer that plans shots (a photo for one sentence, a graphic for the next, a cut or a cross-fade between them) cannot say so. The engine should execute that plan, not make it.

### What stays

One zip, one asset, one workflow input. The `renderer` field proposed below is independent of the version. Version 1 bundles keep rendering exactly as today.

### Format (`schema_version` 2)

A version 2 scene carries `shots` instead of `images`. Other scene fields are as in version 1, except that `screen_text` becomes optional (a shot may carry its own).

| Field | Rule |
|---|---|
| `scenes[].shots` | 1 to 40 shots, in play order |
| `shots[].id` | Text, at most 64 characters, unique in the bundle |
| `shots[].kind` | Optional text, at most 64 characters, for audit and QC only. The renderer does not read it |
| `shots[].image` | Path of a file in the zip ending in `.svg`, `.png`, or `.jpg`. Same size limit as version 1. The image fills the frame, cropped to fit (`cover`) and never stretched, under the headline and the caption. A picture wider than the frame is panned slowly during a `slow_push` shot. An `.svg` drawing is shown whole over a blurred copy of itself, because its labels must not be cropped |
| `shots[].words` | `[from, to]`: the shot starts at word `from` of the scene's narration and ends before word `to`. A word is a run of non-space characters. Across a scene the shots must cover the words contiguously, from 0 to the word count |
| `shots[].transition_in` | `{type, duration_ms}` with `type` one of `cut`, `crossfade`, `dip` and `duration_ms` from 0 to 1000. The first shot of the bundle must be `cut` |
| `shots[].motion` | `none` (default) or `slow_push`, a slow zoom by 0.06. On a picture it restarts at the sentence starts, at least 2.5 s apart, and alternates a wide framing (1.0) and a closer one (1.2), so one picture does not stand still through a long scene. The rule is `pictureView` in `workers/render/hyperframes/scene-state.js`, which both renderers use. Version 1 has no motion |
| `shots[].screen_text` | Optional text, 1 to 1000 characters, shown while the shot plays |

Proposed bundle bounds: at most 400 shots and 200 distinct image files. These are starting values to be set from the measurement below, not measured limits.

### Timing: the voice stays the clock

The scene lasts as long as the voice, plus the 0.25 s lead and the 0.35 s tail, as in version 1. The worker places a word in time with the sentence cues it already computes for captions: the sentence spans come from the voice, and words inside a sentence are spread by character count. A shot starts at the time of its first word. The first shot of a scene starts with the scene (lead included) and the last ends with it (tail included). A shot that would last less than one frame after rounding is refused.

This keeps the producer independent of the voice: it names words, not seconds, so a different voice or speed does not break the plan. The editorial producer counts words with the same rule (`narration.split()`).

### Transitions and motion

`cut` switches at the boundary. `crossfade` fades the new shot in over the previous one for `duration_ms`. `dip` goes through black, reaching full black at the boundary over `duration_ms` in total. A transition is shortened to half of the shorter neighbouring shot, so it never swallows a shot. Scenes do not overlap (each has its own audio), so at the first shot of a scene `crossfade` fades in from the background and `dip` fades in from black. Both renderers draw it; what each one draws is its advertised capability ([renderer-capabilities](renderer-capabilities.md)), not a byte-identical result.

### Clips and animation

A version 2 bundle carries stills only, which covers photo footage, graphics, and data visuals. Stock video clips travel in [version 3](#version-3-stock-video-clips). Animated scenes still go the master MP4 route.

## Version 3: stock video clips

- Status: **Consumer and Remotion composition implemented; one clip bundle rendered on a development host; nothing measured on the target host.** Issue [#185](https://github.com/udienz/video-engines/issues/185). We decided the form below (2026-12-06, default of the implementing session, not confirmed by the owner).

Version 3 is version 2 plus one thing: a shot may hold a clip instead of an image. Anything the renderer must honor needs a new version, so this is `schema_version` 3, accepted next to 1 and 2. Version 2 bundles are unchanged, and a version 2 bundle with a clip is refused.

| Shot field | Meaning |
|---|---|
| `clip` | Path of an `.mp4` file in the zip. A shot has `clip` or `image`, never both |
| `clip_start_ms` | Optional, 0 to 300000, default 0. Where in the clip the shot starts |

The clips are files in the same zip, so the bundle stays one asset and one workflow input. The shot's length comes from its narration words, as in version 2. The worker prepares every clip before the render with FFmpeg: trim from `clip_start_ms`, at most 20 s, scale and crop to the bundle dimensions, the video frame rate of the bundle, H.264, **no audio** (a clip never adds sound), and then Remotion plays that file muted. When a shot is longer than its clip the last frame is held; when it is shorter the clip is cut at the shot.

| Limit | Value (starting values, not measured) |
|---|---|
| Clip file in the zip | 40 MiB |
| Clips per bundle (distinct file and start) | 20 |
| Time to prepare all clips of a bundle | 600 s, checked before each clip; a cancelled task stops there |
| Source clip | one video stream in H.264, HEVC, VP9, or AV1; at most 4096 pixels on a side, at most 300 s, and `clip_start_ms` inside it |
| Piece used after trimming | 20 s |

A clip is untrusted, so FFmpeg and ffprobe read it as an MP4 file only (`-f mov` with a format and protocol whitelist, local files only), and only its first video stream is used (`-map 0:v:0`, no data or subtitle streams); a playlist or a network address in a file is not followed. Anything above a limit, an unreadable file, a second video stream, a codec outside the list, or FFmpeg missing refuses the bundle as `render.bundle_invalid` (no new reason code). Evidence so far: a 1.2 s clip of 1280x720 became 1080x1180 H.264 without audio, played in a Remotion render at 1080x1920, moved while the clip lasted and held its last frame afterwards (PSNR 20 dB against 72 dB between frames, 2026-12-06). The footage service fetches clips and the credit block says "Video by" ([contract](footage-service-contract.md#how-it-works)); the producer writes version 3 when a shot's clip sits in its `--media-dir`, and one fixture, `tests/contract/fixtures/render-bundle/v3-clip.json`, is kept byte-identical in both repositories. Still open: a real stock clip from the providers, memory and time with many clips, the target host, and the HyperFrames renderer.

### Compatibility

- The worker accepts versions 1, 2, and 3 and selects by `schema_version`. Any other value is refused as `render.bundle_invalid`. A worker that predates version 2 refuses a version 2 bundle the same way; no new reason code is added, because an old worker cannot emit one.
- The workflow input must say which bundle versions it accepts. How this fits the `contract_version` mechanism of [workflow instance asset inputs](workflow-instance-assets.md) is checked at implementation.
- The producer (`runner/scripts/build_bundle.py`) writes version 3 only when a shot's clip is in its media folder, and version 2 only when a package has a visual plan made of stills. Every other package keeps producing the same version 1 bytes.
- Engines does not plan shots or plan animation. Those stay in the runner ([boundary](editorial-integration-boundary.md)); the engine keeps validation, storage, timeline execution, sync, rendering, and output QC. Footage search and download move to the engine as a service that editorial calls before it builds the bundle; choosing and judging stay in editorial. The bundle itself does not change: see MVP Footage Service (accepted, not implemented).

### Choices we confirmed (2026-12-05)

| Choice | Decision |
|---|---|
| Who owns time | The voice is the clock; shots name words |
| Stills only in version 2, clips later | Yes |
| Transition and motion sets | `cut`, `crossfade`, `dip`; `none`, `slow_push` |
| Bounds (400 shots, 200 images, 1000 ms) | Starting values, still to be measured |
| Refusal code for an unsupported version | `render.bundle_invalid`, no new code |

### Implementation status

1. **Contract and consumer: done.** Tests in `tests/unit/test_render_bundle.py` cover valid and invalid version 2 bundles, word-to-time placement, fades, and refusals, and the version 1 tests pass untouched.
2. **Remotion: rendered and checked (2026-12-05).** `ShotView` and `dipOpacity` in `workers/render/remotion/src/index.tsx` pass `tsc --strict`. One version 1 and one version 2 bundle of `PH-FRACTAL-004-001` (7 scenes, about 110 s; the version 2 one with 33 shots) rendered from the command line at 1080x1920 and passed the `production-render` QC checks (H.264, AAC, 1080x1920, decodes without errors). Measured on the frames: `dip` reaches black at the shot boundary, `crossfade` blends over its duration, both fade in from the background at a scene start as described above, `slow_push` enlarges over the shot, and 16:9, 1:1, 9:16, and 4:3 photos are cropped, not stretched. Times and memory are in the [render worker README](../../workers/render/README.md#resources).
3. **Producer: done.** `runner/scripts/build_bundle.py` writes version 2 only for a valid visual plan made of stills.
4. **Measurement: not done.** One 60 s bundle of about 13 shots, both renderers, on the target host: peak memory of the whole process group, wall time, frames per second, output size (the same protocol as the renderer section below). Bounds and limits are set from the result.

Documents that change at implementation: this note, the [render worker README](../../workers/render/README.md) (reason codes, limits, measurements), and the runner.

## Version 4: background music

- Status: **Consumer, mixer, and producer implemented and tested with real FFmpeg; not rendered on the target host, not heard by the owner.** Decision ST14 (2026-12-12): we chose one track per Video, no sound effects, and no library of music on the platform.

Version 4 is version 3 plus an optional top-level `music` object, accepted next to 1, 2, and 3. A version 3 bundle that carries a `music` field ignores it (a field the renderer does not read), so only `schema_version` 4 asks for music.

| `music` field | Rule |
|---|---|
| `file` | Path of a file in the zip ending in `.mp3`, `.wav`, `.ogg`, or `.m4a`, at most 20 MiB, 1 to 600 seconds of audio |
| `license` | Required. `id` (text, for example `CC0-1.0`) is required; `holder`, `attribution`, and `source_url` (https only) are optional. The platform must be able to say why it may use the track |
| `gain_db` | Optional, -40 to -6, default -20. The level of the track before ducking |
| `duck` | Optional, default `true`. Lower the track while the voice speaks (sidechain compression) |

How it is mixed: after the renderer (Remotion or HyperFrames) has written the MP4, the worker runs FFmpeg once: the picture is copied (`-c:v copy`), the track is looped to the length of the video, faded in over 1.5 s and out over 2 s, and mixed under the narration, which keeps its level (`amix normalize=0`). The audio is AAC 128 kbit/s, as before. Because the mix works on the finished MP4, it does not depend on the renderer. The provenance of the video records the license, `gain_db`, and `duck`, never the file.

The track is untrusted: FFmpeg reads it as the one format its suffix names, from a local file only (`-f`, `-format_whitelist`, `-protocol_whitelist file`). A track that is missing, is not audio, is too long or large, or has no license makes the bundle fail as `render.bundle_invalid`; a mix that does not finish fails as `render.music_failed` (both fatal).

The producer (`runner/scripts/build_bundle.py`) writes version 4 only when the Video has `music.json` (the file name, its SHA-256, the license, and the levels) and the audio file is in `--media-dir`; the audio is not kept in Git, the same rule as clips. A Video with `music.json` that cannot be delivered stops the bundle instead of dropping the music silently. A Video without it builds as before. The fixture `tests/contract/fixtures/render-bundle/v4-music.json` is the same file, byte for byte, in both repositories.

Not done: sound effects per scene, music that changes with the scene, loudness normalization of the final mix, and listening to a real render on the host. The track and its license come from the owner; we do not ship music.

## Version 6: deterministic 3D template shots

Version 6 adds versioned templates to narration-bound shots. The worker accepts the reviewed templates `phone_mockup@1`, `city_blocks@1`, `wave_field@1`, `orbit_object@1`, `exploded_assembly@1`, `phyllotaxis@1`, and `solar_system@1`; each template is fixed worker code selected by its manifest. Bundles provide parameters and bounded camera motion. Registered static models use the content-addressed format described in the [Sculta decision](../decisions/sculta.md). Version 6 can retain an image-only scene with the version 1 image list and caption to preserve timing in scenes without an explicit selection. Unknown parameters and values outside the manifest ranges are rejected. The shot remains tied to a contiguous word range and is bounded by the template's duration limits. `solar_system@1` accepts shots from 3 to 20 seconds because narration alignment can make a rendered shot shorter than its visual-plan estimate. It is a schematic Sun–Earth model with normal orbit, a delayed outward signal, and a tangent path after arrival; its distances and timings are illustrative, not to scale.

Version 6 uses Remotion and software WebGL (`swangle`). The dedicated render worker advertises only `media.render.3d` and requires a 3D shot in every accepted bundle. The regular render worker continues to advertise only `media.render` and refuses production 3D templates. Studio offers Full 3D only while an online worker reports the validated capability. The `production-render-3d` workflow is limited to 1920×1080 and 600 seconds; the regular `production-render` workflow remains independent.

The templates are deterministic and intentionally procedural. They do not imply a physically accurate simulation unless the selected template and its inputs model that claim. Production and target-host validation are tracked separately from contract tests.

### compose@1 (schema 5 and 6)

A Compose shot has `id`, `words`, a zero duration cut in `transition_in`, `template: "compose@1"` and `params`. Version 6 also accepts `models` when the scene uses registered models. The list must contain exactly the unique hashes referenced by its objects. Validation failures surface as `render.bundle_invalid`.

| Scene field | Contract |
|---|---|
| `projection` | `flat` (2D) or `layered` (2.5D) in version 5, `perspective` in version 6 |
| `background`, `ground` | Hex background color and optional ground color for layered or perspective scenes |
| `camera` | Flat supports static, pan and zoom with center and zoom. Layered and perspective support static, orbit, dolly and fly with bounded camera coordinates. |
| `objects` | 1 to 60 geometries, labels, figures or registered models. Parent objects must appear before their children. Parent depth is limited to four and figures to eight. |
| `motions` | Up to 120 keyframe, oscillation, spin, orbit, path, bend, follow or figure actions. Motions use shot time or a range of narration sentences. |

Flat framing is 10 world units high with width derived from the picture aspect ratio. Objects use local position, rotation in degrees, uniform scale, color, opacity and optional edge lines. Geometries include box, sphere, cylinder, cone, torus, capsule, rect, plane, circle, ellipse, polygon, line, arrow and rod. Torus requires depth. Labels carry up to 80 printable characters and are drawn with a contrasting outline, so they stay readable on a light or a dark background. Registered models require perspective projection. Figure rigs support biped, quadruped, bird and blob bodies with a palette, face and optional accessory.

The validator enforces limits on sizes, motion values, key counts and references. Bend requires a box, cylinder or capsule with at least four height segments. Follow may use the top of a bent object. A scene cannot contain cyclic dependencies, overlapping keyframes of the same property on one object, or overlapping follow, orbit or path constraints on one object. No input code, markup or network references enter the renderer.

Version 5 requires one template throughout a bundle. Compose accepts 1080×1920 and 1920×1080. Legacy version 5 templates retain their portrait profile. Version 6 can mix Compose and existing shot types. On the universal render worker, dispatch requires `media.render.animation.template.compose.v1`. The worker advertises it after checking the shipped components. A production 3D bundle continues to use `media.render.3d`, which the same worker also advertises.

The render worker checks shots with motion for mostly static output. It records `render.motion_static` in provenance when it detects one. The warning does not change the task outcome. See the Compose decision.

### People with a skeleton

A biped `figure` of `compose@1` or `compose@2` may be drawn with a rigged GLB, in every projection and in schema 5 and 6. Three optional fields carry it:

| Field | Written by | Meaning |
|---|---|---|
| `character` | the storyboard | `man`, `woman`, `boy` or `girl` |
| `appearance` | the storyboard, or the owner's default colours | `#rrggbb` for `skin`, `hair`, `top`, `bottom` |
| `rig` | the package step only | SHA-256 of the model, listed in the shot's `models` |

`height`, `position`, `facing`, `accessory` and every motion keep their meaning, so a figure without `rig` and an old bundle render exactly as before. The pose is a function of the frame: both renderers read `shared/scene-3d-rig.js`, set the clip time from the shot time and blend at an action's edges, so seeking to a frame twice gives the same picture.

The model follows `ve_contracts.humanoid`: one skeleton of at most 128 joints, at most 60,000 triangles and 64 clips of 60 seconds, a clip named `idle`, no extensions, no morph targets, embedded PNG only. `Armature|Walk` counts as `walk`. The worker inspects it again before rendering and refuses a bundle whose bytes do not match (`render.bundle_invalid`).

A bundle that uses `rig` needs the renderer feature `humanoid-rig`. The top-level `cast` list records who drew whom: `{id, character, sha256, asset, version}`, with `reason` when the first choice did not draw that person. Reasons are `missing_clips:<actions>`, `too_many_models`, `model_unreadable`, `no_model`, `not_human`, `procedural`, `no_render_worker`, `render_worker_outdated` and the `visual.humanoid_*` codes. No reason stops a package; the person is then drawn by the approved character or the built-in figure.

### compose@2 (schema 6)

`compose@2` draws an approved, content-addressed picture instead of primitives. It is a separate
template, so `compose@1` documents keep validating and rendering exactly as before, and a bundle may
use both. A shot carries `template: "compose@2"`, `params` and `assets`; the canonical validator is
`packages/contracts/src/ve_contracts/compose_scene_v2.py`, and the runner carries a byte-identical
copy at `runner/scripts/compose_scene_v2.py` (a parity test compares them).

It adds two object kinds, `sprite` and `character`, to the compose@1 vocabulary:

| Field | Contract |
|---|---|
| `sprite` | `image` is the SHA-256 of a PNG in the bundle, with size, anchor and the usual transform |
| `character` | one to 24 `parts`, each a `sprite` that may name a `parent`; parts nest up to four deep |
| `parts[].anchor` | the point of the image that sits at the part's position, from 0 to 1 in both axes |
| `actions` | up to 16 named tracks per character; each track moves one part with keys of `rotation`, `position` or `scale` on normalized progress |
| `parameters` | up to 24 declared values (`number`, `integer`, `string` with an enum and a default) and `{"param": name}` placeholders, so one authored template renders with several input sets |
| `motions` | a compose@1 motion, plus `action`, which plays a named track set in a time or sentence window |

Four things tie its movement to the voice:

- `motions[].words: [a, b]` bounds a motion by a range of the shot's narration words instead of `t` or
  `sentences`. The worker turns it into `t` when it knows when each word is spoken, so the same
  document fits any voice.
- The motion type `clip` plays the animation a `model` object already has: from clip length `from` to
  `to` (0 to 40 lengths, eased inside the window), or at its own pace without them. Outside its
  windows the model holds the pose it reached. A model without a `clip` motion loops as before.
- A sprite's `opacity` may be 0, so a layer can appear and disappear.
- A shot may use up to 96 assets, because every layer of a moving drawing is one PNG.

The provenance timeline lists the motions of each shot with the milliseconds they got.

The document stays declarative. There is no expression language, no script and no URL: every image is
a digest, the bundle carries those bytes, and the renderer verifies each file against its digest
before it becomes a texture (`crypto.subtle.digest` in the browser, and `bundle.unpack` on the worker
side). `assets` must list exactly the unique hashes the document uses, so a bundle that carries an
extra or a missing file is refused rather than drawn. Articulation is rigid: a part rotates,
translates or scales about its own anchor. There is no skeletal deformation, no morph target and no
skinning, and the worker does not advertise one.

`stage` turns a perspective scene into a studio for registered models: `{"floor": y, "picture":
"<digest>"}`. The renderer then adds an environment map, a key light with a soft shadow on a floor at
`y`, and the picture as a blurred background (a neutral grey without one). It needs at least one
object of kind `model`. Both renderers share `workers/render/remotion/src/shared/scene-3d-stage.js`. A
staged shot whose GLB is missing, changed or refused becomes a plain shot of its picture, and so does
every staged shot when the renderer itself fails on them; the output then carries the warning
`render.models_shown_as_pictures`.

#### Choreography: narration-driven movement

A session never writes these motions. For a `vector` or `model` scene that explains a movement it
writes `visual.choreography` in `scenes.json` (`ve_contracts.choreography`): one to six beats that say
what moves, what it does, its start and end, why, and the words of the narration that start and end it.

1. Asset Studio makes the asset for those beats. A `vector` becomes 2 to 8 transparent PNG
   layers that Clipen draws (15% past every edge, so a layer that moves inward shows no cut), with keyframed motions per beat, straight or along a quarter of an ellipse (`path`); a `model` becomes a GLB with moving parts
   and one stretch of its animation per beat. A layer is a finished drawing, never a renderer primitive.
   A still GLB needs no clip when every beat is a rigid rotation of the whole object
   (`ve_contracts.choreography.is_rotation`): the beat may name its rate in `rpm` (0.1 to 30,
   negative turns the other way), otherwise `visual.model3d.spin_rpm` (5.6) applies. The runner
   turns it about the thinnest axis of its bounding box with a `spin` motion bounded by the beat's
   words, framed on the circle the object sweeps, with a fixed `static` camera that looks along the
   axis of a flat model, so a ring is seen face-on and its turn shows. When any beat asks
   for more than a rigid rotation, the still model is shown without moving and the report says
   `motion.not_made`.
2. The answer is validated: every beat has a movement that is really there, every value is bounded. A
   drawing that keeps failing is registered as a still with its reason, and the scene shows that.
3. `runner/scripts/moving_drawings.py` and `library_models.py` join the asset's motions to the words of
   the cues and write an ordinary `compose@2` shot. `package/moving.json` says which scenes move and
   why the others do not; the dashboard shows it on the Visuals tab.
4. A flat drawing keeps a still camera. A layered one gets a small camera sway for depth, which never
   replaces a beat.

Pictures drawn from primitives (`compose@1`) stay out of Studio videos. Photos and AI pictures have no
parts, so a choreography on them is advice in `studio_check.py`, not an error.

The stages that carry a picture from the Studio to the frames:

1. The storyboard entry names an alias and the `requirement_key` it binds: `{"compose2": {"bindings": {"<alias>": "<requirement_key>"}, "scene": {...}, "values": {...}}}`.
2. `runner/scripts/build_bundle.py` resolves each alias to the frozen file under `.studio/visual-assets/<requirement_key>/<path>`, verifies its SHA-256, substitutes the digest into `asset`/`image` and writes the bytes as `assets/<digest><suffix>`.
3. The renderer only ever sees digests, so the picture in the frames is the bytes the owner approved.

The worker advertises `media.render.animation.template.compose.v2` only when the compose@2 runtime is
present and matches its recorded checksums, so a package that needs it is not dispatched to an image
that cannot draw it. Wave D rendered golden fixtures with the real renderer; see
`workers/render/local/fixtures/compose2/README.md` for the evidence and how to reproduce it.

## Choosing the renderer

- Status: **Implemented in the worker, off by default.** The field, the refusal of an unknown value, `render.renderer_unavailable`, the HyperFrames adapter, and the image build argument exist and are tested with a stand-in browser; one real HyperFrames render of a bundle ran on a development host (see [Implementation status](#implementation-status-1)). Measured on the target host on 2026-12-12 (one bundle, one run per cell; see the [worker README](../../workers/render/README.md#resources)): HyperFrames took 311 s against Remotion's 265 s at 6 CPUs and 431 s against 382 s at 1 CPU, with about 40 % less memory (1.3 GB against 2.3 GB). No limit is set yet and the default renderer stays Remotion. Issue [#175](https://github.com/udienz/video-engines/issues/175)

The `/video` skill in `claude-project` renders with Remotion or HyperFrames ([`heygen-com/hyperframes`](https://github.com/heygen-com/hyperframes), Apache 2.0, pinned at version 0.10.11). We decided to bring HyperFrames to the engine as a second renderer, without changing the contract version.

### Design

1. **An optional field `renderer` at the top of `bundle.json`**, with the values `remotion`, `hyperframes`, and `auto`. Without it the value is `remotion`, so every bundle that exists renders as it does today and the contract stays version 1. `auto` asks the worker to pick the first enabled backend that draws every feature the bundle needs (`required_features`), and the choice is recorded in provenance (`renderer_requested: "auto"`, `renderer_choice`).
2. **An unknown value is refused** as `render.bundle_invalid` (fatal), like any other value outside the contract.
3. **One task, one workflow.** `media.render` and `production-render` do not change. The renderer is data inside the bundle, chosen by the producer; the scheduler does not read it.
4. **The worker declares which renderers it has.** A setting lists the enabled renderers (default: only `remotion`), and the capability's `details` names what each one draws (`renderer_features`), so the server derives its gate from the deployed backend instead of guessing. A bundle that names a renderer the worker does not offer fails with `render.renderer_unavailable` (fatal); the same bundle is never drawn by the other backend behind the producer's back (plan §27). A bundle that names HyperFrames for something the page does not draw fails with `render.capability_gap` (fatal, `detail.gaps` names the feature), so a fallback run can never stand in for evidence of the requested backend. `auto` fails the same way when no enabled backend draws the bundle, with `detail.needed` and `detail.missing` per backend. The capability also names the 3D catalogue each backend can actually draw (`renderer_templates`). The capability `media.render` is `validated` only when every enabled renderer, the voice file, and Piper are present, so a worker never claims what it cannot do.
5. **What both renderers must guarantee**, so a bundle means the same thing under either:
   - Output: MP4 with H.264 and AAC, at the dimensions and fps specified in the bundle, then the same `media.qc` checks.
   - Narration: the `audio.narration` artifact of the TTS task, the same WAV files for both renderers. HyperFrames' own voice is not used (it has no Indonesian voice).
   - Captions and scene timing: the same per-sentence cues, computed by the worker and handed to the renderer.
   - Bundle trust: only the files `bundle.json` names are read, images under generated names, no code from the bundle executed, no network route outside the worker.
   - The same bounds: scene count, image count, text length, file size.
6. **The HyperFrames side lives in this repository** under `workers/render/hyperframes`, as its own folder with its own lockfile, ported from the adapter in `claude-project` (`project/video-engines/renderers/hyperframes`), not imported from it. Telemetry stays off: the image sets `DO_NOT_TRACK=1` and `HYPERFRAMES_NO_TELEMETRY=1`, and the worker sets both for every render (decided with the implementation, 2026-12-06, default of the implementing session).

### Implementation status

- **What it draws.** `workers/render/hyperframes/template.html` and `scene-state.js` port the Remotion layout and timing (headline, full-frame picture, shots with `crossfade`, `dip`, and `slow_push`, captions from the sentence cues). The worker builds a page from the bundle's images and props (as data; a script end tag in a narration cannot break out), has HyperFrames draw the picture, joins the per-scene narration into one WAV, and muxes it as AAC with FFmpeg.
- **Named features and gaps (E2).** What the page draws is one list (`hyperframes.features()`: `2d`, `captions`, `transitions`, `clips`, `landscape`, `scale`, `scene-deck@1`, plus `compose@1`, `compose@2`, `glb`, `story-run@1`, `story-run-2.5d@1` and `3d-templates` when the image carries three's build, its loader and the shared scene modules), advertised to the server as `renderer_features.hyperframes` and checked before any render time is spent. A shot of a template the page has no drawing rule for, or a catalogue template whose GLB the image cannot load, is a gap named in `render.capability_gap`, never a different picture. `scale` is drawn as a zoomed page, the same picture Remotion gets from `renderScale`, instead of being refused.
- **The declarative 3D shots (compose@1, compose@2).** `workers/render/remotion/src/shared/scene-3d.js` holds the scene semantics both renderers run — object state and matrices, motion tracks, character actions, figure poses and camera poses — and the four Remotion modules (`three/compose/state.ts`, `three/compose2/parts.ts`, `three/compose/figure.ts`, `three/common/camera.ts`) are now type-carrying re-exports of it, so a motion cannot change in one renderer only. `scene-3d-build.js` turns a validated scene into a three graph with the geometry, material, label, sprite, character and camera rules of `ComposeScene.tsx`, and `scene-3d-page.js` draws it on the page's canvas, loading each image by its content address (a digest mismatch fails the frame, as it fails the Remotion render). `three` comes from the image, not the network: `project()` copies `three.module.js` and `three.core.js` beside the page and the template maps `"three"` to that copy with an import map. A frozen `scene-3d.golden.json` (six compose fixtures, five moments each, every figure body and action, four cameras) pins the semantics for both renderers (`make test-local-render`). Evidence is the node tests and the frozen states; a rendered HyperFrames frame of a compose bundle has not been taken, so E2 stays unaccepted.
- **A model object and the deck on the page.** A `compose@1`/`compose@2` object of kind `model` is drawn from the bundle's own GLB: `project()` copies `models/<digest>.glb` beside the page and three's own loader (`examples/jsm/loaders/GLTFLoader.js` with its two utilities) under `vendor/addons/`, mapped as `three/addons/`; the page hashes the bytes against the digest the scene names and refuses anything else (`model.integrity`, `model.missing`, `model.external`), as `templates/model_showcase/index.tsx` does. `scene-deck@1` is SVG: `remotion/src/shared/scene-deck.js` holds the prototype's tween, group transform, depth parallax and camera travel, the page builds one node per element and moves it per frame, and `scene-deck.test.mjs` pins the numbers. A version 3 clip is an MP4 the worker already trimmed, cropped and re-encoded; the page sets `currentTime` and waits for `seeked` before the screenshot, holding the last frame once the clip ends. Absent any of these, the feature stays a name the worker refuses (`render.capability_gap`) rather than a different picture.
- **The 2.5D story scenes on the page.** `remotion/src/shared/scene-story.js` holds what `ChaseScene.tsx` and `Toba.tsx` draw — the forest and rice-field landscape as a tree of three elements, the tracking camera, the runner's pose from the scene's sentence cues, the water, hill, village and cast of the 2.5D story — and `scene-story-page.js` builds that tree with three and puts the characters over it as SVG. `scene-story.test.mjs` holds both against `scene-story.golden.json`, recorded from the components themselves (`scene-story-golden.mjs`), so the page cannot drift from the composition. `project()` copies both modules whenever three is in the image; without three the two templates stay named gaps. No frame of either has been rendered in HyperFrames yet, so this is source parity, not pixel parity.
- **The 21-template 3D catalogue on the page.** `remotion/src/shared/scene-3d-catalogue.js` holds the manifest of every template in `three/templates/<id>/template.json` (the catalogue's `registry.ts`, compose excluded), the resolver the composition applies to a shot's parameters (`resolveParams`, verbatim), and the picture each template draws at a moment of its shot as a tree of meshes, groups, instanced meshes, sprites, lights and models. `scene-3d-catalogue-golden.mjs` records that tree from the React/r3f components themselves — it transpiles `Domain.tsx` and the eight standalone templates, mocks `react` and `remotion`, and records the instanced matrices a component fills through its ref — into `scene-3d-catalogue.golden.json`, and `scene-3d-catalogue.test.mjs` holds the port to it across 258 cases (three progresses per template, every enum value, the integer bounds, several highlights and seeds), plus the manifests against the `template.json` files they came from. `scene-3d-catalogue-page.js` turns the tree into three objects, measures and centres a verified GLB the way `templates/model_showcase/index.tsx` does, and hands `paintCatalogue` the shot's picture box. `project()` copies both modules and the `RoundedBoxGeometry` addon `phone_mockup` needs whenever three is in the image; without them the templates stay named gaps (`model_showcase@1` and `scale_comparison@1` also need three's loader for their GLB).

  The picture is drawn with the same tone mapping as the Remotion renderer: `@react-three/fiber` sets `ACESFilmicToneMapping` on the renderer it creates, so `Scene3D` sets it too. Without it the same lights and materials came out visibly lighter and flatter on the page.

  The first pixel comparison between the two renderers covers this catalogue: a 1080x1920 plan with one 90-frame `area: image` shot per template, rendered by HyperFrames (`hyperframes snapshot`, SwiftShader in headless Chromium) and by the Remotion composition (`renderStill` with ThreeShot), then cropped to the same picture box (`0,300,1080,1180`) and differenced with ffmpeg's `psnr`. Eighteen templates, two frames each (45 and 75 of 90): every pair is pixel-identical (`average:inf`). The same frame taken from a render inside the `WITH_HYPERFRAMES=1` image is pixel-identical too, so the baked three build, the vendored addons and the shared modules all match. The two templates that need a GLB (`model_showcase@1`, `scale_comparison@1`) are still the named gap `glb`. `compose@1`/`compose@2`, the story scenes and the deck have not been compared this way yet: a plan-only harness for them (no narration cues) drew different pictures in the two renderers, and only a real bundle can say whether the difference is the harness or the page. Everything outside this catalogue is therefore still source parity, not pixel parity.
- **One caption rule.** The 7-word cut and the caption progress live in `hyperframes/scene-state.js`, and the Remotion composition imports them, so both renderers change captions on the same frame. A frozen fixture (`tests/fixtures/e2-parity`) pins the resulting frame states for both.
- **Differences from Remotion.** The text differs by a pixel or two from Remotion's (font hinting): on a 3-scene version 2 bundle the frames agree at 26 to 27 dB PSNR against Remotion's, and the difference image shows only the headline and caption.
- **Studio's choice.** Studio's setting `studio.render.renderer` (default `auto`) reaches the editorial builder through the package claim and is written into `bundle.json` as asked; the builder no longer swaps a request for the other backend (plan §27). `auto` is the capability-aware option: the worker resolves it from what the host actually carries, in the operator's `VE_RENDER_RENDERERS` order. The one producer-side refusal left is an animation story (schema 5, not pure `compose@2`) asked for HyperFrames: that composition exists only in Remotion, so the builder refuses it by name instead of a bundle that silently asks for Remotion. A 3D catalogue bundle may name either backend; a template the page does not carry is `render.capability_gap` at render.
- **Enabling it.** Build the worker image with `VE_RENDER_WITH_HYPERFRAMES=1` (adds a browser, about 150 MB) and set `VE_RENDER_RENDERERS=remotion,hyperframes`. The capability reports `failed` with the missing parts if an enabled renderer lacks its program or FFmpeg. Release validation builds the image with the argument and renders a bundle offline under a read-only root; the ordinary image build job still builds the default image only.
- **Evidence, 2026-12-06, development host (8-core WSL2, not the target).** One version 2 bundle of 3 scenes (525 frames, 21 s, one shot of each transition, synthetic narration), 1080x1920, one worker, run from the command line:

| | HyperFrames | Remotion |
|---|---|---|
| Wall time | 53.9 s | 50.4 s |
| Peak of the largest child process | 628 MiB | 711 MiB |
| Output | H.264, 1080x1920, 525 frames, AAC; decodes without errors | same |

The memory figure is the largest single process (`ru_maxrss`), not the process group, so it is not the number a container limit needs. The measurement below is still to do.

### What we know

Measured in `claude-project` on one 4-core machine, one real deliverable (6 scenes, 2473 frames at 25 fps, 98.9 s of voice), one render at a time:

| | HyperFrames | Remotion |
|---|---|---|
| Time to render all shots | 110 s (22.5 frames per second) | 176 s (14.1 frames per second) |
| Master | 22.5 MB | 20.4 MB |
| Media QA | PASS 13, WARN 0, FAIL 0 | PASS 13, WARN 0, FAIL 0 |
| Same scene rendered twice | identical frames | identical frames |

The two masters differ by 0.43 on average (worst 0.61) on a 0 to 255 scale over 12 sample frames. These are 2D scenes made of SVG images only.

### What we do not know

- **Memory.** It was not measured for either renderer in that test. In the engine, Remotion was killed at a 1200 MiB limit for one 8 s scene at 1080x1920 and finished with a 1500 MiB limit (#160). HyperFrames also runs Chrome, so its limit has to be measured, not assumed.
- **The target host.** Nothing was measured on a 2-core host or the Dell 5070 that is now the target node, and nothing on a video longer than about 110 s.
- **Determinism across machines.** It was checked for one scene on one machine.
- **3D and landscape scenes.** The original benchmark covered neither. See [render worker](../../workers/render/README.md) for current dimensions.

### Measurement before any limit is set

Run both renderers on the same bundle (the FRACTAL-005 bundle is the reference), at 1080x1920, one at a time, on the target host, and record in the [render worker README](../../workers/render/README.md): peak resident memory of the whole process group (browser included), wall time, frames per second, and the output size. Repeat once with a 1 CPU limit. A memory limit and a `max_seconds` default for HyperFrames are set from those numbers, with margin, and not before.

### Alternatives considered

- **A separate task type or capability per renderer.** The scheduler could then place a bundle on a worker that has its renderer, but the renderer would have to be known when the workflow is chosen, and the workflow is fixed by the intake setting. It also doubles the workflow definitions. We keep it as the fallback if we run workers with different renderers.
- **Two workflows (`production-render`, `production-render-hyperframes`).** Puts the choice on the operator's intake setting instead of the producer, which does not fit a package that names its own renderer.
- **HyperFrames only.** Faster in the one test, but it drops the renderer that already runs in the engine and has been measured on the host, and the test was one machine and one deliverable.

### Choices not confirmed

| Choice | Default |
|---|---|
| Who chooses the renderer | The producer, through the bundle field; `auto` lets the worker pick from what it carries |
| Default when the field is absent | `remotion` |
| Enabled renderers on a worker | Only `remotion` until HyperFrames is measured on the target host |
| Where the HyperFrames adapter lives | In this repository, ported, not imported |

### Documents that change at implementation

The format table above, the render worker README (task parameters, reason codes, settings, measurements), and the status of this section.

## Scene segments

HyperFrames draws a frame from the scene that owns it, so a scene can be recorded alone and the scenes joined afterwards. On a long video, editing one scene then redraws that scene and the others come from the worker's cache.

- **When the worker uses segments.** A HyperFrames render takes the segment path when the video is at least `SEGMENT_MIN_SECONDS` (300 s, the sum of `scene["frames"]` divided by `fps`) long, or when one of its scenes is already cached. A shorter video with nothing cached is drawn whole, as before. `VE_RENDER_SEGMENT_CACHE_MB=0` disables the cache and the segment path for a full video; a `scenes` preview still draws scene by scene without reading or storing segments. The Remotion renderer does not use segments.
- **The cache key.** A segment is stored under a hash of the whole one-scene HyperFrames project (relative file names and contents: page, scripts, images, clips, models), together with a segment version, the frame rate and the sha256 of `hyperframes/package-lock.json`. An edited picture, text or model changes the key of that scene alone; a changed frame rate or renderer lock changes every key. Entries live in `<VE_SCRATCH_DIR>/scene-segments` (or `VE_RENDER_SEGMENT_CACHE_DIR`), written atomically with a checksum, and the oldest entries are evicted by mtime until the cache fits `VE_RENDER_SEGMENT_CACHE_MB` (default 5120). An unreadable, corrupt or unwritable entry is a miss, never a render failure.
- **One scene at a time.** Each scene is drawn alone as a silent MP4 (picture only) and accepted only when its packet count, counted by `ffprobe -count_packets`, equals the `frames` the bundle declared for that scene. The accepted segments are joined in scene order with the FFmpeg concat demuxer and `-c copy` (no second encode). The narration is joined and muxed on the whole video once, as the whole-video path does, so audio stays in sync.
- **Provenance and fallback.** A video drawn scene by scene records `"segments": {"total": N, "reused": M}` in its provenance; a whole-video render has no `segments` key. Any failure on that path (renderer exit status, frame count mismatch, concat, narration or mux) renders the whole video instead and adds the warning `{"code": "render.segments_unavailable", "reason": ...}`. Cancellation is not swallowed: the task stops as it does on the whole-video path.
- **Preview output (`scenes`).** A task whose output spec holds only `scenes` (artifact `render.scenes`) always draws each scene alone on HyperFrames, short video or not, and returns a zip with `manifest.json` (`version`, `fps`, and per scene `id` from `bundle.json`, or the worker's `scene0`-style name when the bundle has none, `file` `sceneNNN.mp4`, `key` the segment key, `frames`, `seconds`) and one MP4 per scene, H.264 and AAC 48 kHz, with that scene's narration only and no music. With `VE_RENDER_SEGMENT_CACHE_MB` above 0 it shares the cache with the full render, so a later full render reuses the previewed scenes. A preview never falls back to the whole video: a renderer other than HyperFrames, a frame count mismatch, narration or mux failure fails the task with `render.segments_unavailable` (fatal, `detail.reason`). Its provenance records `"music": null` and `"segments": {"total": N, "reused": M}`. A `video` output is unchanged.

## Known gaps

Captions are timed per sentence by the voice and by text length inside a sentence, not per word; in a version 1 bundle the pictures of a scene share its time evenly, so a picture can lag the sentence about it. [Version 2](#version-2) ties each shot to narration words and fixes this ([#160](https://github.com/udienz/video-engines/issues/160)). A whole bundle has not been rendered at 1080x1920 on the target host.

## Development profile for character animation (v5)

The development profile accepts 1080×1920 scenes at 30 fps with Remotion.
The local harness and [dedicated development worker](studio.md#danau-toba-development-preview)
construct `RenderAdapter(…, allow_chase_preview=True)` and accept v5. The universal
production render worker also accepts v5, but only its advertised animation templates; it
accepts versions 1 through 6 and picks the composition from the version, so one container draws
every style. A single-purpose worker accepts only the versions its own mode was built for.

The original single-scene shot contains exactly `id`, `words` spanning the full narration,
`transition_in` with a zero-duration cut, and `template` equal to
`timun-mas-chase@1`. The worker rejects unknown templates, images, clips
and extra shot properties. The executable entry is fixed by the adapter.
The optional music object follows v4.

For `timun-mas-chase@1`, supply 8 to 12 seconds of speech with four timed sentences. Their roles in order
are running, looking back, the pursuit and reaching for the pouch. Timing must
match the WAV within 100 ms. Each cue needs at least six frames. The caption
and pose timeline use the same boundaries. Provenance records the template and
sentence timings. An executed template still needs visual review.

See the [development command](../../workers/render/local/README.md#adapter-preview).
Do not send the legacy `timun-mas-chase@1` format to intake or advertise it as a production capability.

### Reusable story shots

For a 2D story, use `story-run@1` for **every** scene. Each scene has one shot
covering every word with a zero-duration cut. Keep the four fields above and
add `environment` and `actors`. Each actor has one
action for each sentence, split at whitespace after a period, question mark
or exclamation mark. At least one character must appear. Leave absent
characters out of the map.

The [Danau Toba plan](../../config/examples/danau-toba-story.json) uses
`river`, `riverbank`, `village`, `yard`, `kitchen`, `trail`, `field`, `hill` and `lake`.
Its cast consists of `toba`, `ikan-emas`, `putri` and `samosir`. The worker
checks their actions against the allowlist in `bundle.py`. For ten Danau Toba
scenes lasting 50 to 60 seconds including the standard pauses, the worker
distributes spare frames across the scene tails to reach one minute.

The earlier `rice-fields` and `forest` scenes use these actors.

### Versioned 2.5D story template

The animation worker also accepts `story-run-2.5d@1` in a schema version 5
bundle. Each scene has exactly one shot with `id`, `template`, `words`,
`transition_in`, and `params`. The `params` object has exactly two fields:
`environment` (`forest` or `rice-fields`) and `actors`. `actors` contains at
least one of `timun-mas` and `buto-ijo`; each value is one supported action per
narration sentence. The worker refuses unknown fields, actors, environments,
actions, or mismatched sentence counts.

Every scene in a multi-scene bundle uses this same template. Sentence cues and
scene durations come from the canonical narration audio, so scripts can vary
in sentence count, timing, and total length within the workflow's render limit.
The composition reuses the existing SVG character sprites and Three.js
landscape. `workers/render/local/remotion/src/prototype/SHA256SUMS` checks the
character component; the animation capability advertises this template only
when that checksum and the Remotion/Three.js runtime dependencies are available. The prior
`story-run@1` and single-scene, four-sentence `timun-mas-chase@1` contracts
remain unchanged.

### Generic 2D scene deck

For explanatory scenes without the fixed `story-run@1` cast and environments,
use `scene-deck@1` in schema version 5. Each scene has one full-narration shot
and a `params` object containing only `background`, `camera`, and `elements`.
The background and paint values are six-digit hex colors. Camera movement is one
of `static`, `pan-left`, `pan-right`, `zoom-in`, or `zoom-out`. A scene has 1 to
40 uniquely named elements on a 360×640 logical canvas. The bounded element
types are `rect`, `circle`, `ellipse`, `line`, `arrow`, `label`, `layer`, and
`flow`; labels are plain text. Optional sentence-boundary tweens move or scale
elements, or change opacity. Arbitrary markup, URLs, CSS, fonts, and external
assets are not accepted. Multiple scenes use `scene-deck@1` consistently.

The worker draws these declarative primitives with the existing Remotion
animation composition. The capability advertises `scene-deck@1` only when its
component checksum in `workers/render/local/remotion/src/prototype/SHA256SUMS`
matches. This template does not require Three.js; the isolated worker still
requires its configured animation dependencies. Existing `story-run@1` and
`story-run-2.5d@1` bundles are unchanged.

| Actor | Actions |
| --- | --- |
| `timun-mas` | `walk`, `run`, `look-back`, `reach`, `carry` |
| `buto-ijo` | `walk`, `run`, `look-back` |

Characters move forward. A glance turns the head and a reach lifts the pouch.
Use `carry` to keep it visible in later sentences. The shot starts a fresh
local animation clock. Within it, changes in cadence preserve stride phase.
Each scene has its own WAV, lead and tail. Sentence cues drive captions and
actions. The worker checks the cue count, six-frame minimum and 100 ms
audio tolerance before rendering. The artifact timeline records each
environment and sentence's actions on the full video clock.

To review motion, sample frames within each cue and across cuts. Compare
feet to hips, head direction to torso, and the pouch to the hand. Camera
movement by itself cannot verify an action. Check that the last sentence
of a scene is audible before the next scene starts.
