# Dashboard

The owner's operational views (React, Vite, TypeScript) over the [Owner API](../../docs/architecture/owner-api.md). Every read and action goes through the API; the dashboard holds no state rules and no access token. All user-facing text is in Indonesian, keeping the usual technical terms.

## Visual reference

The design follows an approved reference mockup (2026-12-02). Do not redesign it: new pages reuse its sidebar, header, palette, cards, tables, badges, and buttons. The mockup image is not stored in this repository; the values taken from it are the tokens at the top of [`src/style.css`](src/style.css). Target size is 1536 x 960; narrower screens stack the same panels.

## Navigation

The styles are plain CSS in `src/style.css`, without a CSS framework, so a layout problem can be traced in one file.

| Screen width | Navigation |
|---|---|
| 1024 px and wider | The sidebar. A button folds it to icons; the choice is kept in this browser (`localStorage` key `ve.sidebar`) and never sent to the API. A folded item shows its name on hover and on keyboard focus |
| Under 1024 px | A top bar with a menu button. The menu is closed at first, opens as one column, and closes with the button, Escape, or a page change |

The header shows the owner's name from authentik, with initials in the avatar. Until the owner signs in again after the update, it shows `VE_OWNER_DISPLAY_NAME`.

| Meaning | Color |
|---|---|
| Selected navigation, links, primary action | teal |
| HOLD and publication lock | amber |
| Healthy and completed | green |
| QC and processing | blue |

A color always repeats a word or an icon with a text label.

## Views

| Menu | Shows | Actions |
|---|---|---|
| Ringkasan | Counts, active jobs, the pipeline of one job, workers, what needs attention, latest audit events | Retry or cancel a held task |
| Jobs | Jobs, job detail with its task graph | Cancel a job or a task |
| Task Graph | Stages and dependencies of a chosen job | Retry, cancel |
| Workers | Status, heartbeat age, CPU, memory, capabilities | none |
| Artifacts | Artifact records and files | none |
| QC & Approval | The output, QC findings, decisions | Approve or reject per destination, hand off |
| Audit Log | History | none |
| Pengaturan | Effective settings, read only | none |

## What the data means

- **Job aktif**: unfinished productions, plus finished ones with a checked output that is neither handed off nor rejected. **Menunggu QC** counts the second group.
- **Job ID** is the editorial package ID, or a short form of the instance ID for a job started by hand. **Format / Rasio** is the workflow name and the output size its definition asks for.
- A percentage appears only when the worker reported one. Heartbeat age is separate from progress.
- **Worker online** means the worker reported within one lease. CPU and memory show a dash when the telemetry is stale.
- **Orchestrator aktif** means its scheduler completed a pass recently.

Operational views refresh every 10 seconds while the page is visible. The review view refreshes on request, so a page being decided on does not change by itself.

## Develop

```bash
make setup
make dashboard-setup
make dashboard-generate-api   # after any change of the API schema; commit the result
corepack pnpm --filter @video-engines/dashboard dev
```

The dev server binds to `127.0.0.1` and forwards `/api` to the API on `127.0.0.1:8000`. Sign-in needs the [owner authentication settings](../../docs/runbooks/owner-access.md) with `VE_OWNER_PUBLIC_ORIGIN` and the redirect URI pointing at the origin you browse to. Run the checks with `make dashboard-check`.

## Deployment

The [ingress image](../../infrastructure/docker/ingress.Dockerfile) builds the dashboard, and [Caddy](../../docs/architecture/ingress.md) serves it on the same origin as the API. Sign-in ends on it.

Both LAN and remote access require application authentication, and remote access also uses Cloudflare Access ([identity model](../../docs/decisions/mvp-identity-access-model.md)). Do not expose the dashboard through public port forwarding.
