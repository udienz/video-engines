# Studio

The Studio is the single editorial catalog and queue for Videos with `owner = studio` ([decision](../decisions/mvp-studio-module.md)). It is the `ve_api.studio` subpackage of the API and uses the same PostgreSQL. Videos with `owner = git` keep the Git catalog in `video-editorial`; a Video is never in both.

This page describes what is built. Shots are tracked in milestone M12.

## Built in S1: requests, presets, credentials

A request asks Studio to make a video: `{input_type, input_text, preset_key, mode?, language?, overrides?}` (contract `studio-request.v1`). `input_type` is `brief` or `raw_script`; the text is stored exactly as given and cannot change (database trigger).

| Route | Caller | Notes |
|---|---|---|
| `GET /v1/owner/studio/presets` | owner session | Active presets |
| `POST /v1/owner/studio/requests` | owner session, CSRF | Mode defaults to the preset's `gate_policy` |
| `GET /v1/owner/studio/requests/{id}` | owner session | |
| `POST /v1/studio/requests` | token, scope `request` | Mode is forced to `automatic`; `assisted` or `manual` is 422 `studio.mode_not_allowed` |
| `GET /v1/studio/requests/{id}` | token, scope `request` | |

`Idempotency-Key` is required (1 to 128 characters of `A-Za-z0-9._:-`). The same key and body again is a 200 replay with `replayed: true` and creates nothing. The same key with another body is 409 `studio.idempotency_conflict`. A new request answers 201, stores one `studio_task(kind=develop, status=queued)`, and writes the audit event `studio.request.created`. Nothing processes the task yet; the queue and runner protocol arrive in S2.

### Presets

`python -m ve_api.studio.presets sync --from <dir> --sha <video-editorial commit>` loads `config/presets/*.json` (contract `studio-preset.v1`). A repeat sync with the same files changes nothing; a preset whose file is gone becomes inactive.

### Credentials

Tokens start with `vsr_`, are stored as SHA-256, and carry one scope: `runner` or `request`. `make studio-runner` writes the runner token for the dev topology. For other tokens: `python -m ve_api.studio.credentials enroll --name <name> --scope request|runner --token-file <path>`; `revoke --name <name>` revokes them. A revoked or unknown token is 401; the wrong scope is 403.

## Not built yet

The editorial queue and runner protocol (S2), the Claude runner (S3), gates and handoff to intake (S4), the dashboard (S5), and the later shots. The tables for all of them exist since migration `0013` ([Data Model](data-model.md#studio)).
