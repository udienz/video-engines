#!/usr/bin/env bash
# Run one shot renderer inside the render container.
#
#   run.sh hyperframes PLAN.json SHOTS_DIR [--only S1,S2] [--workers N]
#   run.sh remotion    PLAN.json SHOTS_DIR [--only S1,S2] [--concurrency N]
#
# Same arguments as renderers/hyperframes/render_shots.py and renderers/remotion/render.mjs. The plan folder and
# the shots folder are mounted at the same absolute paths, so the arguments pass through unchanged. The image is
# built on first use and rebuilt when the renderer sources change (tag = hash of the sources + uid/gid).
# No network at render time; browsers are baked into the image.
#
# Environment: VE_RENDER_CPUS (default 4), VE_RENDER_MEMORY (default 8g), VE_RENDER_SHM (default 1g).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ctx="$(dirname "$here")"                                       # renderers/

[ $# -ge 3 ] || { echo "usage: run.sh hyperframes|remotion PLAN.json SHOTS_DIR [args...]" >&2; exit 2; }
engine="$1"; plan="$2"; shots="$3"; shift 3
case "$engine" in
  hyperframes) cmd=(python3 /opt/renderers/hyperframes/render_shots.py); workdir=/home/render ;;
  remotion)    cmd=(node render.mjs); workdir=/opt/renderers/remotion ;;   # Remotion finds its browser relative to the cwd
  *) echo "unknown engine: $engine" >&2; exit 2 ;;
esac

plan="$(realpath "$plan")"; mkdir -p "$shots"; shots="$(realpath "$shots")"
plan_dir="$(dirname "$plan")"

uid="$(id -u)"; gid="$(id -g)"
hash="$( (cd "$ctx" && find hyperframes shared remotion docker/Dockerfile -type f -not -path '*/node_modules/*' -not -path '*/hf-project/*' -print0 \
          | sort -z | xargs -0 sha256sum; echo "$uid:$gid") | sha256sum | cut -c1-12)"
image="ve-render:$hash"

if ! docker image inspect "$image" >/dev/null 2>&1; then
  echo "== building $image (first use or sources changed)" >&2
  docker build -q -f "$here/Dockerfile" --build-arg "UID=$uid" --build-arg "GID=$gid" -t "$image" "$ctx" >/dev/null
fi

mounts=(-v "$plan_dir:$plan_dir")
case "$shots/" in "$plan_dir"/*) ;; *) mounts+=(-v "$shots:$shots") ;; esac

exec docker run --rm --network none \
  --cpus "${VE_RENDER_CPUS:-4}" --memory "${VE_RENDER_MEMORY:-8g}" --shm-size "${VE_RENDER_SHM:-1g}" \
  -w "$workdir" "${mounts[@]}" "$image" "${cmd[@]}" "$plan" "$shots" "$@"
