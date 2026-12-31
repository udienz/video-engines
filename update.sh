#!/usr/bin/env bash
# Update this install to the newest version, and go back by itself when the new one does not start.
#
#   ./update.sh              fetch the newest code (git pull), build, back up, switch
#   ./update.sh --no-pull    use the code that is checked out now
#
# Order: build the new images while the old version keeps running, copy the database, switch, wait
# until everything is healthy. If it is not, the database copy is put back and the previous version
# starts again. Your videos, settings and sign-in are kept either way.
set -euo pipefail
# shellcheck source=scripts/solo-lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/scripts/solo-lib.sh"

PULL=1
for arg in "$@"; do
  case "$arg" in
    --no-pull) PULL=0 ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option: $arg (see ./update.sh --help)" ;;
  esac
done

cd "$ROOT"
[ -f "$ENV_FILE" ] && [ -d "$SECRETS_DIR" ] || die "No installation here yet. Run ./install.sh first."
require_docker

PREVIOUS="$(env_get VE_IMAGE_TAG)"
[ -n "$PREVIOUS" ] || die ".env has no VE_IMAGE_TAG; run ./install.sh once to repair it."

if [ "$PULL" -eq 1 ]; then
  step "Fetching the newest version"
  git pull --ff-only || die "git could not update this folder (local changes?). Fix that, or run ./update.sh --no-pull to rebuild what is checked out."
fi
NEW="$(current_tag)"
say "Running $PREVIOUS, updating to $NEW."

step "Building the new version (the current one keeps running)"
VE_IMAGE_TAG="$NEW" dc build
make_secrets "$NEW"   # creates only secrets a newer version added; none is overwritten

if ensure_key_backup "$NEW"; then
  print_recovery_code
fi

step "Copying the database"
dc exec -T backup /bin/sh /solo-backup.sh once
mkdir -p "$BACKUP_DIR/db"
dc cp backup:/backups/. "$BACKUP_DIR/db"
DUMP="$(ls -1t "$BACKUP_DIR"/db/db-*.dump | head -n 1)"
[ -s "$DUMP" ] || die "The database copy is missing; nothing was changed."
say "Saved $(basename "$DUMP")."

step "Switching to $NEW"
if VE_IMAGE_TAG="$NEW" dc up --detach --wait; then
  env_set VE_IMAGE_TAG "$NEW"
  say "Updated to $NEW. The previous version's images stay on disk for a quick way back; remove them with: docker image prune -a"
  say "Open: $(dashboard_origin)"
  exit 0
fi

step "The new version did not start. Going back to $PREVIOUS"
dc ps || true
restore_database "$DUMP"
VE_IMAGE_TAG="$PREVIOUS" dc up --detach --wait \
  || die "The previous version did not start either. Your data is safe in backups/. See INSTALL.md, section Recovery."
say "Back on $PREVIOUS with your data as it was before the update."
say "This folder now holds the newer code. To try again after the fix, run ./update.sh; to stay on the old version, run: git checkout $PREVIOUS"
exit 1
