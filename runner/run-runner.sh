#!/usr/bin/env bash
# One pass of the Studio runner: claim a task, run it in a clean worktree, report the result.
# Pattern: project/video-editorial/scheduler/run-sender.sh. Details: runner/README.md.
#
# The client, the package builder, the schemas and the whole session workspace come from a release
# bundle (this directory: runner/ of video-engines). No second repository has to be checked out: the
# skills, templates, schemas and scripts the session reads travel in the bundle, pinned by
# runner/provenance.json, so a task runs code that was tested.
#
# Settings (environment):
#   VE_STUDIO_URL, VE_STUDIO_TOKEN_FILE, VE_CA_FILE   the Studio runner API (see studio_client.py)
#   RUNNER_BUNDLE    release bundle with scripts/, schemas/, config/, templates/, content/
#                    (default: this dir)
#   CONTENT_SOURCE   bundle (default) builds the workspace from the bundle; checkout keeps the old
#                    behaviour of a git worktree of an editorial clone, which also carries content
#                    (topics, docs) the bundle does not
#   EDITORIAL_REPO   content checkout for CONTENT_SOURCE=checkout
#                    (default ~/studio-work/video-editorial)
#   CONTENT_REF      git ref of the content checkout to start from (default origin/main)
#   CONTENT_SHA      exact content commit; wins over CONTENT_REF when set
#   OPENCODE_BIN     CLI path for the session user; the model comes from the dashboard's chat routes
#   RUN_AS           prefix that runs the agent as another user, e.g. "sudo -u ve-editor". Required:
#                    the agent runs unattended, so the separate user (which cannot
#                    read the Studio token) is the security boundary. ALLOW_SAME_USER=1 skips it
#                    for tests on the dev stack only.
#   EDITOR_USER      the user behind RUN_AS; gets write access to the worktree only (setfacl)
#   KINDS            task kinds to claim (default develop,revise,translate,discover,package,scene_visual)
#   RUN_ROOT         where claims and worktrees live (default ~/studio-runs)
#   PYTHON           python with jsonschema and PyYAML (default python3)
# Exit: 0 after a task was handled or when none is waiting.
set -uo pipefail
umask 077   # claim, logs, and the trusted copy are readable by this user only

BUNDLE="${RUNNER_BUNDLE:-$(cd "$(dirname "$0")" && pwd)}"
CONTENT_SOURCE="${CONTENT_SOURCE:-bundle}"
EDITORIAL_REPO="${EDITORIAL_REPO:-$HOME/studio-work/video-editorial}"
SESSION="${RUNNER_SESSION:-$BUNDLE/run-session.py}"
KINDS="${KINDS:-develop,revise,translate,discover,package,scene_visual}"
RUN_ROOT="${RUN_ROOT:-$HOME/studio-runs}"
PYTHON="${PYTHON:-python3}"
PYTHON_BIN="$(command -v "$PYTHON" 2>/dev/null)" || {
  echo "PYTHON cannot be executed: $PYTHON" >&2
  exit 2
}
# A relative PYTHON (".venv/bin/python") would resolve against the session's cwd after `env -i`.
case "$PYTHON_BIN" in
  /*) ;;
  *) PYTHON_BIN="$(cd "$(dirname "$PYTHON_BIN")" && pwd)/$(basename "$PYTHON_BIN")" ;;
esac
WAIT="${WAIT:-20}"

if [ -z "${RUN_AS:-}" ] && [ "${ALLOW_SAME_USER:-}" != "1" ]; then
  echo "RUN_AS is required: the agent must not run as the user that holds the Studio token" >&2
  exit 2
fi

CLIENT_BOOT="$BUNDLE/scripts/studio_client.py"
DEPS="$BUNDLE/python-deps.py"
for f in "$CLIENT_BOOT" "$BUNDLE/scripts/studio_package.py" "$SESSION" "$DEPS"; do
  [ -s "$f" ] || { echo "release bundle is incomplete: $f is missing" >&2; exit 2; }
done

# The package build runs as the session's user under `env -i`, so it inherits no PYTHONPATH. An
# interpreter that gets PyYAML and jsonschema only from it would pass the claim and then die at
# studio_package.py with a bare ImportError, holding a task over a provisioning detail. Resolve the
# import path this interpreter actually uses, drop what the session can write (RUN_ROOT), and pass
# the remainder into the sanitized process; then prove the packages import there before any claim.
DEPS_PATH="$("$PYTHON_BIN" "$DEPS" path --exclude "$RUN_ROOT")" \
  || { echo "python-deps.py could not resolve the import path" >&2; exit 2; }
${RUN_AS:-} env -i PATH="/usr/bin:/bin" LC_ALL=C.UTF-8 PYTHONPATH="$DEPS_PATH" \
  "$PYTHON_BIN" "$DEPS" check \
  || { echo "the package build cannot import its dependencies (PYTHON=$PYTHON)" >&2; exit 2; }
mkdir -p "$RUN_ROOT"
RUN_DIR="$(mktemp -d "$RUN_ROOT/run.XXXXXX")"
WORKDIR="$RUN_DIR/work"
CLAIM="$RUN_DIR/claim.json"
HB_PID=""

cleanup() {
  [ -n "$HB_PID" ] && kill "$HB_PID" 2>/dev/null
  rm -rf "$RUN_DIR/secrets"
  rm -f "$CLAIM"   # the claim itself also contains production credentials
  # Folders the session user created are not ours to delete until it grants this user access
  # (this user only, never everyone).
  [ -n "${RUN_AS:-}" ] && [ -d "$WORKDIR" ] && ${RUN_AS} setfacl -R -m "u:$(id -un):rwX" "$WORKDIR" 2>/dev/null
  if [ "$CONTENT_SOURCE" = checkout ]; then
    git -C "$EDITORIAL_REPO" worktree remove --force "$WORKDIR" 2>/dev/null
  else
    rm -rf "$WORKDIR" 2>/dev/null
  fi
}
trap cleanup EXIT

# The content the session starts from.
#   bundle:   the copy that travelled with the release; no other repository is needed.
#   checkout: a commit that is already in an editorial clone, never a fetch. CONTENT_SHA pins a
#             tested release; CONTENT_REF names a branch tip the operator updates on purpose.
if [ "$CONTENT_SOURCE" = checkout ]; then
  SHA="${CONTENT_SHA:-$(git -C "$EDITORIAL_REPO" rev-parse "${CONTENT_REF:-origin/main}")}" \
    || { echo "cannot resolve the content ref of $EDITORIAL_REPO" >&2; exit 1; }
else
  SHA="$(sed -n 's/.*"source_commit": *"\([0-9a-f]*\)".*/\1/p' "$BUNDLE/manifest.json" 2>/dev/null || true)"
  SHA="bundle:${SHA:-unknown}"
  for f in "$BUNDLE/content/.claude/skills/video/SKILL.md" "$BUNDLE/templates/compose/README.md"; do
    [ -s "$f" ] || { echo "release bundle is incomplete: ${f#$BUNDLE/} is missing" >&2; exit 2; }
  done
fi

"$PYTHON" "$CLIENT_BOOT" claim --kinds "$KINDS" --wait "$WAIT" --out "$CLAIM"
case $? in 0) ;; 3) exit 0 ;; *) exit 1 ;; esac

# The client runs from a copy of the release bundle in a folder only this user can write. It never
# runs from $WORKDIR, which the session can change: that code would run with the Studio token.
TRUSTED="$RUN_DIR/trusted"
mkdir -m 700 "$TRUSTED" \
  && cp -R "$BUNDLE/scripts" "$BUNDLE/schemas" "$BUNDLE/config" "$BUNDLE/templates" "$TRUSTED/" \
  && chmod -R go-w "$TRUSTED" \
  || { "$PYTHON" "$CLIENT_BOOT" fail "$CLAIM" --class retryable --reason trusted.error; exit 1; }
client() { "$PYTHON" "$TRUSTED/scripts/studio_client.py" "$@"; }

# What the operator needs to diagnose a failed pass, kept on this host: why it failed, from which
# content commit, and the session's last lines. A retryable failure used to leave nothing behind
# (no log artifact, a journal that rotates), so two held tasks today could not be explained.
# Mode 0600 under $RUN_ROOT; the Studio token is never written here.
# The last lines of a captured stderr file as one safe line, so a failure carries its real cause
# (the Studio API stores at most 2000 characters of it) instead of a generic message.
tail_detail() {
  local file="$1" label="$2"
  { printf '%s: ' "$label"; tail -n 5 "$file" 2>/dev/null | tr '\n\r\t' '   ' | tr -cd '[:print:]' | sed -E 's/(bearer|token|key|secret|password)[=: ]+[A-Za-z0-9._~+\/-]{8,}/\1=***/Ig' | cut -c1-1500; } 2>/dev/null
}

keep_failure() {
  local reason="$1" dir="$RUN_ROOT/failures" out
  mkdir -p "$dir" || return 0
  out="$dir/$(date -u +%Y%m%dT%H%M%SZ)-${KIND:-unknown}-$reason-$(basename "${CLAIM:-claim}" .json).log"
  {
    echo "reason=$reason"
    echo "kind=${KIND:-unknown}"
    echo "content_sha=${SHA:-unknown}"
    echo "bundle=$BUNDLE"
    echo "--- session.err (tail)"
    tail -c 4000 "$RUN_DIR/session.err" 2>/dev/null
    echo
    "$PYTHON" - "$CLAIM" <<'PYCLAIM'
import json, sys
with open(sys.argv[1]) as source:
    claim = json.load(source)
print(json.dumps({key: claim.get(key) for key in ('task_id', 'attempt_id', 'generation')}))
PYCLAIM
    echo
  } > "$out" 2>/dev/null
  chmod 600 "$out" 2>/dev/null
}

fail() {
  keep_failure "$2"
  "$PYTHON" "$CLIENT_BOOT" fail "$CLAIM" --class "$1" --reason "$2" --detail "${3:-}"
}

KIND="$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["kind"])' "$CLAIM")"
TIMEOUT="$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["timeout_seconds"])' "$CLAIM")"

if [ "$CONTENT_SOURCE" = checkout ]; then
  # A sparse checkout leaves videos/ and families/ out, so the session starts from Studio's files only.
  git -C "$EDITORIAL_REPO" worktree add -q --detach --no-checkout "$WORKDIR" "$SHA" \
    && git -C "$WORKDIR" sparse-checkout set --no-cone '/*' '!/videos/' '!/families/' \
    && git -C "$WORKDIR" checkout -q \
    || { fail retryable worktree.error "could not prepare the worktree"; exit 1; }
else
  # The bundle's own copy: the same trees the trusted client uses, plus the skills and agents the
  # session reads. Nothing is fetched and no other checkout has to exist.
  mkdir -p "$WORKDIR" \
    && cp -R "$BUNDLE/scripts" "$BUNDLE/schemas" "$BUNDLE/config" "$BUNDLE/templates" "$WORKDIR/" \
    && cp -R "$BUNDLE/content/." "$WORKDIR/" \
    && git -C "$WORKDIR" init -q \
    && git -C "$WORKDIR" add -A \
    && git -C "$WORKDIR" -c user.name=runner -c user.email=runner@localhost \
         commit -qm "content ${SHA#bundle:}" \
    || { fail retryable worktree.error "could not prepare the workspace from the bundle"; exit 1; }
fi

client materialize "$CLAIM" "$WORKDIR" || { fail retryable materialize.error "could not fetch the files"; exit 1; }

( while sleep 30; do client heartbeat "$CLAIM" >/dev/null 2>&1; done ) &
HB_PID=$!

# With RUN_AS, the session's user may write the worktree and nothing else of ours.
if [ -n "${EDITOR_USER:-}" ]; then
  chmod 711 "$RUN_DIR"
  setfacl -R -m "u:$EDITOR_USER:rwX" "$WORKDIR" \
    && setfacl -R -x "u:$EDITOR_USER" "$WORKDIR/.git" \
    && chmod +t "$WORKDIR" \
    || { fail fatal acl.error "could not give $EDITOR_USER the worktree"; exit 1; }  # .git stays read-only; the sticky bit stops the session renaming or removing entries it does not own (.git)
fi

if [ "$KIND" = "package" ]; then
  # No session and no AI, but the files are still Studio data written by earlier sessions, so the
  # build runs as RUN_AS with a clean environment: the user without the Studio token. Only
  # `collect` below holds the token, and it reads the outputs as untrusted files.
  VIDEO_ID="$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["video_id"])' "$CLAIM")"
  case "$VIDEO_ID" in
    ''|*[!a-z0-9_-]*|-*|*..*) fail fatal package.video_id "the claim names an invalid video id"; exit 0 ;;
  esac
  [ -d "$WORKDIR/videos/$VIDEO_ID" ] && [ ! -L "$WORKDIR/videos/$VIDEO_ID" ] \
    || { fail fatal package.video_missing "no folder for the video in the worktree"; exit 0; }
  if [ -n "${EDITOR_USER:-}" ]; then
    setfacl -R -m "u:$EDITOR_USER:rX" "$TRUSTED" \
      || { fail fatal acl.error "could not give $EDITOR_USER the trusted scripts"; exit 1; }
  fi
  # umask 022: sudo keeps our 077, and files the other user writes would be unreadable to collect.
  # PYTHONPATH is the path proved above: the sanitized environment is kept, the dependencies stay.
  ${RUN_AS:-} env -i PATH="/usr/bin:/bin" LC_ALL=C.UTF-8 PYTHONPATH="$DEPS_PATH" \
    sh -c 'umask 022; exec "$@"' sh timeout "$TIMEOUT" \
    "$PYTHON_BIN" "$TRUSTED/scripts/studio_package.py" "$WORKDIR" "$VIDEO_ID" \
    2> "$RUN_DIR/package.err" \
    || { fail fatal package.error "$(tail_detail "$RUN_DIR/package.err" "studio_package.py failed")"; exit 0; }
  printf '{"outcome":"done","reason":"package built"}\n' > "$WORKDIR/.studio/result.json"
  client collect "$WORKDIR" "$CLAIM" 2> "$RUN_DIR/collect.err" \
    || fail retryable collect.error "$(tail_detail "$RUN_DIR/collect.err" "collect failed")"
  exit 0
fi

# The production skill the Video (or this request) chose must be installed and byte-identical to
# the digest pinned when it was accepted. Refuse the task rather than let the session follow a
# different skill than the one the owner selected.
SKILL_CHECK="$("$PYTHON" - "$WORKDIR/.studio/task.json" "$WORKDIR/.claude/skills" <<'PYSKILL'
import hashlib
import json
import sys
from pathlib import Path

task = json.loads(Path(sys.argv[1]).read_text())
skills = Path(sys.argv[2])
chosen = task.get("production_skill")
name = digest = None
if isinstance(chosen, dict) and chosen.get("name"):
    name, digest = chosen["name"], chosen.get("digest")
else:
    plan = (task.get("input") or {}).get("visual_plan") or {}
    if plan.get("skill") and plan.get("skill_digest"):
        name, digest = plan["skill"], plan["skill_digest"]
if name:
    path = skills / name / "SKILL.md"
    if not path.is_file() or path.is_symlink():
        print(f"the selected production skill {name} was not materialized for this task")
        raise SystemExit(1)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        print(f"the installed skill {name} does not match its pinned digest")
        raise SystemExit(1)
PYSKILL
)"
if [ -n "$SKILL_CHECK" ]; then
  fail fatal skill.unavailable "$SKILL_CHECK"
  exit 0
fi

# The baseline prompt and the kind's prompt ship in this release bundle (prompts/), not in the
# content checkout: a content commit must not be able to change what the session is told to do.
for f in "$BUNDLE/prompts/scheduler-daily.md" "$BUNDLE/prompts/studio-$KIND.md"; do
  [ -s "$f" ] || { fail fatal prompt.missing "prompt ${f#$BUNDLE/} is absent or empty"; exit 1; }
done
PROMPT_FILE="$BUNDLE/prompts/studio-$KIND.md"

# Image router settings from the claim (dashboard, "Studio: Produksi"): NAME=value lines for the
# session; the key is a 0600 file in $RUN_DIR/secrets, readable by EDITOR_USER only, removed on exit.
# A claim without them prints nothing and the session keeps its user's own VE_IMAGE_* variables.
IMAGE_LINES="$(client image-env "$CLAIM" "$RUN_DIR/secrets")" \
  || { fail fatal image_env.error "the claim's image settings are invalid"; exit 1; }
IMAGE_ENV=()
[ -n "$IMAGE_LINES" ] && mapfile -t IMAGE_ENV <<< "$IMAGE_LINES"
if [ -n "${EDITOR_USER:-}" ] && [ -d "$RUN_DIR/secrets" ]; then
  KEY_FILES=()
  for key in "$RUN_DIR/secrets/"{image-key,image-fallback-key,chat-key-*}; do
    if [ -f "$key" ]; then KEY_FILES+=("$key"); fi
  done
  setfacl -m "u:$EDITOR_USER:x" "$RUN_DIR/secrets" \
    && setfacl -m "u:$EDITOR_USER:r" "${KEY_FILES[@]}" \
    || { fail fatal acl.error "could not give $EDITOR_USER the image key"; exit 1; }
fi
if ! "$PYTHON" "$SESSION" "$RUN_DIR" "$PROMPT_FILE" "$TIMEOUT" "${IMAGE_ENV[@]}" 2> "$RUN_DIR/session.err"; then
  reason="$(tail -n 1 "$RUN_DIR/session.err")"
  [[ "$reason" =~ ^(agent|opencode)\.[a-z0-9_]+$ ]] || reason=agent.error
  if [ "$reason" = opencode.route_unconfigured ]; then
    fail input "$reason" "No chat router is saved. Add one in Settings > Production, then retry."
  else
    fail retryable "$reason" "Studio session failed: $reason"
  fi
  exit 0
fi

client collect "$WORKDIR" "$CLAIM" --usage-file "$RUN_DIR/usage.json" 2> "$RUN_DIR/collect.err" \
  || fail retryable collect.error "$(tail_detail "$RUN_DIR/collect.err" "collect failed")"
exit 0
