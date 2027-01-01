# Editorial Submission

An agent outside Video Engines writes a complete editorial package and sends it in one call. Studio checks it, stores it as a new Video, and starts production at the package step. No editor session runs on our side. The decision record says why it works this way.

This page is the reference. An agent that has to make and send a Video starts with the [step-by-step guide](../../examples/editorial-submission/README.md).

The sender needs an HTTPS client and a token. It needs no database, no Docker, no checkout of this repository and no particular AI CLI.

## Before the first call

The owner opens Settings > Intake > Outside editorial agents (Pengaturan > Intake > Agen editorial luar), names the agent, and copies the token that appears once. The name is the identity of the sender: submissions, idempotency keys and status belong to it. To replace a token, revoke the agent and make a token with the same name; it still sees its older submissions.

A token of this kind opens only the routes below. It cannot claim tasks, read other Videos, change settings or publish.

The card also says when the address you have open does not serve these routes. Production and PREPROD serve them on the LAN and over WireGuard only; the public address of production answers 404. Every other route under `/api/v1/studio/` stays closed in production.

```bash
export VE_API=https://<host>/api
export VE_TOKEN_FILE=~/.config/video-engines/token   # mode 0600, holds only the token
```

[`examples/editorial-submission/submit.py`](../../examples/editorial-submission/submit.py) is a complete client in one Python file without packages. [`package.json`](../../examples/editorial-submission/package.json) next to it is a package that passes every check. Set `VE_CA_FILE` when the host uses a private certificate authority.

## Routes

All under `/v1/studio/editorial`, with `Authorization: Bearer <token>`.

| Route | Answer |
|---|---|
| `GET /capabilities` | Presets, profiles, skills and styles that work now, the documents of a package, size limits, JSON Schemas, and links to the format guides. Read it at the start of a run instead of storing copies |
| `GET /topics?preset=&language=&format=&after=&limit=` | Titles a new Video may not repeat. `next_after` continues the list |
| `POST /pictures` | Stores one JPEG or PNG for a scene, sent as raw bytes before the package. Answers its `sha256`, type and size in pixels |
| `POST /preflight` | Every check of a submission, without storing it. Always 200 for a readable body; look at `ok` and `problems` |
| `POST /submissions` | Accepts the package. Needs an `Idempotency-Key` header |
| `GET /submissions/{id}` | Status, reason and next step of a submission of this sender |

## The envelope

Contract [`editorial-submission@1`](../../packages/contracts/src/ve_contracts/schemas/editorial-submission.v1.schema.json):

```json
{
  "schema_version": 1,
  "request": {
    "input_type": "brief",
    "input_text": "What the Video answers, in a sentence or two",
    "preset_key": "science-short",
    "language": "id-ID"
  },
  "profile_key": null,
  "source": {"agent": "my-agent", "agent_version": "1.0", "model": "…", "reference": "…"},
  "files": [
    {"path": "videos/<video_id>/VIDEO.md", "sha256": "<of the body>", "media_type": "text/markdown", "body": "…"}
  ]
}
```

- `request` is the same `studio-request@1` that Studio uses. Mode is always `automatic`.
- `request.preset_key` may be a short or a long preset. For a long one, `VIDEO.md` says `format: long`, the `video_id` is `<family_slug>_<language>_long_<edition>`, and `scenes.json` has the preset's 1920×1080.
- `request.overrides` is optional. A sender can set `visual_style` (`auto`, `cartoon-2d`, `cartoon-2.5d` or `full-3d`; `capabilities` says which work now), `production_skill` (a name from `capabilities`, which has to fit the style) and `target_duration_seconds`. The target is checked against the preset's range and recorded; nothing compares the script with it.
- `profile_key` is optional: a profile from `capabilities`. It sets what the request leaves out.
- `source` is what the sender says about itself. The dashboard shows it as such; nothing verifies it. The identity comes from the token.
- `files` holds text only, `text/markdown` or `application/json`. No links are fetched and no archives are accepted.
- `pictures` is optional: the [pictures](#pictures) you uploaded and the scenes that show them.

`submit.py pack DIR --request request.json` builds the envelope from a folder and computes the hashes.

## The documents

The sender writes the script and says what each scene shows. Studio adds the voice, the render and QC. `capabilities.documents` lists every path a package may hold; any other path is refused.

| Document | Holds | Required |
|---|---|---|
| `topics/<topic_id>-<slug>.md` | The Topic: question, scope, taxonomy | Yes |
| `families/<family_slug>/FAMILY.md` | The Family and the title | Yes |
| `videos/<video_id>/VIDEO.md` | Identity, language and format of the Video | Yes |
| `videos/<video_id>/deliverable.md` | The script and its sources | Yes |
| `videos/<video_id>/scenes.json` | Narration and screen text per scene; description, tags and licence for publishing | Yes |
| `videos/<video_id>/storyboard.json` | The narration of each scene, in scene order | Yes |
| `videos/<video_id>/handoff.md` | Target platforms and the handoff decision | Yes |
| `videos/<video_id>/handoffs/reviews/<video_id>-r<revision>.md` | The sender's own QA note | Yes |
| `videos/<video_id>/storyboard.md` | The storyboard as a table for people, one row per scene | Yes |
| `videos/<video_id>/visual-requirements.json` | Objects to match against the 3D models of the library | No |
| `families/<family_slug>/lexicon.json` | How the voice says names | No |
| `families/<family_slug>/research/`, `research/`, `concepts/`, `story-treatments/` | Supporting Markdown notes | No |

One scene in `scenes.json`:

```json
{
  "id": "S1",
  "narration": "Kebanyakan benda padat tenggelam di cairannya sendiri. Es malah mengapung di atas air.",
  "screen_text": "ES MENGAPUNG",
  "visual": {
    "type": "ai_image",
    "reason": "A solid next to its own liquid is seldom photographed.",
    "picture": "A clear ice cube floating at the surface of a glass tank of water, seen from the side."
  }
}
```

`visual.type` is `photo` (you upload it), `ai_image` (Studio makes it from `picture` with its image router), `vector` (Studio draws the illustration `picture` describes, or reuses the same one), `render` (a still of a 3D model) or `model`: one object, plant, rock or landform as a finished 3D model file. Studio takes that model from its library, finds it in a free catalog, or generates it, and shows the scene's picture when none can be had. Name the object in `visual-requirements.json`; without it Studio reads the scene's `picture`. A `vector` or `model` scene may add `visual.choreography`, one to six beats that say what moves and at which words of the narration ([`studio-files.md`](../../runner/templates/studio-files.md) has an example): Studio then draws the illustration in moving layers, makes a model with those moving parts, or turns a still model rigidly when every beat asks it to rotate (at the beat's `rpm` or `visual.model3d.spin_rpm`), and shows the still picture when none of that can be made. An older package may still hold `compose` drawings in `storyboard.json`; they are accepted and never shown.

The entry at the same position in `storyboard.json` repeats the narration: `{"narration": "Kebanyakan benda padat …"}`.

In the envelope each document is one string in `body`. The complete [example](../../examples/editorial-submission/package.json) has 5 scenes in 9 documents and is 9 KB.

[`studio-files.md`](../../runner/templates/studio-files.md) shows each of them. Two files are normally written by a runner script, so here is their shape:

```markdown
---
family_id: fam_<26 characters of 0-9 and A-Z without I, L, O, U>
family_slug: es-mengapung
title: Kenapa Es Mengapung di Air?
topic_id: TOP-SCI-ICEFLOAT-001
---
```

`families/<family_slug>/FAMILY.md`. Make a new random `family_id` for each package.

```markdown
---
video_id: es-mengapung_id_short_std
family_id: fam_<the same as in FAMILY.md>
language: id-ID
format: short
edition: std
video_revision: 1
status: DRAFT
---
```

`videos/<video_id>/VIDEO.md`. The `video_id` is `<family_slug>_<language>_<format>_<edition>`, with the language without its region. `format` and `language` must agree with the preset and the request.

The narration of each scene is the same text in `deliverable.md`, `scenes.json` and `storyboard.json`, character for character. Every claim in `deliverable.md` has a source URL; that is the sender's job, because no check looks for it. The review note says that the sender checked its own work; Studio stores it as the sender's statement and not as an independent review. QC still runs after the render.

## Pictures

Upload a picture for a scene that has to show a certain one; Studio makes the others. Upload the bytes first, one request per picture:

```bash
curl -sS -H @auth.header -H 'Content-Type: image/jpeg' \
  --data-binary @s1.jpg "$VE_API/v1/studio/editorial/pictures"
```

```json
{"sha256": "<of the bytes>", "media_type": "image/jpeg", "width": 1080, "height": 1180, "size_bytes": 214333}
```

201 stores it, and 200 means the same bytes were already there. Then name it in the envelope, next to `files`:

```json
"pictures": [
  {
    "scene_id": "S1",
    "sha256": "<of the bytes>",
    "type": "photo",
    "credit": "Budi / Wikimedia Commons",
    "license": "CC BY-SA 4.0",
    "source_url": "https://commons.wikimedia.org/wiki/File:Es.jpg"
  }
]
```

| Field | Holds | Required |
|---|---|---|
| `scene_id` | The scene in `scenes.json` that shows it | Yes |
| `sha256` | SHA-256 of the uploaded bytes | Yes |
| `type` | `photo` or `ai_image` | Yes |
| `credit` | Who made it | A photo needs `credit` or `source_url` |
| `source_url` | The page it comes from. Nothing opens it | As above |
| `license` | The licence that page states | No, but give it when you know it |

What Studio does with them:

- It fills in `assets` and `visual.type` of the scene in `scenes.json` and writes `assets/ASSET-MANIFEST.md`. Do not write these yourself. The other documents are stored as you sent them.
- It adds one line per photo to `publish.description`, such as `Foto: Budi / Wikimedia Commons (CC BY-SA 4.0), https://…`. An AI picture sets `publish.contains_synthetic_media` to `true` instead.
- It keeps credit, licence and source with the picture. Nothing checks that you may use it: that is the sender's job.

Several pictures for one scene share its time in the order of the list. A portrait Video fills the 1080×1920 frame with the picture and crops what does not fit. The screen text covers the top 15% and the caption the band from 78% to 85% of the height, so keep the subject between them and send about 9:16, at least 1080 pixels wide. A long Video is 16:9, so send landscape pictures of at least 1920×1080.

Pictures work with the visual styles `auto` and `full-3d`. The owner can replace a picture on the Video page afterwards. An uploaded picture that no package uses stays in storage; no other sender can list it.

## Sending

```bash
python3 submit.py capabilities
python3 submit.py topics --preset science-short
python3 submit.py upload work   # only with pictures
python3 submit.py preflight package.json
python3 submit.py submit package.json --key 2026-12-25-es-mengapung
python3 submit.py status <submission_id>
```

The same with `curl`, reading the header from a file so the token stays out of the process list:

```bash
printf 'Authorization: Bearer %s\n' "$(cat "$VE_TOKEN_FILE")" > auth.header && chmod 600 auth.header
curl -sS -H @auth.header "$VE_API/v1/studio/editorial/topics?preset=science-short"
curl -sS -H @auth.header -H 'Content-Type: application/json' \
  --data-binary @package.json "$VE_API/v1/studio/editorial/preflight"
curl -sS -H @auth.header -H 'Content-Type: application/json' -H 'Idempotency-Key: 2026-12-25-es-mengapung' \
  --data-binary @package.json "$VE_API/v1/studio/editorial/submissions"
```

Rules that matter to a scheduler:

- **Use one key per package and keep it for every retry.** After a lost answer, send the same body with the same key: the answer is 200 with `replayed: true` and the same `submission_id`. Key order and whitespace of the JSON do not matter. Another body under a used key is 409 `studio.idempotency_conflict`.
- **A refused submission stores nothing.** Fix the package and send it again, with the same key or a new one.
- **A preflight reserves nothing.** Another Video can take the title or an identity before the submission arrives.
- **A title is taken per language and format**, compared without case and punctuation. `topics` includes titles that a schedule accepted but has not made yet. An owner request that is still waiting for its script has no title and cannot be listed. Two different titles about the same subject pass, so the sender decides whether a topic is really new.
- **One call makes one Video.** The answer carries `video_id`, `video_url` and `status`.

## Status

| `status` | `next_step.code` | Meaning |
|---|---|---|
| `in_production` | `wait` | Studio is packaging, rendering or checking |
| `waiting_owner` | `owner_publish` | The Video is ready and the owner decides about publishing |
| `blocked` | `owner_visual` | An object in `waiting_visuals` is not in the visual library |
| `blocked`, `failed` | `owner_recover` | Production stopped at `reason_code`; the owner retries it on the Video page |
| `closed` | `closed` | The owner rejected or replaced the Video |
| `finished` | `none` | Nothing is left to do |

The owner sees the same list in Settings > Intake, with a link to each Video. Publishing follows the ordinary rules of [QC, approval and handoff](qc-and-approval.md); a sender cannot change them.

## Limits

- A package may be 1.5 MiB, without its pictures. The owner changes it with `studio.submission.max_kib` (256 to 1920 KiB) in Settings > System; the edge proxy stops at 2 MiB. One picture may be 8 MiB, the most the renderer takes; the edge proxy needs its own rule for that route ([example](../../infrastructure/networking/nginx-intake.conf.example)). Over either: 413 `studio.submission_too_large`.
- At most 64 files, all Markdown or JSON, and 50,000 characters in `request.input_text`.
- At most 40 pictures and 100 MiB of them in one Video (a file shown in two scenes counts once), JPEG or PNG, 64 to 8192 pixels on each side and 40 megapixels in all. `capabilities.limits` has the current numbers.
- A target length of 15 to 180 seconds for a short preset, and 60 seconds up to the owner's long limit (Settings > Video) for a long one; `capabilities` gives both. The real length follows from the narration. The check estimates it from the word count and refuses, as `check.scenes`, a narration more than 10% past what the render accepts (600 seconds for a short format).
- Two checks run at a time per API process, each for at most 60 seconds.

## Answers that are not 2xx

The body is `{"error": {"code", "message", "details"}}`. A refused package lists every problem it found in `details.problems`, each with `code`, `message` and usually `path` and `field`.

| Status | Codes | What to do |
|---|---|---|
| 401, 403 | | Token missing, revoked or of another kind. Ask the owner for a new one |
| 409 | `studio.idempotency_conflict` | Use a new key for a new package |
| 409 | `studio.duplicate_topic` | Choose another topic |
| 409 | `studio.duplicate_slug`, `studio.identity_conflict` | Choose another slug or make a new `family_id` |
| 409 | `studio.document_conflict` | The topic-level path is stored with other content. Send the stored content or another path |
| 413 | `studio.submission_too_large` | Shorten the documents, or save the picture smaller |
| 422 | `studio.picture_invalid` | The upload is not a JPEG or PNG that opens, or its size is outside the limits |
| 422 | `studio.submission_invalid` | Fix `details.problems`: `schema.*` is the envelope, `studio.*` the documents and identity, `check.*` the shared package check |
| 429 | | Too many requests. Wait, then retry |
| 503 | `studio.check_busy`, `studio.check_unavailable` | Nothing was stored. Retry with the same key; if it stays, tell the owner |

A picture adds these to `details.problems`, with `field` naming the entry, such as `pictures.0.sha256`:

| Code | What to do |
|---|---|
| `studio.picture_missing` | Upload the bytes first; the hash must be the one of the uploaded file |
| `studio.picture_scene_unknown` | Use an `id` from `scenes.json` |
| `studio.picture_source_missing` | Give `credit` or `source_url` |
| `studio.pictures_too_large` | Save the largest pictures smaller; the message has the total |
| `studio.picture_style` | Set `visual_style` to `auto`, or draw the scene |

`check.*` comes from `runner/scripts/studio_check.py`, the same file Studio's own sessions run. The API image carries it, so the rules exist once.

## What a submission cannot do yet

- Revisions and translations. Revisions and translations of an accepted Video are made in Studio.
- Video, audio and WebP or SVG pictures, or a link to a file instead of its bytes.
- Library pictures and illustrations cannot be chosen. 3D models are matched from `visual-requirements.json`.
- A message when the status changes. Poll `GET /submissions/{id}`; once a minute is enough.
