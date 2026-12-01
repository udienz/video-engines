# compose

Local-first Docker Compose definitions for single-node deployment and development.

- `compose.dev.yaml`: development topology (PostgreSQL, Redis, API, Orchestrator, Worker Gateway, one dispatch agent, and the dev worker on `dev-node`). Ports bind to 127.0.0.1 only. Start it with `make up` from the repository root; see [docs/development.md](../../docs/development.md).
