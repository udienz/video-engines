---
name: video
description: >
  Router for the video skill family: makes a video from topic to MP4 plus a
  Video Engines intake package, fully automatically, with no human approval
  gate. Default is a vertical 1080x1920 Short at 30 fps up to 3 minutes;
  landscape 1920x1080 only on request (a regular video, including 5 to 10
  minutes). Combines the concepts of the blog skills and /shanum. Use when the
  user asks to create, revise, split or recombine, score, add a voice to, or
  render a video, or invokes /video (Indonesian triggers: "buat video",
  "revisi video", "cek video", "render video"). Do not activate just because
  the word "video" appears in an unrelated coding, player, or manual-editing
  request.
user-invocable: true
argument-hint: "[science short|science long|write|rewrite|repurpose|translate|brief|outline|analyze|audio|render] <topic, project, or file>"
---

# Video: from topic to MP4 and intake package

Status: partly built (2026-12-04). The router and sub-skills exist; each one
says which parts are not built yet. `video-qa` and `video-analyze` have a
working media check (`video-qa/scripts/qa.py`). Do not claim a stage that is
not built has run. The full design is in `docs/video-skill-design.md` at the
repo root (Indonesian); the work order is in section 6.

Bundle paths below are resolved with `${CLAUDE_SKILL_DIR}` (a Markdown
substitution done by the host, not a shell variable). Resolve it before use,
quote it, and reject any path that is not absolute.

**Language rule.** Skill and agent files are written in English. The language
of the video itself (narration, on-screen text) follows the handoff `language`
field, default `id-ID`. Design documents under `docs/` may stay Indonesian.

## Before starting

Do not read `docs/decisions/`, handoff notes, or the whole conventions file. A
sub-skill reads only the convention section it needs
(`${CLAUDE_SKILL_DIR}/references/konvensi.md`). For a science topic, the format
section of `references/science-documentary.md` is optional help, not a gate.
Preserve any format already given; otherwise default to a vertical Short and use
landscape only when asked.

## New Videos: Studio or Git

Read `config/studio-only.json`. When `new_videos_via_git` is `true`, the commands below work as
described. When it is `false` and `.studio/task.json` does not exist (so this is not a Studio
task), `write`, `science short`, `science long`, `repurpose`, and `translate` must not write a new
Video in Git. Stop and make a Studio request instead, then tell the user the request ID and that
the Video appears in the dashboard (`#/studio`):

```bash
python3 scripts/studio_client.py request --preset <preset_key> --text "<brief>" [--mode assisted]
```

It needs `VE_STUDIO_URL` and `VE_STUDIO_TOKEN_FILE` (a request token). For a translation, use the
"Tambah bahasa" form on the Video in the dashboard. `rewrite`, `analyze`, `audio`, and `render`
still work on a Git Video until it is adopted or final. Inside a Studio task none of this applies.

## Commands

| Command | Purpose | Blog counterpart |
|---------|---------|------------------|
| `/video write <topic or brief>` | Topic to a package delivered to Video Engines | `blog-write` |
| `/video rewrite <project>` | Revise script, timing, or scenes; re-render only changed shots | `blog-rewrite` |
| `/video repurpose <project>` | Cut a long video into Shorts, or join Shorts into a long video | `blog-repurpose` |
| `/video brief <topic>` | Short research and the script | `blog-brief` |
| `/video outline <topic>` | Storyboard, one row per scene | `blog-outline` |
| `/video analyze <project or mp4>` | Check a finished video or project and report prioritized fixes | `blog-analyze` |
| `/video audio [voice\|align\|setup]` | Narration import (the engine speaks with Libra), local draft voice, word alignment, pronunciation file | `blog-audio` |
| `/video render <project> [--engine remotion\|hyperframes]` | Final render and intake package | (new) |
| `/video translate <video_id> <language>` | Language variant of a finished Video: narration, text, diagrams, description | `blog-translate` |

Planned after the first version works: `factcheck`, `audit`.

Internal sub-skills, called by the router and by other sub-skills, never by
the user: `video-scene`, `video-qa`, `video-package`, `video-repair`.

## Routing

1. Match the two-token prefix `science short` or `science long` before ordinary
   subcommand parsing. Route either to the existing `video-write` flow with
   the Science Documentary profile and the selected format; preserve the
   remaining topic text exactly. Do not require additional flags.
2. Read the subcommand from the argument. Accepted aliases: `make`, `create`,
   `buat` map to `write`; `revise`, `update`, `revisi` to `rewrite`; `split`,
   `clip`, `compile`, `potong`, `gabung` to `repurpose`; `plan` to `brief`;
   `storyboard`, `beat-sheet` to `outline`; `score`, `check`, `nilai` to
   `analyze`; `voice`, `tts`, `suara`, `align` to `audio`; `export`, `final`
   to `render`; `localize`, `terjemah`, `translate` to `translate`.
3. With no subcommand, do not ask (this flow is fully automatic). Decide with
   a conservative default and state the choice in one sentence: a topic or
   brief means `write`; a project path or an MP4 with no instruction means
   `analyze`, because it only reads.
4. Hand over with a compact execution envelope:
   `shared_conventions_loaded`, `profile`, `profile_path`, `format`,
   `target_duration_seconds` (when explicit), `aspect_ratio`, `fps`,
   `language`, `duration_policy`, and resolved work paths. Pass it to every
   sub-skill and separate agent context. Preserve explicit values; never
   re-derive or ask for a value already present. Pass section pointers, not
   the full profile text.

## The `write` flow

`video-write` does it in one session: material, script, storyboard, pictures,
one light QA, check, deliver. No agents, no scores, no second opinion.

## Shell argument rule

Model-written or user-written text (titles, narration, URLs, questions) is
passed to a command only as a single-quoted argument, with any `'` inside the
text written as `'\''`, or through a file option if the script has one. Never
put such text inside double quotes. Examples use `'<placeholder>'`.
