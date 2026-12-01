# artifact-storage

The provider-neutral artifact store (`ve_artifacts`): the interface and the filesystem adapter. It uses the standard library only, so workers can import it. Records, promotion, and recovery live in the control plane (`ve_orchestrator.artifacts`).

| Module | Holds |
|---|---|
| `store.py` | The `ArtifactStore` and `Upload` interfaces, the errors with stable codes, object keys |
| `filesystem.py` | A directory with `staging/` and `objects/`, marker files, verified copies, link-safe reads |
| `__main__.py` | `python -m ve_artifacts init` or `check` |

Layout, access rules, and recovery: [Artifact Storage](../../docs/architecture/artifact-storage.md). Backup and restore adapters are not built yet (issue #42).
