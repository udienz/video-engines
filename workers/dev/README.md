# Development worker

Runs the `test.echo` task and nothing else (`ve_worker_dev`). It exists to exercise the whole path (scheduler, outbox, Redis, dispatch agent, Gateway, worker) and to be the reference implementation for the [conformance suite](../../docs/architecture/worker-conformance.md). It is not a production worker and does not belong in a production topology.

It starts with `make up` as the `worker-dev` service on the node `dev-node`. `make smoke` runs one task through it. See [Development environment](../../docs/development.md#worker-dev-dan-smoke-test).

Task parameters steer it (`sleep`, `fail`, `crash`); the contract is in [Worker Conformance](../../docs/architecture/worker-conformance.md#the-conformance-task-contract). It stages and verifies its inputs and hands off small output files through the [artifact store](../../docs/architecture/artifact-storage.md).
