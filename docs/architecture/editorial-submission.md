# Editorial Submission

An agent outside Video Engines writes a complete editorial package and sends it in one call. Studio checks it, stores it as a new Video, and starts production at the package step. No editor session runs on our side. The [decision record](../decisions/external-editorial-submission.md) says why it works this way.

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
- `profile_key` is optional: a profile from `capabilities`. It sets what the request leaves out.
- `source` is what the sender says about itself. The dashboard shows it as such; nothing verifies it. The identity comes from the token.
- `files` holds text only, `text/markdown` or `application/json`. No links are fetched and no archives or pictures are accepted.

`submit.py pack DIR --request request.json` builds the envelope from a folder and computes the hashes.

## The documents

`capabilities.documents` lists them. Required: the Topic, `FAMILY.md`, `VIDEO.md`, `deliverable.md`, `scenes.json`, `storyboard.json`, `handoff.md` and the review note. [`studio-files.md`](../../runner/templates/studio-files.md) shows each of them, and [the compose guide](../../runner/templates/compose/README.md) shows how to draw a scene. Two files are normally written by a runner script, so here is their shape:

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

The narration of each scene is the same text in `deliverable.md`, `scenes.json` and `storyboard.json`, character for character. Every claim in `deliverable.md` has a source URL. The review note says that the sender checked its own work; Studio stores it as the sender's statement and not as an independent review. QC still runs after the render.

## Sending

```bash
python3 submit.py capabilities
python3 submit.py topics --preset science-short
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

- The whole body may be 1.5 MiB. The owner changes it with `studio.submission.max_kib` (256 to 1920 KiB) in Settings > Production; the edge proxy stops at 2 MiB. Over it: 413 `studio.submission_too_large`.
- At most 64 files. `capabilities.limits` has the current numbers.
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
| 413 | `studio.submission_too_large` | Shorten the documents |
| 422 | `studio.submission_invalid` | Fix `details.problems`: `schema.*` is the envelope, `studio.*` the documents and identity, `check.*` the shared package check |
| 429 | | Too many requests. Wait, then retry |
| 503 | `studio.check_busy`, `studio.check_unavailable` | Nothing was stored. Retry with the same key; if it stays, tell the owner |

`check.*` comes from `runner/scripts/studio_check.py`, the same file Studio's own sessions run. The API image carries it, so the rules exist once.

## What a submission cannot do yet

- Long Videos, revisions and translations. Revisions and translations of an accepted Video are made in Studio.
- Pictures or other binary files. Scenes are drawn with `compose@1` or a science template.
- Library pictures and illustrations cannot be chosen. 3D models are matched from `visual-requirements.json`.
- A message when the status changes. Poll `GET /submissions/{id}`; once a minute is enough.
