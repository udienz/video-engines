# Authentication and accounts

- Status: Implemented for issue [#471](https://github.com/udienz/video-engines/issues/471) (E-AUTH)
- Code: [`ve_api.owner_auth`](../../services/api/src/ve_api/owner_auth.py), [`ve_api.users`](../../services/api/src/ve_api/users.py), [`ve_api.auth_routes`](../../services/api/src/ve_api/auth_routes.py), [`ve_api.bootstrap`](../../services/api/src/ve_api/bootstrap.py)
- Routes: [Owner API](../architecture/owner-api.md)

A deployment accepts one or both sign-in methods. The server owns the state, the dashboard only
renders what `GET /v1/owner/environment` reports.

| Stored password flag | OIDC configured | Mode |
|---|---|---|
| absent or `false` | no | `unconfigured`: every owner route answers `503 auth.not_configured` until the host bootstrap runs |
| `false` | yes | `oidc`: the pre-existing deployment, unchanged |
| `true` | no | `password` |
| `true` | yes | `password_oidc` |

OIDC is configured by the environment (`VE_OIDC_*`); the password flag lives in `app_setting`
under `auth.password_enabled`. Nothing is enabled implicitly: a missing row means off, and no
password is generated automatically.

## Bootstrap and recovery (host only)

Run these from the host that owns the deployment.

```bash
python -m ve_api.bootstrap link                  # one-time link: create the first owner in the browser
python -m ve_api.bootstrap init                  # first owner, password accounts enabled
python -m ve_api.bootstrap recover --login owner # reset after a lockout
```

- `make up` runs `link` by itself while no account exists; `make setup-link` makes a new one
  (production: `make setup-link-production SETUP_ORIGIN=https://<dashboard address>`). The page `#/mulai` sends the token to
  `POST /v1/setup/owner`, which creates the account and signs it in. The token is random, works
  once, ends after an hour or when a newer link is made, and only its SHA-256 is stored. Wrong, used and
  expired tokens all answer `403 auth.setup_link_invalid`; once an account exists the route answers
  `409 auth.setup_closed` for good. Without access to the host nobody can create the first owner.
- For `init` and `recover` the passphrase comes from an interactive prompt or `--secret-file` (mode 0600), never from an
  argument or a log.
- All of them take a transaction-scoped advisory lock, so two runs cannot interleave.
- `init` refuses to run once any local account exists. `recover` recreates or resets that login,
  forces it to an active owner, enables the password method, and ends every password session.
- Every change writes an audit event (`auth.setup_link_issued`, `auth.bootstrap_completed`, `auth.owner_recovered`).

Passwords are hashed with Argon2id. A local password must be at least 15 characters, must not
equal the login or the display name, and is checked again on rehash. Failures answer
`401 auth.invalid_credentials` without revealing whether the account exists; attempts are rate
limited per source and per account.

## Roles

| Role | Can |
|---|---|
| `owner` | Everything, including user management, destination credentials, approvals and publications |
| `operator` | The owner's operational routes, not user management, credentials or publication approval |
| `viewer` | Read-only; every write is refused with `403 auth.forbidden` |
| `test` | Read-only, PREPROD only, always with an expiry. Refused on a production deployment |

At least one active owner must remain: demoting or disabling the last one answers
`409 user.last_owner`. Ownership transfer needs a recently authenticated owner and a target that
has signed in at least once (`user.transfer_target_unproven`).

## OIDC identities and invitations

An OIDC identity is bound by the validated issuer and subject, never by email alone. A valid
token for an unknown or disabled identity is refused (`auth.user_not_member`,
`auth.user_not_active`).

An invitation pins the issuer and a lowercased verified email, expires, and is consumed by
`DELETE ... RETURNING` inside the real login, so it is single-use and cannot be moved to another
identity. The user row appears only after the invited account signs in.

The identity provider must return `email` and `email_verified` in the ID token for the requested
`email` scope; an identity whose email is absent or unverified cannot redeem an invitation and is
refused with `auth.user_not_member`. In authentik, the provider only has this when it carries an
`email` scope mapping that marks verified addresses: the built-in `OpenID 'email'` mapping always
returns `email_verified: False`, so the deployment uses the site mapping
`udienz: OpenID email (verified when from Google)` instead. A provider without that mapping
breaks invitations even though existing members can still sign in.

## Sessions

Sessions stay server-side (`owner_session`) with an HttpOnly cookie and a CSRF token. Each row
records the method (`oidc` or `password`) and when the identity was last proven (`auth_at`).

- Disabling the password method requires an owner who signed in through OIDC within
  `RECENT_AUTH_SECONDS` (300). It ends every password session at that moment, and the server
  refuses password logins and password sessions afterwards even if the dashboard is bypassed.
- A password session is rejected on every request once the method is off
  (`auth.password_disabled`).
- Resetting a password, changing a role or status, and ending sessions remove that account's
  sessions. `test` memberships stop working at `expires_at` and on production.

## Routes

| Route | Does |
|---|---|
| `GET /v1/owner/environment` | Public. Mode, enabled methods, session length, whether this is production |
| `POST /v1/owner/login/password` | Sign in a local account. Sets the session and CSRF cookies |
| `GET /v1/owner/auth` | The auth state, password user count, policy bounds and recent-auth window (owner) |
| `POST /v1/owner/auth/password` | Turn the password method on or off (owner; the owner may not turn off the last method) |
| `GET /v1/owner/users`, `POST /v1/owner/users`, `PATCH /v1/owner/users/{subject}` | List, create a local account, change role, status or display name |
| `POST /v1/owner/users/{subject}/reset-password`, `POST .../sessions/revoke` | Set a new passphrase (ends that account's sessions) or end its sessions |
| `GET`/`POST /v1/owner/users/invitations`, `DELETE /v1/owner/users/invitations/{id}` | Pending OIDC invitations, create one, revoke one |
| `POST /v1/owner/users/transfer-owner` | Hand ownership to a proven, active account (recent auth) |

## Dashboard

Settings has **Keamanan** (the current mode, the password switch, the policy bounds, and the
bootstrap state) and **Pengguna** (accounts, roles, statuses, invitations, passphrase reset, and
session revocation). The sign-in screen shows the password form, the OIDC button, or both, exactly
as the server reports them. The account menu shows the signed-in role.
