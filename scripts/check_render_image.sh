#!/usr/bin/env bash
# Prove that a render worker image can render before it is deployed.
#
#     scripts/check_render_image.sh video-engines/worker-render:<tag>
#
# A container can be healthy while the worker refuses every render: the health check only says that
# the process lives. This starts the worker's own capability report inside the image, without a
# network or credentials, with the renderers the production node enables. It exits with 1 and names
# the missing tool when any `media.render*` capability is not validated.
set -euo pipefail
image=${1:?usage: check_render_image.sh <image>}
docker run --rm -i --network none --shm-size 512m --entrypoint python \
  -e VE_ENVIRONMENT=preprod -e VE_RENDER_TASK=render -e VE_RENDER_UNIVERSAL=1 \
  -e VE_RENDER_RENDERERS="${VE_RENDER_RENDERERS:-remotion,hyperframes}" \
  -e VE_TRANSPORT=gateway -e VE_GATEWAY_URL=http://offline.invalid -e VE_WORKER_TOKEN=offline \
  "$image" - <<'PY'
from ve_worker import WorkerSettings
from ve_worker_render.universal import UniversalAdapter

reports = [
    r for r in UniversalAdapter(WorkerSettings()).capabilities()
    if r["capability"].startswith("media.render")
]
bad = [r for r in reports if r["status"] != "validated"]
for r in reports:
    print(r["capability"], r["status"], ", ".join(r.get("details", {}).get("missing") or []))
names = {r["capability"] for r in reports}
wanted = {"media.render", "media.render.3d", "media.render.animation"}
if bad or not wanted <= names:
    raise SystemExit("REFUSED: this image cannot render; do not deploy it")
print("OK: this image can render")
PY
