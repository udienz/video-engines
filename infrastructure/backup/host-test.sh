#!/usr/bin/env bash
set -euo pipefail
: "${VE_BACKUP_ENV_FILE:?Set VE_BACKUP_ENV_FILE to the external backup environment file}"
set -a
# shellcheck disable=SC1090
source "$VE_BACKUP_ENV_FILE"
set +a
export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE
if ! restic cat config >/dev/null 2>&1; then
  restic init
fi
"$(dirname "$0")/backup.sh"
"$(dirname "$0")/verify-restore.sh"
