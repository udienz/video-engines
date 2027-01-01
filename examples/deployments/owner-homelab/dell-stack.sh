#!/usr/bin/env bash
# Dell 5070: one place (this checkout, ~/ve-prod) for the three compose projects.
# Project names are fixed so volumes and networks keep their names across redeploys:
#   prod  -> video-engines-prod  (control plane: dev + oidc + production + s3 + dell + edge overlays)
#   node  -> video-engines-node  (workers: dell-node)
#   store -> video-engines-store (RustFS)
# The projects meet on external networks, made here when missing: ve-store (services and RustFS) and
# ve-gateway (Gateway and workers). VE_DELL_EDGE says how the edge nginx reaches the API and ingress:
# "wireguard" (default, host ports on 10.77.0.2) or "network" (it joins ve-edge). Set it in .env, so
# every call uses the same choice; examples/deployments/owner-homelab/dell-network.md has the order of the change.
# Usage: examples/deployments/owner-homelab/dell-stack.sh <prod|node|store|all> <compose args...>   e.g. `prod up -d`, `all ps`
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
c="$here/infrastructure/compose"
o="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

edge="${VE_DELL_EDGE:-$(sed -n 's/^VE_DELL_EDGE=//p' "$here/.env" 2>/dev/null | tail -n 1)}"
edge="${edge:-wireguard}"
case "$edge" in
  wireguard) edge_file=compose.dell-wireguard.yaml ;;
  network) edge_file=compose.dell-edge.yaml ;;
  *) echo "VE_DELL_EDGE must be wireguard or network" >&2; exit 2 ;;
esac

networks() {
  local net
  for net in "$@"; do
    docker network inspect "$net" >/dev/null 2>&1 || docker network create --internal "$net" >/dev/null
  done
}

run() {
  case "$1" in
    prod)  shift; docker compose -p video-engines-prod --project-directory "$c" --env-file "$here/.env" \
             -f "$c/compose.dev.yaml" -f "$c/compose.oidc.yaml" -f "$c/compose.production.yaml" \
             -f "$c/compose.s3.yaml" -f "$o/compose.dell.yaml" -f "$o/$edge_file" "$@" ;;
    node)  shift; docker compose -p video-engines-node -f "$o/compose.dell-node.yaml" "$@" ;;
    store) shift; docker compose -p video-engines-store -f "$c/compose.rustfs.yaml" "$@" ;;
  esac
}

target="${1:?usage: dell-stack.sh <prod|node|store|all> <compose args...>}"; shift
[ "${1:-}" != up ] || networks ve-store ve-gateway $([ "$edge" = wireguard ] || echo ve-edge)
if [ "$target" = all ]; then
  for t in store prod node; do echo "== $t"; run "$t" "$@"; done
else
  run "$target" "$@"
fi
