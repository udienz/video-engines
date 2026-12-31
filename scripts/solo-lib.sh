# Shared by install.sh, update.sh and restore.sh (one-computer install, compose.solo.yaml).
# Sourced, not run. Needs bash 3.2 or newer, which is what macOS ships.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SECRETS_DIR="$ROOT/secrets"
BACKUP_DIR="$ROOT/backups"
ENV_FILE="$ROOT/.env"
export VE_DEV_SECRETS_DIR="$SECRETS_DIR"

say() { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# docker compose with this install's files; every script calls it, nobody types the flags.
dc() {
  docker compose --env-file "$ENV_FILE" \
    -f "$ROOT/infrastructure/compose/compose.dev.yaml" \
    -f "$ROOT/infrastructure/compose/compose.solo.yaml" "$@"
}

# Start every service and wait until each is healthy. media-probe is left out: it is a one-shot
# check that exits on purpose, which `up --wait` reports as a failure.
up_all() {
  local services
  services="$(dc config --services | grep -vx media-probe | tr '\n' ' ')"
  # shellcheck disable=SC2086
  dc up --detach --wait $services
}

# The value of KEY in .env, empty when absent.
env_get() { { sed -n "s/^$1=//p" "$ENV_FILE" 2>/dev/null || true; } | tail -n 1; }

# Set KEY=value in .env, replacing an existing line.
env_set() {
  local key="$1" value="$2" tmp
  touch "$ENV_FILE"
  tmp="$(mktemp)"
  grep -v "^${key}=" "$ENV_FILE" >"$tmp" || true
  printf '%s=%s\n' "$key" "$value" >>"$tmp"
  cat "$tmp" >"$ENV_FILE"
  rm -f "$tmp"
}

# Version tag of the images: the first 12 characters of the checked-out commit.
current_tag() { git -C "$ROOT" rev-parse --short=12 HEAD 2>/dev/null || echo local; }

# Where release images are published (.github/workflows/publish-images.yml).
RELEASE_REGISTRY="${VE_RELEASE_REGISTRY:-ghcr.io/udienz}"

# Download this version's images instead of building them. Succeeds only when the registry has
# every project image of the stack; a missing one leaves the caller to build.
pull_release_images() {
  local tag="$1" image pulled=()
  while read -r image; do
    case "$image" in
      video-engines/*:"$tag")
        docker pull -q "$RELEASE_REGISTRY/$image" >/dev/null 2>&1 || return 1
        pulled+=("$image") ;;
    esac
  done < <(VE_IMAGE_TAG="$tag" dc config --images | sort -u)
  [ "${#pulled[@]}" -gt 0 ] || return 1
  for image in "${pulled[@]}"; do docker tag "$RELEASE_REGISTRY/$image" "$image"; done
}

# Prebuilt images when the registry has this version, a local build when it does not.
get_images() {
  local tag="$1"
  if pull_release_images "$tag"; then
    say "Downloaded the prebuilt images of version $tag."
  else
    say "No prebuilt images for $tag; building them here."
    VE_IMAGE_TAG="$tag" dc build
  fi
}

require_docker() {
  command -v docker >/dev/null 2>&1 \
    || die "Docker is not installed. Install Docker (https://docs.docker.com/get-docker/), then run this again."
  if ! docker info >/dev/null 2>&1; then
    case "$(uname -s)" in
      Linux) die "Docker is installed but this user cannot use it. Start it (sudo systemctl start docker) and allow your user: sudo usermod -aG docker \$USER, then log out and in." ;;
      *) die "Docker is installed but not running. Open Docker Desktop, wait until it says it is running, then run this again." ;;
    esac
  fi
  local version major minor
  version="$(docker compose version --short 2>/dev/null || true)"
  [ -n "$version" ] || die "Docker Compose v2 is missing. Update Docker, or install the compose plugin."
  version="${version#v}"
  major="${version%%.*}"
  minor="${version#*.}"
  minor="${minor%%.*}"
  if [ "$major" -lt 2 ] || { [ "$major" -eq 2 ] && [ "$minor" -lt 17 ]; }; then
    die "Docker Compose $version is too old; version 2.17 or newer is needed."
  fi
}

# True when bind-mounted files cannot be given to another user (Docker Desktop).
chown_unsupported() {
  case "$(docker info --format '{{.OperatingSystem}}' 2>/dev/null)" in
    *"Docker Desktop"*) return 0 ;;
  esac
  [ "$(uname -s)" != "Linux" ]
}

# Generate the secret files. Existing files are never overwritten. On Linux each file goes to the
# user that reads it with mode 0400; where that is impossible (Docker Desktop) they are readable by
# any user of this computer, which is what `make up` does as well.
make_secrets() {
  local mode="" image="video-engines/api:$1"
  chown_unsupported && mode="--dev"
  mkdir -p "$SECRETS_DIR"
  # Root inside the container is needed to give files away; it never leaves the container.
  docker run --rm --user 0:0 --network none \
    -v "$SECRETS_DIR:/secrets" \
    -v "$ROOT/scripts/make_secrets.py:/make_secrets.py:ro" \
    --entrypoint python "$image" /make_secrets.py --dir /secrets --nodes dev-node $mode >/dev/null
}

# Seal the key that opens every stored credential. Prints a new recovery code on the first line and
# the sealed key after it; the key itself is never printed.
seal_credential_key() {
  docker run --rm --user 10001:10001 --network none \
    -v "$SECRETS_DIR:/secrets:ro" \
    -v "$ROOT/scripts/credential_key_backup.py:/credential_key_backup.py:ro" \
    --entrypoint python "video-engines/api:$1" /credential_key_backup.py seal --key-file /secrets/ve_credential_key
}

# Create backups/credential-key.enc once and set RECOVERY_CODE. Returns 1 when it already exists.
ensure_key_backup() {
  local tag="$1" out
  if [ -s "$BACKUP_DIR/credential-key.enc" ]; then
    return 1
  fi
  mkdir -p "$BACKUP_DIR"
  out="$(seal_credential_key "$tag")" || die "could not seal the credential key"
  RECOVERY_CODE="$(printf '%s\n' "$out" | sed -n 1p)"
  printf '%s\n' "$out" | sed -n '2,$p' >"$BACKUP_DIR/credential-key.enc"
  chmod 600 "$BACKUP_DIR/credential-key.enc"
  return 0
}

print_recovery_code() {
  cat <<TEXT

  ==============================================================
   RECOVERY CODE (shown once): $RECOVERY_CODE

   Save it in your password manager or write it down.
   It opens backups/credential-key.enc, the copy of the key that
   protects the API keys you save in the dashboard. You need it
   only to move to a new computer; without it you would enter
   those keys again.
  ==============================================================
TEXT
}

# The address the dashboard answers on.
dashboard_origin() {
  local address port
  address="$(env_get VE_INGRESS_ADDRESS)"
  port="$(env_get VE_DEV_HTTPS_PORT)"
  printf 'https://%s:%s' "${address:-127.0.0.1}" "${port:-8443}"
}

# Replace the database with a copy made by solo-backup.sh. Every service that uses it is stopped
# first; the caller starts them again.
restore_database() {
  local dump="$1"
  dc down --remove-orphans
  dc up --detach --wait postgres
  dc exec -T postgres psql -U video_engines -d postgres -v ON_ERROR_STOP=1 \
    -c 'DROP DATABASE IF EXISTS video_engines WITH (FORCE)' \
    -c 'CREATE DATABASE video_engines OWNER video_engines'
  dc exec -T postgres pg_restore -U video_engines -d video_engines --no-owner --exit-on-error <"$dump"
}

# Put the credential key from backups/credential-key.enc back into secrets/. The recovery code is
# read from the terminal and never written anywhere; the key goes from one container to the next
# through a pipe, not through a file or the screen. The key it replaces is kept beside it.
restore_credential_key() {
  local sealed="$1" tag="$2" owner="10001" mode="400"
  chown_unsupported && { owner="0"; mode="444"; }
  local code
  printf 'Recovery code: ' >&2
  read -r -s code
  printf '\n' >&2
  # Runs as the owner of the sealed file (mode 0600); it needs no secret of the stack.
  printf '%s\n' "$code" | docker run --rm -i --user "$(id -u):$(id -g)" --network none \
    -v "$sealed:/sealed.enc:ro" \
    -v "$ROOT/scripts/credential_key_backup.py:/credential_key_backup.py:ro" \
    --entrypoint python "video-engines/api:$tag" /credential_key_backup.py open --sealed /sealed.enc \
    | docker run --rm -i --user 0:0 --network none -v "$SECRETS_DIR:/secrets" --entrypoint sh \
        "video-engines/api:$tag" -c "
          set -e
          cat > /secrets/.ve_credential_key.new
          [ -s /secrets/.ve_credential_key.new ] || { rm -f /secrets/.ve_credential_key.new; exit 1; }
          chown $owner /secrets/.ve_credential_key.new
          chmod $mode /secrets/.ve_credential_key.new
          [ ! -f /secrets/ve_credential_key ] || cp -p /secrets/ve_credential_key /secrets/ve_credential_key.before-restore
          mv /secrets/.ve_credential_key.new /secrets/ve_credential_key
        " || die "The recovery code did not open the key file. Nothing was changed."
}
