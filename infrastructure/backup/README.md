# Backup

Consistent database backup, artifact replication, retention and restore procedures. A backup is not proven until restore-tested.

## MVP storage topology

The accepted [MVP Storage Model](../../docs/decisions/mvp-storage-model.md) describes a NAS as the intended durable repository, but no NAS is present or tested. The current implementation is a filesystem adapter that can use a dedicated local disk. A proposed update describes that initial topology and a later RustFS migration ([MVP RustFS Storage Migration](../../docs/decisions/mvp-storage-evolution-and-retention.md)); it is not accepted until owner confirmation.

- The durable artifact repository is the mounted storage path configured by `VE_STORAGE_DIR` (NAS under the current accepted model; dedicated local disk under the pending proposal).
- Local SSD holds disposable worker workspace, cache, and scratch data; it is not the only copy of persisted artifacts.
- Google Drive is the off-site backup/archive destination.
- PostgreSQL contains operational records and artifact metadata; back it up consistently with the metadata needed to resolve artifact references.
- Use client-side encrypted backup tooling (Restic is the selected approach) with rclone as the Google Drive transport. Keep encryption keys outside Git and document recovery.
- Do not use a live Google Drive mount as a render workspace.
- NAS is primary storage, not a backup. Protect against propagated deletion/corruption with versioned backup retention.

See [MVP Storage Model](../../docs/decisions/mvp-storage-model.md). The real NAS validation follow-up is tracked in [issue #89](https://github.com/udienz/video-engines/issues/89); #39 remains open until its acceptance is confirmed.

## Backup and restore verification

`backup.sh` creates one encrypted Restic snapshot containing a PostgreSQL custom dump and the immutable `objects/` tree. The database dump and bytes therefore share one snapshot. It then applies retention of 7 daily, 4 weekly, and 6 monthly snapshots. These retention values are defaults, not confirmed operational policy. `verify-restore.sh` restores the latest snapshot to local temporary storage, restores PostgreSQL into a uniquely named temporary database, and checks the SHA-256 of every `PROMOTED` artifact against its restored object. It drops the temporary database and removes its temporary files on exit.

Install `restic` and `rclone` on the host. The PostgreSQL tools (`pg_dump`, `pg_restore`, `psql`, `createdb`, `dropdb`) need nothing installed there: set `VE_PG_CONTAINER` to the name of the running database container (for the Compose stack, `docker ps` shows it, for example `video-engines-dev-postgres-1`) and the scripts run them inside it, so the version always matches the server and `PGHOST`, `PGPORT`, and `PGPASSWORD` are not needed. Without `VE_PG_CONTAINER` the scripts use the host's tools, and those must be the server's major version or newer, because `pg_dump` refuses an older client (Debian 13 packages version 17). Create a mode-0600 environment file outside Git, readable only by the backup account, with these entries:

```sh
RESTIC_REPOSITORY=rclone:gdrive:video-engines
RESTIC_PASSWORD_FILE=/etc/video-engines/restic-password
RCLONE_CONFIG=/etc/video-engines/rclone.conf
VE_PG_CONTAINER=video-engines-dev-postgres-1
PGUSER=video_engines_backup
PGDATABASE=video_engines
VE_STORAGE_DIR=/var/lib/video-engines/artifacts
```

## The restic password in the dashboard

The password can be entered in the dashboard (Pengaturan, tab "Cadangan"), where it is stored encrypted in the database like the other service credentials ([MVP Managed Configuration](../../docs/decisions/mvp-managed-configuration.md)). The backup scripts never read the database: they read the file `RESTIC_PASSWORD_FILE`, so a restore works with the database gone. After entering or changing the password:

**Test the password against the repository first.** The command below the test replaces the file without checking the new value and keeps no copy of the old one, so a wrong password entered in the dashboard destroys the working file, and the next backup fails with `wrong password or no key found`. This happened on 2026-12-02. This test asks for the password and writes nothing:

```sh
sudo bash -c 'set -a; . /etc/video-engines/backup.env; set +a; unset RESTIC_PASSWORD_FILE; export RCLONE_CONFIG=/etc/video-engines/rclone.conf; restic cat config --no-lock >/dev/null && echo OK'
```

Only after `OK`, enter the same value in the dashboard and write the file:

```sh
sudo make restic-password RESTIC_PASSWORD_DIR=/etc/video-engines SECRETS_DIR=/etc/video-engines/secrets   # a one-shot container writes restic-password, mode 0400
```

The dashboard shows whether that file is as new as the stored value ("Salinan file") and asks the owner to confirm a copy outside the server, for example in a password manager ("Salinan di luar server"). The command records when it wrote the file; it cannot see the file afterwards, so a file deleted by hand still shows as current.

**Changing the password is not only changing the value.** The repository is sealed with the old password until it is re-keyed, so a new password in the dashboard does not open it. In order:

1. Add the new key and remove the old one on the host: `restic key add`, then `restic key remove <old key ID>` (or `restic key passwd`), using the current `RESTIC_PASSWORD_FILE` for the old password.
2. Enter the new password in the dashboard, run `make restic-password`, and confirm the outside copy.
3. Run a backup and `verify-restore.sh` to prove the new password opens the repository.

Until step 3 passes, keep the old password somewhere safe.

With the host's tools instead of `VE_PG_CONTAINER`, add `PGHOST`, `PGPORT`, and `PGPASSWORD`.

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

## Checked on 2026-12-02

On the development VM, against a throwaway PostgreSQL 19 database with one synthetic promoted artifact and the Google Drive remote `gdrive-cloudra`, `host-test.sh` passed (the PostgreSQL tools ran from the server's image through wrapper scripts, which is the host mode): it created the repository, took one snapshot, restored it into a temporary database, and matched the artifact's SHA-256. It took about 7 minutes for 100 KiB (restic writes many small files through Drive), so a daily run is fine but a short timeout is not. With one byte of the stored object changed after the metadata was written, `verify-restore.sh` printed `Artifact hash mismatch` and exited 1. This is not evidence about the production host, its artifacts, or its schedule: the daily timer is not installed anywhere yet (issue #42). Both modes (`VE_PG_CONTAINER` and host tools) were then run against a local restic repository: backup and restore verified in each, a changed object exited 1, and a wrong container name failed before any work.
