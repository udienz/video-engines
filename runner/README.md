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
  config/              defaults the client and package builder read    
  templates/           package templates the builder renders           
  prompts/             the instructions the session is given           
  content/.claude/     the skills and agents the session reads         
  provenance.json      the sha256 of every bundled file
```

`runner/` is the only source of these files: edit them here and record the new SHA-256 in
`provenance.json` in the same commit, or the bundle build fails.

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

## Which model a session runs

The session is always the OpenCode CLI (`OPENCODE_BIN`), and its model comes only from the chat
routes saved in the dashboard (Settings, production), delivered with the claim. The order of models
behind a route is the router's job (for example an OmniRoute combo). The next route is tried only
when a provider refuses before any work started. When the last route reports a used-up budget or
quota, the task is held with `opencode.budget_exhausted` instead of retried. With no route saved, the task is held with
`opencode.route_unconfigured`; the host has no fallback engine, endpoint, model or key.

Every route is declared to the CLI as text-only, so a picture the agent opens is not sent to the
model. Text models refuse such a request, which used to end the session with
`opencode.invalid_result` after all the writing was done.

Each step of a session sends the whole conversation again, so what a tool prints is paid for many
times. The session therefore cannot open `scripts/*.py` (running them is allowed), a tool result is
cut at 400 lines or 16,000 bytes with the full text kept in a file, and
[`templates/studio-files.md`](templates/studio-files.md) with `scripts/studio_check.py` replaces
reading the validators to learn the file formats. The CLI's unused tools and the skills of the
editor's own account are left out of every request, and the CLI summarises the conversation near
80,000 tokens. The session's full instructions stay in `.studio/instructions.md` for after that.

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
