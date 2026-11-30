# Orchestrator

Own job/task lifecycle coordination, state transitions, scheduling requests, recovery/reconciliation, and human approval gates. PostgreSQL remains authoritative for workflow state.


## MVP task dispatch

The Orchestrator owns authoritative job/task state transitions, eligibility, scheduling, lease policy, retries, and reconciliation in PostgreSQL. It dispatches eligible work through Dramatiq using Redis as the broker. Queue messages are transient dispatch signals (prefer task IDs and contract versions), not workflow state. A PostgreSQL-backed recovery/reconciliation path must safely re-enqueue eligible or expired work. See [MVP Job Queue and Task Dispatch](../../docs/decisions/mvp-job-queue.md).
