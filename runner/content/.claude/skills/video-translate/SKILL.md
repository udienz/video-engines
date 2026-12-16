---
name: video-translate
description: >
  Makes a language variant of a finished Video: the same Family, claims, scenes,
  and research in another language, as a new Video with its own narration, on-screen
  text, localized diagrams, and description. Use when the user asks to translate a
  video, make an English (or other language) version, or runs "/video translate".
  Not for a new topic (video-write) or for editing the source video (video-rewrite).
user-invocable: true
argument-hint: "<source video_id> <target language, BCP 47>"
---

# Video Translate

Read `${CLAUDE_SKILL_DIR}/../video/references/konvensi.md` first; it applies here.
Resolve `${CLAUDE_SKILL_DIR}` as an absolute path and reject any path that is not absolute.

A language variant is a new Video of the same Family (`video_id =
<family_slug>_<lang>_<format>_<edition>`, see `docs/video-layout.md`). The source
Video is never changed, so its final state and its published video stay as they are.

## Steps

1. Pick a source Video whose QA passed. Create the target:
   `python3 scripts/video_manifest.py new-video --family <slug> --language <BCP 47> --format <short|long>`.
2. Translate, scene by scene, into the target `scenes.json`: `narration`, `screen_text`,
   and `publish.description` and `publish.tags`. Keep scene IDs, order, asset
   structure, and every claim. A translation adds, drops, or softens no claim; a number
   stays the same and is written out as it is spoken; the labels "calculated result"
   and "analogy" stay. Re-time for the target language: check the word count against the
   duration range (about 2.5 words per second is a measurement of the Indonesian F5
   voice only, so call the English figure an estimate) and shorten rather than exceed
   the range.
3. Write the target `deliverable.md` with the same structure as the source, the narration
   in `“…”` blocks equal to `scenes.json` character for character (`build_bundle.py`
   checks this), and the same claim IDs. Write `handoff.md` with `status: ON_HOLD`.
4. Localize the assets. Photos and other language-free files are copied unchanged. For
   each SVG, list in `videos/<target>/metadata/localization.json` the exact source
   text of every text node and its translation, then run
   `python3 scripts/localize_assets.py <target video_id>`. It writes translated SVGs
   (asset ID plus `-EN`-style suffix), copies the rest, and writes
   `assets/ASSET-MANIFEST.md` with sizes and SHA-256. It stops if a source text is
   missing or a source file no longer matches its manifest. Point `asset_manifest` in
   `scenes.json` at that manifest.
5. Run `python3 scripts/video_manifest.py validate` and
   `python3 -m unittest discover -s tests`.
6. Check the translation once yourself against the source (meaning, claims, numbers),
   write the QA note and `storyboard.md` (`video-write` steps 4 and 7), and run
   `scripts/evaluate_gates.py`.
7. Voice, render, and QA run through the usual stages (`video-audio`, `video-render`,
   `video-qa`) with the target language; they are not part of this skill.

## Build status

Steps 1 to 6 are built (`scripts/localize_assets.py` and its tests); the first use is
`langit-kenapa-langit-biru_en_short_std`. Not built: a text-to-speech voice and word alignment
for languages other than Indonesian, and a machine check that a translation keeps every claim
(the author does it by reading). A variant is not sent to intake until it has a master
render, and it is never published without the owner's permission.

## Studio mode

Active when `.studio/task.json` exists. Skip branches, commits, pull requests, and sending: a runner
collects the files. The task prompt is `prompts/studio-translate.md`.

1. Read `.studio/task.json`: `video_id` is the source Video and `input.language` the target. The
   target is `<family_slug>_<lang>_<format>_<edition>`, with the same family, format, and edition.
2. Write only under `videos/<target>/`. The source Video and the Family files are not changed, and
   the API refuses the whole task if any other path changes.
3. Make `VIDEO.md` (same `family_id`, `format`, `edition`, `video_revision: 1`, and the target
   `language`), `deliverable.md`, `storyboard.md`, `scenes.json`, and `assets/ASSET-MANIFEST.md`
   as steps 2 to 4 above say. Keep every scene ID and their order: the API refuses a translation
   that changes them.
4. Copy language-free assets byte for byte. Studio stores files by hash, so an unchanged copy makes
   no new picture. Make a new file only for an asset with text in it (`localize_assets.py`), and
   never ask for a new picture of a scene (`scene_visual` is not part of a translation).
5. Skip step 5 and the gates script of step 6: the script gate of Studio comes next.
6. Write `.studio/result.json`: `{"outcome": "done", "reason": "..."}`, or `needs_human` when a claim
   cannot be translated without changing its meaning.
