# Worker Conformance

- Status: Implemented in Milestone 5
- Suite: [`tests/integration/conformance`](../../tests/integration/conformance/test_worker_conformance.py)
- Related: [Worker Gateway](worker-gateway.md), [Dispatch Agent](dispatch-agent.md), [Workers](../../workers/README.md)

A new worker implementation proves it follows the contract by passing one suite. The suite runs a live cluster in one process: real PostgreSQL and Redis, the Orchestrator's scheduler loop, the Worker Gateway and the dispatch agent served over HTTP, and the worker under test. The worker talks to the cluster only through its two tokens, as it would in production.

## What the suite checks

| Behavior | Test |
|---|---|
| Registration with a validated capability, worker goes `ONLINE` | `test_a_worker_registers_with_a_validated_capability` |
| Claim, run, verified artifact handoff, and result across a chain of tasks | `test_a_chain_runs_to_success_and_hands_off_verified_artifacts` |
| Progress is reported and the lease is renewed past its first expiry | `test_a_running_task_reports_progress_and_keeps_its_lease` |
| Cancellation reaches the worker through its heartbeat, the worker stops and confirms | `test_cancellation_stops_the_worker_and_is_confirmed` |
| A transient failure is retried; a fatal one holds the task | `test_a_transient_failure_is_retried_and_a_fatal_one_is_held`, `test_a_fatal_failure_holds_the_task_for_a_person` |
| A crash is reported by exception class only, never by message | `test_a_crashing_adapter_is_reported_by_class_name_only` |
| A worker whose lease was fenced stops and cannot change the new execution | `test_a_worker_that_lost_its_lease_cannot_change_the_new_execution` |
| A duplicate wake-up does not run the task twice | `test_a_duplicate_wake_up_does_not_run_the_task_twice` |
| The development smoke command works end to end | `test_the_smoke_command_runs_an_echo_task_through_the_whole_topology` |

The Gateway's own rules (authentication, stale generation on every call, assignment checks, idempotent handoff) are tested separately in `tests/integration/test_worker_gateway.py`.

## The conformance task contract

Behavior cannot be provoked in an arbitrary worker, so the suite uses one task type that every worker under test must implement. A worker advertises the validated capability `test.echo` and, for a `test.echo` task, behaves as follows. The adapter in [`workers/dev`](../../workers/dev/README.md) is the reference.

- Report the phase `echo` as progress when the task starts.
- `parameters.sleep` (seconds): do simulated work for that long, checking for cancellation at least twice a second.
- `parameters.crash` (true): fail with an unhandled exception.
- `parameters.fail` (`transient`, `fatal`, or `unknown`): report a failure of that class with the reason code `echo.requested_failure`.
- Otherwise stage and verify every input, write one small output for every declared slot, hand each off with its SHA-256 and size, and report success.

## Testing a new worker

Add an entry to `IMPLEMENTATIONS` in `tests/integration/conformance/harness.py`: a function that takes the `WorkerSettings` of the cluster (Gateway URL, agent URL, both tokens, storage directory) and returns an object with `start()`, `stop()`, and an `outcomes` list. Every test then runs once per implementation. For a worker written with the SDK that is a few lines; see `_echo_worker`.

```bash
make up                      # PostgreSQL and Redis for the tests
set -a; . ./.env; set +a
uv run pytest tests/integration/conformance
```
