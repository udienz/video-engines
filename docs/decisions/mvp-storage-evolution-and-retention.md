# Storage Evolution, Object Storage, and Retention

- Status: Accepted current direction (2026-12-08). The durable artifact store is S3-compatible object storage, targeting RustFS on the dedicated disk. The S3 adapter is implemented; live RustFS validation and S3 backup/restore remain open.
- Supersedes the NAS-primary topology in [MVP Storage Model](mvp-storage-model.md). NAS/NFS is not a deployment target.
- Scope: artifact storage, host migration, durability, backup, and retention.

## Current implementation

- **S3 adapter:** `VE_STORAGE_BACKEND=s3` selects `ve_artifacts.s3.S3Store`. It uses S3 Signature Version 4 and path-style addressing. One bucket contains `staging/` and `objects/` prefixes, each with a store marker. The intended deployment target is RustFS.
- **Filesystem adapter:** `VE_STORAGE_BACKEND=filesystem` uses `VE_STORAGE_DIR`. It remains supported for local development and filesystem-specific tests; it is not the selected durable production backend.
- **Artifact identity:** references remain provider-neutral: artifact ID, logical store name (`VE_STORAGE_PROVIDER`), SHA-256, and size. No host path or S3 credential leaves the Artifact Storage Manager.
- **Workers:** workers without direct access to the object store use the Worker Gateway. The Gateway holds S3 credentials; worker containers do not.
- **Backup:** the existing Restic scripts snapshot PostgreSQL plus the filesystem adapter's `objects/` tree only. They do not back up an S3 bucket. The filesystem restore workflow is not evidence that S3 data is protected.
- **Retention:** deletion of promoted artifacts is not implemented. Only abandoned staging and temporary files are removed after `VE_STORAGE_TEMPORARY_MAX_AGE_SECONDS`.

## Decisions

1. **Use S3-compatible object storage for durable artifacts.** Configure `VE_STORAGE_BACKEND=s3`, endpoint, bucket, region, and credentials. The bucket contains the same staging and object areas as the filesystem adapter. Missing markers or an unreachable endpoint fail closed with `storage.unavailable`. The filesystem adapter remains available for local development and compatibility.
2. **Validate against the actual RustFS deployment before production.** Current S3 tests use an in-memory fake server; they do not prove compatibility with a real RustFS release. Validate bucket creation and permissions, restart, disk full, disconnect/reconnect, interrupted upload, integrity, pagination, and concurrent access on the target host.
3. **Implement S3 backup and restore before relying on the store's durability.** The current Restic scripts only read `VE_STORAGE_DIR`; they do not enumerate, copy, or restore S3 objects. Build a bucket-level backup or replication path that is consistent with PostgreSQL metadata, then restore it and verify every promoted artifact's SHA-256. Until this exists, the bucket has no verified second copy.
4. **Move storage by migrating the bucket, not by changing application contracts.** Quiesce writers, copy or replicate objects, compare object counts and SHA-256 values, switch the endpoint, then run readiness and representative read/write checks. Keep the old bucket read-only until the new target passes integrity and restore tests. Artifact IDs and hashes remain unchanged.
5. **Keep PostgreSQL data, the artifact store, and worker scratch separate.** Scratch is disposable; a full scratch disk during a transcode is a transient failure that is retried. The database volume is never shared with workers. The artifact store's full-capacity behavior still needs a dedicated failure test.

## Retention (proposed defaults; none are applied by code yet)

| Class | Proposal | Reason |
|---|---|---|
| Published or approved-for-handoff final videos, thumbnails, QC reports | Keep until the owner deletes | They are the record of what went out |
| Render bundles and package assets of a published video | Keep while the video is published | Needed to re-render or audit |
| Footage candidates that were not chosen (photos, clips) | Expire after 30 days from the request | Largest class, no value once the shot is decided; also limits bulk-use exposure under provider terms |
| Outputs of failed or cancelled productions | Expire after 14 days | Kept long enough to debug |
| Backup snapshots | 7 daily, 4 weekly, 6 monthly | Existing filesystem Restic defaults; not yet an S3 policy |

These numbers are proposals, not confirmed policy. They need an owner answer (**C4** in the [Owner Actions](../runbooks/owner-actions.md#c-decisions)) before code deletes anything, because deleting is irreversible. The implementation must:

- delete only artifacts that no active production, approval, handoff, or publication references;
- run in bounded batches with an audit event per deletion (who, what, why, which rule);
- support a dry run that lists what would go;
- be off by default until the owner turns it on;
- never delete the only durable copy when the last verified backup is older than the retention rule it is applying.

## Not yet proven

- Live RustFS compatibility and failure behavior on the target host.
- S3 bucket backup, restore, replication destination, and retention policy.
- A full artifact-store disk/bucket capacity failure and recovery.
- Restore from the actual off-site backup destination.

## Consequences

- The deployment requires a reachable S3-compatible service (RustFS target); the fake-server unit tests alone do not prove production readiness.
- A host or bucket loss can currently lose artifacts created since the last external copy; the S3 backup path must be completed before production reliance.
- Until retention ships, durable object usage only grows. Monitor bucket/disk capacity and alert before it becomes critical.
