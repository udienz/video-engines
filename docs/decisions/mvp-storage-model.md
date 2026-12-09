# MVP Storage Model

**Status:** Superseded on 2026-12-08 by [Storage Evolution, Object Storage, and Retention](mvp-storage-evolution-and-retention.md). This file is retained as the historical 2026-11-30 decision; its NAS-primary guidance is no longer current.  
**Decision date:** 2026-11-30  
**Scope:** Artifact and media storage topology for the initial Video Engines deployment

## Decision

Use a **hybrid storage topology**:

- **NAS is the persistent, shared artifact store** for durable production inputs and outputs.
- **Local SSD on each worker/node is the active workspace, cache, and scratch area** for downloads, temporary files, intermediate render data, and high-I/O processing.
- **Google Drive is the off-site backup/archive destination**, not a live render filesystem and not the operational source of truth.

This is a storage-role decision, not a decision about a specific NAS product, filesystem, network protocol, or hardware purchase. Those details remain implementation/deployment choices to validate against the actual homelab.

## Storage responsibilities

| Tier | Role | Examples | Authority |
|---|---|---|---|
| NAS | Durable shared artifact repository | Research packages, scripts/storyboards, approved source assets, audio, images, footage, project files, render outputs, final masters, QC reports | Canonical file bytes for persisted artifacts |
| Local SSD | Per-node workspace/cache/scratch | Temporary downloads, render intermediates, proxies, extracted frames, caches, active working copies | Disposable; can be rebuilt from NAS and task inputs |
| Google Drive | Off-site backup/archive | Encrypted backup sets and selected archival copies | Backup copy only; not live working storage |

PostgreSQL remains the operational source of truth for jobs, tasks, approvals, artifact metadata, references, checksums, and storage locations. It does not store media file bytes.

## Artifact lifecycle

1. The Artifact Storage Manager assigns a provider-neutral artifact ID and records metadata in PostgreSQL.
2. Persisted artifacts are written to the NAS through a provider adapter; workers stage required inputs onto local SSD before processing.
3. Workers write temporary/intermediate outputs to local SSD. Outputs that must persist are uploaded/promoted to the NAS and verified before the task reports success.
4. The database records immutable artifact identity/version, provider/object key, checksum (SHA-256), size, media type, provenance, and relevant rights metadata.
5. Workers must not depend on another worker's local absolute path. Cross-node contracts use artifact IDs and provider-neutral references.
6. Local scratch/cache data may be evicted after successful promotion and task completion, subject to retention rules.
7. Google Drive receives backup/archive data through a controlled backup workflow; production tasks do not render directly to a mounted Google Drive.

## Reliability and safety requirements

- NAS availability is required for durable artifact reads/writes. If it is unavailable, tasks requiring persisted artifacts must pause/fail safely rather than silently treating local scratch as canonical storage.
- A task is not complete until required output artifacts are promoted to the NAS and integrity-checked.
- Do not delete the only durable copy during cleanup. Apply retention and deletion policies to persisted artifacts explicitly.
- Protect NAS access with least-privilege service credentials and network segmentation; do not expose NAS services to the public internet.
- Google Drive backup must be encrypted client-side before upload (for example, Restic with rclone as the remote transport). Keep encryption keys outside the repository and separately recoverable.
- Back up PostgreSQL consistently alongside the artifact metadata needed to restore references. A backup is not proven until a restore test succeeds.
- NAS is primary storage, not a backup by itself. Maintain the independent Google Drive copy and validate backup freshness and integrity.
- Avoid treating a sync mirror as a backup: accidental deletion or corruption can propagate unless snapshots/versioned backup retention protect recovery.

## Deferred decisions

The following are deliberately not selected by this record:

- NAS make/model, capacity, disk layout, redundancy, and snapshot capability
- SMB vs NFS vs another NAS access protocol
- Whether the Artifact Storage Manager uses a filesystem adapter, an object-storage-compatible API, or both
- Exact NAS directory/object-key layout and naming conventions
- Backup schedule, retention periods, bandwidth windows, and restore objectives
- Which artifact classes are backed up immediately versus archived after approval/QC

Resolve these during infrastructure sizing and implementation planning. Do not assume a particular NAS protocol or purchase has already been approved.

## Consequences

- Workers use local SSD for performance but share durable artifacts through the NAS.
- The architecture remains provider-neutral through the Artifact Storage Manager.
- Google Drive is isolated from the render hot path and serves as independent off-site protection.
- NAS outage becomes a production dependency and must be reflected in worker health checks, task retry policy, and operational alerts.
- Storage capacity planning must account for NAS durable artifacts plus local SSD scratch/cache capacity.

## Status

- 2026-12-08: Superseded by the S3-compatible storage direction recorded in [Storage Evolution, Object Storage, and Retention](mvp-storage-evolution-and-retention.md). The NAS-primary topology and protocol discussion above are historical, not current implementation requirements.

