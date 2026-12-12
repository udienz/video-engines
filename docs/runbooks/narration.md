# Narration Runbook

How to run, check, and recover the step that speaks the narration. Design: [Narration Lifecycle](../architecture/narration-lifecycle.md). Decision: [Narration Is Spoken Once](../decisions/mvp-narration-spoken-once.md).

## What runs

| Service | Image | Setting | Offers |
|---|---|---|---|
| `worker-tts` | `video-engines/worker-render` built with `VE_RENDER_WITH_LIBRA=1` (production) or `VE_RENDER_WITH_F5=1` | `VE_RENDER_TASK=tts`, `VE_RENDER_VOICE_ENGINE=libra` (production) or `f5` | `media.tts` |
| `worker-render` | the same image | `VE_RENDER_TASK=render` (default) | `media.render` |

`make up-render` starts both. They enroll as separate workers (`render-worker`, `tts-worker`), so one capability never overwrites the other. Memory and CPU: `VE_TTS_MEMORY_LIMIT` (5g) and `VE_TTS_CPUS` (set it to 0.9 times the host's cores; Docker refuses more than the real cores). F5 peaked at 3.3 GB on a short scene; the longest scene is not measured.

## Check it works

1. The workers page (or `GET /v1/owner/workers`) shows `media.tts` as `validated` on the TTS worker. `failed` with `missing: ["voice", "f5_tts"]` means the image was built without F5: rebuild with `VE_RENDER_WITH_F5=1`. It does **not** mean "use Piper": nothing falls back by itself.
2. After a production, count the syntheses: tasks `narrate` with an attempt are real speech; a `narrate` task with state reason `tts.reused` and no attempt took an earlier narration.

```sql
SELECT t.node_id, t.state, t.state_reason_code, count(a.id) AS attempts
FROM task_instance t LEFT JOIN task_attempt a ON a.task_id = t.id
WHERE t.workflow_instance_id = '<instance>' AND t.node_id IN ('narrate', 'render')
GROUP BY 1, 2, 3;
```

3. One normal production shows `narrate` with 1 attempt. A render retry shows `render` with 2 or more attempts and `narrate` still 1.

## Things that happen

| You see | Meaning | Do |
|---|---|---|
| `narrate` waits in `READY`, nobody claims | No worker offers `media.tts` as validated | Check step 1 |
| `tts.engine_unavailable` | The task wants an engine the worker is not set for, or F5 files are missing | Fix the image or the setting. Do not change the workflow to `piper` to get past it |
| `tts.model_mismatch` | The workflow names a model this worker does not carry | Align the workflow `model` with the worker's model, then publish a new workflow version |
| `render.narration_mismatch` | The script and the bundle carry different narration text | The producer built them from different revisions: send the package again from one revision |
| `narrate` runs again for a new revision | Its script bytes, `engine`, `model`, or `nfe` differ from every earlier narration | Expected. If only pictures changed, compare the two `narration.script` assets: the bytes must be equal |
| Task timeout on `narrate` | The `tts` timeout (5400 s default) is shorter than the synthesis | Raise `tts` in `VE_EXEC_TIMEOUTS_SECONDS`; speed is about 30 minutes per 90 s of video on CPU |

## Changing the voice a workflow asks for

Shipped definitions are not published by a deploy or a startup hook: the active version in the database is what runs, so a change to `config/workflows/production-render.json` reaches production only when an operator publishes it. Since 2026-12-12 the file names Libra (`engine: libra`, `model: Libra-TTS`, `voice: nina`, a default). After a deploy of that change, publish it under the key that `intake.render_workflow_key` (or `intake.workflow_key`) names in the dashboard. For the key `production`: `make publish-workflow-production WORKFLOW=production-render SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`. For another key: `docker compose ... exec -T api python -m ve_api.workflows publish --key <key> --file - < config/workflows/production-render.json` (same compose files as `COMPOSE_PROD` in the Makefile). Until then, new packages still ask for F5 and fail with `tts.engine_unavailable` on a Libra-only worker. Studio Videos apply the owner's voice profile in their own copy and do not wait for this step.

## Speaking again on purpose

Change what shapes the audio, in a new version of the workflow: the `nfe` or `model` parameter of the `narrate` task, then publish it (`make publish-workflow`). New instances then have a different reuse key. To re-speak one package without a workflow change, change the narration script (a new revision); there is no switch that ignores the key, on purpose.

## Editing one scene (spoken-scene cache)

Set `VE_RENDER_SCENE_CACHE_DIR` on the TTS worker to a folder on a persistent volume (Libra only). A script with some scenes changed then speaks only those scenes; the provenance of the narration says how many scenes came from the cache (`scenes_from_cache`). The folder has no size limit yet, and nothing breaks if it is deleted: the next narration speaks every scene and fills it again. Unset (the default), every scene is spoken. See [narration lifecycle](../architecture/narration-lifecycle.md).

## Using Piper

Only as an explicit, deliberate last resort: set `VE_RENDER_VOICE_ENGINE=piper` on the TTS worker and publish a workflow whose `narrate` parameters name `engine: piper` and the Piper model (`id_ID-news_tts-medium`). Both are needed. Record why in the PR that changes the workflow. Piper is GPL-3.0-or-later and its voice's dataset licence is only "See URL"; check the licence before relying on it beyond our own videos.

## Rollback

The earlier workflow versions stay stored. To return to the previous shape, publish the earlier version of `production-render`; it needs a render worker image that still speaks inside the render task, which this change removed, so a rollback is a rollback of the image too. Narration artifacts are not deleted by a rollback.
