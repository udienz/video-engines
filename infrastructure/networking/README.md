# networking

Internal DNS, reverse proxy, Cloudflare Tunnel/Access and firewall boundaries. Never expose DB, Redis or worker internals publicly.

- [`nginx-owner-api.conf.example`](nginx-owner-api.conf.example): the [temporary VPS](../../docs/runbooks/temporary-vps.md) site that publishes only the owner API.
