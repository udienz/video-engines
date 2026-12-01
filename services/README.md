# Services

Control Plane services live here. Services should have explicit ownership, API boundaries, health checks, and observable failure modes.

## Contents

- [`api/`](api/): application API boundary.
- [`orchestrator/`](orchestrator/): workflow and task lifecycle, scheduling, recovery.
- [`node-manager/`](node-manager/): node inventory, health, and capabilities.
- [`worker-gateway/`](worker-gateway/): authenticated worker boundary.

How to run them locally: [docs/development.md](../docs/development.md).
