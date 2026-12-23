# Studio runner release bundle

The runner is the trusted part of the Studio loop: it holds a `vsr_` runner token, claims a task,
runs one agent session against a content worktree, and reports the result. The files in this
directory are that trusted part, shipped with the engine release instead of being read from another
repository's branch tip at task time.

```
runner/
  run-runner.sh        one pass: claim, prepare worktree, run, collect   (host-only)
  run-session.py       runs the agent CLI inside the claim               (host-only)
  scripts/             Studio client, package builder, image client
  schemas/             claim/complete/request schemas the client validates (vendored)
  config/              defaults the client and package builder read       (vendored)
  templates/           package templates the builder renders              (vendored)
  prompts/             the instructions the session is given              (vendored)
  content/.claude/     the skills and agents the session reads            (vendored)
  provenance.json      where every vendored file came from and its sha256
```

The release records the SHA-256 of each bundled file in `provenance.json`. The engine owns
`scripts/studio_client.py`, which completes runner attempts, and the Studio develop and scene_visual prompts, which define the scene character policy for both scheduled and manual tasks. Refresh the remaining vendored files
from the recorded `udienz/video-editorial` commit with
`python3 scripts/sync_runner_content.py --editorial <checkout>`. The sync preserves the engine client.

## Build

```bash
python3 scripts/build_runner_bundle.py --out dist/
```

The build verifies every file against `provenance.json`, then writes
`dist/runner-bundle-<version>.tar.gz` and `dist/runner-bundle-<version>.manifest.json`. The archive
is reproducible: same inputs, same sha256.

## Install on the runner host

```bash
sudo install -d -o root -g root -m 0755 "$RUNNER_HOME/$(version)"
sudo tar -xzf runner-bundle-<version>.tar.gz -C "$RUNNER_HOME/$(version)"
sudo ln -sfn "$RUNNER_HOME/$(version)" "$RUNNER_HOME/current"
```

Point `ve-studio-runner.service` at `current/run-runner.sh` and set `RUNNER_BUNDLE` only when the
bundle is not the directory of that script. Nothing else has to be checked out: the workspace of the
session is built from the bundle itself (its `scripts/`, `schemas/`, `config/`, `templates/` and
`content/.claude/`), so a host installs one archive and runs.

`CONTENT_SOURCE=checkout` keeps the older behaviour for an operator who wants a full editorial clone
as the workspace (it also carries content the bundle does not: topics, docs, families). It reads the
commit named by `CONTENT_REF` (default `origin/main`) or `CONTENT_SHA` from `EDITORIAL_REPO`, and
never fetches.

## Which model a session runs

The session is always the OpenCode CLI (`OPENCODE_BIN`), and its model comes only from the chat
routes saved in the dashboard (Settings, production), delivered with the claim. The order of models
behind a route is the router's job (for example an OmniRoute combo). The next route is tried only
when a provider refuses before any work started. With no route saved, the task is held with
`opencode.route_unconfigured`; the host has no fallback engine, endpoint, model or key.

Keys are written to private files outside the worktree and only a file reference goes into the CLI
configuration. Skill examples use `CLAUDE_SKILL_DIR` relative to each trusted skill. Offline CLI
tests verify the launch contract, not the model's editorial quality.

The session reports how sure it is about the amount: `actual` when the CLI reported a cost,
`unknown` when it reported none (stored as zero, so the attempt is still visible).

## When a completed editor session loses its result

Materialization records file hashes next to the runner's private claim. After a successful CLI
exit, the client compares editor output against those hashes. For `develop` and `revise`, it can
send candidate files to Studio even when `.studio/result.json` is missing or malformed. Studio
checks documents, task scope and lease generation before marking the attempt succeeded and
advancing the Video. The recovery audit records the attempt and `result.missing` or `result.invalid`.
An empty or rejected candidate goes to the task's existing hold and retry flow.

## Why it is split this way

- A task used to `git fetch origin main` of the editorial repository and run whatever landed there,
  with the Studio token in the environment. An unreviewed commit could therefore run as the runner.
- The client, the package builder, the schemas and the session prompts are code and instructions the
  engine protocol owns. Pinning them to the engine release makes "the runner behaved differently
  last night" a manifest diff, and stops a content commit from changing what a session is told to do.
- Content that a session *reads as instructions* (skills, agents) is shipped in the bundle too;
  content a session *produces* (videos, families, assets) still arrives from Studio at task time.
- An operator who wants the whole editorial tree in the workspace can still point the runner at a
  checkout with `CONTENT_SOURCE=checkout`; nothing depends on it.
