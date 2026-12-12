# Handover: Studio fixes, TTS/regen, skills, compose consolidation (2026-12-12)

Update this file after every finished task. A new session should be able to continue from here alone.

## Applied (2026-12-12 ~19:40 WIB, Host validated)

- engines#317 (`25de717`) and editorial#181 merged; `~/ve-prod` at `25de717`, `VE_IMAGE_TAG=25de717343d5`, schema `0019`, all `video-engines-prod` services healthy, API and Gateway `/healthz` 200. Rollback: `VE_IMAGE_TAG=d69bb0432349`, restore `~/studio-work/prod-backup/pre-25de717-*.dump`.
- `video-engines-node` and `-store` now managed by `scripts/dell-stack.sh` (store untouched, node render/tts workers recreated and healthy, same image).
- `/opt/ve-studio-runner/run-runner.sh` updated (baseline prompt check); claude-project main has `install-skills.sh` and `project/video-studio/skills.md`.
- Simulated as `ve-editor`: `prompts/scheduler-daily.md` from merged main readable, `video` and `cartoon-3d-short` skills visible. Not run: a full scheduler run or a Studio request with `/skill` mention.
- Old compose copies `~/ve-node` can be removed once you are happy (backup in `~/studio-work/compose-backup-20261212T190538`).

## Status

| Task | State | Where |
|---|---|---|
| T1 `request.invalid` on large prompts | code done | engines PR (this branch). Cause: dashboard sent `language: null` / `overrides: null`; the contract rejects explicit null (length was fine: 8 KB vs 50000 limit). Fix: omit optional fields; the 422 message now names the failing field. |
| T2 TTS choice + regenerate | code done | per-Video TTS override (migration `0019`), "render again" (`kind: render`), `generator: "ai"` for scene regen, dashboard controls (Produksi tab, scenes). Per-scene TTS not done (one `media.tts` task per Video). Compose: Libra built into the render image, `worker-tts` default engine `libra`. |
| T3 baseline prompt | code done | editorial PR (`prompts/scheduler-daily.md`) + claude-project runner scripts fail with `prompt.missing` when absent/empty. |
| T4 skills | partly | `/video` family and `cartoon-3d-short` installed for `ve-editor` (`project/video-studio/runner/install-skills.sh`); `/skill` mention passed as `requested_skills` in `.studio/task.json`; prompts honor it (editorial PR). Docs: `project/video-studio/skills.md`. |
| T5 compose consolidation | code done | `scripts/dell-stack.sh <prod\|node\|store\|all>`, four compose files now tracked; rendered config identical to running (checked with `docker compose config`). Backup: `~/studio-work/compose-backup-20261212T190538`. |

## Decisions

- Compose project names/volumes/networks unchanged, so apply is a no-op recreate-wise.
- F5 and Libra are both in the image, but one TTS worker speaks one engine (`VE_RENDER_VOICE_ENGINE`, default `libra`). A Video override to F5 fails `tts.engine_unavailable` until a second F5 worker with engine routing exists. Not built.
- Security review flagged `compose.dell.yaml` ports on `10.77.0.2` (18000/18080/18100). Unchanged (existing topology, WireGuard-bound); option: firewall to the VM and worker peers only, or Caddy `header_up X-VE-Client-IP`. Owner decision.

## Next steps

- Merge order: video-editorial PR first, then claude-project runner scripts (`sudo install -m 755 project/video-studio/runner/run-runner.sh /opt/ve-studio-runner/`), then engines PR.
- Deploy engines per `docs/runbooks/studio-production.md` (pg_dump first; migration `0019` is new), then `cd ~/ve-prod && git checkout <merged main> && scripts/dell-stack.sh prod up -d` and `... node up -d` (worker image needs rebuild for Libra default).
- Test "render again" on dev before trusting it from `approved_for_handoff`.
