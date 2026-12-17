# Worker Onboarding and Removal

Background: [Worker Gateway](../architecture/worker-gateway.md), [Dispatch Agent](../architecture/dispatch-agent.md), [Worker Hardware Profile](../architecture/worker-hardware-profile.md), [worker settings](../../packages/worker-sdk/README.md).

## What a worker needs

- Network access to the Worker Gateway and to the dispatch agent of its node. No database or Redis access.
- The artifact store: `staging` writable, `objects` read-only.
- Local scratch space.
- Two secrets: its own worker token and the node token. One node has one dispatch agent, one queue (`ve.dispatch.<node>`), and one Redis account.

## Add a worker

1. Probe the host: `make probe` (CPU) or `make probe-igpu` with `VE_RENDER_GID`. The report states what was proven; a capability that failed its probe attracts no work.
2. Enroll it where the database is reachable:
   `python -m ve_worker_gateway.enroll enroll --node <node> --name <worker> --token-file <path>`
3. Give the worker that file as `VE_WORKER_TOKEN` through its secrets directory, and start it (`python -m ve_worker_media`, or the Compose service).
4. In the dashboard or `GET /v1/owner/workers`: state `ONLINE`, a recent heartbeat, and the expected capabilities as `validated`.

Further workers on `dev-node` are added with `make up-media` and `make up-render`. A second node needs its own dispatch agent and Redis account; this has not been run on real separate hosts.

## Rotate, retire or remove

- Rotate: enroll again with `--rotate`, then restart the worker. The old token stops working at once.
- Retire (the usual way to take a worker out for good):
  `python -m ve_worker_gateway.enroll retire --node <node> --name <worker>`, then stop its container.
  It sets the worker to `DISABLED` and revokes every token, so the gateway refuses it and
  `enroll` will not issue a token for it again. The row, its attempts and its audit trail stay, and
  the worker leaves the dashboard inventory and the counters. `enroll --reactivate` is the
  deliberate way back.
- Revoke: `python -m ve_worker_gateway.enroll revoke --node <node> --name <worker>` drops the tokens
  but leaves the worker enabled; use it for a stolen token you are about to replace.
- Maintenance: stop the worker. There is no drain command yet; cancel or let running tasks finish first.
