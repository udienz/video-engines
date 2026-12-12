"""Background music (bundle version 4): validation, extraction, and the mix with real FFmpeg."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any

import pytest

from ve_worker_render import bundle as render
from ve_worker_render import music

FFMPEG = shutil.which("ffmpeg") is not None
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="FFmpeg is not installed")
LICENSE = {"id": "CC0-1.0", "source_url": "https://example.org/track"}


def run(*argv: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(argv, capture_output=True, check=True)


def tone(path: Path, seconds: float, freq: int = 440) -> Path:
    fmt = {".mp3": "mp3", ".wav": "wav", ".ogg": "ogg"}[path.suffix]
    run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds},volume=6",
        "-f", fmt, "-y", str(path))  # fmt: skip
    return path


def bundle_v4(tmp_path: Path, music_object: Any, *, track: bytes | None = b"x") -> Path:
    document: dict[str, Any] = {
        "schema_version": 4,
        "title": "Demo",
        "fps": 25,
        "width": 1080,
        "height": 1920,
        "scenes": [
            {
                "narration": "Halo dunia.",
                "shots": [
                    {
                        "id": "a",
                        "image": "a.svg",
                        "words": [0, 2],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                    }
                ],
            }
        ],
    }
    if music_object is not None:
        document["music"] = music_object
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        archive.writestr("a.svg", "<svg/>")
        if track is not None:
            archive.writestr("audio/theme.mp3", track)
    return path


def good(**changes: Any) -> dict[str, Any]:
    return {"file": "audio/theme.mp3", "license": LICENSE, **changes}


def test_a_version_4_bundle_without_music_is_a_version_3_bundle(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    assert render.unpack(bundle_v4(tmp_path, None), public)["music"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"license": None},  # a track without a license is refused
        {"license": {"holder": "someone"}},  # a license needs an id
        {"license": {"id": "CC0-1.0", "source_url": "http://example.org"}},  # https only
        {"file": "audio/theme.flac"},
        {"gain_db": 0},  # too loud under a voice
        {"gain_db": -60},
        {"gain_db": True},
        {"duck": "yes"},
        {"file": ""},
    ],
)
def test_a_bad_music_object_is_refused(tmp_path: Path, changes: dict[str, Any]) -> None:
    public = tmp_path / "public"
    public.mkdir()
    with pytest.raises(render.BundleError):
        render.unpack(bundle_v4(tmp_path, good(**changes)), public)


def test_a_missing_or_unreadable_track_is_refused(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    with pytest.raises(render.BundleError):
        render.unpack(bundle_v4(tmp_path, good(), track=None), public)
    with pytest.raises(render.BundleError):  # bytes that are not audio
        render.unpack(bundle_v4(tmp_path, good(), track=b"not audio at all"), public)


@needs_ffmpeg
def test_a_good_track_is_extracted_under_a_generated_name_with_its_license(tmp_path: Path) -> None:
    track = tone(tmp_path / "t.mp3", 3).read_bytes()
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(bundle_v4(tmp_path, good(gain_db=-18), track=track), public)
    meta = props["music"]
    assert meta["file"] == "music.mp3" and (public / "music.mp3").read_bytes() == track
    assert meta["gain_db"] == -18.0 and meta["duck"] is True and meta["license"]["id"] == "CC0-1.0"


@needs_ffmpeg
def test_a_track_over_the_size_limit_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(music, "MAX_BYTES", 100)
    public = tmp_path / "public"
    public.mkdir()
    big = tone(tmp_path / "t.mp3", 3).read_bytes()
    with pytest.raises(render.BundleError):
        render.unpack(bundle_v4(tmp_path, good(), track=big), public)


@needs_ffmpeg
def test_a_version_3_bundle_ignores_a_music_field(tmp_path: Path) -> None:
    path = bundle_v4(tmp_path, good())
    with zipfile.ZipFile(path) as source:
        document = json.loads(source.read("bundle.json"))
    document["schema_version"] = 3
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        archive.writestr("a.svg", "<svg/>")
    public = tmp_path / "public"
    public.mkdir()
    assert render.unpack(path, public)["music"] is None


# --- the mix, with real FFmpeg -------------------------------------------------------------------


def mean_volume(path: Path, start: float = 0, length: float | None = None) -> float:
    window = ["-ss", str(start)] + (["-t", str(length)] if length else [])
    done = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            *window,
            "-i",
            str(path),
            "-af",
            "volumedetect",
            "-vn",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    return float(re.search(r"mean_volume: (-?[\d.]+) dB", done.stderr.decode()).group(1))  # type: ignore[union-attr]


def video_with_voice(path: Path, seconds: float) -> Path:
    """A picture and a "voice": a quiet tone for the first half, silence for the second."""
    half = seconds / 2
    run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c=black:s=64x64:d={seconds}:r=25",
        "-f", "lavfi", "-i", f"sine=frequency=200:duration={half}",
        "-filter_complex", f"[1:a]volume=0.5,apad=whole_dur={seconds}[a]",
        "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-shortest", "-y", str(path))  # fmt: skip
    return path


@needs_ffmpeg
@pytest.mark.parametrize("duck", [True, False])
def test_the_mix_keeps_the_picture_adds_the_track_and_ends_with_the_picture(
    tmp_path: Path, duck: bool
) -> None:
    video = video_with_voice(tmp_path / "v.mp4", 6)
    track = tone(tmp_path / "t.wav", 2)  # shorter than the video, so it must loop
    meta = {"gain_db": -12.0, "duck": duck, "license": {"id": "CC0-1.0"}}
    out = tmp_path / "mixed.mp4"
    subprocess.run(
        music.mix(video, track, out, seconds=music.video_seconds(video), meta=meta),
        check=True,
        capture_output=True,
    )
    probe = json.loads(
        run(
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name,codec_type:format=duration",
            "-of",
            "json",
            str(out),
        ).stdout
    )
    codecs = {s["codec_type"]: s["codec_name"] for s in probe["streams"]}
    assert codecs == {"video": "h264", "audio": "aac"}  # the picture is copied, the audio is AAC
    assert abs(float(probe["format"]["duration"]) - 6.0) < 0.2
    # the second half has no voice: the source is silent there and the mix holds the looped track
    assert mean_volume(video, 3.5, 2) < -80
    assert mean_volume(out, 3.5, 2) > -40


@needs_ffmpeg
def test_ducking_lowers_the_track_while_the_voice_speaks(tmp_path: Path) -> None:
    video = video_with_voice(tmp_path / "v.mp4", 6)
    track = tone(tmp_path / "t.wav", 6, freq=1000)
    results = {}
    for duck in (True, False):
        out = tmp_path / f"mixed-{duck}.mp4"
        meta = {"gain_db": -6.0, "duck": duck, "license": {"id": "CC0-1.0"}}
        subprocess.run(
            music.mix(video, track, out, seconds=6.0, meta=meta), check=True, capture_output=True
        )
        results[duck] = mean_volume(out, 1.5, 1.4)  # after the fade in, while the voice speaks
    assert results[True] < results[False] - 3


@needs_ffmpeg
def test_the_fixture_shared_with_video_editorial_is_a_valid_version_4_bundle(
    tmp_path: Path,
) -> None:
    """The same file, byte for byte, is `tests/fixtures/render-bundle/v4-music.json` in
    video-editorial, where the producer test pins its output to this shape."""
    fixture = Path(__file__).parents[1] / "contract/fixtures/render-bundle/v4-music.json"
    document = json.loads(fixture.read_text(encoding="utf-8"))
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        archive.writestr("assets/a.svg", "<svg/>")
        archive.writestr("audio/music.mp3", tone(tmp_path / "t.mp3", 3).read_bytes())
    public = tmp_path / "public"
    public.mkdir()
    meta = render.unpack(path, public)["music"]
    assert meta["file"] == "music.mp3" and meta["license"]["id"] == "CC0-1.0"
    assert (render.MAX_FILE_BYTES, music.MAX_BYTES, music.GAIN_RANGE_DB) == (
        8 * 1024 * 1024,
        20 * 1024 * 1024,
        (-40.0, -6.0),
    )
