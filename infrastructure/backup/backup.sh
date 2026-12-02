#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${VE_BACKUP_ENV_FILE:?Set VE_BACKUP_ENV_FILE to a root-readable, untracked environment file}"
if [[ ! -r "$VE_BACKUP_ENV_FILE" ]]; then
  echo "Cannot read VE_BACKUP_ENV_FILE" >&2
  exit 2
fi
set -a
# shellcheck disable=SC1090
source "$VE_BACKUP_ENV_FILE"
set +a
# shellcheck disable=SC1091
source "$(dirname "$0")/pg.sh"
: "${RESTIC_REPOSITORY:?Set RESTIC_REPOSITORY}"
: "${RESTIC_PASSWORD_FILE:?Set RESTIC_PASSWORD_FILE}"
: "${PGDATABASE:?Set PGDATABASE}"
: "${VE_STORAGE_DIR:?Set VE_STORAGE_DIR}"

command -v restic >/dev/null
command -v rclone >/dev/null
pg_require pg_dump
test -r "$RESTIC_PASSWORD_FILE"
test -r "$VE_STORAGE_DIR/objects/.ve-store"
test -d "$VE_STORAGE_DIR/objects"

bundle=$(mktemp -d "${TMPDIR:-/tmp}/ve-backup.XXXXXX")
trap 'rm -rf "$bundle"' EXIT
mkdir -p "$bundle/objects"
pg pg_dump --format=custom > "$bundle/postgres.dump"
cp -a "$VE_STORAGE_DIR/objects/." "$bundle/objects/"

export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE
restic backup --tag video-engines --host video-engines "$bundle"
restic forget --tag video-engines --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune
