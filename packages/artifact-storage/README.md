# artifact-storage

The provider-neutral artifact store (`ve_artifacts`): the interface plus filesystem and S3-compatible adapters. It uses the standard library only, so workers can import it. Records, promotion, and recovery live in the control plane (`ve_orchestrator.artifacts`).

| Module | Holds |
|---|---|
| `store.py` | The `ArtifactStore` and `Upload` interfaces, stable errors, object keys |
| `filesystem.py` | Filesystem adapter: staging/objects directories, markers, verified copies, link-safe reads |
| `s3.py` | S3-compatible adapter: SigV4 requests, staging/objects prefixes, verified promotion, local spool/cache |
| `__main__.py` | `python -m ve_artifacts init` or `check` for the configured backend |

The S3 adapter is covered by unit tests against an in-memory fake S3 server; live RustFS compatibility still needs target-host validation. Backup and restore scripts currently support the filesystem adapter only, not S3 buckets.

Layout, access rules, and recovery: [Artifact Storage](../../docs/architecture/artifact-storage.md).