# Worker Gateway

The authenticated boundary between workers and control-plane state (`ve_worker_gateway`). Workers hold one bearer token and never touch PostgreSQL or Redis.

Protocol, authentication, capability rules, and artifact handoff: [Worker Gateway](../../docs/architecture/worker-gateway.md).

| Module | Holds |
|---|---|
| `auth.py` | Bearer authentication of worker tokens |
| `enroll.py` | `python -m ve_worker_gateway.enroll`: enroll, rotate, revoke and retire workers |
| `schemas.py` | Request and response bodies |
| `workers.py` | Registration, worker heartbeat, capability sync |
| `attempts.py` | Claim with inputs, artifact handoff to the Artifact Storage Manager |
| `app.py` | The app, its readiness checks, and the storage recovery loop |
| `routes.py` | The `/v1` HTTP surface over the fenced operations in `ve_orchestrator.execution.attempts` |

The Gateway imports the Orchestrator's execution package as a library so there is one implementation of the state machine and the fencing rules. It runs no scheduler.

Port 8100. Configuration is `VE_DATABASE_URL`, the [storage variables](../../docs/architecture/artifact-storage.md#configuration), the shared `VE_*` settings, and the `VE_EXEC_*` values in [Task Execution](../../docs/architecture/task-execution.md#configuration).
