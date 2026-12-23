# docker

Image definitions, built by the Compose files in [`compose/`](../compose/).

| File | Image |
|---|---|
| `python-service.Dockerfile` | API, Orchestrator, Worker Gateway and the small Python workers (`SERVICE_PACKAGE`, `SERVICE_MODULE`) |
| `ingress.Dockerfile` | Caddy with the built dashboard |
| `worker-render.Dockerfile` | [Render worker](../../workers/render/README.md), also used for narration |
| `worker-media.Dockerfile` | Media worker (FFmpeg) |
| `tunnel.Dockerfile` | Tunnel client for remote access |
| `chase-dev.Dockerfile` | Development-only chase preview |
