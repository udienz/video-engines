# Backup

Consistent database backup, artifact replication, retention and restore procedures. A backup is not proven until restore-tested.

## MVP storage topology

- NAS holds the durable shared artifact repository.
- Local SSD holds disposable worker workspace, cache, and scratch data; it is not the only copy of persisted artifacts.
- Google Drive is the off-site backup/archive destination.
- PostgreSQL contains operational records and artifact metadata; back it up consistently with the metadata needed to resolve artifact references.
- Use client-side encrypted backup tooling (Restic is the selected approach) with rclone as the Google Drive transport. Keep encryption keys outside Git and document recovery.
- Do not use a live Google Drive mount as a render workspace.
- NAS is primary storage, not a backup. Protect against propagated deletion/corruption with versioned backup retention.

See [MVP Storage Model](../../docs/decisions/mvp-storage-model.md).
