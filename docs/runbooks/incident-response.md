# Incident Response and Recovery

PostgreSQL decides what happened. Redis, the agents, and worker scratch space can be thrown away.

## First look

1. Dashboard **Attention** (or `GET /v1/owner/tasks?state=HOLD`).
2. `make ps`, then `/readyz` of each service. The answer names the failing dependency with a code.
3. `make logs`. Search by `task_id`, `attempt_id`, or the request's correlation ID.
4. `/metrics` of the Orchestrator: undispatched ready tasks, overdue leases, unpublished outbox rows, pending notifications.
5. **Audit** for who changed what, and why.

## By symptom

| Symptom | Meaning | Do |
|---|---|---|
| Task on `HOLD` | It needs a person | Read the reason code, fix the cause, retry with a reason, or cancel |
| `READY` with `scheduling.no_eligible_worker` | No worker passes the hard gates | Check worker state, heartbeat, capabilities, free resources, storage readiness. The attempt's placement lists the reason per worker |
| `storage.unavailable`, API or Gateway not ready | Store not mounted or marker missing | Restore the mount. Do not run `python -m ve_artifacts init` on an empty mount point: that would accept the wrong directory as the store |
| `dependency.schema_missing` or `_outdated` | Migration not applied | Run the `migrate` service (`make up`) |
| Redis down | No new wake-ups | Start Redis. Unclaimed dispatches expire and are sent again |
| Orchestrator down | Nothing is scheduled or recovered | Restart it. It continues from the database |
| Worker lost | Lease expires, execution fenced | Nothing, unless the retries run out and the task holds |
| `definition.projection_unavailable` | Stored projection differs from the definition | The Orchestrator rebuilds it. If the rebuild fails, see the error log; do not edit the rows |
| `input.unresolved` | A task input has no single source | The task rows were changed outside the engine. Cancel the production, find out how, submit again |
| QC `FAIL` | The output broke a rule | Fix the cause and produce again. The gate has no override |

## Credential leak

Rotate the affected credential first: worker tokens and submitter tokens with their `--rotate` commands, the OIDC client secret in authentik and the secrets directory. Delete owner sessions (`DELETE FROM owner_session`) to sign everyone out. Then read the audit history for the exposed identity.

## Recover the database and artifacts

Follow [Backup](../../infrastructure/backup/README.md): restore the snapshot to a scratch location, verify it, then restore the database and the `objects` tree from the same snapshot. Start the services and check `/readyz`. Attempts that were running at backup time expire and are retried.

This path is proven in CI with a local Restic repository only. Restoring from the off-site copy has not been done on a real host ([issue #42](https://github.com/udienz/video-engines/issues/42)).

## Record it

Note the time, what was seen, the reason codes, what was changed, and what is still unknown, in the issue that tracks the incident.
