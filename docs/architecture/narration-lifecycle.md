# Narration Lifecycle

- Status: Implemented and tested with a stand-in voice (`tests/integration/conformance/test_narration_lifecycle.py`); F5 on the target host is not run yet
- Code: [`ve_worker_render.narration`](../../workers/render/src/ve_worker_render/narration.py) (`media.tts`), [`ve_worker_render.audio_archive`](../../workers/render/src/ve_worker_render/audio_archive.py), [`ve_contracts.narration`](../../packages/contracts/src/ve_contracts/narration.py), [`ve_orchestrator.narration_reuse`](../../services/orchestrator/src/ve_orchestrator/narration_reuse.py)
- Decision: [Narration Is Spoken Once](../decisions/mvp-narration-spoken-once.md)
- Operations: [Narration runbook](../runbooks/narration.md)
- Related: [Render Bundle](render-bundle.md), [Workflow Instance Asset Inputs](workflow-instance-assets.md)

One production speaks its narration one time. The result is an artifact, and every later step reads that artifact.

## The path

```text
editorial                      engines
---------                      -------
narration.script  ──────────►  narrate (media.tts, Libra) ──► audio.narration ─┐
render.bundle     ───────────────────────────────────────►  render (media.render) ──► check (media.qc)
```

| Step | Reads | Writes | Speaks? |
|---|---|---|---|
| Editorial | the approved deliverable | `narration.script` and `render.bundle` | never |
| `narrate` (`media.tts`, class `tts`) | `narration.script` | `audio.narration` | **once**, with the workflow's voice (Libra) |
| `render` (`media.render`) | `render.bundle` and `audio.narration` | the MP4 | never |
| captions, alignment | the WAV files of `audio.narration` | timing | never |

The render worker has no voice: no engine setting, no model, no speaker. A test keeps it that way (`test_the_render_worker_has_no_voice`).

## Artifacts

`narration.script` (JSON, written by the editorial producer; the same content gives the same bytes): `schema_version` 1, `language`, optional `pronunciation` (word to spoken word), and `scenes` of `id` and `narration`.

`audio.narration` (a zip): `narration.json` and `scene<N>.wav`, one per scene in play order. The manifest holds `engine`, `model`, `nfe`, the `reuse_key`, and per scene `id`, `file`, `text_sha256` (of the text as the editor wrote it, before pronunciation), `seconds`, and `sentence_seconds`. The reader treats the zip as untrusted data: fixed file names, size limits, and nothing executed. The archive of one script is byte-identical when the synthesis is.

The package carries the script as a second asset with the role `narration-script`; `production-render` selects it as the instance input `narration-script`. The bundle keeps its own narration text, because shots are bound to its words; the render refuses audio whose `text_sha256` does not match the bundle's narration (`render.narration_mismatch`, fatal), so a picture is never drawn over the wrong voice.

## When speech is made again

The reuse key is `sha256` of the task type, the script bytes, and the workflow task parameters (`engine`, `model`, and `nfe` for F5 or `voice` for Libra; the language is in the script bytes). All three parameters are required in the workflow, so nothing that shapes the audio hides in a worker default. The worker stores the key in the artifact's provenance, and the orchestrator computes the same key (one function in `ve_contracts.narration`) when an instance is created.

| Change | Speaks again? |
|---|---|
| Render attempt fails and is retried | No: `render` reads the output of `narrate`, which already succeeded |
| A new revision changes only pictures, layout, or caption style | No: the script bytes are equal, so `narrate` takes the earlier artifact (`READY` to `SUCCEEDED`, reason `tts.reused`, no attempt, audited) |
| Narration text or pronunciation changes | Yes |
| `engine`, `model`, `nfe`, or `voice` changes in the workflow | Yes |
| `narrate` itself fails | It retries like any task; a retry speaks again, because no result existed |

A reused artifact must be `PROMOTED` in the same storage provider. If it is not there, nothing is reused and the task runs.

### A script with some scenes changed (spoken-scene cache)

When the whole script changed, `narrate` runs, but it need not speak every scene. With `VE_RENDER_SCENE_CACHE_DIR` set to a folder on a persistent volume, the worker keeps each spoken scene under a key made of the engine parameters, the language, the voice revision, and the spoken text (after pronunciation). A scene whose key is known is copied, not spoken, so editing one scene speaks one scene. The archive has the same bytes either way (a test compares them), and its provenance says how many scenes came from the cache (`scenes_from_cache`).

Decision ST4 (2026-12-12): we chose this over a per-scene `reuse_key` and a `narration.script` version 2, because the measurement (report `docs/studio-st4-report-2026-12-12.md` in the `claude-project` workspace) showed per-scene audio identical to audio from the whole script, so no contract needs to change. Only Libra uses it (`scene_cache.CACHEABLE`): it speaks each sentence with a fixed seed, and that is what was measured. F5 and Piper speak every scene until their repeatability is measured. A cache entry that fails its checksum or cannot be written is a miss, never a failed task. The folder has no size limit yet; delete it to start empty.

## Voice rules

- **Libra is the voice** of the shipped workflows (2026-12-12, we decided narration is Libra everywhere). `production-render` names it (`engine: libra`, `model: Libra-TTS`, `voice: nina`, a default, not confirmed). F5 stays a supported engine for a workflow that names it and a worker set to it.
- **Piper is the last-resort fallback.** It runs only when the workflow names `engine: piper` and the worker is configured with `VE_RENDER_VOICE_ENGINE=piper`. A worker never switches to it: with F5 missing, the capability `media.tts` is `failed` (`tts.engine_unavailable`) and a task fails for good; the request is never spoken by another voice.
- The model name is checked (`tts.model_mismatch`), so the audio cannot come from a model the workflow did not name.

## Reason codes

| Code | Class | Meaning |
|---|---|---|
| `tts.invalid_parameters`, `tts.script_invalid`, `tts.engine_unavailable`, `tts.model_mismatch` | fatal | the task cannot be spoken as asked |
| `render.narration_mismatch` | fatal | the audio was spoken from other text than the bundle's |
| `tts.reused` | not a failure | the state reason of a task that took an earlier narration |

The `tts` task class timeout is 5400 seconds (`VE_EXEC_TIMEOUTS_SECONDS`), a default we chose from the 28 to 32 minutes per 90 s of video measured on the Dell 5070 with the editorial tools. It is not confirmed on the worker.

## Not done

Word-level alignment in the narration artifact (captions stay per sentence, timed from `sentence_seconds`), measuring F5 in the TTS worker on the Dell, and a store-level retention rule for old narration artifacts.
