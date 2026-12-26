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
   again until it prints `OK`. A line that starts with `look:` is advice about the drawing.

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

`visual.type` is `photo`, `ai_image` or `drawing` (only in `auto`). `license` is `standard` or `creative_commons`, and the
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
      "visual": {"type": "drawing", "reason": "Shows a force, which a photo cannot."}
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

The last four `publish` fields are optional; fill them all:

- `category_id`: the YouTube category of this video: `27` education, `28` science and technology,
  `24` entertainment (stories and legends), `1` film and animation, `22` people and blogs.
- `thumbnail_text`: 2 to 5 words that make a viewer curious, true to the video. `thumbnail_scene`:
  the scene whose picture reads best small. Studio writes the words on that picture itself, so do
  not ask for a picture with text.
- `localizations`: the title and description in one other language (`en` for an Indonesian video,
  `id` for an English one), saying the same facts and keeping the source URLs.

### storyboard.json

One entry per scene, in scene order, with `narration` and `compose` (fields below).

```json
[
  {
    "narration": "Udara di dalam balon dipanaskan. Balon pun naik.",
    "compose": {
      "projection": "layered", "background": "#dff1fb",
      "objects": [
        {"id": "balloon", "kind": "sphere", "position": [0, 0, 0], "radius": 1.2, "color": "#d9534f"},
        {"id": "basket", "kind": "box", "parent": "balloon", "position": [0, -1.7, 0], "size": [0.6, 0.4, 0.5], "color": "#8a5a2b"},
        {"id": "title", "kind": "label", "position": [0, 3.2, 0], "text": "UDARA PANAS", "font_size": 0.4, "color": "#22313f"}
      ],
      "motions": [
        {"type": "keyframes", "target": "balloon", "property": "position", "ease": "smooth",
         "keys": [{"t": 0, "value": [0, -0.6, 0]}, {"t": 1, "value": [0, 0.8, 0]}]}
      ]
    }
  }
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

`requirement_key` equals the `id` of the object that draws it. Optional fields: `shot_ids`, `required`,
`projection`, `style`, `actions`, `factuality`, `preferred_formats`, `continuity_key`. No other field and no null.
`category` is lower case.

```json
{
  "schema_version": 1,
  "requirements": [
    {"requirement_key": "balloon", "concept": "Hot air balloon with a wicker basket", "category": "prop",
     "scene_ids": ["S1"], "features": ["round envelope", "basket"]}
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

## compose@1 fields

A field that is not listed is refused. Colours are `#RRGGBB`. Ids match `[a-z][a-z0-9_-]{0,31}`.

Object, every kind: `id`, `kind`, `position` [x,y,z], `rotation` (degrees), `scale` 0.01 to 20, `color`,
`opacity` 0.15 to 1, `edges` (boolean), `parent` (an earlier id). Extra fields per kind:

| Kind | Fields |
|---|---|
| `box` | `size` [w,h,d], `segments` 1 to 32 |
| `rect`, `plane` | `size` [w,h] |
| `sphere`, `circle` | `radius` |
| `ellipse` | `radius` [x,y] |
| `cylinder` | `radius_top`, `radius_bottom`, `height`, `segments` |
| `cone` | `radius`, `height` |
| `capsule` | `radius`, `height`, `segments` |
| `torus` | `radius`, `tube`; not in `flat` |
| `polygon` | `points`: 3 to 24 pairs [x,y] |
| `line`, `arrow`, `rod` | `from` [x,y,z], `to` [x,y,z], `width` 0.01 to 2 |
| `label` | `text` (1 to 80 characters, one line), `font_size` 0.2 to 3 |
| `figure` | `body`, `height` 0.5 to 6, `palette` {primary, secondary, skin}, `face`, `accessory`, `facing`, `character`, `appearance` |

Depth z: -10 to 10 in `flat`, -30 to 5 in `layered`, -50 to 50 in `perspective`; x and y -50 to 50.

Motion, every type: `type`, `target`, and either `t` [start,end] from 0 to 1 or `sentences` [start,end]. Extra fields:

| Type | Fields |
|---|---|
| `keyframes` | `property` (position, rotation, scale, opacity, color), `keys` 2 to 32 of {`t`, `value`} with rising `t`, `ease` (linear, smooth, in, out) |
| `oscillate` | `property` (position, rotation), `axis` x, y or z, `amplitude`, `period_s` 0.1 to 30, `phase_deg`, `damping` 0 to 5 |
| `spin` | `axis`, `turns_per_s` -5 to 5 |
| `orbit` | `center` [x,y,z] or `around` (an id), `radius`, `period_s`, `axis` |
| `path` | `points` 2 to 16, `ease`, `orient` (boolean) |
| `bend` | `axis` x or z, `amplitude`, `profile` (linear, quadratic), `period_s`, `phase_deg`, `damping`; needs `segments` 4 or more |
| `follow` | `leader` (an id), `point` (top, center), `offset` [x,y,z] |
| `action` | `action` (idle, walk, run, jump, wave, point, look, talk, sit, fall, carry), `speed` 0.25 to 3; figures only |

Camera: `move`, `ease` (linear, smooth), `from`, `to`. `flat` moves are static, pan and zoom, with poses
{`center` [x,y], `zoom` 0.5 to 3}. Other projections move by static, orbit, dolly or fly, with poses {`pos`, `target`, `fov` 10 to
100, `angle`, `dist`, `height`}.

`templates/compose/README.md` explains layout, people and the science families.
