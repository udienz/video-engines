# Scripts

Repeatable development, validation, maintenance, and migration helpers. Document usage and make destructive behavior explicit.

## Contents

- `ci_changes.py`: decides whether a change needs the full CI or only the documentation check; used by `.github/workflows/ci.yml`. The rule and its limits are described in [docs/development.md](../docs/development.md#ci).
- `check_docs.py`: documentation check (broken links, orphans, archive leaks). Run with `make docs-check`; see the documentation rules in [CLAUDE.md](../CLAUDE.md).
- `preprod_fixture.py`: submits one fixture package to PREPROD and follows it to the end (`make preprod-fixture`); see [the PREPROD runbook](../docs/runbooks/preprod.md#run-the-acceptance-fixtures).
- `preprod_bootstrap.py`: publishes the workflow definitions inside the PREPROD api container, under a fixed preprod identity, because PREPROD has no OIDC owner (`make preprod-bootstrap`).
