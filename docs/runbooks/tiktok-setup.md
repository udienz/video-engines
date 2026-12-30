# Set up TikTok publishing through Zernio

For the owner, once. Design: [Publishing Adapters](../architecture/publishing-adapters.md) and the frozen [Zernio TikTok contract v1](../architecture/zernio-tiktok-contract-v1.md).

TikTok publishing uses the Zernio API v2 SDK against Zernio profile and account bindings. The old native TikTok provider is disabled by owner decision (`DISABLED_BY_OWNER`): its snapshots are ignored and it never creates a post. All Zernio work in this repository has been tested against local fakes and an isolated database only. No live Zernio call, TikTok authorization, or live upload has been run.

Never put the Zernio API key, a token, or a TikTok secret in chat, an issue, or a repository file. Enter the API key only in the dashboard.

## 1. Zernio account and API key

1. Use a Zernio account that can manage the workspace and the TikTok account or accounts you own.
2. In Zernio, create an API key. The key is write-only in Studio: after saving, Studio reports only whether a key is configured and when it was stored. It is encrypted in the vault and never returned, logged, or read from an environment variable.
3. Use one enabled TikTok destination for science and storytelling. Bind its verified Zernio account once. Review routes both brands to that destination while preserving each video's original brand. Other platforms keep separate brand destinations.

## 2. Prepare the sender during setup

Prepare one TikTok destination for both brands (science and storytelling). A new TikTok destination is enabled when it is created; one that was turned off stays off, also after another account is bound to it. There is no separate TikTok sending flag: once the Zernio API key is stored and the destination has a valid Zernio binding and connection, a public TikTok target can be approved and sent like any other destination. The Zernio API key is still write-only and there is no environment variable (`ZERNIO_API_KEY`, `LATE_API_KEY`, or any other) fallback. `VE_PUBLISHING_ENABLED=false` blocks all external publishing calls. Only approve and publish a TikTok target when you are ready to send it.

## 3. Connect TikTok in Studio

Studio shows no direct (native) TikTok login, setting or credential; Zernio is the only TikTok connection it offers.

Settings → Publishing → TikTok (Zernio):

1. Save the Zernio API key. Studio never shows it again; replace or delete it from the same page.
2. Press **Periksa** (check). This is a read-only call to Zernio: it lists profiles, accounts, and publishing limits, and never creates a profile or post. Pick an existing profile or, as an explicit action, create one. Pressing create again reuses the same idempotency key and does not create a duplicate profile.
3. If the chosen profile has no connected TikTok account yet, press **Sambungkan TikTok** (connect) with that `profile_id`. Studio asks Zernio for an authorization URL, accepts only an HTTPS redirect, opens it, and waits. After you finish TikTok authorization in Zernio, Zernio returns to the public Studio callback `/api/v1/owner/zernio/oauth/callback`. The server verifies the transaction, session, owner, state, and connection, then redirects to a clean Studio URL with no query parameters. The callback itself does not save the destination binding.
4. Press **Periksa lagi** (recheck) on the same page to refresh the stored connection state. Recheck only refreshes stored state; it never creates a new connection. When the account is shown as connected and valid, press **Gunakan akun ini** (use this account) to save the binding. Studio rechecks the profile, account, and platform through read-only calls before saving; an account already bound to another destination or brand is refused.
5. If the chosen profile already has a connected, valid TikTok account, choose that account and save the binding directly without starting OAuth. Reconnect from the same page when a connection is disconnected or a binding changed.

The OAuth flow stores no TikTok token in the browser. The Zernio API key and connection are used server-side only. Login never publishes a video.

## 4. Approve and publish

TikTok appears as a target in the normal review plan (`GET /v1/owner/publication-plan`, `POST /v1/owner/publication-approvals`) with a target plan (mode `public`, artifact hash, caption, disclosure flags, cover offset, schedule, snapshot version). Zernio TikTok publishing supports only `public`; `draft` is refused by the server (`tiktok.plan_incomplete`). If the connected TikTok account does not support public posts, Studio shows the reason and blocks sending; it never offers a draft and never converts a draft to public. The server recomputes the plan and snapshot version; a changed file, account, binding, or target returns `409` (`approval.stale` or `approval.plan_changed`). Bad input returns `422` with the field and action.

Only ready targets are created, all or nothing. After the approval commits, a TikTok failure never undoes YouTube or Instagram; each destination advances on its own. Public mode must read as public on the approval screen.

When QC passed, one click on the approve button decides for every target in the plan. The text above the button lists the destinations, accounts, audience and schedule. The AI label is filled in from the package metadata when it is known. There is no separate audience step: Zernio sending is public only, and approving is the choice to post publicly. The approval text and the button both say so. [TikTok's content sharing guidelines](https://developers.tiktok.com/docs/en/content-sharing-guidelines) ask for a privacy dropdown without a default; we decided that the explicit approval click covers that choice.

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
| Global publishing is off (`VE_PUBLISHING_ENABLED=false`) | All external publishing calls stop, including the read-only status polling of posts that were already created | Turn global publishing on when the deployment is ready to send; polling resumes from the database on the next pass. |
| Connection disconnects or requires account selection | Studio shows the stored status and asks for reconnect or recheck | Reconnect or recheck from the destination. Do not paste tokens anywhere else. |

## 6. Upgrade and rollback

Migration `0046_zernio_provider` adds Zernio tables and provider triggers. Downgrade refuses while any Zernio binding, OAuth flow, credential, upload, snapshot, or attempt exists, because dropping those tables loses bindings and state. Remove Zernio data only through an approved operational procedure, never by editing production rows.

Migration `0048_remove_zernio_enabled_setting` deletes the stored `publish.tiktok.zernio.enabled` row, if one exists. It does not change destinations, bindings, or approvals, so an existing destination keeps its `enabled` state and sends once its binding and connection are valid. The downgrade is a no-op: the flag does not come back.

This runbook describes the built and locally tested path only. Live Zernio workspace behavior, TikTok authorization, and real uploads remain unverified until a live test is authorized.
