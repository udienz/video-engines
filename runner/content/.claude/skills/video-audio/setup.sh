#!/usr/bin/env bash
# Idempotent setup for /video audio: a virtualenv, Python packages (word timing, draft voice), and models.
# Production audio is not made here: Video Engines makes it once (media.tts). See the video-audio SKILL.md.
# Run from anywhere: bash .claude/skills/video-audio/setup.sh
set -euo pipefail

# Models and virtualenvs live in VE_EDITORIAL_WORK (default: <repository>/work, gitignored).
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
work="${VE_EDITORIAL_WORK:-$repo/work}"
models="$work/models"
venv="$work/venv"
voice="id_ID-news_tts-medium"
base="https://huggingface.co/rhasspy/piper-voices/resolve/main/id/id_ID/news_tts/medium"

command -v ffmpeg >/dev/null || { echo "ffmpeg is missing" >&2; exit 1; }
mkdir -p "$work"
[ -d "$venv" ] || python3 -m venv "$venv"
"$venv/bin/pip" install -q -r "$(dirname "${BASH_SOURCE[0]}")/requirements.txt"

mkdir -p "$models/piper"
for f in "$voice.onnx" "$voice.onnx.json"; do
  [ -s "$models/piper/$f" ] || curl -sSL -f -o "$models/piper/$f" "$base/$f"
done

# Downloads the faster-whisper "small" model on first use, then loads it.
"$venv/bin/python" -W ignore - "$models" <<'PY'
import sys
from faster_whisper import WhisperModel
WhisperModel("small", device="cpu", compute_type="int8", download_root=sys.argv[1] + "/whisper")
PY

# Check the voice loads and speaks.
"$venv/bin/python" -W ignore - "$models/piper/$voice.onnx" <<'PY'
import io, sys, wave
from piper import PiperVoice
buf = io.BytesIO()
with wave.open(buf, "wb") as w:
    PiperVoice.load(sys.argv[1]).synthesize_wav("Uji suara.", w)
assert len(buf.getvalue()) > 10000, "voice produced no audio"
PY
# F5-TTS Indonesia v2, the draft voice (--local-draft). It lives in its own virtualenv so torch stays out of the main one.
# The model (1.35 GB, CC-BY-NC) is not downloaded here: point TTS_INDO_V2_DIR at the Hugging Face folder
# Eempostor/F5-TTS-INDO-FINETUNE-V2 (default ~/git/TTS-INDO-V2).
f5="$work/f5-venv"
here="$(dirname "${BASH_SOURCE[0]}")"
[ -d "$f5" ] || python3 -m venv "$f5"
"$f5/bin/pip" install -q --no-deps f5-tts==1.2.0
"$f5/bin/pip" install -q --extra-index-url https://download.pytorch.org/whl/cpu -r "$here/requirements-f5.txt"
# Vocos vocoder (about 54 MB, MIT), kept as local files so a flaky DNS cannot stall synthesis.
vocos="$models/vocos-mel-24khz"
mkdir -p "$vocos"
for f in config.yaml pytorch_model.bin; do
  [ -s "$vocos/$f" ] || curl -sSL -f -o "$vocos/$f" "https://huggingface.co/charactr/vocos-mel-24khz/resolve/main/$f"
done
tts="${TTS_INDO_V2_DIR:-$HOME/git/TTS-INDO-V2}"
missing=""
for f in f5_tts_indo_v2.pt vocab.txt ref_reporter.mp3; do [ -s "$tts/$f" ] || missing="$missing $f"; done
if [ -n "$missing" ]; then
  echo "WARN: F5 model files missing in $tts:$missing. 'audio.py voice --local-draft' stops until they exist. Production audio does not need them: Video Engines makes it." >&2
else
  echo "video-audio F5 ok: $tts"
fi
echo "video-audio setup ok: $models"
