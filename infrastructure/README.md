# Infrastructure

Deployment and operations assets. Keep secrets external and document network exposure, backup, restore, and maintenance procedures.

## Dashboard network exposure

- Trusted LAN clients use the dashboard's internal address directly; restrict this route to an explicitly defined trusted subnet/VLAN using firewall rules.
- Remote clients use Cloudflare Tunnel and Cloudflare Access Free, configured with the existing `udienz/auth` authentik OIDC provider.
- The Video Engines application uses a separate OIDC client registered in authentik for both LAN and remote application sessions.
- Register a distinct OIDC client in authentik for Cloudflare Access; never reuse the Video Engines application's client secret.
- Do not create public WAN port-forwarding rules to the dashboard or API origin.
- Authentication is required on both paths through the existing authentik service. LAN membership alone is not authorization. Remote access additionally passes Cloudflare Access; the app's own OIDC session remains required.
- See [MVP Identity and Access Model](../docs/decisions/mvp-identity-access-model.md) and [udienz/auth](https://github.com/udienz/auth).

## Artifact storage and backup

- NAS is the durable shared repository for persisted production artifacts; local SSD is used for per-node workspace, cache, and scratch.
- Google Drive is the off-site backup/archive destination, not a live render filesystem.
- PostgreSQL stores operational metadata and artifact references, not media bytes.
- Keep NAS services private to the trusted homelab network. Backups must be independently recoverable and restore-tested.
- See [MVP Storage Model](../docs/decisions/mvp-storage-model.md).

## Task queue infrastructure

- Run Redis as an internal-only service for the Dramatiq broker; do not expose it to the public internet.
- Dramatiq workers consume dispatched tasks; PostgreSQL remains the authoritative task/workflow ledger.
- Redis persistence is useful for broker recovery but does not replace PostgreSQL-backed reconciliation and task recovery.
- Keep broker credentials and connection settings in deployment secrets/configuration, never in Git.
- See [MVP Job Queue and Task Dispatch](../docs/decisions/mvp-job-queue.md).
