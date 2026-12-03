# MVP Hardware Discovery

- Status: Accepted
- Decision date: 2026-12-01
- Scope: How the platform learns node hardware, iGPU acceleration, and NAS access
- Issues: decided in #55; implemented in #68
- Applies: [MVP Worker Runtime](mvp-worker-runtime.md), [MVP Worker Scheduling](mvp-worker-scheduling.md), [MVP Storage Model](mvp-storage-model.md)

## Context

Those decisions say that capabilities must be validated, not assumed, and that seeing `/dev/dri` does not prove hardware acceleration. They leave open which machines exist and which NAS protocol is used.

## Decision

We chose **automatic discovery by the workers themselves**. The owner does not fill in an inventory.

- At startup each worker detects CPU, memory (including container limits), and visible devices.
- It runs a real acceleration probe: `vainfo` and a small hardware encode of a generated test pattern with FFmpeg. The result is reported as advertised, validated, or failed, together with the execution path actually used.
- The profile goes to the Worker Gateway at registration and again on a configurable schedule. A failed probe withdraws the validated capability and reports a reason code.
- Hard concurrency starts at 1 per worker ([execution defaults](mvp-execution-defaults.md)) and is raised in configuration after measurement.
- The NAS is a mount path in configuration. SMB or NFS is the operating system's concern, not the application's. A readiness check proves the path is writable and reports free space. The Artifact Storage Manager's first adapter is a filesystem adapter behind an interface.

## Alternatives we rejected

- **A manual inventory table in an issue**: it asks the owner for facts the workers can measure, and it goes stale when hardware changes.

## Consequences

- Nothing blocks Milestones 5 and 6 on the owner.
- A node with a broken driver is visible as a failed probe, not as a silently slow CPU fallback.
- Benchmarks in Milestone 8 still run on the owner's hardware.

## Status

- 2026-12-03: the target node changed from the planned mini PC to a Dell 5070. We were told that its CPU, RAM, and the rest of the plan stay the same. This decision needs no change: workers measure their own machine, so no document names a model. The first `make probe-igpu` on the Dell 5070 records its iGPU generation and whether `ffmpeg.vaapi` validates (issue #36). If the machine has more than one render node, adjust the device in `infrastructure/compose/compose.igpu.yaml`.
