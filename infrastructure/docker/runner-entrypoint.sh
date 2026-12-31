#!/bin/sh
# Runs one pass of the Studio runner after another. A pass waits up to WAIT seconds for a task and
# exits 0 whether it handled one or none; a failed pass is followed by a pause, so a missing token or
# an unreachable API never spins.
set -u
: "${VE_STUDIO_TOKEN_FILE:?VE_STUDIO_TOKEN_FILE is not set}"
ALIVE=/tmp/runner-alive

# The editor must be able to walk into the runs folder (a volume does not keep the image's ACL).
mkdir -p "$RUN_ROOT"
setfacl -m u:ve-editor:--x "$(dirname "$RUN_ROOT")" "$RUN_ROOT" \
  || echo "cannot set ACLs here; sessions will fail with Permission denied" >&2

# The token is written by the one-shot enroll-runner service; wait for it instead of failing.
until [ -s "$VE_STUDIO_TOKEN_FILE" ]; do
  echo "waiting for the runner token at $VE_STUDIO_TOKEN_FILE"
  sleep 5
done

# The container is healthy while this loop lives, also during a task that runs for hours.
( while :; do touch "$ALIVE"; sleep 30; done ) &

while :; do
  /opt/ve-runner/run-runner.sh
  code=$?
  [ "$code" -eq 0 ] || { echo "runner pass ended with code $code; pausing" >&2; sleep 15; }
  sleep 1
done
