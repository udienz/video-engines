# MVP Studio Module

- Status: Accepted
- Decision date: 2026-12-11
- Scope: Where editorial records live for newly created Videos, and how Videos are created
- Decisions: ST1, ST5, ST8, ST9 in the claude-project `KEPUTUSAN.md`
- Design: Video Production Studio design (claude-project, `docs/superpowers/specs/2026-12-11-video-production-studio-design.md`)

## Decision

We chose one entry point for creating videos, the Studio, inside this repository.

- All video creation goes through the Studio. People use the dashboard; the scheduler and agents use the same Studio API. Agents do not create or change production records through GitHub.
- PostgreSQL is the source of truth for editorial and production records of Videos with `owner = studio`. Git keeps editorial configuration (brand, rules, taxonomy, presets, prompts, skills, schemas) and the history of older Videos.
- No new repository. The Studio is the `ve_api.studio` subpackage of the modular monolith and uses the same PostgreSQL. Skills and editorial tooling stay in `video-editorial`.
- AI editorial steps (research, script, storyboard, assets, package) run as Claude Code sessions (`claude -p`) that act as Studio clients. A non-AI runner claims tasks and holds the Studio token; the session holds no credential.
- Same stack as the engine: Python 3.13, FastAPI, uv, SQLAlchemy Core with Alembic, and the existing React dashboard.

## What changes

- The rule "do not create a parallel editorial catalog" now reads: the Studio catalog is the only catalog for `owner = studio` Videos, the Git catalog only for `owner = git` Videos, never both for one Video.
- Intake is not changed. The Studio calls `ve_api.intake.submit()` in process with the actor `system:studio`. The inventory gets a producer `studio`.
- Videos with `owner = git` keep the scheduler, pull request, and sender path until it is retired in the last Studio shot.

## Consequences

- HTTP behaviour of intake and asset upload must not change; the existing contract tests guard it.
- Editorial queue tables are separate from engine `task_instance`; fencing follows the worker gateway.
- Work is tracked in the Studio milestone, shot by shot.
