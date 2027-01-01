# networking

Internal DNS, reverse proxy, Cloudflare Tunnel/Access and firewall boundaries. Never expose DB, Redis or worker internals publicly.


- [`nginx-owner-api.conf.example`](nginx-owner-api.conf.example): the temporary VPS site that publishes only the owner API.
- [`nginx-intake.conf.example`](nginx-intake.conf.example): opt-in snippet that also forwards intake and asset upload.
