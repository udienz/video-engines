# Remote Render Worker

How to run the render worker on a machine that is not the control-plane host, how to measure it, and what only that host can prove. Design: [Remote Render Worker](../architecture/remote-render-worker.md) and its [decision record](../decisions/mvp-remote-render-worker.md). Nothing here has run on a second host yet; the steps are what the code and tests support, not a record of a deployment.

## What the host must provide

Provisional sizing, a starting point for buying or renting a host and not a measured need: 4 vCPU, 8 GB RAM, 100 GB SSD for scratch, no GPU, Linux 64-bit, Docker. The only render measurements we have come from an 8-core WSL2 development host (a 110 s bundle in 226 s, a 1.6 GiB cgroup peak; [render README](../../workers/render/README.md#resources)). None is from the target class.

| Need | Why |
|---|---|
| Outbound HTTPS to the Gateway address (`https://<ingress address>/gateway`) | The worker makes only outbound calls. It listens on nothing |
| Trust in the ingress certificate (its internal CA, or a public one) | See [HTTPS Ingress](../architecture/ingress.md) |
| Local scratch disk, disposable | Inputs, the Remotion bundle, and the output live here for one attempt. It is never backed up and never the only copy of anything |
| The render image (about 1.7 GB), including the voice | [Render image](../../workers/render/README.md#image) |
| No database, Redis, or store credentials | The worker holds one token |

## Add the worker

1. On the control plane, list the worker's node as a pull node: `VE_EXEC_PULL_NODES='["render-1"]'` for the Orchestrator, then restart it. Until then the node's attempts would be queued for a dispatch agent that does not exist there. This changes the Orchestrator's configuration, so it needs the owner's go-ahead on a real host.
2. Enroll the worker where the database is reachable ([Worker onboarding](workers.md)): `python -m ve_worker_gateway.enroll enroll --node render-1 --name render-1-w1 --token-file <path>`. Move the token file to the worker host over a protected channel.
3. On the worker host, settings (a secrets directory holds the token as `ve_worker_token`):

   | Variable | Value |
   |---|---|
   | `VE_TRANSPORT` | `gateway` |
   | `VE_GATEWAY_URL` | `https://<ingress address>/gateway` |
   | `VE_WORKER_TOKEN` | the enrolled token (or `VE_SECRETS_DIR`) |
   | `VE_SCRATCH_DIR` | a directory on the scratch disk |
   | `VE_MAX_CONCURRENCY` | `1` until measured otherwise |
   | `VE_SHUTDOWN_GRACE_SECONDS` | how long a running render may finish after a stop signal; `120` by default, longer than a render needs is not useful because the task is returned and retried |

   `VE_AGENT_URL`, `VE_NODE_TOKEN`, and `VE_STORAGE_DIR` are not needed.
4. Start the render worker (`python -m ve_worker_render`, or the image). Check in the dashboard or `GET /v1/owner/workers`: state `ONLINE`, a recent heartbeat, `media.render` as `validated`.
5. Run one render of a short bundle (a version 2 bundle of a few shots) through `production-render` and watch `ve_artifact_transfer_seconds`, `ve_task_queue_wait_seconds`, and `ve_attempt_duration_seconds` on the Gateway and Orchestrator metrics.

Remove or rotate as for any worker ([Worker onboarding](workers.md#rotate-or-remove)). A stopped worker returns its running task within the grace period; one that is killed leaves it to the lease, and reconciliation retries it.

## Benchmark

`scripts/benchmark_render.py` runs one bundle through the render adapter and writes a JSON report: phase durations, peak resident memory and process count of the whole process tree, child CPU seconds, peak scratch use, wall time, output size, and the `ffprobe` verdict. It requires `--host-class` and puts it in the report, so a number from one kind of host is never shown as another's:

```bash
python scripts/benchmark_render.py --host-class dedicated-worker --label render-1 \
    --bundle bundle.zip --voice /opt/voices/id_ID-news_tts-medium.onnx --out report.json
```

| Host class | Means |
|---|---|
| `local-dev` | A developer machine such as the WSL2 host. Useful to compare code changes |
| `temporary-vps` | The development VPS (2 vCPU, 3.9 GB, measured 2026-12-06). It cannot hold a render beside the other services; a run there needs the owner's go-ahead |
| `dedicated-worker` | The worker host. Only this class counts for acceptance |

Run it for the representative bundles: the 110 s version 2 bundle and a short clip bundle, at scale `1.0`. For Piper alone (the [TTS record](../decisions/mvp-tts-in-render-worker.md#when-to-revisit) asks for it), read the `narrate` phase. Upload duration comes from the Gateway metric `ve_artifact_transfer_seconds{direction="upload"}`, which a render through the real path produces. Recovery after a killed worker: kill the worker process during `render` and note the time until the next attempt starts; the lease and retry settings decide it, and `tests/integration/conformance/test_remote_worker.py` shows the expected sequence.

`--stub-renderer` replaces the renderer and the voice with stand-ins so the script itself can be tested anywhere; its report says `renderer: stub` and carries a warning. It is not a measurement.

## What only the worker host can prove (L3), and the owner (L4)

Nothing below is checked by any automated test. Each is a box for the real host.

- [ ] The worker reaches the Gateway through the ingress and registers; `media.render` is `validated`.
- [ ] A large upload and download pass the real path end to end (Caddy, any proxy, the network). We did not find a body size limit or timeout in `infrastructure/caddy/Caddyfile`; that is a reading of the file, not a test.
- [x] A render of a real 108 s bundle finishes within the `render` timeout, and the peak memory fits the host with margin. Measured 2026-12-08 on the Dell 5070 (`dedicated-worker`, image built from `main` `d555115`, limits 4 GB, 512 MB shm, 6 CPUs): `PH-BULAN-001-001` r1.1 (6 scenes, 231 words, 1080x1920, 30 fps) took 263 s wall against the 60-minute default timeout, peak 3,040 MB (about 76 % of the limit), 10 processes, 98 MB scratch, 154 s child CPU, 6.2 MB output. Adapter level only: it did not go through the Gateway. The phase split in the report adds up to about 5 s of the 263 s; do not use it.
- [x] Piper's share of the render time, measured apart. Same host and image, same narration: 108.3 s of audio in 4.1 s (real-time factor 0.038, model load 0.4 s), about 1.6 % of the render wall time. The renderer dominates; the TTS stays in the render worker ([TTS record](../decisions/mvp-tts-in-render-worker.md)).
- [ ] Killing the worker process, and then the whole host, during a render: the task is retried and finishes elsewhere or after the restart; no duplicate artifact.
- [ ] Cutting the network during a render and during an upload: the render stops at its deadline, the upload is retried or the task is retried.
- [ ] The scratch disk filling up: the attempt fails as transient and nothing else on the host is hurt. Shown at adapter level on 2026-12-08: with a 60 MB tmpfs as scratch (the normal peak is 98 MB) the render failed with `storage.scratch_full`, class `transient`, after 4 m 18 s, and the host and the other containers stayed healthy. Not shown: the retry through the Orchestrator, and a worker in the loop.
- [ ] The control plane's disk and bandwidth carry the transfer (the dedicated artifact disk exists; see the [storage record](../decisions/mvp-storage-evolution-and-retention.md)).
- [ ] L4, owner: the owner accepts the host, its network path, and the credential handling.

## Risks to know

- **Every byte crosses the Gateway.** Its disk and uplink carry the staging and promotion of each output. The single 40 GB disk of the development VPS cannot (4.6 GB free).
- **Whole-file retries.** A transfer cut at 95 % starts again. Acceptable for a few hundred MB; measure before a long video.
- **A stolen worker token** lets someone claim only work assigned to that worker and fetch only the inputs of an attempt it holds; revoke it with the enroll command. It cannot read other tasks' inputs or write other attempts' staging.
- **Clock and lease.** The worker stops an attempt by itself at its timeout plus two heartbeat intervals; its clock only measures durations, never compares with the server's.
