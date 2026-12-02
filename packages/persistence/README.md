# persistence

PostgreSQL schema, Alembic migrations, and database helpers for the control plane (`ve_persistence`). Used by the API, Orchestrator, and Worker Gateway. Workers never import it: they reach state only through the Worker Gateway.

The table design and the rules the database enforces are described in [docs/architecture/data-model.md](../../docs/architecture/data-model.md).

## Modules

| Module | Purpose |
|---|---|
| `schema.py` | SQLAlchemy Core tables: the source for autogenerate |
| `migrations/` | Alembic environment and forward-only revisions |
| `migrate.py` | `python -m ve_persistence.migrate` with `upgrade`, `check`, `current`, or `revision` (no alembic.ini needed) |
| `readiness.py` | `/readyz` check that the database is at the code's migration head |
| `db.py` | Maps `postgresql://` URLs to the psycopg 3 driver |

## Commands

All commands read `VE_DATABASE_URL`.

```bash
make db-upgrade                        # apply all migrations
make db-check                          # fail if schema.py changed without a migration
make db-current                        # revision applied to the database
make db-revision MSG="add task notes"  # autogenerate a new migration
```

In the Compose dev topology the one-shot `migrate` service runs `upgrade` before the other services start.

## Adding a migration

1. Change `schema.py`.
2. Run `make db-revision MSG="..."` against a database at the current head, then review the generated file. Autogenerate does not see triggers, functions, or data changes: write those by hand with `op.execute`. It does not see a CHECK constraint added to a table that already exists either, and `migrate check` will not report it: add it with `op.create_check_constraint` and read the table back with `\d`. (Two CHECK constraints of `0013` were missing from the database for this reason until the squash.)
3. Never edit a migration that has been merged to `main`. Add a new one. One exception was made, once: before the first release, with the owner's agreement, the thirteen migrations written until then were squashed into `0001_initial_schema` (2026-12-02). Their numbers (`0001` to `0013`) appear in older issues, pull requests, and roadmap evidence. A database that was at one of those revisions is not upgraded by this code and must be created again. From the first release on, this exception does not apply.
4. Migrations are forward-only: `downgrade()` raises. A release rollback must not need a destructive downgrade.
5. Update [docs/architecture/data-model.md](../../docs/architecture/data-model.md) in the same pull request.
6. Run `make db-upgrade db-check` and the integration tests (`make test-integration`).

CI builds a clean database from all migrations and runs `migrate check`, so a model change without a migration fails the build.

## Readiness

Services report `dependency.schema_missing` when the database has no migration table, `dependency.schema_outdated` when it is behind the code, and `dependency.schema_unknown_revision` when it carries a revision this code does not know (usually a newer release). In all three cases `/readyz` returns 503.
