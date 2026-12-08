# Footage worker on the Dell node

Moves the footage downloads off the development VM. Decision: [MVP Footage Worker on the Dell Node](../decisions/mvp-footage-worker-on-dell.md). The VM keeps the search (provider keys, cache, rate limits); the Dell worker only downloads and holds no key.

## Switch on

1. Release the control plane first, as in [Temporary VPS](temporary-vps.md#update): back up, build `api`, `orchestrator`, `footage`, and `worker-gateway`, and start them. `api` brings `migrate` up, which applies migration 0005 (saved hits, a claim generation, the states `searched` and `downloading`). The footage process stays in its default mode, `local`, so nothing changes yet.
2. Enroll the worker on the VM and copy its token to the Dell without printing it:

   ```bash
   compose exec -T worker-gateway python -m ve_worker_gateway.enroll enroll \
     --node dell-node --name dell-footage --token-file /tmp/dell-footage-token
   ```

   The token is a file with mode 0400 under `/etc/video-engines-node/worker-footage/ve_worker_token` on the Dell, owner uid 10001, like the other workers. Never `cat` it.
3. On the Dell, build the image from the same commit and add the service to the node compose file:

   ```bash
   docker build -f infrastructure/docker/python-service.Dockerfile \
     --build-arg SERVICE_PACKAGE=ve-worker-footage --build-arg SERVICE_MODULE=ve_worker_footage \
     -t video-engines/worker-footage:dev .
   ```

   ```yaml
   worker-footage:
     image: video-engines/worker-footage:dev
     restart: unless-stopped
     networks: [uplink]
     mem_limit: 256m
     cpus: 1
     environment:
       VE_LOG_LEVEL: ${VE_LOG_LEVEL:-INFO}
       VE_SECRETS_DIR: /run/worker-token
       VE_TRANSPORT: gateway
       VE_GATEWAY_URL: http://10.77.0.1:8100
       VE_SCRATCH_DIR: /var/lib/ve-scratch
       VE_HEALTH_FILE: /tmp/worker-alive
     volumes:
       - /etc/video-engines-node/worker-footage:/run/worker-token:ro
       - /var/lib/ve-scratch/footage:/var/lib/ve-scratch
   ```

   Create `/var/lib/ve-scratch/footage` owned by uid 10001 before the first start.
4. Check the worker registered and its capability is `validated`:

   ```sql
   SELECT w.name, w.state, c.capability, c.status FROM worker w
   JOIN worker_capability c ON c.worker_id = w.id WHERE c.capability = 'media.footage';
   ```

5. Turn the VM footage process to remote mode with `VE_FOOTAGE_MODE=remote` (an override file or the `footage` service environment) and start it again. From then on the VM searches and the Dell downloads.
6. Send one real request through intake and read its result. A request that ends `done` with candidates, and a Dell worker log line `request closed`, is the proof. Record it in the issue.

## Switch back

Set `VE_FOOTAGE_MODE=local` and start `footage` again. A request that was `searched` or `downloading` is not lost: the loop returns a `downloading` request whose worker went quiet to `searched` after ten minutes, and a request searched more than an hour ago to `pending`. Stop `worker-footage` on the Dell first so it does not claim a request the VM no longer expects.

## Rotate or revoke the token

`enroll --rotate` issues a new token and revokes the old ones; `revoke --node dell-node --name dell-footage` revokes them all. Copy a new token as in step 2 and restart the worker.

## What to watch

- `worker.state` of `dell-footage` is `ONLINE` with a fresh `last_heartbeat_at`.
- No `footage_request` stays in `searched` for more than a few minutes while the worker is online, and none stays in `downloading` for more than ten.
- The worker reports `footage.egress_blocked` when the Dell cannot reach `images.pexels.com` or `cdn.pixabay.com`; fix the network, not the worker.
