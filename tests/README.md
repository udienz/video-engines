# Tests

- [`unit/`](unit/): isolated domain logic
- `contract/`: every contract fixture gets the same verdict from its JSON Schema and its Pydantic model (see [packages/contracts](../packages/contracts/README.md))
- `integration/`: service, database, and adapter interactions against real PostgreSQL and Redis; database tests create and drop their own database (see [docs/development.md](../docs/development.md))
- `e2e/`: critical user workflows

Keep tests aligned with architecture boundaries.