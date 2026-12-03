# Configuration

Safe defaults, examples, and schemas only. Never commit real credentials, tokens, private keys, or production environment files.

- `workflows/`: production workflow definitions, published with `make publish-workflow` ([runbook](../docs/runbooks/production-intake.md)): [`production-master.json`](workflows/production-master.json) and [`production-render.json`](workflows/production-render.json).
- `.env.example`: placeholder settings for local development. `make env` copies it to `.env` at the repository root (ignored by Git). See [docs/development.md](../docs/development.md).