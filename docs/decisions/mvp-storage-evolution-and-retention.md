# Storage Evolution, Object Storage, and Retention

- Status: default, not confirmed by the owner yet, except point 2: on 2026-12-08 we decided to use an S3-compatible store (RustFS on the Dell's dedicated disk) and the adapter was built (see [Artifact Storage](../architecture/artifact-storage.md#s3-backend-2026-12-08)). It merges the proposal of PR #207 (`mvp-rustfs-storage-migration.md`): a dedicated disk now, RustFS later, which that PR records as the owner's stated preference. No NAS is present or selected (issues [#89](https://github.com/udienz/video-engines/issues/89), [#42](https://github.com/udienz/video-engines/issues/42))
- Date: 2026-12-06
- Scope: how the artifact store can move to a new server or to object storage without changing contracts, what survives a disk or host loss, and what may be deleted and when

Builds on [MVP Storage Model](mvp-storage-model.md) (NAS durable, local SSD scratch, Google Drive off-site) and [Artifact Storage](../architecture/artifact-storage.md). If the owner accepts this record, it supersedes the NAS-primary wording of the storage model: the durable store is whatever `VE_STORAGE_DIR` points at (a dedicated local disk first), and a NAS stays possible. Until then the storage model remains the formal decision.

## What exists today

- One adapter: a directory (`VE_STORAGE_DIR`) with `staging/` and `objects/`, a store marker that stops a missing mount from being mistaken for an empty store, SHA-256 on promotion, recovery passes, and readiness checks. The directory can be a local volume or a mounted share; the code does not know which.
- Artifact references are provider-neutral: an ID, the logical store name (`VE_STORAGE_PROVIDER`), a SHA-256, and a size. No absolute path leaves the Artifact Storage Manager. This is the property that lets storage move.
- Backup: one encrypted Restic snapshot holding a PostgreSQL dump and the whole `objects/` tree, with 7 daily, 4 weekly, and 6 monthly snapshots kept ([Backup](../../infrastructure/backup/README.md)). `verify-restore.sh` restores it into a temporary database and checks the hash of every promoted artifact. It has been tested in CI against an NFS mount and Restic; it has not been run against Google Drive on the owner's host.
- Deletion: **none**. Retention of promoted artifacts is not implemented ([Artifact Storage](../architecture/artifact-storage.md#limits)). Only abandoned staging and temporary files are removed, after `VE_STORAGE_TEMPORARY_MAX_AGE_SECONDS`.

## Decision

1. **Stay on the filesystem adapter for the MVP, on a dedicated disk.** Mount the durable disk at a stable path (for example `/srv/video-engines/artifacts`), point `VE_STORAGE_DIR` at it, run `python -m ve_artifacts init` once on the mounted store and `ve_artifacts check` after, and never run `init` on every boot (the development Compose file does, because its volumes are the store). Do not place the store on the OS disk, and never treat scratch as a fallback when the mount is missing: the marker check fails closed with `storage.unavailable`. This is a single-host filesystem store, not a multi-node object store. A NAS remains a valid target for the same adapter; its checks (#89) apply only if one is used.
2. **RustFS is the preferred later store, added as a second adapter only when a measured need appears.** It would implement the same `ArtifactStore` interface (write to staging, promote with hash, read by reference, list for recovery) and needs no change to contracts, workflows, workers, or the database schema, because references carry only an ID, a store name, a hash, and a size. Notes for that work: the interface has local-path operations such as `readable_path`, so the S3 adapter needs a bounded temporary-file or streaming path; object keys map to stable bucket and prefix names; RustFS credentials and S3 URLs never reach editorial packages or workers; durability, S3 behavior, lifecycle, and backup semantics are validated against the chosen RustFS release, not assumed from protocol compatibility. The need we would accept: more than one host must write the store at once, the filesystem proves unreliable under the failure tests, or capacity outgrows one disk. Before calling that path production-ready: test restart, disk full, disconnect and reconnect, interrupted upload, integrity check, and restore.
3. **Moving to a new server means moving the volume, not the code.** Procedure in the [host bring-up runbook](../runbooks/mvp-host-bringup.md#move-to-another-host): stop writers, take a verified backup, restore the database and `objects/` on the new host, point `VE_STORAGE_DIR` at it, start. For a later move to RustFS the same steps apply with a verified object copy: quiesce writes, copy or replicate, compare counts and SHA-256, switch the endpoint, run readiness and representative reads and writes, and keep the old store read-only until the new one passes a restore test. Store name, artifact IDs, and hashes are unchanged, so every existing reference still resolves.
4. **Disk separation.** On a real host keep three areas apart: PostgreSQL data, the artifact store, and worker scratch. Scratch is disposable: a full scratch disk during a transcode is a transient failure that is retried, and a worker without scratch space gets no work ([fault scenarios](../testing/fault-scenarios.md)). What happens when the artifact store itself fills has no test of its own; the runbook asks the operator to watch free space. The database volume is never shared with workers.
5. **Durability levels, stated plainly.** A promoted artifact has one copy on the store plus the Restic snapshot. NAS RAID, if the owner has it, is a bonus we do not assume. Between two backups the newest artifacts exist once.

## Retention (proposed defaults; none are applied by code yet)

| Class | Proposal | Reason |
|---|---|---|
| Published or approved-for-handoff final videos, thumbnails, QC reports | Keep until the owner deletes | They are the record of what went out |
| Render bundles and package assets of a published video | Keep while the video is published | Needed to re-render or audit |
| Footage candidates that were not chosen (photos, clips) | Expire after 30 days from the request | Largest class, no value once the shot is decided; also limits bulk-use exposure under provider terms |
| Outputs of failed or cancelled productions | Expire after 14 days | Kept long enough to debug |
| Backup snapshots | 7 daily, 4 weekly, 6 monthly (already the Restic default) | Existing |

These numbers are our proposal and are not confirmed. They need an owner answer (**C4** in the owner actions) before code deletes anything, because deleting is irreversible. The implementation is tracked as a separate issue; it must:

- delete only artifacts that no active production, approval, handoff, or publication references;
- run in bounded batches with an audit event per deletion (who, what, why, which rule);
- support a dry run that lists what would go;
- be off by default until the owner turns it on;
- never delete the only durable copy when the last verified backup is older than the retention rule it is applying.

## Alternatives

| Option | Benefit | Why not for the MVP |
|---|---|---|
| RustFS immediately | S3 API from day one, easier multi-node access later | Adds a service and an adapter that do not exist yet before the MVP needs them |
| Wait for a NAS | Central shared store | No NAS is present; it would block the MVP |
| Store on the OS disk | No setup | Couples durable artifacts to the system disk and can fill the host |
| Dedicated disk with the filesystem adapter (chosen) | Existing hardware, no new dependency, already supported | Single host; moving to RustFS needs an adapter and a verified copy |

## Not decided

- The dedicated disk's mount path and filesystem, once the host is available. [#89](https://github.com/udienz/video-engines/issues/89) stays open until the real store is tested on the host (NAS product, protocol, and RAID only if a NAS is used).
- When to build the RustFS adapter. This record only guarantees that adding it does not change the application contracts.
- Off-site destination beyond Google Drive.

## Consequences

- The deployment package needs no object-storage service, which keeps the first host to the Compose services already tested.
- A host loss costs at most the work since the last backup. The backup schedule is therefore a real availability decision for the owner, not a detail.
- Until retention ships, disk use only grows. The bring-up runbook tells the operator to watch free space and sets a warning threshold.
