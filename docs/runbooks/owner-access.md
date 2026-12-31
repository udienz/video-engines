# Configure owner access

This runbook configures the two separate authentik clients required by [MVP Identity and Access Model](../decisions/mvp-identity-access-model.md). Do not use either client's credentials for the other integration.

## Authentik applications

Create two **confidential OIDC clients** at the existing `auth.udienz.web.id` authentik instance and use the existing Google source as the upstream sign-in method.

1. **Video Engines API**: enable Authorization Code, require PKCE with `S256`, and register both exact callback URIs: `VE_OIDC_REDIRECT_URI` for the public dashboard host and `VE_OIDC_LAN_REDIRECT_URI` for the internal LAN host. Both end in `/api/v1/owner/callback`; Caddy removes the `/api` prefix before forwarding to the API. Allow the `openid` and `profile` scopes: the API asks for both and reads the owner's `name` from the ID token. If authentik does not offer `profile` for this client, sign-in still works and the dashboard shows `VE_OWNER_DISPLAY_NAME`. Authenticate the token exchange with HTTP Basic. Store the client ID and secret in the API's secret store.
2. **Cloudflare Access**: configure Cloudflare Zero Trust to use the same authentik issuer as a separate OIDC identity provider. Register the exact callback URI shown by the Cloudflare dashboard. Store this second client secret only in Cloudflare.

The API owner allowlist is the authentik user's stable `sub`, never the email address. Obtain it from a verified ID token or the authentik user record, confirm the value belongs to the intended operator, then set `VE_OWNER_SUBJECT`. No real subject or credential belongs in this repository.

## API configuration

Set the owner and OIDC values together or leave all unset. The two Cloudflare Access values are a pair: set both, or leave both unset, which refuses every request on the remote listener (used by the [temporary VPS deployment](temporary-vps.md)):

| Variable | Value |
|---|---|
| `VE_OWNER_SUBJECT` | Exact configured owner's OIDC `sub` |
| `VE_OWNER_DISPLAY_NAME` | Optional. The name the dashboard shows when authentik gave none at sign-in (default `Pemilik`). A session made before the update keeps showing it until the owner signs in again |
| `VE_OIDC_ISSUER` | Exact authentik issuer URL |
| `VE_OIDC_CLIENT_ID` | Video Engines client ID |
| `VE_OIDC_CLIENT_SECRET` | Video Engines client secret |
| `VE_OIDC_REDIRECT_URI` | Exact callback URL registered in authentik |
| `VE_OIDC_LAN_REDIRECT_URI` | Exact internal LAN callback URL registered in authentik |
| `VE_OWNER_PUBLIC_ORIGIN` | Browser-visible origin, including scheme and port if non-default |
| `VE_CLOUDFLARE_ACCESS_ISSUER` | `https://<team-name>.cloudflareaccess.com` |
| `VE_CLOUDFLARE_ACCESS_AUDIENCE` | Access application's audience tag |

An incomplete OIDC configuration, or only one Access value, prevents startup. `VE_OWNER_SESSION_SECONDS` defaults to 28,800 seconds (8 hours), and is capped at 86,400. The owner can change the length in Pengaturan, Sistem (4, 8, 12 or 24 hours); that choice wins for the next login. Apply the migrations before starting the API (`0006` creates the session tables, `0009` adds the owner's name to them). Keep the dashboard origin behind the trusted LAN firewall and Cloudflare Tunnel; do not expose the origin directly to the Internet. Remote ingress must validate/inject `Cf-Access-Jwt-Assertion`; direct LAN requests do not carry this assertion but still require the API session.

In Compose, keep the client secret in the external file `oidc_client_secret` under the secrets directory; do not export `VE_OIDC_CLIENT_SECRET`. `make` includes the optional owner-auth Compose overlay only when that file exists. For example, on the host run `sudo make secrets SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= SECRETS_ARGS=--external` and enter only the Video Engines API client secret at the prompt. Set the other values in the host's untracked `.env`, set `SECRETS_DIR=/etc/video-engines/secrets` for Compose commands, then run `make compose-config` and `make up`.

## Verify both paths on the host

1. Confirm that both clients have distinct IDs and secrets and the exact callback URI is registered. Confirm the expected owner `sub` independently.
2. Start the API with all environment values above and the current schema. Confirm incomplete configuration causes startup failure.
3. From a trusted LAN browser, open `https://<lan-host>:8443/api/v1/owner/login`, complete authentik sign-in, and confirm the callback ends on the dashboard at `/`, where `/api/v1/owner/session` now answers 200. Repeat from outside the LAN through Cloudflare Access at `https://<public-host>/api/v1/owner/login` and confirm Access and application login both succeed.
4. Confirm an unauthenticated `POST /api/v1/owner/workflows` with a valid JSON body is rejected with 401. The collection has no GET endpoint, so `GET /api/v1/owner/workflows` returns 405 before authentication is checked. Also confirm a wrong-sub account cannot create a session and a request to the origin from the public Internet cannot bypass Access.

The LAN and remote sign-ins, both Authentik client registrations, the production owner `sub`, firewall/Tunnel routing, and public-origin bypass check are host-only evidence. They are not proven by CI and do not close issue #44 until recorded after deployment.
