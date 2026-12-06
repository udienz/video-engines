# Worker SDK

Everything a worker needs to join a cluster (`ve_worker`): clients for the Worker Gateway and the node's dispatch agent, the claim and run loop, and the adapter interface. It imports no database or broker client, and a test keeps it that way ([`test_worker_isolation.py`](../../tests/unit/test_worker_isolation.py)).

Protocol: [Worker Gateway](../../docs/architecture/worker-gateway.md) and [Dispatch Agent](../../docs/architecture/dispatch-agent.md). How to prove a worker correct: [Worker Conformance](../../docs/architecture/worker-conformance.md).

| Module | Holds |
|---|---|
| `config.py` | `WorkerSettings`: Gateway URL, the worker token, the transport, and for the `agent` transport the agent URL, the node token, and storage |
| `remote_store.py` | `RemoteArtifactStore`: reads inputs and stages outputs through the Gateway, with whole-file retries ([Remote Render Worker](../../docs/architecture/remote-render-worker.md)) |
| `client.py` | `Gateway` and `Agent` HTTP clients; `GatewayError` with the stable error code |
| `adapter.py` | The `Adapter` protocol, `TaskContext`, `OutputObject`, and the control-flow exceptions |
| (`ve_artifacts`) | The [artifact store](../artifact-storage/README.md) the run loop stages outputs in and reads inputs from |
| `profile.py` | `Profiler`: CPU, memory, devices, storage, and the iGPU probe ([Worker Hardware Profile](../../docs/architecture/worker-hardware-profile.md)) |
| `runtime.py` | `Worker`: register, heartbeat, wait for a wake-up, claim, run, report |

## Writing an adapter

An adapter reports its runtime and capabilities, supplies telemetry, and runs one task:

```python
class MyAdapter:
    def runtime(self) -> dict: ...  # versions, reported at registration
    def capabilities(self) -> list[dict]: ...  # capability, status (advertised, validated, failed)
    def telemetry(self) -> dict: ...  # sent with every worker heartbeat
    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]: ...
```

Inside `execute`, call `ctx.progress(phase, percent)` and `ctx.check()` at safe points. `check()` raises `TaskCancelledError` when the Orchestrator asked the task to stop and `FencedError` when the execution was replaced. Raise `TaskFailureError(reason_code, failure_class=...)` to report a failure on purpose. Any other exception is reported by class name only, as `adapter.crashed`.

`ctx.stage_input(name)` copies a declared input from the store into `ctx.scratch`, the attempt's local directory, and verifies its size and SHA-256. An adapter writes its outputs there too and returns `OutputObject(artifact_type, path, media_type, provenance)` for each slot. The run loop stages, hands off, and removes the scratch directory when the attempt ends.

Settings (`VE_*`): `GATEWAY_URL`, `WORKER_TOKEN`, `TRANSPORT`, `MAX_CONCURRENCY`, `SCRATCH_DIR` (local disk), `HANDOFF_TIMEOUT_SECONDS`, `PROBE_INTERVAL_SECONDS`, and `HEALTH_FILE`.

`TRANSPORT=agent` (the default) wakes through the node's dispatch agent and reads the store's directory, so it also needs `AGENT_URL`, `NODE_TOKEN`, and `STORAGE_DIR`. `TRANSPORT=gateway` is for a worker on another host: it pulls assignments from the Gateway and moves every byte through it, so it needs only `GATEWAY_URL` and `WORKER_TOKEN`, and makes only outbound HTTPS calls. Its node must be listed in the Orchestrator's `VE_EXEC_PULL_NODES`. More settings for the gateway transport: `TRANSFER_RETRIES` (3) and `TRANSFER_BACKOFF_SECONDS` (2) for whole-file retries, `SHUTDOWN_GRACE_SECONDS` (120) for how long a running attempt may finish after a stop signal before it is cancelled and returned as a transient `worker.shutdown`, and `SCRATCH_HEADROOM_MB` (512), the free scratch space kept beyond a task's inputs (below it the task fails transiently as `storage.scratch_full` before anything is downloaded).

Independent of the transport, a worker stops an attempt on its own after the task's timeout plus two heartbeat intervals (transient `task.timeout`), so a worker the Gateway cannot reach does not run past the deadline.

The run loop renews the lease on its own thread, so a long adapter call does not lose its lease. A worker that is told its execution was replaced stops reporting and does nothing else.
