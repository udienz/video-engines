# caddy

Ingress configuration.

- `Caddyfile`: the production and development ingress (dashboard, API under `/api`, LAN HTTPS with Caddy's internal CA). Decision: [MVP LAN Ingress](../../docs/decisions/mvp-lan-ingress.md); see [Ingress](../../docs/architecture/ingress.md).
- `Caddyfile.visual-lab`: the ingress of the [Visual Lab](../../docs/runbooks/visual-lab.md) stack.
