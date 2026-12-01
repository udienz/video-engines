# MVP Job Queue and Task Dispatch

**Status:** Accepted for MVP  
**Decision date:** 2026-11-30  
**Scope:** Asynchronous task dispatch in the initial Video Engines deployment  
**Clarified by:** [MVP Dispatch Agent](mvp-dispatch-agent.md) (2026-12-01): on execution nodes, only the dispatch agent consumes Dramatiq messages; worker adapters do not connect to Redis.

## Decision

Use **Dramatiq with Redis as the message broker** for asynchronous task dispatch.

- Dramatiq is the queue/worker execution library.
- Redis is the broker and transient message transport.
- PostgreSQL remains the authoritative source of truth for jobs, tasks, workflow state, leases, attempts, approvals, and execution history.
- The Orchestrator owns workflow transitions and decides when work is eligible to be dispatched.
- Dramatiq messages are dispatch signals, not the canonical representation of a job or task.

## Message contract

- Keep messages small and versionable. Prefer a stable task_id plus a contract/schema version and minimal routing metadata.
- Do not place full scripts, media bytes, large payloads, credentials, or mutable workflow state in Redis messages.
- Workers load authoritative task details through the Worker Gateway/API using the task identifier.
- Artifact inputs and outputs are referenced by provider-neutral artifact IDs, not machine-specific paths.
- A message must not be treated as proof that a task is still eligible to run; the worker must claim/validate the task through the authoritative control-plane boundary.

## Delivery, retries, and idempotency

- Design task execution for at-least-once dispatch: duplicate delivery or retry must not create duplicate durable side effects.
- Use task leases, heartbeat, expiry, and fencing/generation checks as defined by the worker execution architecture.
- A stale or duplicate worker result must be rejected by the control plane.
- Retry policy is task-class-aware, bounded, observable, and records attempt/failure metadata in PostgreSQL.
- Automatically retry eligible transient failures within the bounded task-class retry budget. Do not blindly retry permanent validation, policy, invalid-input, or unsupported-capability failures.
- When a supported execution adapter provides a durable, integrity-checked, compatible checkpoint, recovery may resume from it. Otherwise, restart the task from durable inputs; checkpoint/resume is not assumed for every task class.
- Retry attempts use attempt-scoped outputs and idempotent side effects. Only validated, complete artifacts may be promoted.
- Do not use Redis queue state as the only recovery mechanism. A PostgreSQL-backed reconciliation process must find eligible, expired, or undispatched tasks and safely re-enqueue them.
- Ensure the state-change-to-dispatch path is recoverable. A transactional outbox or equivalent durable dispatch-intent mechanism should be evaluated during implementation to avoid losing dispatch signals between a PostgreSQL commit and broker publication.

## Responsibility boundaries

- Orchestrator: authoritative state transitions, eligibility, scheduling, lease policy, retries, and recovery.
- Redis + Dramatiq: transient task dispatch and worker invocation.
- Worker Gateway: authenticated worker communication and task claim/result boundary.
- Workers: execute the assigned operation; they do not connect directly to PostgreSQL or Redis.
- n8n: higher-level automation and integrations only; it does not host long-running render execution or replace the task orchestrator.

## Operational requirements

- Run Redis as an internal service, not exposed to the public internet.
- Configure broker persistence/recovery deliberately, but do not confuse broker persistence with the durable task ledger in PostgreSQL.
- Expose queue depth, oldest-message age, retry counts, dead/failed task counts, worker availability, and dispatch latency through observability.
- Define bounded retry/backoff and an operator-visible recovery path for poison or repeatedly failing tasks.
- Keep task handlers idempotent and safe under worker restart, duplicate delivery, and broker restart.
- Do not allow long-running rendering to block API request handlers or n8n executions.

## Deferred decisions

- Exact Dramatiq middleware and broker configuration
- Redis persistence mode and memory limits
- Queue names, priorities, and per-task-class routing
- Worker process/thread counts and concurrency limits
- Retry/backoff values and poison-task handling thresholds
- Transactional outbox schema and implementation details
- Checkpoint schema, cadence, retention, and task-class support matrix
- Whether any future task class needs a different broker or execution mechanism

These are implementation and capacity-planning decisions, not reasons to replace Dramatiq for the MVP.

## Consequences

- The MVP uses one focused Python task-dispatch stack.
- PostgreSQL remains recoverable and authoritative even if Redis loses transient queue state.
- Workers remain replaceable and communicate only through the Worker Gateway and documented contracts.
- Queue technology does not leak into editorial package contracts or cross-repository handoff formats.
