# Workers

Execution-plane components. Each worker declares supported operations, capabilities, resource requirements, input/output contracts, timeout behavior, and health reporting.

## MVP execution contract

Workers are woken through Dramatiq + Redis by the node's dispatch agent, which is the only Dramatiq consumer on a node, and must claim and validate task eligibility through the Worker Gateway/API. Worker adapters do not connect directly to PostgreSQL or Redis. See [MVP Dispatch Agent](../docs/decisions/mvp-dispatch-agent.md). Handlers must be idempotent and tolerate duplicate delivery, retries, worker restarts, and stale results; durable outputs are promoted through the Artifact Storage Manager. See [MVP Job Queue and Task Dispatch](../docs/decisions/mvp-job-queue.md).

## MVP runtime policy

- Docker is the default runtime for all workers; Docker Compose is the MVP deployment mechanism.
- CPU-oriented workers run in containers with resource limits and concurrency configured by deployment policy.
- Workers requiring Intel iGPU acceleration also run in containers, with only the necessary host device node(s) and permissions passed through.
- Prefer narrowly scoped access to the required `/dev/dri` render node; do not use privileged containers or expose the entire host `/dev` tree as a shortcut.
- Validate host drivers, device permissions, container userspace libraries, codec/profile support, and workload-specific acceleration before enabling an iGPU capability.
- Remotion/Chromium and FFmpeg acceleration are distinct capabilities; do not assume that device visibility accelerates every stage.
- Native host workers are an exception for a demonstrated compatibility requirement. Document the reason and preserve the same Worker Gateway, task, artifact, and health contracts.
- Worker capability/health reporting must make CPU fallback distinguishable from actual hardware-accelerated execution.

## MVP capability-based scheduling

- Each task declares required capabilities, optional preferences, and relevant compatibility/resource constraints.
- Each worker advertises its supported and validated capabilities, versions where relevant, health/readiness, and available capacity through the Worker Gateway/API.
- The Orchestrator selects only workers that satisfy all hard requirements; preferences cannot override a missing required capability.
- A worker must claim the task through the Worker Gateway/API. A queue message alone is not permission to execute.
- If no eligible worker is available, the task remains pending/retryable with an observable scheduling reason; it must not be sent to an incompatible worker.
- CPU fallback is allowed only when the task contract permits it. Required iGPU work must not silently run on a CPU-only worker.
- Capability names and task requirements remain node-neutral; do not embed hostnames or device paths in portable task definitions.
- Capability-based scheduling does not yet define Redis queue names, routing keys, priority lanes, fairness, or worker selection algorithms.

## MVP resource management

- Enforce hard maximum active-task limits per worker and, where needed, per workload class or exclusive device.
- Combine those hard limits with dynamic resource observations: CPU, effective container/cgroup memory, active slots, accelerator/device use where measurable, health, and telemetry freshness.
- Resource telemetry may make a worker temporarily ineligible even when a concurrency slot remains; it must never authorize work beyond a hard limit.
- Enforce concurrency both at scheduler admission and locally before execution to handle duplicate dispatch, races, and stale reports.
- Missing or stale telemetry makes a worker ineligible for resource-sensitive tasks; never assume capacity from missing measurements.
- CPU fallback is allowed only when the task contract permits it. Report resource pressure, rejection, fallback, and accelerator unavailability with reason codes.
- Exact limits, thresholds, sampling intervals, and safety margins are deferred until representative workload benchmarks.

## MVP failure recovery

- Workers emit heartbeats and report progress/failure through the Worker Gateway/API. The Orchestrator uses lease expiry and reconciliation to detect interrupted execution.
- Expired assignments are fenced with a new generation before recovery; late results from the old worker generation are rejected.
- Retry transient failures automatically within the bounded retry budget. Do not retry permanent validation, policy, or unsupported-capability failures without a corrected task.
- Resume from a checkpoint only when the execution adapter supports it and the checkpoint is durable, complete, integrity-checked, and compatible with the task/runtime.
- If checkpoint/resume is unsupported or unsafe, restart from durable task inputs. Do not assume every renderer can resume mid-job.
- Write outputs to attempt-scoped temporary locations. Only validated outputs are promoted; partial or stale attempts cannot replace accepted artifacts.
- Checkpoints needed for recovery must be persisted to NAS; local SSD scratch alone is not durable across node loss.
- Fatal, unknown unsafe, repeated systemic, or retry-budget-exhausted failures enter `HOLD` with diagnostics and attempt history. A human action is required before resuming or cancelling.

See [MVP Worker Failure and Recovery](../docs/decisions/mvp-worker-failure-recovery.md).

## MVP worker selection

- The Orchestrator applies hard capability, health, lease, concurrency, and resource-admission gates before ranking candidates.
- Rank only eligible workers using resource headroom, current load, data locality/cache availability, device suitability, and expected staging/transfer overhead where reliable.
- Scoring never overrides a missing required capability, hard concurrency limit, or failed resource-admission check.
- Local cache is an optimization, not the source of truth. Validate artifact identity/version/integrity and stage from NAS when local data is absent or invalid.
- Required iGPU/device capability is a hard gate; CPU fallback is allowed only when the task contract explicitly permits it.
- Record the selected worker, decisive ranking factors, and rejected-candidate reasons. Exact weights and tie-break rules remain deferred until workload benchmarking.

See [MVP Worker Selection Algorithm](../docs/decisions/mvp-worker-selection-algorithm.md).

## MVP task priority and fairness

- Task priority is an Orchestrator-owned scheduling attribute; workers cannot raise their own priority.
- The Orchestrator orders ready/eligible waiting tasks by effective priority with bounded aging or an equivalent anti-starvation mechanism.
- Priority never bypasses capability, health, lease, hard concurrency, or resource-admission requirements.
- Workers execute only successfully claimed tasks. They do not reorder the global task backlog or infer priority from Dramatiq delivery order.
- MVP scheduling is non-preemptive: a higher-priority waiting task does not interrupt an active render or TTS task.
- Preserve original priority and expose effective priority/dispatch reason for audit. Exact priority levels and aging parameters are deferred.

See [MVP Task Priority and Fairness](../docs/decisions/mvp-task-priority-fairness.md).

## MVP task cancellation

- Workers receive cancellation requests through the Worker Gateway/API; they do not mutate authoritative workflow state.
- Running handlers cooperate by checking for cancellation at defined safe points and stopping only the processes they own for that task.
- Report acknowledgement and the actual stop outcome; do not claim cancellation is complete merely because a signal was received.
- Write to attempt-scoped temporary locations. Partial outputs from cancelled attempts must never be promoted as final artifacts.
- Reject late results from cancelled/stale generations. Resource slots and leases are released only when execution is stopped or safely fenced.
- Cancellation is not a retry condition. MVP workers do not expose pause/resume.

See [MVP Task Cancellation](../docs/decisions/mvp-task-cancellation.md).

## MVP task timeout policy

- Each task class has a centrally configured execution timeout; workers must not silently substitute unlimited or arbitrary local defaults.
- Report execution start, heartbeat, progress, and termination outcome through the Worker Gateway/API so the Orchestrator can enforce the deadline.
- Queue waiting and retry backoff are not execution time. Staging and artifact-promotion phases should be separately observable where practical.
- On timeout, cooperate with the Orchestrator's durable cancellation request and report whether termination is confirmed or still pending.
- Do not promote partial output from a timed-out attempt. A timeout is not an automatic retry instruction.
- Exact timeout values are benchmark-tuned per task class.

See [MVP Task Timeout Policy](../docs/decisions/mvp-task-timeout-policy.md).

## MVP task progress reporting

- Report a stable task phase and structured status through the Worker Gateway/API for every task.
- Report numeric percentage only when the adapter exposes a meaningful and reliable progress signal; otherwise report phase/status without inventing a percentage.
- Keep phase-local progress distinct from overall task progress. Do not average phases into an overall percentage without validated weights.
- Send heartbeats independently of progress updates. A healthy heartbeat does not require measurable progress, and progress does not renew a lease.
- Include attempt/generation identity with updates; stale or cancelled-generation progress must not overwrite current task status.
- Adapter support must be validated individually: FFmpeg, Remotion, and TTS may expose different levels of progress detail.

See [MVP Task Progress Reporting](../docs/decisions/mvp-task-progress-reporting.md).

## MVP workflow dependency contract

- Workers execute only tasks belonging to a workflow instance's pinned immutable definition version. Schema migration and normalization are Orchestrator responsibilities; workers receive validated task contracts and must not rewrite canonical workflow definitions. Definition-version cleanup must not remove a version while any retained workflow instance or recovery operation still references it. The Orchestrator automatically publishes and activates new versions after strict validation; workers do not select or change the active version. Owner-initiated rollback changes the active version only for newly created workflow instances; workers continue existing instances on their pinned versions. Each task still passes per-attempt runtime validation.
- Workers still validate their claimed assignment and local execution prerequisites immediately before starting; never assume scheduler validation guarantees local device or input readiness.
- Report structured capability/version mismatch, missing input/artifact, integrity, or runtime prerequisite failures through the Worker Gateway/API. Do not silently alter the task contract or downgrade required capabilities.

- Workers execute only tasks made eligible and successfully claimed through the Worker Gateway/API; they do not evaluate or mutate the global workflow graph.
- Consume upstream inputs through declared durable artifact references and contracts, never machine-specific paths.
- Produce outputs to attempt-scoped locations and promote only validated artifacts. Intermediate, partial, failed, or cancelled outputs do not satisfy downstream dependencies.
- Independent tasks may execute in parallel when the Orchestrator admits them; workers must not assume sequential workflow execution.
- Report terminal success/failure accurately so the Orchestrator can evaluate dependent tasks. A cancellation is not a successful predecessor outcome.

See [MVP Task Dependency and Workflow](../docs/decisions/mvp-task-dependency-workflow.md).

## Worker groups

- [`dev/`](dev/README.md): the development echo worker and reference implementation
- The [worker SDK](../packages/worker-sdk/README.md) holds the client, run loop, and adapter interface every worker uses

- [`ai/`](ai/)
- [`footage/`](footage/README.md): downloads the stock photos and clips the control plane searched for, through the Worker Gateway only
- [`media/`](media/)
- [`render/`](render/README.md): the render worker for editorial bundles (Remotion and HyperFrames) and the TTS worker that speaks the narration once (Libra)
- [`quality/`](quality/)
- [`publishing/`](publishing/)
