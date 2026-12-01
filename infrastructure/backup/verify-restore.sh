#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${VE_BACKUP_ENV_FILE:?Set VE_BACKUP_ENV_FILE to the backup environment file}"
set -a
# shellcheck disable=SC1090
source "$VE_BACKUP_ENV_FILE"
set +a
: "${RESTIC_REPOSITORY:?Set RESTIC_REPOSITORY}"
: "${RESTIC_PASSWORD_FILE:?Set RESTIC_PASSWORD_FILE}"
: "${PGDATABASE:?Set PGDATABASE}"
: "${VE_STORAGE_DIR:?Set VE_STORAGE_DIR}"

command -v restic >/dev/null
command -v rclone >/dev/null
command -v pg_restore >/dev/null
command -v createdb >/dev/null
command -v dropdb >/dev/null
command -v psql >/dev/null
command -v sha256sum >/dev/null
export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE

target=$(mktemp -d "${TMPDIR:-/tmp}/ve-restore.XXXXXX")
restore_db="${PGDATABASE}_restore_${RANDOM}_$$"
cleanup() {
  dropdb --if-exists "$restore_db" >/dev/null 2>&1 || true
  rm -rf "$target"
}
trap cleanup EXIT

restic restore latest --target "$target"
dump=$(find "$target" -type f -name postgres.dump -print -quit)
objects=$(dirname "$dump")/objects
test -n "$dump" && test -d "$objects"
createdb "$restore_db"
pg_restore --exit-on-error --no-owner --dbname="$restore_db" "$dump"

count=0
metadata="$target/promoted-artifacts.tsv"
psql --no-psqlrc --tuples-only --no-align --field-separator=$'\t' --dbname="$restore_db" \
  --command="SELECT object_key, sha256 FROM artifact WHERE state = 'PROMOTED' ORDER BY object_key" \
  > "$metadata"
while IFS=$'\t' read -r key expected; do
  [[ "$key" == objects/* && "$key" != *..* ]] || { echo "Unsafe object key in restored database" >&2; exit 1; }
  actual=$(sha256sum "$objects/${key#objects/}" | cut -d ' ' -f 1)
  [[ "$actual" == "$expected" ]] || { echo "Artifact hash mismatch: $key" >&2; exit 1; }
  count=$((count + 1))
done < "$metadata"
if (( count == 0 )); then
  echo "Restore contained no PROMOTED artifacts to verify." >&2
  exit 1
fi

echo "Restore verified: $count promoted artifact(s) match their SHA-256 metadata."
