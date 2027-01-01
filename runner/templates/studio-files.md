# Files of one Studio Video

Every file a session writes, in the shape the checks accept. The example below is a complete Video
that passes. Copy the shapes and replace the content; nothing else about the format is hidden in the scripts.

## Order

1. Write the topic file.
2. `python3 scripts/video_manifest.py new-family --title "..." --topic <topic id> --slug <slug>`
3. `python3 scripts/video_manifest.py new-video --family <slug> --language id-ID --format short`
   (`long` for landscape). It prints `videos/<video_id>/VIDEO.md` and writes `FAMILY.md` and `VIDEO.md`: leave both.
4. Write the files below in `videos/<video_id>/`.
5. `python3 scripts/studio_check.py <video_id>` lists every problem at once. Fix them and run it
   again until it prints `OK`. A line that starts with `look:` is advice.

The narration of a scene is the same text, character for character, in `deliverable.md` (between
“ and ”), `scenes.json` and `storyboard.json`. Write all three from one small script.

## Example

### topics/TOP-SCI-BUOYANCY-001-balon-udara-panas.md

`primary_domain` is a domain such as `SCI`, `SCI.PHYSICS`, `SCI.EARTH`, `SCI.BIOLOGY`, `SCI.ASTRONOMY`, `GEO`,
`HISTORY` or `SOC.PSYCHOLOGY`. `themes` and `editorial_lenses` need one entry or more, in these forms;
`LENS.EXPLAINER`, `LENS.CAUSE_AND_EFFECT`, `LENS.PROCESS` and `LENS.HISTORICAL_NARRATIVE` are in use.
There is no registry file to look up.

```markdown
---
id: TOP-SCI-BUOYANCY-001
revision: "1.0"
status: ACTIVE
title: Balon udara panas
summary: Udara panas lebih renggang, jadi balon terdorong naik.
central_question: Kok bisa balon naik tanpa mesin?
scope:
  included: [gaya apung udara]
  excluded: [navigasi balon]
brand_id: science
taxonomy:
  primary_domain: SCI.PHYSICS
  secondary_domains: []
  themes: [THEME.INVISIBLE_FORCES]
  editorial_lenses: [LENS.EXPLAINER]
---

# Balon udara panas
```

### deliverable.md

`brand_id` comes from `.studio/task.json`. One source URL per claim under "Sumber".

```markdown
---
deliverable_id: DEL-BUOYANCY-001
title: Kenapa Balon Udara Bisa Naik?
topic_id: TOP-SCI-BUOYANCY-001
revision: 1.0
status: DRAFT
brand_id: science
language: id-ID
format: short
---

# Kenapa Balon Udara Bisa Naik?

| Adegan | Narasi |
|---|---|
| S1 | “Udara di dalam balon dipanaskan. Balon pun naik.” |

## Sumber

- https://www.grc.nasa.gov/www/k-12/airplane/hotair.html
```

### scenes.json

`visual.type` is `photo`, `ai_image`, `model`, `render` or `vector`. `model` is a finished 3D model
file (GLB) that Studio finds or makes and places; `render` shows a still of one; `vector` is an
illustration Studio draws from `picture` (cross-sections, orbits, processes, story pictures). Shapes
you draw with code are never shown; a drawing or model of Studio may move, see `choreography` below. `picture` says what an `ai_image`, `model`, `render` or `vector`
scene shows; for a model it is the background and the fallback. `license` is `standard` or `creative_commons`, and the
three flags are booleans. A scene with a picture lists its id in `assets`; the picture scripts fill it in.

```json
{
  "handoff_id": "balon-udara-panas_id_short_std",
  "deliverable_id": "DEL-BUOYANCY-001",
  "title": "Kenapa Balon Udara Bisa Naik?",
  "language": "id-ID", "width": 1080, "height": 1920, "fps": 30,
  "scenes": [
    {
      "id": "S1",
      "narration": "Udara di dalam balon dipanaskan. Balon pun naik.",
      "screen_text": "UDARA PANAS",
      "visual": {"type": "model", "reason": "One object that is worth seeing from all sides.",
                 "picture": "A red hot air balloon with a wicker basket over green fields, seen from below."}
    }
  ],
  "publish": {
    "description": "Kenapa balon udara bisa naik.\n\nSumber:\n- https://www.grc.nasa.gov/www/k-12/airplane/hotair.html",
    "tags": ["balon udara", "sains"],
    "license": "standard", "embeddable": true, "public_stats_viewable": true, "contains_synthetic_media": true,
    "category_id": "28",
    "thumbnail_text": "Balon bisa terbang?", "thumbnail_scene": "S1",
    "localizations": {
      "en": {"title": "Why does a hot air balloon rise?", "description": "Why a hot air balloon rises."}
    }
  }
}
```

A `vector` or `model` scene whose narration explains a movement also says what the viewer sees move:

```json
"visual": {
  "type": "vector", "reason": "The push of the ground on the water cannot be photographed.",
  "picture": "Cross-section of the sea: rock below in two blocks, water above. Labels: Air, Dasar laut.",
  "choreography": [
    {"moves": "right rock block", "action": "jumps straight up by a step", "from": "level with the left block",
     "to": "a step higher", "purpose": "The ground moves up, not sideways.", "cue": "Dasar laut terangkat",
     "until": "mendadak"},
    {"moves": "water above it", "action": "is lifted into a hump", "from": "flat surface", "to": "raised hump",
     "purpose": "The lifted ground lifts the water.", "cue": "air ikut terdorong"}
  ]
}
```

`cue` and `until` are copied from the narration of that scene; every other field is short English text.
There are one to six beats. `python3 scripts/studio_check.py` says which one does not hold.

A beat that turns the whole object rigidly (its `action` says rotate, spin or berputar) may set its
own `"rpm"` from 0.1 to 30; negative turns the other way, and leaving it out uses the server's
`visual.model3d.spin_rpm` (5.6). A still model with no clip turns about its thinnest axis, with a
fixed camera, so a ring spacecraft needs no moving parts. The `cue` must still appear in the
narration.

The last four `publish` fields are optional; fill them all:

- `category_id`: the YouTube category of this video: `27` education, `28` science and technology,
  `24` entertainment (stories and legends), `1` film and animation, `22` people and blogs.
- `thumbnail_text`: 2 to 5 words that make a viewer curious, true to the video. `thumbnail_scene`:
  the scene whose picture reads best small. Studio writes the words on that picture itself, so do
  not ask for a picture with text.
- `localizations`: the title and description in one other language (`en` for an Indonesian video,
  `id` for an English one), saying the same facts and keeping the source URLs.

### storyboard.json

One entry per scene, in scene order, with its `narration`.

```json
[
  {"narration": "Udara di dalam balon dipanaskan. Balon pun naik."}
]
```

### storyboard.md

```markdown
# Storyboard

| Adegan | Yang dilihat penonton | Teks layar |
|---|---|---|
| S1 | Balon merah naik pelan. | UDARA PANAS |
```

### visual-requirements.json

One entry per object a `model` or `render` scene shows. `actions` names movement of parts that the
narration explains ("pestle rises and falls"), or a rigid rotation of the whole object ("ring spins
about its axis"); leave it out when the scene has a `choreography`. A still model satisfies a
rotation; other actions need a model that really moves, and the scene keeps its picture when none can
be had. Two objects that move relative to each other (the Moon around the Earth) are one requirement for the whole system (`Earth–Moon system with an ocean layer`), so that one model can move both. Put the plain English name first in `concept`. Optional fields: `shot_ids`, `required`,
`projection`, `style`, `actions`, `factuality`, `preferred_formats`, `continuity_key`. No other field and no null.
`category` is lower case.

```json
{
  "schema_version": 1,
  "requirements": [
    {"requirement_key": "balloon", "concept": "Hot air balloon with a wicker basket", "category": "prop",
     "scene_ids": ["S1"], "features": ["round envelope", "basket"],
     "projection": "perspective", "preferred_formats": ["glb"]}
  ]
}
```

### handoff.md

```markdown
---
handoff_id: balon-udara-panas_id_short_std
deliverable_id: DEL-BUOYANCY-001
topic_id: TOP-SCI-BUOYANCY-001
brand_id: science
revision: 1.0
status: DRAFT
language: id-ID
target_platforms: [youtube, tiktok, instagram]
handoff_decision: AUTO_ACCEPT
---

# Handoff
```

### handoffs/reviews/balon-udara-panas_id_short_std-r1.0.md

The file name is `<video_id>-r<revision>.md`. Keep the three labels as they are.

```markdown
- **Decision ID:** QA-balon-udara-panas_id_short_std-r1.0
- **Tanggal:** 2026-12-24
- **QA:** PASS

Notes, one line per thing fixed or left open.
```

Older documents may hold a `compose` drawing in `storyboard.json`. It is ignored: the scene shows a
picture or a model instead.
