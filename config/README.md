# Configuration

Safe defaults, examples, and schemas only. Never commit real credentials, tokens, private keys, or production environment files.

- `workflows/`: production workflow definitions, published by the API on a new installation and with `make publish-workflow` for a newer version ([runbook](../docs/runbooks/production-intake.md)): [`production-master.json`](workflows/production-master.json) and [`production-render.json`](workflows/production-render.json).
- `.env.example`: placeholder settings for local development. `make env` copies it to `.env` at the repository root (ignored by Git). See [docs/development.md](../docs/development.md).
- `.env.preprod.example`: the acceptance copy of the platform, started by `make preprod-up` ([runbook](../docs/runbooks/preprod.md)).
- `.env.visual-lab.example`: the persistent PREPROD copy, started by `make visual-lab-up` ([runbook](../docs/runbooks/visual-lab.md)).