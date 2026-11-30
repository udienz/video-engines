# Workers

Execution-plane components. Each worker declares supported operations, capabilities, resource requirements, input/output contracts, timeout behavior, and health reporting.

## MVP execution contract

Workers are invoked through Dramatiq + Redis but must claim and validate task eligibility through the Worker Gateway/API. Workers do not connect directly to PostgreSQL or Redis. Handlers must be idempotent and tolerate duplicate delivery, retries, worker restarts, and stale results; durable outputs are promoted through the Artifact Storage Manager. See [MVP Job Queue and Task Dispatch](../docs/decisions/mvp-job-queue.md).
