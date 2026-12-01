# HTTPS Ingress

- Status: Implemented in Milestone 5
- Code: [`infrastructure/caddy/Caddyfile`](../../infrastructure/caddy/Caddyfile), the `ingress` and `tunnel` services in [`compose.dev.yaml`](../../infrastructure/compose/compose.dev.yaml), [`scripts/export_ingress_ca.py`](../../scripts/export_ingress_ca.py)
- Decision: [MVP LAN Ingress](../decisions/mvp-lan-ingress.md); [MVP Identity and Access Model](../decisions/mvp-identity-access-model.md)

Caddy is the one HTTPS entry in front of the API and the Worker Gateway. The dashboard joins it in Milestone 7. Caddy issues and renews its certificates from its own internal CA, so nothing depends on public DNS or on a Cloudflare token.

## Routes

| Path | Goes to |
|---|---|
| `/api/*` | the API, with the `/api` prefix removed |
| `/gateway/*` | the Worker Gateway, with the `/gateway` prefix removed |
| any path containing a `metrics` segment | refused with 404, in any case and under any prefix |
| everything else | 404 |

`/metrics` is for an internal scraper. The refusal is a `handle` block written before the proxy blocks, because Caddy runs `handle` blocks in the order written and a bare `respond` would run after the proxy and let `/api/metrics` through. The tests request the metrics path in nine spellings (case, percent-encoding, double slash, dot segments) and check that no upstream saw it.

Workers on other machines reach the Gateway at `https://<ingress address>/gateway`. Workers on the same Compose network keep using `http://worker-gateway:8100` on the `workers` network.

## Addresses and certificates

The site address is a bare IP address by default (`VE_INGRESS_ADDRESS`, default `127.0.0.1`), so nothing depends on LAN DNS. A hostname works the same way. A client that opens `https://<ip>/` sends no server name, and Docker's port mapping hides the address it dialed, so the Caddyfile sets `default_sni` to the site address. Without it the handshake to a bare IP address fails. Issuance for an IP address was verified on a running ingress, and the test suite checks the handshake and hostname verification against `127.0.0.1`.

The ingress listens on `127.0.0.1:8443` by default. To serve the LAN, set `VE_INGRESS_BIND` and `VE_INGRESS_ADDRESS` in `.env` to the host's LAN address and run `make up`.

## Trusting the root certificate

A device trusts the ingress once it trusts Caddy's root, one step per device:

```bash
make ingress-ca        # writes secrets/video-engines-root.crt, prints its fingerprint and the steps
```

The output has install commands for Debian and Ubuntu, macOS, Windows, iPhone, Android, and Firefox. Compare the fingerprint on the device with the printed one before trusting the file. The root certificate is public; its key stays in the `caddy-data` volume. Keep that volume: a new one means a new root and every device must trust it again.

## Remote path

`docker compose --profile remote up` also starts the Cloudflare Tunnel connector. It needs the tunnel token in `secrets/cloudflare_tunnel_token` (`make secrets SECRETS_ARGS=--external` prompts for it). In the Cloudflare dashboard, point the tunnel's public hostname at `https://ingress:8444` and turn on "No TLS Verify": that private listener marks remote requests before forwarding them to the API, and browsers see Cloudflare's own certificate. The listener holds a certificate for `ingress` only, the server name `cloudflared` sends by default, so leave "Origin Server Name" empty and do not match the SNI to the host header. The LAN listener uses the separate host port and strips any client-supplied remote marker. Cloudflare Access in front of the hostname is the owner's setup. The connector image reads the token from the secret file into its own process, so the token is not in `docker inspect`. We did not run the tunnel in Milestone 5: it needs a token we do not have. The configuration is validated and the image builds.

Authentication stays mandatory on both paths. The ingress terminates TLS; it does not authenticate anyone (login arrives with issue #44).
