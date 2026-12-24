# Studio in production

How Video Studio was put on the production control plane on the Dell (2026-12-12), in the order that worked, with what to check and what went wrong. The design is in [Studio](../architecture/studio.md); the runner scripts live in the workspace repository (`project/video-studio/runner/`). Evidence: Host validated for the steps below on the Dell on 2026-12-12; Production accepted is the owner's (30 days without a new `videos/` commit).

## 1. Upgrade the control plane

1. Pause the old sender: `sudo systemctl stop video-editorial-sender.timer`.
2. Back up: `pg_dump --format=custom` of the production database to a file you keep, and a copy of `.env`. The scheduled restic backup also works, but if its repository holds a stale lock the job fails after saving the dump (`restic unlock` once you know no backup runs).
3. Check out the release commit in the production checkout and set `VE_IMAGE_TAG` in `.env` to its first 12 characters.
4. Build and start with the compose files the running project uses (on the Dell: `compose.dev.yaml`, `compose.oidc.yaml`, `compose.production.yaml`, `compose.s3.yaml`, `compose.dell.yaml`; `make up-production` does not include the last two): `docker compose --env-file .env <files> build migrate worker-gateway footage api ingress orchestrator dispatch-agent`, then `up --detach --wait`. The `migrate` service applies the schema; PostgreSQL and Redis keep running.
5. Check: `select version_num from alembic_version`, the intake record count is unchanged, `/readyz` answers 200, and every container is healthy.

### Record the release manifest

`python3 scripts/release_manifest.py --project video-engines-prod --runner /srv/video.udienz.web.id/prod/runner/current --tests "<CI run URL>" --acceptance "<acceptance record>" --rollback-tag <previous tag> --out release-manifest-<commit>.json` writes what is running: the source commit, the immutable image ID of every service, the runner bundle version and manifest digest, the Alembic revision, a fingerprint of the non-secret configuration (never a secret value), the test evidence, and the rollback tag and bundle. `--verify release-manifest-<commit>.json` fails when the control plane no longer matches that record.

### Checklist penerimaan setelah deploy #415

- Pastikan `GET /readyz` mengembalikan HTTP 200.
- Buka `/openapi.json` pada API yang berjalan. Pastikan ada operasi `GET /v1/owner/studio/held-tasks`. Dengan sesi owner, buka tab Tertahan di halaman Studio dan pastikan daftar task bisa dimuat.
- Periksa aset JavaScript yang disajikan dashboard. Bundle harus memuat teks **Task hold tanpa Video**.
- Jika owner mengizinkan retry terpisah, cari task `61a362b0-e07e-4c1a-8f41-2ea10f0d8e66` dan pastikan statusnya masih `hold` serta handoff dapat berjalan tanpa destinasi publikasi. Buka task pada daftar **Task hold tanpa Video** atau halaman Video terkait. Pilih **Coba lagi**, isi alasan `compose@1 deployed (#412)`, lalu konfirmasi sekali. Pastikan task masuk antrean dan pantau task yang sama.

## 2. Presets, legacy import, adoption

Run these in the `api` image with the editorial checkout mounted read-only (`-v <checkout>:/ed:ro`), from the `origin/main` commit:

- `python -m ve_api.studio.presets sync --from /ed/config/presets --sha <sha>`
- `python -m ve_api.studio.legacy import --repo /ed --sha <sha> [--dry-run]` imports every Video of the repository with `owner = git`. The dry run needs the presets first (`no preset ... for this brand and format` otherwise).
- `python -m ve_api.studio.legacy adopt --repo /ed --sha <sha> --video <id>` hands one Video to Studio. Then add its ID to `config/studio-owned.txt` in video-editorial through a pull request.

## 3. Credentials Studio needs

- `make studio-credentials-production` registers the submitter `studio` and the inventory producer `studio`. Studio submits intake in its own process and only reads the `submitter_credential` row, so the tokens written to the secrets directory are not used: delete them. Without the row a finished package is held with `studio.credential_missing`.
- The runner needs its own token (next section).

## 4. The runner with two users

The session runs `claude` with `bypassPermissions`, so two users keep the Studio token away from it: `ve-runner` holds the token and runs the script, `ve-editor` runs `claude` and never reads the token.

1. `useradd --system --create-home --home-dir /var/lib/ve-runner --shell /usr/sbin/nologin ve-runner`, and the same for `ve-editor` (`/var/lib/ve-editor`). Install `acl`, `python3-jsonschema`, and `python3-yaml`.
2. Token: `docker compose <files> run --rm --no-deps --user 0:0 -v /etc/ve-studio-runner:/out api python -m ve_api.studio.credentials enroll --name studio-runner --scope runner --token-file /out/token --owner-uid <uid of ve-runner>` (the directory is `root:ve-runner`, mode 0750). `make studio-runner-production` does the same into the secrets directory; move the file.
3. A read-only deploy key for `ve-runner` on the editorial repository, and a clone at `/var/lib/ve-runner/video-editorial`.
4. Install the runner **release bundle** (`runner/` of this repository, built with `python3 scripts/build_runner_bundle.py`): extract it under a versioned directory on the runner host and point the unit at `current/run-runner.sh`. Keep a copy of the `opencode` binary beside it (`ve-editor` cannot read another user's home). The settings go to `/etc/ve-studio-runner/env` (`VE_STUDIO_URL`, `VE_STUDIO_TOKEN_FILE`, `EDITORIAL_REPO`, `OPENCODE_BIN`, `RUN_AS=sudo -n -H -u ve-editor`, `EDITOR_USER=ve-editor`, `RUN_ROOT`, `KINDS`, `PYTHON=/usr/bin/python3`; model, endpoint and key are saved in the dashboard's chat routes, not on this host); leave `scene_visual` out of `KINDS` until `ve-editor` has the image model key. The bundle carries the client, the package builder, the schemas, the config, the templates and the skills/agents the session reads (`content/.claude/`), so a task never runs another repository's branch tip and no other checkout is required: the runner builds the session workspace from the bundle (`CONTENT_SOURCE=bundle`, the default). `CONTENT_SOURCE=checkout` keeps the older behaviour for an operator who wants a full editorial clone as the workspace; it reads the commit named by `CONTENT_REF` (default `origin/main`) or an exact `CONTENT_SHA` from `EDITORIAL_REPO` and never fetches. Update vendored skills with `python3 scripts/sync_runner_content.py --editorial <checkout>` and rebuild the bundle.
5. `/etc/sudoers.d/ve-studio-runner`: `ve-runner ALL=(ve-editor) NOPASSWD: ALL`. Install the two units from the runner folder.
6. `ve-editor` needs traverse rights on the runner's folders: `setfacl -m u:ve-editor:--x /var/lib/ve-runner /var/lib/ve-runner/runs`. Without them every task fails with `Permission denied` on `trusted/scripts/`.
7. Log `ve-editor` in to Claude: `sudo runuser -u ve-editor -- env HOME=/var/lib/ve-editor /opt/ve-studio-runner/claude`, then `/login`. Check `... claude auth status` shows `loggedIn: true`. On the Dell `sudo -u <user>` asks for a password; use `runuser`.
8. `systemctl start ve-studio-runner.service` once: it must claim nothing and exit 0. Then `systemctl enable --now ve-studio-runner.timer`.

## 5. A package that did not upload

`package` runs without a session, but `collect` still has to read what `ve-editor` wrote. The runner sets `umask 022` for both the package step and the session, because `sudo` keeps the caller's `077`; with the old script the task ended `succeeded` with 0 assets and the gate `pre_handoff` refused it (`missing package/render-bundle.zip`). Read the answer of `collect` in the runner journal (`documents`, `assets`), not only the task status. To repeat the build, use **Susun paket ulang** on the Video's **Task** tab (it shows when the Video is `approved` or `on_hold` and no package task is open; a task on hold has **Coba lagi** instead). A package that passes goes to intake as the next package revision and starts the render workflow.

## 6. Roll back

- Runner: `systemctl disable --now ve-studio-runner.timer`; a schedule keeps firing only while a runner claims. To roll the runner code back, point `current` at the previous bundle version; the unit file does not change.
- Old path: `systemctl enable --now video-editorial-sender.timer`.
- Schema: restore the dump taken in step 1 and the previous `VE_IMAGE_TAG` (an older image refuses the newer schema).

## 7. One render worker for every style

The node runs two permanent roles: a universal render worker that also transcodes and checks
media, and the Libra TTS worker. The universal worker sets `VE_RENDER_UNIVERSAL=1` and is built
from the Docker target `universal`, which is also the Dockerfile's default target; the Dell
Compose service `worker-render` in `infrastructure/compose/compose.dell-node.yaml` is that role. It advertises `media.render`,
`media.render.3d` and `media.render.animation` with their template capabilities, plus `media.qc`
and `media.transcode`, and draws each bundle with the composition its schema version names. The
`worker-media`, `worker-render-3d` and `worker-render-animation` services are retired; their
identities can stay enrolled until their tokens are revoked, and no workflow changes: the same
`production-render`, `production-render-3d` and `production-render-animation` keys match the one
worker.

Keep `intake.render_workflow_key` on the regular `production-render` workflow, and publish
[`production-render-3d.json`](../../config/workflows/production-render-3d.json) under
`production-render-3d` and
[`production-render-animation.json`](../../config/workflows/production-render-animation.json)
under `production-render-animation`: intake and the Studio handoff choose the key per bundle, and
the bundle's own templates decide it, not a per-request setting.

Verify after a deploy that the worker reports `media.render`, `media.render.3d`,
`media.render.animation`, `media.transcode` and `media.qc` as `validated` (the 3D and animation
reports name the templates they can draw), and that an ordinary 2D package still reaches QC. A
style whose tools are missing refuses only its own tasks. Roll back by restoring the previous
image tag in the release overlay and starting the dedicated services again; already accepted jobs
retain their pinned workflow version.

## Recover a Studio Video

Open the Video as an owner. These actions also work on existing records. Never change a status directly in SQL.

- **Missing task or receipt.** Check the audit history by Video ID. If intake has no receipt after a refresh, ask an administrator to reconcile the delivery with intake before resending. For a draft without a task, give the administrator the Video ID and the last audit event.
- **Task on hold.** In Task, check the failure and attempt count. If the reason is missing, check the runner log for that task ID. Fix the input or runner, choose **Coba lagi** and explain what changed. Each retry records the reason and previous failure in `studio.task.retried`. Attempts remain in `studio_task_attempt`.
- **Empty platform list.** For automatic Videos with private upload enabled by policy, Studio fills a missing or empty list only when exactly one supported destination for the preset brand opts into automatic private upload. Readiness and QC still apply. Explicit targets stay unchanged. If intake rejects a package, check the field path in Ringkasan before correcting it.
- **Publishing destination unavailable.** Check the platform and brand in Ringkasan or Jobs. Studio checks new packages before intake. Jobs checks again before retry or restart, including for existing packages. Configure every intended destination and its credentials, then reload. If the targets were wrong, correct the editorial handoff and rebuild the package with the approved targets. Leave earlier intake records intact. Run only one revision.
- **Missing handoff fields.** Studio shows the missing keys from the editorial gate. For `taxonomy.themes`, correct the linked Topic using the active registry. Rebuild the package after the correction. The previous gate report stays in the audit log.
- **Package on hold.** Read the gate details in Ringkasan. For `studio.brand_mismatch`, select a preset matching the package brand. For missing credentials, ask an administrator to restore the Studio submitter credential. Rebuild only after correcting the problem. The original report remains in the `studio.task.triggered` audit event. The new package must pass the checks again.
- **Failed task.** A failed attempt stays closed. If the latest revision task failed or was cancelled and the Video still needs revision, send new correction notes. For a failed package, use the rebuild action when the script is approved and no package task is open. For production failures open the job and use only the actions offered there.
- **Rejected script or handoff.** Both actions require an explanation. The gate and audit event store it. Choose **Minta perubahan naskah** and describe the correction, even if an older rejection has no reason. The previous gate stays on its revision. Review and approve the corrected script before packaging. Manual mode still requires approval before sending. Abandoned, superseded and finalized Videos cannot use this recovery path.

### Cartoon 2D routing and rollout gate

Publish the [animation workflow](../../config/workflows/production-render-animation.json)
under `production-render-animation` in the isolated acceptance environment. This
workflow keeps the existing narration and QC stages. Its render task requires
`media.render.animation` and its QC profile expects 1080×1920.

Studio package claims for `cartoon-2d` expose the required profile as
`input.render_bundle`, also materialized in `.studio/task.json`. The packager
must emit a version 5 Remotion bundle at 1080×1920 and 30 fps with exactly one
`story-run@1` shot in each scene. The Editorial storyboard-to-story conversion
is W3. Studio holds incompatible packages with `studio.animation_bundle_incompatible`.
Regenerate the approved package with the compatible packager, then retry handoff.
A missing or misrouted workflow yields `studio.animation_workflow_unavailable`.
Publish the verified definition and retry. The universal render worker still
validates the complete bundle against its supported story contract.

The owner can manage `studio.animation.2d_enabled` in Settings > Production.
It accepts only boolean true/false; reset restores the host value of
`VE_STUDIO_ANIMATION_2D_ENABLED` (false if unset). Enable it only after isolated
acceptance and deployment approval. Request, schedule and handoff read this same
value; the actual online worker capability is still required. The independent
2.5D capability is not disabled by the 2D switch. If 2D is unavailable, choose
2.5D only after confirming that change in visual intent; no automatic substitution.
For a held 2D package, restore the setting/capability and use Susun ulang paket.

Older runner reports with target_platforms [""] are treated as no target. An
explicit invalid platform is not silently substituted. Studio reports the adapter
IDs accepted by its contract and points to Settings > Publication and package
correction; an automatic target is selected only under the existing single
opted-in destination rule.
