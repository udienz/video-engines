# Narration Runbook

How to run, check, and recover the step that speaks the narration. Design: [Narration Lifecycle](../architecture/narration-lifecycle.md). Decision: [Narration Is Spoken Once](../decisions/mvp-narration-spoken-once.md).

## What runs

| Service | Image | Setting | Offers |
|---|---|---|---|
| `worker-tts` | `video-engines/worker-render` built with `VE_RENDER_WITH_LIBRA=1` | `VE_RENDER_TASK=tts`, `VE_RENDER_VOICE_ENGINE=libra` | `media.tts` |
| `worker-render` | the same image | `VE_RENDER_TASK=render` (default) | `media.render` |

`make up-render` starts both in development. They enroll as separate workers (`render-worker`, `tts-worker`), so one capability never overwrites the other. Production synthesis uses Libra only. Memory and CPU follow the configured worker limits; do not enable a different synthesis engine.

## Check it works

1. The workers page (or `GET /v1/owner/workers`) shows `media.tts` as `validated` on a Libra TTS worker. If it is `failed`, inspect the capability details and worker logs, restore the Libra model files or configuration, then retry only the blocked narration task. No other engine is a fallback.
2. Libra's deployed model configuration supports Indonesian (`id`) and English (`en`). Regional tags such as `id-ID` normalize to the base model language. The worker validates the configured model language list before synthesis and reports an unsupported language in task details.
3. After a production, count the syntheses: tasks `narrate` with an attempt are real speech; a `narrate` task with state reason `tts.reused` and no attempt took an earlier narration.

```sql
SELECT t.node_id, t.state, t.state_reason_code, count(a.id) AS attempts
FROM task_instance t LEFT JOIN task_attempt a ON a.task_id = t.id
WHERE t.workflow_instance_id = '<instance>' AND t.node_id IN ('narrate', 'render')
GROUP BY 1, 2, 3;
```

4. One normal production shows `narrate` with 1 attempt. A render retry shows `render` with 2 or more attempts and `narrate` still 1.

## Things that happen

| You see | Meaning | Do |
|---|---|---|
| `narrate` waits in `READY`, nobody claims | No worker offers `media.tts` as validated | Check step 1 |
| `tts.engine_unavailable` | The task requests an unsupported engine, or the Libra worker/model is unavailable | Select Libra in the workflow or Studio profile; restore and validate the Libra worker, then retry the narration task. Do not synthesize a replacement while a valid audio artifact exists. |
| `tts.language_unsupported` | The script language is not available in the installed Libra model | Check the language and worker model configuration in the task details/logs; use a supported language or restore the matching Libra model, then retry narration. |
| `tts.model_mismatch` | The workflow names a model this worker does not carry | Align the workflow `model` with the worker's model, then publish a new workflow version |
| `render.narration_mismatch` | The script and the bundle carry different narration text | The producer built them from different revisions: send the package again from one revision |
| `narrate` runs again for a new revision | Its script bytes, `engine`, `model`, or `nfe` differ from every earlier narration | Expected. If only pictures changed, compare the two `narration.script` assets: the bytes must be equal |
| Task timeout on `narrate` | The `tts` timeout (5400 s default) is shorter than the synthesis | Raise `tts` in `VE_EXEC_TIMEOUTS_SECONDS`; speed is about 30 minutes per 90 s of video on CPU |

## Changing the voice a workflow asks for

Shipped definitions are not published by a deploy or a startup hook: the active version in the database is what runs. The production definition currently names Libra (`engine: libra`, `model: Libra-TTS`, `voice: nina`). If a workflow task still requests another engine, update and publish the workflow through the approved release procedure; that task fails with `tts.engine_unavailable` on the Libra-only worker. Studio Videos apply the owner's Libra voice profile in their own workflow copy.

## Speaking again on purpose

Change a Libra input that shapes the audio, such as the voice or narration script, in a new revision. The reuse key prevents synthesis when the canonical audio inputs are unchanged. Historical F5 `nfe` values remain part of old reuse keys only; do not add them to new production workflows.

## Editing one scene (spoken-scene cache)

Set `VE_RENDER_SCENE_CACHE_DIR` on the TTS worker to a folder on a persistent volume (Libra only). A script with some scenes changed then speaks only those scenes; the provenance of the narration says how many scenes came from the cache (`scenes_from_cache`). The folder has no size limit yet, and nothing breaks if it is deleted: the next narration speaks every scene and fills it again. The production, one-command and Dell node Compose files set it. Unset, every scene is spoken. See [narration lifecycle](../architecture/narration-lifecycle.md).

## Legacy artifacts

Previously generated F5 or Piper audio remains readable as historical media when its artifact and provenance are valid. Current production settings and workers synthesize with Libra only. Preserve and reuse valid audio artifacts; never re-synthesize solely to change the historical engine label.

## Rollback

The earlier workflow versions stay stored. To return to the previous shape, publish the earlier version of `production-render`; it needs a render worker image that still speaks inside the render task, which this change removed, so a rollback is a rollback of the image too. Narration artifacts are not deleted by a rollback.
