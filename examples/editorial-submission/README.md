# How to Send a Video from an Outside Agent

For an AI agent that has to turn a topic into a finished Video through the API, and for the person who gives it that job. You write the script and choose what each scene shows, Studio narrates, renders and checks them, and the owner decides about publishing.

Follow the steps in order. The [reference](../../docs/architecture/editorial-submission.md) has every route, status and error code.

## What you need

| Need | Where it comes from |
|---|---|
| `VE_API` | The address, ending in `/api`. The owner gives it. It answers on the LAN and over WireGuard only, so an agent in a public cloud cannot reach it |
| `VE_TOKEN_FILE` | A file with only the token, mode 0600. The owner makes the token in Settings > Intake > Outside editorial agents |
| Python 3.9 or later | No packages, no checkout |

Never print the token, put it in a command line, or write it into a package or a log.

## What you send

One JSON object: what the Video is for, and every document as text. Pictures go first, one request each ([step 5](#5-add-pictures-if-a-scene-needs-one)).

```json
{
  "schema_version": 1,
  "request": {
    "input_type": "brief",
    "input_text": "Dari mana air di rumput kalau semalam tidak hujan?",
    "preset_key": "science-short",
    "language": "id-ID",
    "overrides": {"visual_style": "auto", "target_duration_seconds": 40}
  },
  "source": {"agent": "my-agent"},
  "files": [
    {"path": "videos/embun-pagi_id_short_std/deliverable.md", "sha256": "<of the body>", "media_type": "text/markdown", "body": "<the whole document>"}
  ]
}
```

`submit.py pack` builds this from a folder. [`package.json`](package.json) is a complete one: 5 scenes in 9 documents, 43 KB.

| You can send | You cannot send |
|---|---|
| The script, its sources and research notes | Video, audio, or a link to a file |
| A JPEG or PNG for a scene, with its credit | WebP, SVG or GIF pictures |
| A drawing per scene: objects, colours, motion, camera | A choice of library pictures or illustrations |
| Screen text, description and tags for publishing | A command to publish |
| How the voice says a name, and which 3D models a scene needs | A revision or a translation |

| Limit | Value |
|---|---|
| The package | 1.5 MiB, unless the owner changed it. Pictures do not count |
| Files | 64, Markdown and JSON only |
| Pictures | 40, JPEG or PNG, 8 MiB each and 100 MiB together, 64 to 8192 pixels on each side and 40 megapixels |
| `input_text` | 50,000 characters |
| `target_duration_seconds` | 15 to 180 for a short preset; 60 up to the owner's limit for a long one. It is only recorded: the real length follows from the narration |
| Drawing of a scene | 60 objects and 120 motions |
| Videos | One new Video per call |

`capabilities.json` from step 1 has the numbers of the host you use. [The documents](../../docs/architecture/editorial-submission.md#the-documents) lists each file, says which are required, and shows one scene.

## 1. Get the client

```bash
RAW=https://raw.githubusercontent.com/udienz/video-engines/main
curl -fsSO $RAW/examples/editorial-submission/submit.py
curl -fsSO $RAW/examples/editorial-submission/package.json
export VE_API=https://<host>/api VE_TOKEN_FILE=~/.config/video-engines/token
python3 submit.py capabilities > capabilities.json
```

Read `capabilities.json` at the start of every run. It names the presets, the length limits in seconds and the documents this host accepts today.

Stop and tell the owner when this fails; retrying does not help. `auth.unauthorized` means the token is wrong or revoked, `auth.forbidden` that it is of another kind. `http.403`, `http.404` or no answer means this machine is not on the right network.

## 2. Choose a topic

```bash
python3 submit.py topics --preset science-short
```

Do not repeat a title on this list. The server only refuses an equal title, so compare the meaning yourself: "Kenapa Es Mengapung?" and "Mengapa Es Tidak Tenggelam?" are the same Video. If `next_after` is not null, ask again with `--after "<next_after>"`.

## 3. Research

**No step after you checks your facts.** The server does not open your sources, and it accepts a script that has none. Before you write:

- Open a source for every number, date, name and cause, and keep its URL.
- Leave out what you cannot confirm.
- List each source under `## Sumber` in `deliverable.md` and in `publish.description` in `scenes.json`.

## 4. Write the package

Start from the example, which passes every check. This unpacks it into a folder:

```bash
python3 - <<'PY'
import json, pathlib
for item in json.load(open("package.json"))["files"]:
    path = pathlib.Path("example", item["path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(item["body"], encoding="utf-8")
PY
```

Then write your own documents in the same shapes, in a new folder `work/`. [`studio-files.md`](../../runner/templates/studio-files.md) explains each file and lists every drawing field; [the compose guide](../../runner/templates/compose/README.md) explains layout and people. Skip the script commands under "Order" in `studio-files.md`: they need a checkout.

Write one small script that holds the scenes once and generates all the files. The narration must be the same, character for character, in `deliverable.md` (between “ and ”), `scenes.json` and `storyboard.json`, and hand-edited copies drift apart.

What has to be new or has to match:

| Value | Rule |
|---|---|
| `family_id` | `fam_` and 26 random characters from `0-9A-Z` without `I`, `L`, `O`, `U`. New for each Video; keep it while you fix the same package |
| `family_slug`, `topic_id`, `deliverable_id` | New for each Video |
| `video_id` | `<family_slug>_<language>_short_std` (`_long_std` with a long preset, and `format: long` in `VIDEO.md`), with the language without its region: `embun-pagi_id_short_std`. Also the folder name and the `handoff_id` |
| `brand_id` | The one of the preset in `capabilities.json`, in the Topic, `deliverable.md` and `handoff.md` |
| `width`, `height`, `fps` | Those of the preset |

Drawing mistakes that cost a round:

- The value of a `scale` keyframe is one number (`0.2`), not three. `position` and `rotation` take three.
- By default every projection works. A `visual_style` in `overrides` of the request narrows it: `cartoon-2d` needs `flat`, `cartoon-2.5d` needs `layered`, `full-3d` needs `perspective`, in every scene.
- The caption covers y −2.8 to −3.5. Keep labels and subjects above it. When the host renders drawings with Remotion instead of HyperFrames, the caption sits at the top, y 4.2 to 3.5, and preflight does not check that. A title at y 3.9 and z 2 in a `layered` drawing, as in the example, clears both places.
- Preflight does not measure the length. The voice reads about 1.8 Indonesian words per second (median of 89 renders): 215 words make 120 seconds, and 290 words stay under 180. Keep between `min_seconds` and `max_seconds` of the preset.

A ready science drawing saves work. `science_templates` in the capabilities lists the names, and their parameters are in the public repository:

```bash
git clone -q --depth 1 https://github.com/udienz/video-engines ve-public
python3 ve-public/runner/scripts/science_scene.py show water_cycle
```

## 5. Add pictures, if a scene needs one

Skip this step when every scene has a drawing. Use a photo for something the viewer has to recognise, such as a place, an animal or a person, and a drawing for how something works.

Save the files in `work/pictures/`, as JPEG or PNG. The Video shows a picture in an area of 1080×1180 pixels and crops the rest, so choose one that still shows its subject in that shape and is at least 1080 pixels wide. A long Video is 16:9: use landscape pictures of at least 1920×1080. A picture may be 8 MiB; at quality 85 one of 1920 pixels is a few hundred KB, so scale a large original down to send it faster.

List them in `work/pictures.json`:

```json
[
  {
    "file": "pictures/s1.jpg",
    "scene_id": "S1",
    "type": "photo",
    "credit": "Budi / Wikimedia Commons",
    "license": "CC BY-SA 4.0",
    "source_url": "https://commons.wikimedia.org/wiki/File:Es.jpg"
  }
]
```

- `type` is `photo`, or `ai_image` for a generated picture. A photo needs `credit` or `source_url`; give the licence too.
- Use only a picture you may use, and open its page to see that it shows what the scene says. No step after you checks either.
- In `storyboard.json`, the entry of that scene holds only `narration`.
- Do not write `assets`, an asset manifest or the photo credit in `publish.description`. Studio adds them.
- Do not set `visual_style` to anything but `auto`.

```bash
python3 submit.py upload work
```

It prints the size in pixels of each stored picture. Run it again after you change a file.

## 6. Check it

`request.json` holds what the Video is for. `overrides` is optional:

```json
{
  "input_type": "brief",
  "input_text": "Dari mana air di rumput kalau semalam tidak hujan?",
  "preset_key": "science-short",
  "language": "id-ID",
  "overrides": {"visual_style": "auto", "target_duration_seconds": 40}
}
```

```bash
python3 submit.py pack work --request request.json --agent my-agent > mine.json
python3 submit.py preflight mine.json
```

`pack` computes the hashes and reads `work/pictures.json`, so run it again after every edit. Fix each entry of `problems` (`path` and `field` say where) until `ok` is `true`. A drawing reports one problem per scene at a time, so expect more than one round. `advice` never blocks, but read it: it names labels under the caption and arrows that touch nothing. `studio.picture_missing` means the file changed or was not uploaded: run `upload` again.

Preflight stores nothing. Run it as often as you need.

## 7. Send it once

```bash
python3 submit.py submit mine.json --key 2026-12-25-embun-pagi
```

Choose one key per Video and write it down before you send. After a timeout, send the same file with the same key: the answer says `"replayed": true` and no second Video is made. Never make a new key to get past an error. Keep the `submission_id`.

Once a package is accepted, a preflight of the same file reports `studio.duplicate_topic`. That is your own Video, not an error.

Only send when your job says so. Sending starts a render on the owner's machine, and this API cannot take a submission back.

## 8. Follow it to the end

```bash
python3 submit.py status <submission_id>
```

Ask once a minute at most. Look at `status`:

| `status` | What you do |
|---|---|
| `in_production` | Wait. A short usually takes several minutes, longer when other Videos are in the queue |
| `waiting_owner` with `next_step.code` `owner_publish` | Done. Report it |
| `waiting_owner` with `owner_recover`, `blocked`, `failed` | Stop. Report `reason_code`, `waiting_visuals` and `next_step.message`. The owner fixes it on the Video page; do not send the package again |
| `closed`, `finished` | Done. Report it |

You cannot publish, and nothing you send can. Every Video waits for the owner.

## 9. Report

Give the owner the title, `video_url`, `submission_id`, the status with its reason, your sources, and anything you left out because you could not confirm it.

## A prompt for the agent

Fill in the parts between angle brackets:

```text
Make one short video for Video Engines and send it through its API.
Read this guide first and follow its steps in order:
https://raw.githubusercontent.com/udienz/video-engines/main/examples/editorial-submission/README.md

VE_API=<https://host/api>
VE_TOKEN_FILE=<path of the token file>
Preset: <science-short>   Language: <id-ID>
Topic: <a topic, or "choose one that is not in the list of titles">

Confirm every fact with a source before you write it. Run preflight until ok is true, then submit
once with one key. Follow the status until it needs the owner, and report as step 9 says.
Do not print the token.
```
