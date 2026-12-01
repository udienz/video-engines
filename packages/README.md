# Packages

Reusable contracts and libraries shared across services and workers. Each package needs a clear owner and dependency boundary.

## Contents

- [`shared/`](shared/): configuration, logging, errors, health checks, service app factory.
- [`contracts/`](contracts/): versioned contracts (JSON Schema 2020-12 and Pydantic models).
- [`persistence/`](persistence/): PostgreSQL schema, migrations, and readiness check.
- [`artifact-storage/`](artifact-storage/): provider-neutral artifact manager and adapters.
