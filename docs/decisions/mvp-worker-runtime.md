# MVP Worker Runtime

- Status: Accepted
- Decision date: 2026-11-30
- Scope: MVP worker deployment and hardware access
- Clarified by: [MVP Dispatch Agent](mvp-dispatch-agent.md) (2026-12-01): rule 5 applies to worker adapters; the per-node dispatch agent is the only Dramatiq consumer and has no authority over task state.

## Decision

Use a **controlled hybrid worker runtime**:

1. Docker is the default runtime for all Control Plane and Execution Plane services and workers.
2. Use Docker Compose for the MVP deployment topology.
3. Workers that need Intel iGPU access remain containerized and receive narrowly scoped device passthrough from the Debian host (for example, the required `/dev/dri` render node).
4. Native host processes/systemd workers are exceptions only when a demonstrated driver, device, or host-integration requirement cannot be met reliably in a container. Any exception must be documented with its reason and operational boundary.
5. Runtime choice must not change worker contracts: all workers use the Worker Gateway/API and the established Dramatiq dispatch path; no worker accesses PostgreSQL or Redis directly.

## Context

The platform needs predictable deployment and dependency isolation while retaining access to host hardware such as Intel integrated graphics. A Docker-only policy without device passthrough would unnecessarily constrain hardware-accelerated workloads. Making native workers the default would weaken deployment consistency and portability.

## Runtime model

- **Control Plane:** Docker Compose services, including API, dashboard, orchestrator, PostgreSQL, Redis, and supporting services.
- **CPU workers:** containerized by default, with CPU and memory limits/concurrency controlled by deployment configuration and scheduler policy.
- **iGPU-capable workers:** containerized with only the required device nodes and permissions passed through. Prefer the render node (commonly `/dev/dri/renderD128`) over broad device access when supported by the workload.
- **Native exception:** allowed only for a concrete compatibility requirement; it must still communicate through the same gateway/contracts and queue model.

## Intel iGPU and media acceleration constraints

- Host driver availability, device-node permissions, container runtime access, and userspace media libraries must all be validated on the target Debian host.
- Select and validate the appropriate acceleration stack per workload (for example, VA-API or oneVPL where applicable); do not assume every Intel generation or software build supports the same feature set.
- FFmpeg hardware acceleration must be explicitly tested against the actual codec, pixel format, driver, and Intel GPU generation.
- Remotion/Chromium workloads do not automatically become faster merely because the container can see the iGPU. Browser compositing, encoding, and media processing are separate capabilities and must be benchmarked independently.
- CPU fallback must remain available where practical. A failed hardware-acceleration path must be observable and must not silently claim accelerated execution.
- Do not expose the full `/dev` tree or privileged container mode as a shortcut. Grant only the device and group permissions required by the worker.

## Storage and task execution

- Worker scratch and temporary files use node-local SSD; durable artifacts are promoted through the Artifact Storage Manager to NAS.
- iGPU access is a worker capability, not a separate workflow or a reason to bypass the Worker Gateway.
- Dramatiq + Redis remains the dispatch mechanism; PostgreSQL remains authoritative for task state, leases, retries, and reconciliation.
- Worker messages and contracts remain provider- and node-neutral. Do not encode host device paths in editorial deliverables or portable task definitions.

## Consequences

### Benefits

- Consistent container-based deployment for most services.
- Hardware acceleration can be enabled selectively without making native execution the default.
- Worker contracts remain portable across current and future nodes.
- Native exceptions remain possible without normalizing host-specific deployment.

### Trade-offs

- Device passthrough, group permissions, and userspace library compatibility require host-specific validation.
- Container images for iGPU workers may need additional media libraries and version pinning.
- Hardware acceleration support varies by GPU generation, driver, codec, and workload; benchmarks are required before assigning production workloads.

## Acceptance and validation

Before enabling an iGPU worker for production:
1. Confirm the Intel GPU and driver are recognized by the Debian host.
2. Confirm only the intended device node is available inside the container.
3. Validate permissions for the worker's effective UID/GID and relevant render group.
4. Run workload-specific VA-API/oneVPL and FFmpeg capability checks as applicable.
5. Compare output correctness and performance against CPU fallback for representative inputs.
6. Record the supported codec/profile/pixel-format matrix and known limitations.
7. Verify health reporting distinguishes hardware acceleration from CPU fallback.

## Deferred

- Exact Docker Compose service definitions and image build files.
- Exact device-node and group IDs for each host.
- Intel driver, VA-API, oneVPL, FFmpeg, and Chromium version matrix.
- Per-worker CPU, memory, concurrency, and GPU scheduling limits.
- Which specific workloads will use iGPU after benchmarking.
- Native worker exceptions, if any, and their operational runbooks.
