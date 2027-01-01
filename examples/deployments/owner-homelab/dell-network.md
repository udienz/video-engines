# Dell network: production without WireGuard

On the production host the control plane, the workers and the artifact store are three Compose projects.
They used to call each other through the WireGuard address, 10.77.0.2. When that interface went down the
workers lost the Gateway and every service lost the store, although all of them run on one machine. A
container that publishes a port on a missing address also fails to restart, and Docker does not retry it.

| Network | Members | Names on it |
|---|---|---|
| `ve-store` | RustFS, API, Orchestrator, footage, Worker Gateway | `ve-store-rustfs:9000` |
| `ve-gateway` | Worker Gateway and the workers | `ve-prod-gateway:8100` |
| `ve-edge` | edge nginx, API, ingress | `ve-prod-api:8000`, `ve-prod-ingress:8080` |

The networks are internal and separate on purpose: a worker must not reach the store, the database or
Redis, and PREPROD joins none of them. `scripts/dell-stack.sh ... up` creates the missing ones.

Do not replace 10.77.0.2 with the ethernet address or `0.0.0.0`. These ports carry plain HTTP; only
the HTTPS port of the edge nginx belongs on the ethernet.

This order has been checked as Compose configuration only. It has not yet been run on the host.

## 1. Move the internal traffic

Take a backup first ([backup and restore](../../../infrastructure/backup/README.md)) and choose a moment without a running render.
Run from `~/ve-prod` with the new version checked out.

```bash
docker network create --internal ve-store
docker network create --internal ve-gateway
# The running store answers on the new name before anything uses it.
docker network connect --alias ve-store-rustfs ve-store video-engines-store-rustfs-1
scripts/dell-stack.sh prod up -d     # new store and Gateway addresses
scripts/dell-stack.sh node up -d     # the workers follow the Gateway
scripts/dell-stack.sh store up -d    # drops the store's port on 10.77.0.2
```

Check that `scripts/dell-stack.sh all ps` shows every service healthy, that the dashboard shows the
workers connected, and that one worker task finishes with its artifact stored.

To go back, check out the previous version and run the three `up -d` commands again, `store` first.

## 2. Move the edge nginx

Until this step the API and the ingress still publish ports on 10.77.0.2, because the edge nginx
forwards there. Its configuration is outside this repository.

1. Create the network with `docker network create --internal ve-edge` and add `ve-edge` as an external
   network to the Compose file of the nginx, so it survives a recreated container.
2. Put `VE_DELL_EDGE=network` in `~/ve-prod/.env` and run `scripts/dell-stack.sh prod up -d`. The site
   is unreachable from here until the next step.
3. Forward to `ve-prod-api:8000` instead of 10.77.0.2:18000 and to `ve-prod-ingress:8080` instead of
   10.77.0.2:18080. Use `resolver 127.0.0.11 valid=10s;` with the name in a variable: nginx otherwise
   keeps the old container address after a deploy and answers 502 until it is reloaded.
4. Test with `nginx -t`, reload, and open the dashboard from another device on the LAN.

To go back, set `VE_DELL_EDGE=wireguard`, run `prod up -d` and restore the nginx targets.

The nginx itself also listens on the WireGuard address. While one container holds both addresses, a
restart without WireGuard fails for the ethernet too. Give the WireGuard listener its own small
forwarding container, so only remote access depends on it.

## 3. Prove it

1. Take WireGuard down (from the LAN or the console, not over WireGuard). The dashboard still opens
   from a LAN device and a worker task finishes.
2. Restart the control plane while WireGuard is down. Every service comes back without a manual start.
3. `ss -ltn` shows no Video Engines port on 10.77.0.2 or the ethernet address, only the HTTPS of the nginx.
4. The isolation check in PREPROD still refuses every address and name.

## Read-only root filesystem (SEC-04)

`compose.dell.yaml` gives `api`, `orchestrator`, `footage`, `worker-gateway` and `dispatch-agent` a
read-only root filesystem with a scratch `/tmp`, as the one-computer install does (proven there in CI).
Their writable places stay mounted: the artifact staging and objects volumes, and `/tmp`. The render,
TTS and footage workers of `compose.dell-node.yaml` keep a writable root: Chromium, Remotion and the
voice model write caches there, and that is not proven read-only yet.

**Accepted, not proven (we decided 2027-01-01).** Proving it needs a real render and a real voice run
with a read-only root, and the pull-request CI has no Docker render: only the tag-time release
validation renders once, in the development topology, not in this file. The render and TTS workers
already run with all capabilities dropped and `no-new-privileges`, and they hold no database,
Redis or provider secret, so the remaining risk is small. Whoever wants to try it on a node: set
`read_only: true` on one worker, add `tmpfs` for `/tmp` (Chromium, Remotion and HyperFrames use
`HOME=/tmp`), keep the scratch and spoken-scenes volumes as they are, render one video, and revert
if it fails.

Install it like any other change: `examples/deployments/owner-homelab/dell-stack.sh prod up -d`
after the backup. Check `docker compose ... ps` shows the five healthy and `/readyz` ready. To go back,
remove the `read_only` and `tmpfs` lines of the service (or set `read_only: false`) and run the same
`up -d`; no data changes either way.

Host units for this installation: [systemd](systemd/README.md).
