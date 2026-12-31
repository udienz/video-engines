#!/usr/bin/env bash
# Put a saved copy of the data back, on this computer or on a new one.
#
#   ./restore.sh backups/db/db-20261231T020000Z.dump
#
# On a new computer: clone the repository, run ./install.sh, copy your backups/ folder here, then
# run this. It asks for the recovery code printed at the first install, so the API keys you saved
# in the dashboard open again. Without the code the data still comes back; you enter those keys again.
set -euo pipefail
# shellcheck source=scripts/solo-lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/scripts/solo-lib.sh"

DUMP="${1:-}"
case "$DUMP" in -h|--help|"") sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; esac
[ -s "$DUMP" ] || die "No such file: $DUMP"
DUMP="$(cd "$(dirname "$DUMP")" && pwd)/$(basename "$DUMP")"
cd "$ROOT"
[ -f "$ENV_FILE" ] && [ -d "$SECRETS_DIR" ] || die "No installation here yet. Run ./install.sh first."
require_docker
TAG="$(env_get VE_IMAGE_TAG)"

if [ -s "$BACKUP_DIR/credential-key.enc" ]; then
  step "Restoring the key for your saved API keys"
  restore_credential_key "$BACKUP_DIR/credential-key.enc" "$TAG"
else
  warn "backups/credential-key.enc is not here; API keys saved in the dashboard will have to be entered again."
fi

step "Restoring the database from $(basename "$DUMP")"
say "Everything now in the database is replaced by the copy."
restore_database "$DUMP"
step "Starting"
dc up --detach --wait
say "Restored. Open $(dashboard_origin) and sign in with the account you had."
