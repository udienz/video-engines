# docker

Image definitions, built by the Compose files in [`compose/`](../compose/).

| File | Image |
|---|---|
| `python-service.Dockerfile` | API, Orchestrator, Worker Gateway and the small Python workers (`SERVICE_PACKAGE`, `SERVICE_MODULE`) |
| `ingress.Dockerfile` | Caddy with the built dashboard |
| `worker-render.Dockerfile` | [Render worker](../../workers/render/README.md), also used for narration |
| `worker-media.Dockerfile` | Media worker (FFmpeg) |
| `runner.Dockerfile` | Studio runner for the one-computer install: the runner bundle, the pinned `opencode` CLI, and a loop (`runner-entrypoint.sh`). The loop runs as root, which holds the Studio token; each session runs as `ve-editor`, which cannot read it |
| `tunnel.Dockerfile` | Tunnel client for remote access |
| `chase-dev.Dockerfile` | Development-only chase preview |

The Python image also holds the `scripts`, `schemas`, `config` and `templates` folders of `runner/` in
`/opt/video-engines/runner`. The API runs `studio_check.py` from there for [packages sent by outside
agents](../../docs/architecture/editorial-submission.md).

## Before a render worker is deployed

Run `scripts/check_render_image.sh <image>`. It runs the worker's own capability report in the image,
offline, and refuses an image that cannot render. A healthy container is not proof: on 24 December 2026
an image built without `WITH_HYPERFRAMES=1` was healthy and refused every render for 88 minutes. After
the deploy, `worker_capability` must show `media.render`, `media.render.3d` and `media.render.animation`
as `validated`.
