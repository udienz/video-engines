# Scripts

Repeatable development, validation, maintenance, and migration helpers. Document usage and make destructive behavior explicit.

## Contents

- `ci_changes.py`: decides whether a change needs the full CI or only the documentation check; used by `.github/workflows/ci.yml`. The rule and its limits are described in [docs/development.md](../docs/development.md#ci).
- `check_docs.py`: documentation check (broken links, orphans, archive leaks). Run with `make docs-check`; see the documentation rules in [CLAUDE.md](../CLAUDE.md).
