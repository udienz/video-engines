# MVP LAN Ingress

- Status: Accepted
- Decision date: 2026-12-01
- Scope: HTTPS for LAN access to the API, Worker Gateway, and later the dashboard
- Issues: decided in #52; implemented in #67 (see [HTTPS Ingress](../architecture/ingress.md))
- Refines: [MVP Identity and Access Model](mvp-identity-access-model.md)

## Context

The session decision (D6) uses an HTTP-only `Secure` cookie, and browsers send `Secure` cookies only over HTTPS. The identity decision already says LAN clients reach the application directly, without Cloudflare, and that the remote path uses Cloudflare Tunnel and Access. Workers on other nodes also call the Worker Gateway over the LAN.

## Decision

We chose **Caddy in the Compose topology with its internal certificate authority**.

- Caddy sits in front of the API and the Worker Gateway, and in front of the dashboard from Milestone 7.
- Certificates are issued and renewed automatically. No Cloudflare token and no public DNS entry are involved.
- The default site address is the host's IP address, so nothing depends on LAN DNS. A hostname can be set in configuration. Issuance for a bare IP address is verified during implementation (#67); if it fails, we fall back to a hostname and record the change here.
- Trusting the CA is one step per device. A script exports the root certificate and prints the steps for each platform.
- The remote path does not change: Cloudflare Tunnel points at the same proxy.
- Authentication stays mandatory on both paths, as before.

## Alternatives we rejected

- **nginx and certbot with the Cloudflare DNS challenge**: certificates trusted everywhere, but needs a Cloudflare token with DNS edit rights on the host and puts the LAN IP into public DNS.
- **Everything through Cloudflare Tunnel**: one path and no local certificates, but it reverses the accepted decision that LAN access is direct, and LAN traffic would leave the network.
- **Plain HTTP on the LAN**: breaks the `Secure` cookie.

## Consequences

- No extra credential to store or rotate for TLS.
- Each device needs the root certificate once. Devices that cannot install one (guests) cannot use the LAN path and use the remote path.
