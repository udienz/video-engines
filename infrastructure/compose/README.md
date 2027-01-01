# compose

Local-first Docker Compose definitions for single-node deployment and development.

- `compose.dev.yaml`: development topology (PostgreSQL, Redis, API, Orchestrator, Worker Gateway, one dispatch agent, and the dev worker on `dev-node`), plus the Caddy ingress that also serves the built dashboard. `--profile remote` adds the Cloudflare Tunnel connector and `--profile media` the media probe and the FFmpeg worker (`make up-media`), and `--profile render` the render worker (`make up-render`). The artifact store is two named volumes; `storage-init` marks them, and workers mount `objects` read-only ([Artifact Storage](../../docs/architecture/artifact-storage.md)). `compose.telegram.yaml` mounts the Telegram bot token into the Orchestrator and is added by the Makefile only when the secret file exists. `compose.igpu.yaml` passes one Intel render node to the probe; see [HTTPS Ingress](../../docs/architecture/ingress.md) and [Worker Hardware Profile](../../docs/architecture/worker-hardware-profile.md). Ports bind to 127.0.0.1 only. Start it with `make up` from the repository root; see [docs/development.md](../../docs/development.md).
- `compose.solo.yaml`: overlay over `compose.dev.yaml` for one computer and one owner, used by `./install.sh`, `./update.sh` and `./restore.sh` (project `video-engines`). It runs the services as production, tags images with `VE_IMAGE_TAG`, keeps the artifact store in the named volumes, leaves the echo worker off, and adds the Studio runner (`runner`, image from `infrastructure/docker/runner.Dockerfile`; its token is issued by the one-shot `enroll-runner`) and a daily local database copy (`backup`). The FFmpeg, render and voice workers are enabled through `COMPOSE_PROFILES=media,render` in `.env`. Guide: [Pasang satu perintah](../../docs/panduan/pasang.md).
- `compose.read-only-render.yaml`: CI-only overlay over `compose.dev.yaml` that gives `worker-render` and `worker-tts` a read-only root filesystem with tmpfs at their scratch directory and `/tmp`, plus `/opt/remotion/node_modules/.cache` for `worker-render`. `make up-render-ci` uses it, so the release-validation and platforms workflows prove the read-only path; `examples/deployments/owner-homelab/compose.dell-node.yaml` sets read-only roots for all three node workers (`worker-render`, `worker-tts` and `worker-footage`), with tmpfs for `/tmp` (and the Remotion cache) while scratch stays a mounted volume.

## Dell 5070 (production host)

All three projects are driven from one checkout (`~/ve-prod`) by `examples/deployments/owner-homelab/dell-stack.sh <prod|node|store|all> <compose args>`.
Project names are fixed so volumes and networks keep their names:

| Target | Project | Files |
|---|---|---|
| `prod` | `video-engines-prod` | `compose.dev.yaml`, `compose.oidc.yaml`, `compose.production.yaml`, `compose.s3.yaml`, `compose.dell.yaml`, and `compose.dell-wireguard.yaml` or `compose.dell-edge.yaml` by `VE_DELL_EDGE` (env from `~/ve-prod/.env`) |
| `node` | `video-engines-node` | `compose.dell-node.yaml` (workers; secrets under `/etc/video-engines-node`) |
| `store` | `video-engines-store` | `compose.rustfs.yaml` (RustFS, data on `/srv/ve-artifacts`) |

The projects talk over the external Docker networks `ve-store` and `ve-gateway`, not over a host address, so production does not stop when WireGuard is down. How to move a running host, and how the edge nginx follows: [Dell network runbook](../../examples/deployments/owner-homelab/dell-network.md).

The review stack `video-engines-dev` stays separate (`compose.dev.yaml` alone).
