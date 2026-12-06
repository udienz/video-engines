# Storage Evolution, Object Storage, and Retention

- Status: default, not confirmed by the owner yet (issues [#89](https://github.com/udienz/video-engines/issues/89), [#42](https://github.com/udienz/video-engines/issues/42))
- Date: 2026-12-06
- Scope: how the artifact store can move to a new server or to object storage without changing contracts, what survives a disk or host loss, and what may be deleted and when

Builds on [MVP Storage Model](mvp-storage-model.md) (NAS durable, local SSD scratch, Google Drive off-site) and [Artifact Storage](../architecture/artifact-storage.md). It does not replace them.

## What exists today

- One adapter: a directory (`VE_STORAGE_DIR`) with `staging/` and `objects/`, a store marker that stops a missing mount from being mistaken for an empty store, SHA-256 on promotion, recovery passes, and readiness checks. The directory can be a local volume or a mounted share; the code does not know which.
- Artifact references are provider-neutral: an ID, the logical store name (`VE_STORAGE_PROVIDER`), a SHA-256, and a size. No absolute path leaves the Artifact Storage Manager. This is the property that lets storage move.
- Backup: one encrypted Restic snapshot holding a PostgreSQL dump and the whole `objects/` tree, with 7 daily, 4 weekly, and 6 monthly snapshots kept ([Backup](../../infrastructure/backup/README.md)). `verify-restore.sh` restores it into a temporary database and checks the hash of every promoted artifact. It has been tested in CI against an NFS mount and Restic; it has not been run against Google Drive on the owner's host.
- Deletion: **none**. Retention of promoted artifacts is not implemented ([Artifact Storage](../architecture/artifact-storage.md#limits)). Only abandoned staging and temporary files are removed, after `VE_STORAGE_TEMPORARY_MAX_AGE_SECONDS`.

## Decision

1. **Stay on the filesystem adapter for the MVP.** The NAS, a mounted volume, or a plain disk all work behind it. We add no object-storage service to the first deployment.
2. **Object storage is a second adapter, added only when a measured need appears.** RustFS or any S3-compatible service would implement the same adapter interface (write to staging, promote with hash, read by reference, list for recovery). It needs no change to contracts, workflows, workers, or the database schema, because references already carry only an ID, a store name, a hash, and a size. The need we would accept: more than one host must write the store at once, the NAS protocol proves unreliable under the failure tests, or capacity outgrows one volume.
3. **Moving to a new server means moving the volume, not the code.** Procedure in the [host bring-up runbook](../runbooks/mvp-host-bringup.md#move-to-another-host): stop writers, take a verified backup, restore the database and `objects/` on the new host, point `VE_STORAGE_DIR` at it, start. Store name, artifact IDs, and hashes are unchanged, so every existing reference still resolves.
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

## Not decided

- NAS product, protocol (NFS or SMB), capacity, and RAID layout. [#89](https://github.com/udienz/video-engines/issues/89) stays open until the real NAS is tested on the host.
- Whether to run RustFS at all. This record only guarantees that adding it does not change the application contracts.
- Off-site destination beyond Google Drive.

## Consequences

- The deployment package needs no object-storage service, which keeps the first host to the Compose services already tested.
- A host loss costs at most the work since the last backup. The backup schedule is therefore a real availability decision for the owner, not a detail.
- Until retention ships, disk use only grows. The bring-up runbook tells the operator to watch free space and sets a warning threshold.
