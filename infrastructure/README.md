# Infrastructure

Deployment and operations assets. Keep secrets external and document network exposure, backup, restore, and maintenance procedures.

## Dashboard network exposure

- Trusted LAN clients use the dashboard's internal address directly; restrict this route to an explicitly defined trusted subnet/VLAN using firewall rules.
- Remote clients use Cloudflare Tunnel and Cloudflare Access Free with Google OIDC.
- Do not create public WAN port-forwarding rules to the dashboard or API origin.
- Authentication is required on both paths. LAN membership alone is not authorization; define and test the local identity/authentication boundary before enabling the LAN-direct route.
- See [MVP Identity and Access Model](../docs/decisions/mvp-identity-access-model.md).
