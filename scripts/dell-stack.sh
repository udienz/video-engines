#!/usr/bin/env bash
# Dell 5070: one place (this checkout, ~/ve-prod) for the three compose projects.
# Project names are fixed so volumes and networks keep their names across redeploys:
#   prod  -> video-engines-prod  (control plane: dev + oidc + production + s3 + dell overlays)
#   node  -> video-engines-node  (workers: dell-node)
#   store -> video-engines-store (RustFS)
# Usage: scripts/dell-stack.sh <prod|node|store|all> <compose args...>   e.g. `prod up -d`, `all ps`
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
c="$here/infrastructure/compose"

run() {
  case "$1" in
    prod)  shift; docker compose -p video-engines-prod --project-directory "$c" --env-file "$here/.env" \
             -f "$c/compose.dev.yaml" -f "$c/compose.oidc.yaml" -f "$c/compose.production.yaml" \
             -f "$c/compose.s3.yaml" -f "$c/compose.dell.yaml" "$@" ;;
    node)  shift; docker compose -p video-engines-node -f "$c/compose.dell-node.yaml" "$@" ;;
    store) shift; docker compose -p video-engines-store -f "$c/compose.rustfs.yaml" "$@" ;;
  esac
}

target="${1:?usage: dell-stack.sh <prod|node|store|all> <compose args...>}"; shift
if [ "$target" = all ]; then
  for t in store prod node; do echo "== $t"; run "$t" "$@"; done
else
  run "$target" "$@"
fi
