# Worker Gateway

The authenticated boundary between workers and control-plane state (`ve_worker_gateway`). Workers hold one bearer token and never touch PostgreSQL or Redis.

Protocol, authentication, capability rules, and artifact handoff: [Worker Gateway](../../docs/architecture/worker-gateway.md).

| Module | Holds |
|---|---|
| `auth.py` | Token generation and hashing, bearer authentication |
| `enroll.py` | `python -m ve_worker_gateway.enroll`: enroll, rotate, and revoke workers |
| `schemas.py` | Request and response bodies |
| `workers.py` | Registration, worker heartbeat, capability sync |
| `attempts.py` | Claim with inputs, artifact handoff |
| `routes.py` | The `/v1` HTTP surface over the fenced operations in `ve_orchestrator.execution.attempts` |

The Gateway imports the Orchestrator's execution package as a library so there is one implementation of the state machine and the fencing rules. It runs no scheduler.

Port 8100. Configuration is `VE_DATABASE_URL` plus the shared `VE_*` settings and the `VE_EXEC_*` values in [Task Execution](../../docs/architecture/task-execution.md#configuration).
