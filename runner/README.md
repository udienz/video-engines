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

## Which engine a session runs (cost, D22–D24)

`VE_AI_ENGINE` names one engine and that engine is the only one used: a manual choice always wins.
With `VE_AI_ENGINE=auto` the session starts with `VE_AI_PRIMARY`, falls back to `VE_AI_FALLBACK`
(and to `VE_AI_LAST` only when `VE_AI_MAX_FALLBACKS=2`) when the provider refuses the work.

The `opencode` adapter keeps the provider ID `ninerouter` for compatibility. The endpoint
comes from `VE_9ROUTER_URL` and may point at OmniRoute. `VE_OPENCODE_MODEL` selects the
provider-qualified alias; `VE_9ROUTER_KEY_FILE` must be readable by the isolated editor.
Only a file reference goes into the CLI configuration. Skill examples use `CLAUDE_SKILL_DIR`
relative to each trusted skill, not one shared directory. Offline CLI tests verify the launch
contract, not the model's editorial quality or access to research and vision tools.

Each claim carries a `budget` block: the day's limit, what is left of it, and the cost each engine
has *actually* been measured at in the ledger. When the remaining allowance falls below
`VE_AI_BUDGET_TIGHT` (default `0.2`, i.e. the last fifth of the day's limit), the automatic order
starts with the cheapest engine that has at least three measured attempts; the rest stay as
fallbacks. An engine without enough measurements is never assumed cheap, and a budget with no limit
set changes nothing. Manual `VE_AI_ENGINE` ignores all of this.

The session reports which engine it used and how sure it is about the amount: `actual` when the CLI
reported a cost, `unknown` when it reported none (stored as zero, so the attempt is still visible).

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
