# media

Deterministic video/audio processing, FFmpeg, Remotion, transcoding and compositing. Duration and output profile are task inputs.

The package (`ve_worker_media`) holds one adapter so far: an FFmpeg transcode on the CPU. TTS and Remotion come later. Start it with `make up-media` in development, or `python -m ve_worker_media` with the [worker settings](../../packages/worker-sdk/README.md).

## `media.transcode`

| Item | Value |
|---|---|
| Task type and class | `media.transcode`, `ffmpeg` |
| Capability | `media.transcode` version `1`, `validated` only when the software H.264 encode probe passes. `ffmpeg.software` and `ffmpeg.vaapi` are reported beside it |
| Input slot | `source`: one video |
| Output slot | `video`: MP4 with H.264 (`yuv420p`) and AAC, when the source has audio |
| Parameters | `width` and `height` (even, 16 to 7680, both or neither), `fps` (1 to 120), `crf` (0 to 51, default 23), `preset` (`ultrafast` to `slower`, default `medium`), `audio_bitrate_kbps` (32 to 512, default 128). Unset size and frame rate follow the source |
| Timeout | The central `ffmpeg` task class timeout (`VE_EXEC_TIMEOUTS_SECONDS`, 30 minutes by default) |
| Progress | Phases `stage`, `transcode`, `verify`. A percentage only when the source states its duration |
| Cancellation | FFmpeg is terminated, then killed after 5 seconds |
| Determinism | The same source, parameters, and FFmpeg build give the same bytes |
| Provenance | Adapter and FFmpeg versions, encoder, `cpu`, parameters, input artifact IDs, duration |

Resolution, frame rate, and codec settings belong to the workflow definition of a deliverable. The choice of a transcode as the first operation is ours and not confirmed yet.

## Failures

| Reason code | Class |
|---|---|
| `ffmpeg.invalid_parameters`, `task.contract_mismatch`, `ffmpeg.input_unreadable`, `ffmpeg.failed`, `ffmpeg.output_invalid` | fatal |
| `ffmpeg.killed` (stopped by a signal), `storage.scratch_full`, `storage.unavailable` | transient |

## Untrusted input

The source is opened with the `file` protocol only and a fixed list of demuxers (`mov`, `matroska`, `avi`, `mpegts`, `wav`), so a playlist cannot make FFmpeg read a URL or another path. Parameters never reach FFmpeg as free text.

## Tests

`tests/integration/test_media_transcode.py` runs the adapter against the installed FFmpeg, and `tests/integration/conformance/test_media_pipeline.py` runs it in a live cluster. Both generate their fixture from FFmpeg's test sources, so no media file is stored in Git.
