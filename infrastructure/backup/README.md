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

See [MVP Storage Model](../../docs/decisions/mvp-storage-model.md). The real NAS validation follow-up is tracked in [issue #89](https://github.com/udienz/video-engines/issues/89); #39 remains open until its acceptance is confirmed.

## Backup and restore verification

`backup.sh` creates one encrypted Restic snapshot containing a PostgreSQL custom dump and the immutable `objects/` tree. The database dump and bytes therefore share one snapshot. It then applies retention of 7 daily, 4 weekly, and 6 monthly snapshots. These retention values are defaults, not confirmed operational policy. `verify-restore.sh` restores the latest snapshot to local temporary storage, restores PostgreSQL into a uniquely named temporary database, and checks the SHA-256 of every `PROMOTED` artifact against its restored object. It drops the temporary database and removes its temporary files on exit.

Install `restic`, `rclone`, PostgreSQL client tools, and make the database reachable. Create a mode-0600 environment file outside Git, readable only by the backup account, with these entries:

```sh
RESTIC_REPOSITORY=rclone:gdrive:video-engines
RESTIC_PASSWORD_FILE=/etc/video-engines/restic-password
RCLONE_CONFIG=/etc/video-engines/rclone.conf
PGHOST=127.0.0.1
PGPORT=5432
PGUSER=video_engines_backup
PGPASSWORD=...
PGDATABASE=video_engines
VE_STORAGE_DIR=/var/lib/video-engines/artifacts
```

The rclone config and Restic password file stay outside Git and must be backed up separately. The mode-0600 environment file must contain the fields above; the Restic password and rclone config must already exist outside Git. On the host, this one command initializes an empty repository if needed, creates a Google Drive snapshot, restores it, restores the database to a temporary database, and validates every promoted artifact (at least one is required):

```sh
VE_BACKUP_ENV_FILE=/etc/video-engines/backup.env infrastructure/backup/host-test.sh
```

If initializing the remote separately, run `restic init` with the environment loaded, then use the same end-to-end check:

```sh
set -a
. /etc/video-engines/backup.env
set +a
restic init
VE_BACKUP_ENV_FILE=/etc/video-engines/backup.env infrastructure/backup/host-test.sh
```

After the successful host test, schedule the backup daily. For example, if the checkout is installed at `/opt/video-engines`, add this to the backup account crontab to run at 02:00 Jakarta time:

```cron
CRON_TZ=Asia/Jakarta
0 2 * * * VE_BACKUP_ENV_FILE=/etc/video-engines/backup.env /opt/video-engines/infrastructure/backup/backup.sh
```

Validate the Google Drive remote and credentials on the host; CI uses a local Restic repository and does not prove Drive access. The backup account needs read access to the database and artifact store, plus write access to its local temporary directory. Restore verification creates and drops a temporary database on the configured PostgreSQL server, so use an account allowed to create databases.
