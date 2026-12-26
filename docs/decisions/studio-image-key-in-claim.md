# The Image Router Key Travels in the Studio Claim

- Status: Accepted (a default we set on 2026-12-12, not confirmed by the owner yet)
- Decision date: 2026-12-12
- Scope: delivery of separate image and chat credentials to the isolated Studio runner (#553)

## Managed chat contract (#553)

Owner-only `/v1/owner/chat-routes` stores an ordered array of zero to three independent endpoints as one encrypted credential. Empty resets to the previous host runtime and acquisition settings. Each entry requires a distinct HTTP(S) `/v1` base URL without userinfo, query or fragment, a router model ID and a write-only bearer key. Omit the key to reuse it only for the same URL. The owner can adopt existing acquisition credentials without re-entry. Saving a nonempty list selects OpenCode for new AI claims. The old runner environment remains available for rollback. Image credentials and models never participate in chat failover.

The owner reads route metadata and server limits, not secrets. Invalid entries reject the entire update. Explicit verification lists models with authentication, without inference. Only a runner claim for an AI task can carry chat keys. Hand them to OpenCode via private files outside the worktree. On transient refusal before work begins, try the next configured endpoint within the claim deadline and budget. Never switch on policy, malformed input, or after tool use.
- Amends: [MVP Managed Configuration](mvp-managed-configuration.md), category 2 (service credentials), for this one credential
- Design: [Studio, "Production settings"](../architecture/studio.md#production-settings)

## Decision

The image router key is a service credential (`studio.image_api_key`): entered in the dashboard (Pengaturan, Produksi), sealed in the database like the Telegram and YouTube secrets, write-only for every owner route. Unlike them it is not only used inside the control plane: the answer to `POST /v1/studio/runner/claim` carries it, with the router address, model, price, and strategy, in `production.image`, for the task kinds whose session may make a picture (`develop`, `revise`, `translate`, `scene_visual`), and since 2026-12-26 for `package`, which makes the pictures the scenes still lack.

The guards:

- Only a token with scope `runner` gets a claim; the runner calls the API over TLS (or loopback on the same host).
- The key is read from the vault when the claim is answered and is not written anywhere by the engine: not into the task row, the attempt, an audit event, or a log line. A `discover` claim never carries it.
- The runner writes it into a 0600 file in the task's private scratch folder, gives the session user (`ve-editor`) read access to that file only, passes `VE_IMAGE_KEY_FILE` to the session, and deletes the folder when the task ends.
- `GET /v1/owner/credentials` shows only whether it is set; the connection test uses it in a request header and returns an error code, never the router's text.

## Why

We want every production setting in the dashboard: the owner could not see which model made the pictures, and changing it meant editing an `env` file on the runner host and restarting. With the key in the claim, the router, model, and key change in the dashboard and apply to the next task, and the host keeps no copy.

## What we rejected

- **The key as a file on the runner host** (the state before this change). It is the smaller attack surface (the key never crosses the network and the database never holds it in a form the API can open), but it cannot be set or rotated from the dashboard, and the model and router address would stay in the same host file. The owner asked for the dashboard.
- **The engine calling the router itself for the session.** It would keep the key inside the control plane, but the session makes pictures as part of its own work (prompting, retrying, cropping), and a proxy in the engine is a new service to build and run.

## Consequences

- The Claude session can read the key, as it could before through its user's environment. A session that leaks it leaks a router key, not a Studio or platform credential.
- A runner from before this change ignores `production` and keeps its host variables, so both can run during the rollout.
- Rotating the key is one dashboard action; the next claim carries the new one.

Update 2026-12-23: we removed the old runner environment as a fallback. Chat routes are the only model configuration of the runner; with none saved an AI task is held until one is added.

Update 2026-12-26: a `package` claim carries the image settings too. A scene without a picture no longer fails the Video; the package build makes the picture, which is also the fallback of a 3D scene. The build runs no AI session, only the scripts of the runner release, and reads the key from the same 0600 file. Before this, a `package` claim never carried the key.
