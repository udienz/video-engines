---
name: video-audio
description: >
  Imports the narration audio that Video Engines made once (Libra-TTS), aligns
  word timing for captions, and keeps the pronunciation file. Subcommands
  import-narration, align, setup, and voice (a local draft only, --local-draft).
  Use when the user asks for a voice, TTS, or captions for a video ("/video
  audio", "suara video"). Not for paid voice services.
user-invocable: true
argument-hint: "[import-narration|align|setup|voice] <project>"
---

# Video Audio

Use inherited conventions when `shared_conventions_loaded: true`;
otherwise read only the convention sections relevant to audio.

## Commands

- `setup`: run `bash "${CLAUDE_SKILL_DIR}/setup.sh"`. It creates `work/venv`
  (`VE_EDITORIAL_WORK`, default `<repository>/work`, gitignored), installs the
  pinned packages from `requirements.txt`, downloads the faster-whisper `small`
  model and the Piper draft voice into `work/models/`, and checks that they load.
  It also builds the F5 virtualenv (`requirements-f5.txt`, CPU torch) for local
  drafts. It is safe to run again. If the network blocks a download, report the
  host and the exact error.
- `import-narration`: **the production path.** Video Engines speaks the script once
  (`media.tts`, Libra) and returns the `audio.narration` zip. This command unpacks it,
  keeps the canonical WAVs in `canonical/`, writes the padded `S<n>.wav` (0.25 s lead,
  0.35 s tail, as the engine does) and `voice.json` (`origin: engines`, seconds, frames,
  `text_sha256`). It refuses audio spoken from other text than the scenes file.
  Nothing is synthesized. See [the audio lifecycle](../../../docs/workflows/audio-lifecycle.md).
- `voice`: a local **draft** only, and only with `--local-draft`
  (`voice.json` says `origin: local-draft`; `send_handoff.py --master` refuses a
  master made from it). Without the flag it stops and points to `import-narration`.
  A draft is spoken here with F5-TTS Indonesia v2 (`--engine f5`) on CPU in its own
  virtualenv (`work/f5-venv`), model folder `TTS_INDO_V2_DIR` (default
  `~/git/TTS-INDO-V2`); it is slow. `--engine piper` is the alternative draft engine and
  runs only when named. Nothing falls back silently. These are draft tools only: the engine
  speaks every production master with Libra, the only engine it offers (D31), so a master
  always comes from `import-narration`. The F5 model is CC-BY-NC, see
  [DEC-2026-12-05-002](../../../docs/decisions/DEC-2026-12-05-002-tts-indo-v2-default.md).
  `--max-seconds` fails when the total is too long; `--fps 30` overrides the fps.
- `align`: runs faster-whisper on each scene, matches its words to the script
  spelling (difflib), interpolates words whisper missed or heard differently,
  and writes `words.json` (scene-relative times) and `captions.srt` (up to six
  words per cue, no cue shorter than 0.3 s). It warns and exits 1 when fewer
  than 80% of a scene's words matched, because the timing is then not reliable.

```bash
PY=work/venv/bin/python
$PY "${CLAUDE_SKILL_DIR}/scripts/audio.py" import-narration '<narration.zip>' '<X.scenes.json>' --out '<work>/<DELIVERABLE-ID>/r<revision>/audio'
$PY "${CLAUDE_SKILL_DIR}/scripts/audio.py" align '<X.scenes.json>' --voice-dir '<the same audio folder>'
$PY "${CLAUDE_SKILL_DIR}/scripts/audio.py" voice '<X.scenes.json>' --out '<dir>' --local-draft [--engine f5|piper]
```

Tests: `cd scripts && ../../../../work/venv/bin/python -m unittest test_audio`
(the real-voice tests are skipped without the models).

## Pronunciation

Keep a pronunciation file per video: a JSON object that maps a script word to
what the voice should read (for example `{"REM": "rem"}`). Whole words only, case
sensitive; the script text and captions keep the original spelling. Test
foreign words and abbreviations before producing the full voice.

## Build status

Built: `voice`, `align`, pronunciation map, SRT export (2026-12-04). Run on
`DEL-FRACTAL-001-002`: 6 scenes, 98.9 s, 209 words, 86 to 100% of words matched
per scene, in about 3 s for `voice`. Nobody has listened to the audio yet, so
voice quality and pronunciation are unverified. The F5 default (2026-12-05) was
checked on two lines: Whisper reads the speech back as the script, `align` works on it,
and `voice` took about 55 times the speech length on 8 CPU cores (a 100 s video: about 1.5 hours). Not built: `vo_tighten`-style
pause trimming, EDL and stem export, and the pronunciation test list. The ideas
come from `piper_voice.py`, `words_from_voice.py`, `vo_tighten.py`, and
`captions.py` in `project/youtube-shorts/scripts/`; the code is new. Kokoro has
no Indonesian, so it is not used.

Environment (checked 2026-12-04 on a 4-core container): `piper-tts` 1.9.0 and
`faster-whisper` 1.2.1 import and run; Piper made 4.4 s of speech in 0.14 s and
`small` transcribed it with word times in 1.7 s. `av` must stay below 17, or
faster-whisper fails on `open() got an unexpected keyword argument
'metadata_errors'`. `piper-tts` is GPL-3.0; use it as a tool and do not copy its
code into this repo. Speed on the 2-core machine is not measured. Whisper wrote
"fractal" for a script that says "fraktal", which is why `align` matches to the
script spelling.
