# Set up TikTok publishing through Zernio

For the owner, once. Design: [Publishing Adapters](../architecture/publishing-adapters.md) and the frozen [Zernio TikTok contract v1](../architecture/zernio-tiktok-contract-v1.md).

TikTok publishing uses the Zernio API v2 SDK against Zernio profile and account bindings. The old native TikTok provider is disabled by owner decision (`DISABLED_BY_OWNER`): its snapshots are ignored and it never creates a post. All Zernio work in this repository has been tested against local fakes and an isolated database only. No live Zernio call, TikTok authorization, or live upload has been run.

Never put the Zernio API key, a token, or a TikTok secret in chat, an issue, or a repository file. Enter the API key only in the dashboard.

## 1. Zernio account and API key

1. Use a Zernio account that can manage the workspace and the TikTok account or accounts you own.
2. In Zernio, create an API key. The key is write-only in Studio: after saving, Studio reports only whether a key is configured and when it was stored. It is encrypted in the vault and never returned, logged, or read from an environment variable.
3. Decide which brands share the TikTok account. One TikTok account can serve both destinations, or give each destination its own account; Zernio bindings are per destination. A changed account, profile, or binding stops old approvals from sending.

## 2. Turn on the automatic sender

In Studio settings the managed setting `publish.tiktok.zernio.enabled` is a server-validated boolean and defaults to `false`. Create or update it through the settings UI or owner API; no environment variable (`ZERNIO_API_KEY`, `LATE_API_KEY`, or any other) is a fallback for the key or this flag. New automatic TikTok sends are blocked until the flag is explicitly `true`. Turning it off stops new sends and read-only status checks continue. `VE_PUBLISHING_ENABLED=false` blocks all external publishing calls.

## 3. Connect TikTok in Studio

Settings → Publishing → TikTok (Zernio):

1. Save the Zernio API key. Studio never shows it again; replace or delete it from the same page.
2. Press **Periksa** (check). This is a read-only call to Zernio: it lists profiles, accounts, and publishing limits, and never creates a profile or post. Pick an existing profile or, as an explicit action, create one. Pressing create again reuses the same idempotency key and does not create a duplicate profile.
3. Pick the TikTok account for the destination and save the binding. Studio rechecks the profile, account, and platform through read-only calls before saving; an account already bound to another destination or brand is refused.
4. Press **Sambungkan** (connect). Studio asks Zernio for an authorization URL, accepts only an HTTPS redirect, opens it, and waits. After you finish TikTok authorization in Zernio, Zernio returns to the Studio callback. The server verifies the transaction, session, owner, state, and connection, stores the connection against the destination, and redirects to a clean Studio URL with no query parameters.
5. If the callback was interrupted or Zernio asks you to choose an account explicitly, press **Periksa lagi** (recheck) on the same page. Recheck only refreshes stored state; it never creates a new connection. Reconnect from the same page when a connection is disconnected or a binding changed.

The OAuth flow stores no TikTok token in the browser. The Zernio API key and connection are used server-side only. Login never publishes a video.

## 4. Approve and publish

TikTok appears as a target in the normal review plan (`GET /v1/owner/publication-plan`, `POST /v1/owner/publication-approvals`) with a target plan (mode `public` or `draft`, artifact hash, caption, disclosure flags, cover offset, schedule, snapshot version). The server recomputes the plan and snapshot version; a changed file, account, binding, or target returns `409` (`approval.stale` or `approval.plan_changed`). Bad input returns `422` with the field and action.

Only ready targets are created, all or nothing. After the approval commits, a TikTok failure never undoes YouTube or Instagram; each destination advances on its own. Publishing `draft` mode sends a TikTok draft and is not a public post. Public mode must read as public on the approval screen.

A send pass rechecks the snapshot, artifact hash, destination, account, binding, provider, manual-export block, and disclosure before using a stored Zernio key. It uploads the MP4 directly to Zernio with hash verification, then creates one post with an idempotency key and polls the job and post until published. Zernio is the only TikTok path: the worker never uses the native TikTok API, MCP, or a REST fallback.

## 5. Recovery

| Situation | What you see | What to do |
|---|---|---|
| A request outcome is unknown (timeout, crash after the one create request, or `zernio.outcome_unknown`) | TikTok attempt stays `UNCERTAIN`; no automatic second post is sent | Wait for the engine's status check; if it stays uncertain, inspect the post in Zernio and resolve it there. Do not create a replacement from Studio. |
| Create returns `409`, `in_flight`, `post_pending`, or `duplicate_content` | Engine records `zernio.in_flight`, `zernio.conflict`, or reconciles an existing Zernio post; it does not send a second create | Let reconciliation finish. If Zernio names the existing post, the attempt adopts it; otherwise check Zernio for the pending post. |
| `401` / `zernio.unauthorized` | Key rejected or connection no longer valid; check and connect actions report authorization failure | Replace the Zernio API key in Studio settings, or reconnect TikTok from the destination. Readiness clears only after a read-only check succeeds. |
| `403` / `zernio.forbidden` / `zernio.create_refused` | The key lacks permission, or Zernio permanently refused the post (for example account restrictions). Publishing cannot retry this as a permission grant | Check the key's permissions and the TikTok account status in Zernio. Fix the cause in Zernio, then use a fresh approval; do not edit the attempt state by hand. |
| `402` / `zernio.payment_required` | Zernio billing or quota blocks the call; no automatic retry | Fix billing or plan in Zernio, then retry from a new review approval. |
| Provider, profile, account, or binding changed (`zernio.provider_changed`, `zernio.binding_changed`, `publish.account_changed`) | Old approval is refused before upload or create | Review the destination again in Studio and create a new approval. Old approvals are not silently reused. |
| Engine crashes or restarts mid-upload or mid-post | Work resumes from the database on the next pass; a completed upload or created post is reused | Restart normally. Do not delete rows or start a second approval; the next pass continues the existing publication. |
| You exported manually from Studio (`tiktok.manual_export`) | Automatic sending is blocked while manual export awaits confirmation, and after confirmation blocks API resend for that account and video | Confirm or discard the manual export in the normal Studio flow. Do not approve a duplicate API send. |
| `publish.tiktok.zernio.enabled` is off | New TikTok sends are blocked with a clear readiness reason; read-only reconciliation continues | Turn the setting on in Studio only when you are ready to send. |
| Connection disconnects or requires account selection | Studio shows the stored status and asks for reconnect or recheck | Reconnect or recheck from the destination. Do not paste tokens anywhere else. |

## 6. Upgrade and rollback

Migration `0046_zernio_provider` adds Zernio tables and provider triggers. Downgrade refuses while any Zernio binding, OAuth flow, credential, upload, snapshot, or attempt exists, because dropping those tables loses bindings and state. Remove Zernio data only through an approved operational procedure, never by editing production rows.

This runbook describes the built and locally tested path only. Live Zernio workspace behavior, TikTok authorization, and real uploads remain unverified until a live test is authorized.
