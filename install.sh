#!/usr/bin/env bash
# Install Video Engines on this computer with one command, runner included.
#
#   git clone https://github.com/udienz/video-engines.git && cd video-engines && ./install.sh
#
# What it does: checks Docker, builds the images, generates every secret, starts everything and
# prints the address to open. Run it again at any time: nothing that exists is overwritten.
#   ./install.sh --address 192.168.1.20   also serve other computers on the network at that address
#   ./install.sh --new-recovery-code      seal the credential key again under a new recovery code
set -euo pipefail
# shellcheck source=scripts/solo-lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/scripts/solo-lib.sh"

ADDRESS=""
NEW_CODE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --address) ADDRESS="${2:-}"; shift 2 ;;
    --new-recovery-code) NEW_CODE=1; shift ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option: $1 (see ./install.sh --help)" ;;
  esac
done

STARTED="$(date +%s)"
cd "$ROOT"

step "Checking this computer"
require_docker
NCPU="$(docker info --format '{{.NCPU}}' 2>/dev/null || echo 2)"
MEM_GB="$(docker info --format '{{.MemTotal}}' 2>/dev/null | awk '{printf "%d", $1 / 1073741824}')"
FREE_GB="$(df -Pk "$ROOT" | awk 'NR==2 {printf "%d", $4 / 1048576}')"
say "Docker is ready: $NCPU CPU cores, ${MEM_GB} GB memory for containers, ${FREE_GB} GB free disk."
[ "${MEM_GB:-0}" -ge 4 ] || die "Docker has only ${MEM_GB} GB of memory. At least 8 GB is needed (Docker Desktop: Settings, Resources)."
[ "${MEM_GB:-0}" -ge 8 ] || warn "8 GB of memory or more is recommended; videos may fail to render with less."
[ "${FREE_GB:-0}" -ge 10 ] || die "Only ${FREE_GB} GB of disk is free. At least 20 GB is needed for the images."
[ "${FREE_GB:-0}" -ge 20 ] || warn "20 GB of free disk or more is recommended."
case "$(uname -m)" in
  x86_64|amd64) ;;
  *) warn "This is not an x86-64 computer. It runs, but some picture engines are not available on this processor." ;;
esac

step "Preparing settings"
TAG="$(env_get VE_IMAGE_TAG)"
[ -n "$TAG" ] || { TAG="$(current_tag)"; env_set VE_IMAGE_TAG "$TAG"; }
[ -n "$(env_get COMPOSE_PROFILES)" ] || env_set COMPOSE_PROFILES "media,render"
if [ -z "$(env_get VE_RENDER_CPUS)" ]; then
  # At most 90% of the cores Docker has, so the computer stays usable while a video renders.
  CPUS="$(awk -v n="$NCPU" 'BEGIN {c = n * 0.9; if (c < 1) c = 1; printf "%.1f", c}')"
  env_set VE_RENDER_CPUS "$CPUS"
  env_set VE_TTS_CPUS "$CPUS"
fi
if [ -n "$ADDRESS" ]; then
  case "$ADDRESS" in
    *[!0-9.]*|"") die "--address needs the IP address of this computer on your network, such as 192.168.1.20" ;;
  esac
  env_set VE_INGRESS_BIND "$ADDRESS"
  env_set VE_INGRESS_ADDRESS "$ADDRESS"
fi
say "Settings are in .env (version $TAG)."

step "Building the images (the first time takes 20 to 40 minutes; later runs take seconds)"
VE_IMAGE_TAG="$TAG" dc build

step "Generating secrets"
make_secrets "$TAG"
say "Secret files are in secrets/. They stay on this computer and are never printed."

if [ "$NEW_CODE" -eq 1 ]; then
  mkdir -p "$BACKUP_DIR"
  mv -f "$BACKUP_DIR/credential-key.enc" "$BACKUP_DIR/credential-key.enc.old" 2>/dev/null || true
fi
if ensure_key_backup "$TAG"; then
  print_recovery_code
fi

step "Starting"
if ! VE_IMAGE_TAG="$TAG" dc up --detach --wait; then
  dc ps || true
  die "Something did not become healthy. Look at the line above that is not 'healthy', then run: docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.solo.yaml logs <name>. Running ./install.sh again is safe."
fi

ORIGIN="$(dashboard_origin)"
step "First sign-in"
dc exec -T api python -m ve_api.bootstrap link --if-needed --origin "$ORIGIN" || true

ELAPSED=$(( $(date +%s) - STARTED ))
cat <<TEXT

Video Engines is running ($((ELAPSED / 60)) min $((ELAPSED % 60)) s).

  Open:  $ORIGIN
  The browser warns about the certificate (it is made by this computer). Continue anyway.
  Use the one-time link above to create your account.

  Then open Settings, Production, and add an AI chat route: that lets the runner write videos.

  Update later:   ./update.sh
  Stop / start:   docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.solo.yaml stop | start
TEXT
