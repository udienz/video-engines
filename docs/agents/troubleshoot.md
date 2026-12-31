# Troubleshooting for agents

Work from the top. Every command on this page only reads. The rules in the [agent guide](README.md) apply.

Set `dc` to the compose files of the installation, for example:

```bash
dc() { docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml "$@"; }
sql() { dc exec -T postgres psql -U video_engines -d video_engines -At -F ' | ' -c "$1"; }
```

## 0. Ask for the report

The owner opens Settings, Advanced, **Problem report** (Pengaturan, Lanjutan, **Laporan masalah**) and pastes the text. It lists the parts, workers, task counts, last 20 failures with their codes and task IDs, and changed settings. It holds no scripts, names, addresses or keys, so hold texts and logs still come from the commands below. When the dashboard itself does not open, start at step 1.

## 1. Is every part up

```bash
dc ps --all --format '{{.Service}} {{.State}} {{.Health}} {{.ExitCode}}'
curl -sS http://127.0.0.1:8000/readyz; echo      # names the failing dependency
df -h /var/lib/docker .
free -g
```

`migrate`, `storage-init` and the `enroll-*` services end with exit code 0 on purpose.

## 2. What waits, and why

```bash
sql "SELECT state, state_reason_code, count(*) FROM task_instance GROUP BY 1,2 ORDER BY 3 DESC LIMIT 20"
sql "SELECT t.kind, a.failure_class, a.reason_code, left(t.hold_reason, 300), t.updated_at
     FROM studio_task t LEFT JOIN LATERAL (SELECT failure_class, reason_code FROM studio_task_attempt
     WHERE task_id = t.task_id ORDER BY generation DESC LIMIT 1) a ON true
     WHERE t.status = 'hold' ORDER BY t.updated_at DESC LIMIT 20"
sql "SELECT name, state, last_heartbeat_at, now() - last_heartbeat_at AS silent FROM worker ORDER BY 3 DESC"
```

Then read the log of the part that owns the step, with the task ID from the dashboard:

```bash
dc logs --since 2h api orchestrator | grep <task id>
journalctl -u ve-studio-runner --since -2h --no-pager | tail -50
```

## 3. By symptom

| Symptom or code | Check | Cause | Fix | Proof |
|---|---|---|---|---|
| Studio stays on "menulis" | `systemctl list-timers ve-studio-runner.timer` | The runner is not installed, stopped, or has no token | [Runner section](../runbooks/studio-production.md#4-the-runner-with-two-users) | The queued task gets an attempt |
| `opencode.route_unconfigured` | Settings, Production, chat routes | No AI model saved | The owner adds a route in the dashboard, then **Coba lagi** | The next attempt runs longer than a few seconds |
| `opencode.budget_exhausted` | Same place | The provider's balance or quota is used up | The owner tops up or puts another model first | Same |
| `package.picture_missing` | The hold text names the scenes | A scene has no picture and must not borrow one, for example a photo that serves as evidence | Add a picture or approve a model on the Video, then **Coba lagi** | The package task succeeds |
| `package.invalid` | The hold text names the field | A document of the Video is incomplete or contradicts itself | Ask for a revision with that text | Same |
| `package.timeout` | Attempts of the task | Image provider slow | Nothing at first: it repeats by itself and keeps finished pictures. If it holds, check the image route | Same |
| `package.error` | `/readyz`, disk, runner journal | A fault of the program or a full disk | Free disk space or report the bug with the hold text | Same |
| `collect.error` | Runner journal, disk | The runner could not read or send its files | [A package that did not upload](../runbooks/studio-production.md#5-a-package-that-did-not-upload) | Same |
| `scheduling.no_eligible_worker` | Worker query above | The worker is down, silent, or lacks the capability | Start the worker; `make up-render` on a local installation | The task leaves `READY` |
| `tts.engine_unavailable` | `dc logs worker-tts` | The image has no Libra weights | Rebuild with `VE_RENDER_WITH_LIBRA=1` | `media.tts` is `validated` under Workers |
| Render killed, exit code 137 | `docker inspect -f '{{.State.OOMKilled}}' <container>` | Memory limit too low | Raise `VE_RENDER_MEMORY_LIMIT`; on Docker Desktop or WSL2 also its own share | The task succeeds on retry |
| `resource.memory_low` in Visual Assets | `free -g` | Less memory is free than a quarter of the machine, at most 8 GiB | Wait for the render, or close other programs | The panel says work may run |
| `storage.unavailable` | `findmnt` on the artifact directory | Disk not mounted, or the marker is missing | Mount the disk. Do not run `init` | `/readyz` answers 200 |
| `storage.scratch_full`, `resource.disk_low` | `df -h` | Disk full | Ask the owner what may go. `docker image prune` removes only untagged images | Free space, then **Coba lagi** |
| Build ends with `already exists` | `docker version` | Two services build one tag on Docker 29 | Update to a version where each image has one builder | `make up` ends without an error |
| Container does not start: `cannot assign requested address` | `ip -br addr` | A port is bound to an address the host lost, such as a VPN | [Dell network](../runbooks/dell-network.md) | The container starts |
| Dashboard answers `auth.not_configured` | none | No account exists yet | The owner runs `make setup-link` and opens the printed link | The overview opens |

More codes: [Incident response](../runbooks/incident-response.md), [Narration](../runbooks/narration.md), [INSTALL.md, Troubleshooting](../../INSTALL.md#troubleshooting). What a code means for automatic recovery is decided in `services/api/src/ve_api/studio/recovery.py`.

## 4. After a fix

1. Retry with the button on the held task and write what changed. Do not start a second Video to test.
2. Watch the same task until the next step starts.
3. Report the code, the cause, the fix and the proof.
