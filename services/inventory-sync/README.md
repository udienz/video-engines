# Inventory sync

Reads the Git sources the owner added in the dashboard (page "Sumber Git") and registers every Video Editorial artifact it finds through `POST /v1/inventory`, as the `git_repository` producer. Design and the rules of the producer: [Inventory](../../docs/architecture/inventory.md).

## What it does

1. Takes the next source that is due (a manual sync was requested, or its interval has passed). A lease (`locked_until`, `FOR UPDATE SKIP LOCKED`) keeps two runners from taking the same source.
2. Shallow-clones the branch with the credential of that source only. An HTTPS token goes through `GIT_ASKPASS` and an SSH key through a 0600 temporary file; neither is in a URL, an argument, or a log. SSH sources need `host_keys` and use `StrictHostKeyChecking=yes`. No hooks, no submodules, no LFS.
3. Reads the front matter of `topics/`, `research/packages/`, `concepts/`, `story-treatments/`, `deliverables/` and `production-handoffs/` (top-level `key: value` lines only; at most 5000 files, 256 KiB each). Nothing in the repository is executed.
4. Registers each artifact with its ID, revision (`revision` from the file, else `1`), stage, Topic, path, and commit. It never sends a title or an editorial status: those belong to Video Editorial.
5. Records the run (`inventory_source_run`) with a stable reason code on failure, and schedules the next run. A failing source does not stop the others.

## Run

```bash
python -m ve_inventory_sync run                 # loop; what the compose service runs
python -m ve_inventory_sync once --source NAME  # one source now, then exit
```

Settings: `VE_DATABASE_URL`, `VE_CREDENTIAL_KEY` (the key that opens stored credentials), `VE_INVENTORY_URL`, `VE_INVENTORY_TOKEN` (the `git_repository` credential); the three secrets may be files in `VE_SECRETS_DIR`. Limits: `VE_TICK_SECONDS`, `VE_LEASE_SECONDS`, `VE_GIT_TIMEOUT_SECONDS`, `VE_MAX_FILES`, `VE_MAX_FILE_BYTES`. The image needs `git` and `ssh`: build it with `--build-arg WITH_GIT=1` (see [`compose.inventory-sync.yaml`](../../infrastructure/compose/compose.inventory-sync.yaml)).

Reason codes of a failed run: `source.auth_failed`, `source.access_denied`, `source.not_found`, `source.host_key_rejected`, `source.host_keys_missing`, `source.git_timeout`, `source.git_failed`, `source.too_many_files`, `source.unexpected_error`, `credential.vault_unavailable`, `credential.cannot_open`, `inventory.token_refused`, `inventory.api_unreachable`, `inventory.items_rejected`.
