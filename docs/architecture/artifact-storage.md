# Artifact Storage

- Status: Implemented in Milestone 6 on a directory. No NAS is chosen or tested yet.
- Code: [`packages/artifact-storage`](../../packages/artifact-storage/README.md) (the store) and [`ve_orchestrator.artifacts`](../../services/orchestrator/src/ve_orchestrator/artifacts.py) (records, promotion, recovery)
- Decision: [MVP Storage Model](../decisions/mvp-storage-model.md)

Artifact Storage owns file bytes. PostgreSQL holds each artifact's identity, type, size, SHA-256, provider, object key, state, and provenance. A downstream task or an intake request can use an artifact only when it is `PROMOTED`.

## Layout and access

The store is one directory with two areas. An object key is relative to it and never holds a host path.

| Path | Holds | Workers | API and Worker Gateway |
|---|---|---|---|
| `staging/<attempt_id>/<slot>` | Outputs of one attempt, before promotion | read and write | read and write |
| `objects/<artifact_id>` | Promoted artifacts, mode `0444` | read only | read and write |
| `<area>/.ve-store` | Marker that says this is the store | read | read |

The directory can be a local volume or a mounted share; the code does not know which. The development Compose file uses two named volumes and mounts `objects` read-only in the workers. The API, the Gateway, and the footage service write both areas; the orchestrator mounts both read-only. The provider name stored with each artifact is the logical name of the store (`VE_STORAGE_PROVIDER`, default `primary`).

Prepare a store once, after it is mounted:

```bash
python -m ve_artifacts init --root /var/lib/video-engines/artifacts
python -m ve_artifacts check --root /var/lib/video-engines/artifacts
```

A missing marker means the mount is absent. Every read and write then fails with `storage.unavailable` instead of filling the local directory left behind. The development Compose file runs `init` on every start because its volumes are the store; do not copy that to a real share.

## S3 backend (2026-12-08)

`VE_STORAGE_BACKEND=s3` selects the S3 adapter (`ve_artifacts.s3.S3Store`, standard library only) instead of a directory. It talks to any S3-compatible server with Signature Version 4 and path-style addressing; the first target is RustFS on the Dell's dedicated disk. One bucket holds the same two areas as prefixes (`staging/<attempt_id>/<slot>`, `objects/<artifact_id>`), each with a `.ve-store` marker object, so a bucket that was recreated empty is reported as `storage.unavailable` like a missing mount.

How it differs from the filesystem adapter:

- **Verified bytes are published.** `promote` reads the staged object into a local spool file while hashing it, compares size and SHA-256, and uploads the spooled bytes. Nothing is copied server-side, so a worker cannot swap the staged object between the check and the publish.
- **Uploads spool locally first** (`VE_STORAGE_S3_SPOOL_DIR`, default the system temporary directory) and go out in one PUT on commit. One PUT is limited to 5 GiB; a larger object is refused with `artifact.too_large` until multipart upload exists.
- **`readable_path` downloads into a cache** (`VE_STORAGE_S3_CACHE_DIR`, default `<spool>/ve-s3-cache`) and reuses a file of the right size, because promoted objects never change. `remove_stale_temporaries` also removes old spool and cache files.
- **No file mode or link checks apply**; the object store has neither.
- **The write probe overwrites one fixed key per area** (`staging/.ve-write-check`, `objects/.ve-write-check`) and deletes nothing. A delete took about 1 s on RustFS, which put the readiness check past the 3 s container healthcheck. Listings ignore the key because they match only UUID names.
- **Workers that mount no store** keep using the Gateway (`VE_TRANSPORT=gateway`); the Gateway holds the S3 credentials, workers do not.

Prepare the bucket once, with the settings below in the environment:

```bash
python -m ve_artifacts init     # creates the bucket if it is missing and writes both markers
python -m ve_artifacts check
```

Not covered yet: the scripts in `infrastructure/backup/` read `VE_STORAGE_DIR` and so do not back up an S3 store; the bucket needs its own backup (for example a bucket-level copy to another disk or Google Drive). Restore and retention are unchanged in intent but untested on S3.

## How a worker output is promoted

A worker with the store mounted writes `staging/<attempt>/<slot>` itself (`stage`). A worker without it sends the bytes to the Gateway, which receives them with `stage_upload` into the same place, under a temporary name and with a size limit, and renames only a complete body; the steps below are the same afterwards ([Remote Render Worker](remote-render-worker.md)).

1. The adapter writes the output to the worker's local scratch. The SDK copies it to staging, computing size and SHA-256, and calls `POST /v1/attempts/{id}/artifacts` ([Worker Gateway](worker-gateway.md)).
2. The Gateway checks the fencing token and the declared slot, and records the artifact as `PENDING` under a new ID.
3. With no database lock held, it copies the staged file into `objects/` while hashing it. Only bytes that match the declared size and hash are renamed into place.
4. In a new transaction it checks the fencing token again and marks the artifact `PROMOTED`. An execution fenced in the meantime publishes nothing.

The worker keeps no handle on a published file, because the Gateway publishes its own copy. Staging is treated as untrusted: the control plane follows no link there, reads only regular files, and refuses keys and names outside the store's patterns.

A task result may only name artifacts that the same attempt handed off, each in its own slot (`result.artifact_invalid`).

## Registered assets

A submitter registers an asset with `PUT /v1/assets/{sha256}?artifact_type=...` ([Editorial Intake](editorial-intake.md)). For a new asset, the API streams the body into `objects/` under a temporary name, compares the hash with the one in the path, records the artifact as `PENDING`, renames the file, and promotes it. A retry that finds the same content and type still hashes the request body and enforces the size limit before returning the existing artifact reference. A different body is refused with `artifact.integrity_mismatch` (422), and an oversized body with `artifact.too_large` (413); this retry path does not write to the store.

## Refusals

| Code | HTTP | Meaning | Record |
|---|---|---|---|
| `storage.unavailable` | 503 | The store cannot be reached or has no marker. Repeat the call | stays `PENDING` |
| `artifact.integrity_mismatch` | 422 | The bytes do not match the declared size and SHA-256 | `INVALID` |
| `artifact.staged_missing` | 422 | Nothing is staged for that slot | `INVALID` |
| `artifact.unsafe_object` | 422 | The staged entry is a link, a device, or a bad name | `INVALID` |
| `artifact.too_large` | 422 for outputs, 413 for uploads | Over `VE_STORAGE_MAX_ARTIFACT_BYTES` | none |
| `artifact.conflict` | 409 | The slot already holds other content | unchanged |
| `artifact.not_declared` | 422 | The task does not declare that slot and type | none |

The worker SDK reports the first three as `transient`, so the task is retried within its budget and then goes to HOLD.

## Recovery

The Worker Gateway runs one bounded pass every `VE_STORAGE_MAINTENANCE_INTERVAL_SECONDS`. Several instances may run it at once.

| Found | Action |
|---|---|
| A `PENDING` upload older than the grace period, bytes intact | Promote it |
| A `PENDING` upload older than the grace period, bytes missing or different | Mark `INVALID` (`artifact.upload_interrupted`) and remove the file |
| A `PENDING` output of an ended attempt, older than the grace period | Mark `INVALID` (`artifact.attempt_ended`) and remove the file |
| A `PENDING` output of a live attempt | Leave it: the worker repeats the handoff |
| Staging of an ended attempt | Remove it, without following links |
| Staging that no attempt in the database explains | Leave it |
| A temporary file in `objects/` older than its maximum age | Remove it |

A promoted artifact is never deleted. Every state change writes an audit event in the same transaction.

## Readiness and admission

- The API and the Worker Gateway report a `storage` check in `/readyz`. Only one probe runs at a time, so a hung share cannot use up the service's threads; later probes report `storage.unavailable` at once.
- A worker sends `storage_ready` with its telemetry: the markers are present, it can write to staging, and its scratch is writable. The scheduler refuses tasks with inputs or outputs to a worker without it (`storage.not_ready`). Tasks with no artifacts still run.
- A worker whose probe hangs stops sending heartbeats and is no longer given work.

## Configuration

API and Worker Gateway:

| Variable | Default | Meaning |
|---|---|---|
| `VE_STORAGE_BACKEND` | `filesystem` | `filesystem` or `s3` |
| `VE_STORAGE_DIR` | `/var/lib/video-engines/artifacts` | The store, for the filesystem backend |
| `VE_STORAGE_S3_ENDPOINT` | none | S3 backend: `http(s)://host:port`, required |
| `VE_STORAGE_S3_ACCESS_KEY`, `VE_STORAGE_S3_SECRET_KEY` | none | S3 backend: credentials, required; read from `VE_SECRETS_DIR` files `ve_storage_s3_access_key` and `ve_storage_s3_secret_key` or the environment |
| `VE_STORAGE_S3_BUCKET` | `video-engines-artifacts` | S3 backend: bucket |
| `VE_STORAGE_S3_REGION` | `us-east-1` | S3 backend: signing region |
| `VE_STORAGE_S3_TIMEOUT_SECONDS` | 30 | S3 backend: per-request timeout |
| `VE_STORAGE_S3_SPOOL_DIR`, `VE_STORAGE_S3_CACHE_DIR` | system temporary directory | S3 backend: local scratch for uploads and for `readable_path` |
| `VE_STORAGE_PROVIDER` | `primary` | Logical store name recorded with each artifact |
| `VE_STORAGE_MAX_ARTIFACT_BYTES` | 50 GiB | Largest output or upload |
| `VE_STORAGE_MAINTENANCE_INTERVAL_SECONDS` | 60 | Time between recovery passes |
| `VE_STORAGE_MAINTENANCE_BATCH` | 50 | Records and staging directories per pass |
| `VE_STORAGE_PENDING_GRACE_SECONDS` | 3600 | How long an unfinished promotion is left alone |
| `VE_STORAGE_TEMPORARY_MAX_AGE_SECONDS` | 3600 | Age at which an abandoned temporary file is removed |

Workers: `VE_STORAGE_DIR` (the same store), `VE_SCRATCH_DIR` (local disk, default `/var/lib/video-engines/scratch`), and `VE_HANDOFF_TIMEOUT_SECONDS` (default 900), how long a handoff waits for the copy.

All the defaults are ours and not confirmed by measurement; Milestone 8 sets them from benchmarks.

## Limits

- No NAS is present or selected. The accepted storage model still describes a NAS target; the proposal in [MVP RustFS Storage Migration](../decisions/mvp-storage-evolution-and-retention.md) recommends a dedicated local disk for the initial deployment and RustFS later. The filesystem adapter relies on atomic rename and `fsync`; verify those semantics on the actual mount. NFS behavior remains covered synthetically in CI, not on the target host (#39, #89).
- The control plane must be able to read and delete what workers stage. In Compose every service runs as uid 10001; a share with other user mappings needs the same access.
- All workers share the staging area. A worker could overwrite or remove another attempt's staged file; the hash check then rejects it, so the effect is a failed handoff, not wrong published bytes. Every worker can read every promoted object.
- A handoff and an intake request copy or hash whole files while the caller waits. Their cost on large files has not been measured.
- Retention and deletion of promoted artifacts are not implemented.
- Encrypted Restic backup and restore automation are implemented and passed a development-VM restore test with a synthetic artifact (#42). The target-host schedule, Google Drive remote, and restore against the deployed durable store remain unverified under #89.
