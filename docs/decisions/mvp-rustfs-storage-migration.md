# MVP Artifact Storage: Dedicated Disk Now, RustFS Later

- Status: Proposed; aligns with the owner's stated RustFS preference, pending acceptance
- Proposal date: 2026-12-06
- Scope: Durable artifact storage for the current single-engine host and migration to a future server
- Related: [MVP Storage Model](mvp-storage-model.md), [Artifact Storage](../architecture/artifact-storage.md), issues #42 and #89

## Context

The NAS hardware is not available yet. The current Video Engines server will initially host the control plane and the artifact store, but the durable data disk is separate from the system/workspace disk and the deployment must be movable to a new server later. The current implementation has a provider-neutral `ArtifactStore` protocol and a filesystem adapter; it does not yet have an S3/RustFS adapter.

The owner has expressed a preference for RustFS. That does not require deploying RustFS before the MVP can use the existing disk.

## Proposed topology

### Initial deployment (no S3 service required)

- Mount the dedicated durable disk at a stable path, for example `/srv/video-engines/artifacts`.
- Point `VE_STORAGE_DIR` at that mount and use the existing filesystem adapter. Run `ve_artifacts init` once on the mounted store, then `ve_artifacts check`; do not run initialization on every production boot.
- Keep worker scratch, render intermediates, browser cache, and temporary downloads on local SSD under `VE_SCRATCH_DIR`. They are disposable and are not the canonical artifact store.
- Keep PostgreSQL metadata separate from artifact bytes and back them up consistently.
- Do not place the durable artifact directory on the OS/root filesystem or treat local scratch as a fallback when the mount is missing. The marker check must fail closed.

This means the initial MVP can use the existing hard disk with no S3 service and no RustFS installation. It is a single-host filesystem store, not a multi-node object store.

### Later migration to RustFS

- Deploy RustFS with its data directory on the dedicated durable disk (or a dedicated disk set), initially on the current host if needed.
- Add and test an S3-compatible adapter behind the existing `ArtifactStore` boundary. Keep artifact IDs, checksums, media types, provenance, and editorial/worker contracts unchanged.
- Use stable bucket/prefix mappings for object keys. Do not expose RustFS credentials or S3 URLs to editorial packages or workers.
- Move RustFS to the new server by quiescing writes, backing up PostgreSQL and object data, copying/replicating objects, verifying counts and SHA-256 checksums, switching the configured endpoint/credentials, and running readiness plus representative read/write tests.
- Keep the old store read-only until the new server passes verification and a restore test.

The current `ArtifactStore` protocol includes local-path operations such as `readable_path`; the S3 adapter may need a bounded temporary-file/streaming implementation. That is an adapter concern, not a change to package or task contracts.

## Durability and recovery requirements

- A separate disk is not a backup. Encrypted Restic backup and tested restore remain required (#42).
- The object store and PostgreSQL metadata must be recoverable as one consistent set.
- A missing mount, unavailable RustFS endpoint, failed checksum, or failed promotion must produce `storage.unavailable` or an integrity failure; never silently write to a local fallback directory.
- Test restart, disk-full, disconnect/reconnect, interrupted upload, and restore before calling the storage path production-ready.
- Validate RustFS durability, S3 API behavior, lifecycle/retention, and backup semantics against the selected release; do not assume these from protocol compatibility alone.

## Alternatives

| Option | Benefit | Cost / reason not chosen for the initial MVP |
|---|---|---|
| Install RustFS immediately | S3 API from day one; easier later multi-node access | Adds a service and adapter before the MVP needs it; current code only has a filesystem adapter |
| Wait for NAS | Central shared store | NAS hardware is not available; blocks MVP unnecessarily |
| Use local filesystem on the OS disk | No setup | Couples durable artifacts to system disk and risks filling the host |
| Use dedicated disk with filesystem adapter now | Uses existing hardware, no S3 dependency, already supported by code | Single-host; migration to RustFS needs an adapter and verified copy |

## Acceptance needed

- Confirm this supersedes the NAS-primary wording in the accepted MVP Storage Model.
- Confirm the dedicated disk mount path and filesystem once the host is available.
- Implement the RustFS/S3 adapter and migration tooling before moving to a multi-node deployment.
- Complete encrypted backup/restore and host failure tests before production readiness.

Until accepted, the existing [MVP Storage Model](mvp-storage-model.md) remains the formal decision. This proposal does not claim that RustFS, backup/restore, or target-host durability has been implemented or tested.
