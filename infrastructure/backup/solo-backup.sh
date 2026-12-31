#!/bin/sh
# Local database backup of the one-computer install (compose.solo.yaml).
#   loop    dump now, then every VE_BACKUP_INTERVAL_SECONDS, keeping the newest VE_BACKUP_KEEP
#   once    one dump now (./update.sh calls this before it changes anything)
#   check   exit 0 when the newest dump is younger than twice the interval
# The password is read from the secret file; it is never printed.
set -eu
DIR="${VE_BACKUP_DIR:-/backups}"
KEEP="${VE_BACKUP_KEEP:-14}"
INTERVAL="${VE_BACKUP_INTERVAL_SECONDS:-86400}"

dump() {
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  PGPASSWORD="$(cat /run/secrets/postgres_password)" \
    pg_dump --format=custom --host=postgres --username=video_engines \
      --dbname=video_engines --file="$DIR/.db-$stamp.tmp"
  mv "$DIR/.db-$stamp.tmp" "$DIR/db-$stamp.dump"
  echo "backup db-$stamp.dump written"
  # Newest first; everything past KEEP goes.
  ls -1t "$DIR"/db-*.dump | tail -n +"$((KEEP + 1))" | while read -r old; do rm -f "$old"; done
}

case "${1:-}" in
  loop)
    while :; do
      dump || echo "backup failed; trying again after the interval" >&2
      sleep "$INTERVAL"
    done ;;
  once) dump ;;
  check) test -n "$(find "$DIR" -name 'db-*.dump' -mmin "-$((INTERVAL * 2 / 60 + 5))" 2>/dev/null)" ;;
  *) echo "usage: solo-backup.sh loop|once|check" >&2; exit 2 ;;
esac
