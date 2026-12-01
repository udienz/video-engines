# MVP Observability

- Status: Accepted
- Decision date: 2026-12-01
- Scope: Operational signals; the metrics interface now, the stack later
- Issues: decided in #53; implemented in #70
- Applies: Implementation Guide, section 8 (observability requirements)

## Decision

We decided to split the question.

1. **Interface, now.** Every service exposes Prometheus-format metrics at `/metrics`, from the shared service factory. The endpoint is served on the internal network only, not through the ingress. No new service runs.
2. **Stack, later.** What collects and shows the metrics is decided after Milestone 4, when the real list of signals exists. At the end of M4 we open a decision issue with a concrete proposal that automates provisioning of dashboards and alerts from files in the repository.

The signals to expose as each part lands: queue age, eligible-but-undispatched tasks, lease expiry, retries, HOLD, worker capacity, artifact promotion failures, and projection and reconciliation drift.

## Alternatives we rejected for now

- **Prometheus and Grafana as a Compose profile today**: fully automatable, but it uses memory on a shared machine before we know what to show.
- **Only our own dashboard**: signals that are not stored in PostgreSQL would have no history.

## Consequences

- Milestone 4 is not blocked.
- The metrics format is a standard, so the later stack choice does not change the services.
