# Scripts

Repeatable development, validation, maintenance, and migration helpers. Document usage and make destructive behavior explicit.

## Contents

- `solo-lib.sh`, `credential_key_backup.py`: shared code of `install.sh`, `update.sh` and `restore.sh` at the repository root (the one-computer install; see [Pasang satu perintah](../docs/panduan/pasang.md)). `credential_key_backup.py` seals `ve_credential_key` under a recovery code (AES-256-GCM, scrypt) and runs inside the API image.
- `ci_changes.py`: decides which CI jobs and which integration tests a change needs; used by `.github/workflows/ci.yml`. The rule and its limits are described in [docs/development.md](../docs/development.md#ci).
- `check_docs.py`: documentation check (broken links, orphans, archive leaks). Run with `make docs-check`; see the documentation rules in [CLAUDE.md](../CLAUDE.md).
- `preprod_fixture.py`: submits one fixture package to PREPROD and follows it to the end (`make preprod-fixture`); see [the PREPROD runbook](../docs/runbooks/preprod.md#run-the-acceptance-fixtures).
- `preprod_bootstrap.py`: publishes the workflow definitions inside the PREPROD api container, under a fixed preprod identity, because PREPROD has no OIDC owner (`make preprod-bootstrap`).
