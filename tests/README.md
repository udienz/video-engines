# Tests

- [`unit/`](unit/): isolated domain logic
- `contract/`: every contract fixture gets the same verdict from its JSON Schema and its Pydantic model (see [packages/contracts](../packages/contracts/README.md))
- `integration/`: service, database, and adapter interactions against real PostgreSQL and Redis; database tests create and drop their own database (see [docs/development.md](../docs/development.md))
- `e2e/`: critical user workflows

Keep tests aligned with architecture boundaries.
Follow the mandatory test governance in [CLAUDE.md](../CLAUDE.md#test-governance-mandatory-2026-12-30).
PR CI reports changes to Python test modules and definitions plus advisory duplicate/marker signals.
Report test impact and independent review in the PR; the report does not replace behavioral checks.
