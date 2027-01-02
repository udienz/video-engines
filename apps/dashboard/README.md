# Dashboard

The owner's operational views (React, Vite, TypeScript) over the [Owner API](../../docs/architecture/owner-api.md). Every read and action goes through the API; the dashboard holds no state rules and no access token. All user-facing text is in Indonesian, keeping the usual technical terms.

## Visual reference

The design follows the reference images and mockup we approved on 2026-12-02: a navy sidebar, a blue accent, white cards, and the Plus Jakarta Sans font. Do not redesign it: new pages reuse these. The images are not stored in this repository; the values taken from them are the variables at the top of [`src/style.css`](src/style.css).

## Styling and components

Tailwind CSS (with Preflight), components from shadcn/ui in [`src/components/ui`](src/components/ui), and Lucide icons through [`src/ui/icons.tsx`](src/ui/icons.tsx); the YouTube and Telegram marks are drawn there because Lucide has no brand icons. Colours are used as utilities (`bg-card`, `text-muted-foreground`, `border-border`, `bg-primary`), which `@theme inline` maps to the variables. The visuals only this dashboard has (task graph, pipeline, phase boxes, counts) stay as classes in the `components` layer of `src/style.css`.

The components are copied sources, adjusted here: 44 px targets, 16 px field text, and a `danger` button. Their `cn` import points at `src/lib/utils.ts`.

The content security policy allows files from this origin only. So fonts are bundled, the build never inlines an asset as a `data:` URL, and selects are native. Opening a dialog or the drawer logs one refused inline style from the scroll-lock library; `src/style.css` locks the scroll itself.

## Navigation

| Screen width | Navigation |
|---|---|
| 1280 px and wider | The sidebar, open until the owner folds it to icons |
| 768 to 1279 px | The sidebar, folded until the owner opens it. A folded item shows its name on hover and on keyboard focus |
| Under 768 px | A top bar with a menu button that opens the sidebar as a drawer; it closes with its button, Escape, or a page change |

The choice is kept in this browser (`localStorage` key `ve.sidebar`) and never sent to the API. The logo links to Ringkasan, and "Integrasi" links to the settings tabs of YouTube and Telegram.

## Settings

Pengaturan has six pages, one URL each (`#/pengaturan/ai`, `video`, `suara`, `penerbitan`, `notifikasi`, `sistem`; `sistem` has the parts `umum`, `akun`, `cadangan`, `skill`, `integrasi`). The older addresses (`intake`, `publikasi`, `proteksi`, `produksi`, `skill`, `cadangan`, `keamanan`, `pengguna`, `lanjutan`) still open the page that holds that content now. Where a managed setting appears comes from the server (`category`, `level`, `title`, `help`, `unit`, `source` in `GET /v1/owner/managed-settings`, written in `ve_orchestrator/setting_labels.py`): a basic setting shows at once, an advanced one sits under "Lanjutan (n)", and the search box at the top reads the titles and help of every page. A setting with no entry in that table shows as an advanced setting of its group, with the dashboard's own words. Managed settings are edited in place, kept while moving between tabs, and sent from the save bar; leaving Pengaturan with unsaved edits, by a link or by closing or reloading the page, asks first (declining returns to Pengaturan), and Enter in a setting field saves. The AI connection cards (text, image, and the dedicated vision connection) keep their own save button: an edit is marked as not saved, can be discarded, and is kept across tabs like the other settings. The vision connection ("Koneksi visi") sits on the Video page: it chooses inherit or a dedicated route, shows the saved effective URL/model/source/status without ever showing a key, saves URL, model and write-only key atomically, lists models or tests one real image one request at a time, and asks before deleting a saved route or switching back to inherit. The legacy `visual.model3d.judge_model` setting is labeled as the override for recipe authoring and inherited vision. The destination defaults, the profile editor and the schedule editor lose their input when their tab is left, so changing tabs asks first there. The question is asked by the router (`useLeaveGuard` in `src/ui/hooks.ts`); a form reports its input with `useUnsaved` (`src/ui/unsaved.tsx`). The status filters and page cursors of the job, artifact, audit, and review lists are kept in the address (`#/jobs?state=FAILED`), and the tab title names the page. Retrying a held task asks for a reason, which arrives filled in with what will happen and the earlier cause; it can be edited. Credentials are saved on their own, and deleting one asks for confirmation. Approving, rejecting, and handing off in QC & Approval also ask, naming the destination and the video.

## List views

The lists remember how each account left them: hidden columns, page size, sort order and dropdown filters, stored by `GET`/`PUT /v1/owner/views` so another device shows the same view (`src/ui/useView.ts`, `src/ui/tableView.tsx`). A column header that sorts orders the whole list on the server, not only the page on screen. The first column of a table cannot be hidden. Search text and page position are never remembered. A link that names a filter (or a Topic) shows exactly what it says, and the remembered filters are not applied to it or changed by it. "Reset view" forgets the choices for that list. An account that may only read can change the view on screen, and is told it was not saved.

| List | Sort | Columns | Page size | Filters |
|---|---|---|---|---|
| Studio videos | yes | yes | yes | yes |
| Inventory by package | yes | yes | yes | yes |
| Asset demands | yes | yes | yes | yes |
| Inventory by video | yes, dropdown | no | yes | yes |
| Jobs | yes | yes | yes | yes |
| Artifacts | yes | yes | yes | none |
| Asset library | yes, dropdown | no | no | yes |
| Render queue | yes, dropdown | no | no | yes |
| Calendar, one per tab | yes | yes | yes | range and filters, kept in the address |

A list with column headers sorts from the headers; a list of cards or rows has a "Urutkan" dropdown instead, and its first entry brings back the default order. Inventory by video is grouped by Topic, Series and Episode in its default order and flat once a sort is chosen. The API takes `sort` (a fixed set per list) and `order`; the render queue then pages with `after` (a job id) instead of `before`.

A table the page already holds in full (calendar, production details, workers, users and the like) shows 25 rows a page (`src/ui/Paged.tsx`); lists the server pages keep their own pager.

The calendar (`#/kalender`) has five tabs (`?tab=`): the whole period, schedules, what ran, manual requests, and publications. It holds the whole period, so search, order and pages happen in the browser (`src/ui/views/CalendarTable.tsx`); on a phone each row is a card. The server cuts a list at `occurrence_limit` rows and names it in `truncated`, and the tab says so.

## Menu, search, and status

Each account keeps its theme, folded sidebar, and hidden menu entries (`GET`/`PATCH /v1/owner/shell`, `src/ui/shellPrefs.ts`), so another device looks the same. Entries are hidden on Pengaturan, Sistem, Umum; Settings cannot be hidden, and "Tampilkan semua menu" brings the rest back. The pages about the machinery (Job, Inventaris, Grafik Task, Worker, Artifak, Log Audit; `TECHNICAL` in `src/ui/sections.ts`) sit in one group, Teknis, that opens by itself on its own pages. Hiding an entry changes the menu only: the page stays open by its address and from search, and permissions do not change.

Ctrl+K or Cmd+K, or the "Cari" button, searches pages, settings tabs, and, from two characters, Studio videos, inventory packages, visual assets, production skills, and schedules (`src/ui/CommandPalette.tsx`). It uses the existing list endpoints, so a role sees only what it may read. It only navigates.

An automatic retry reads "Dicoba ulang otomatis" and a held task "Perlu tindakan", so the two are not confused. A table wider than its panel fades at the right edge while there is more to scroll to (browsers with CSS scroll timelines).

## Theme

Three choices: Otomatis (the default, follows the device, also while the page is open), Siang, and Malam. The button in the header switches between light and dark; Otomatis is chosen on Pengaturan, Sistem, Umum. The choice is kept on the account, with a copy in this browser (`localStorage` key `ve.theme`) that paints the page before the account is read.

- The dark theme is the base in `src/style.css`; the light theme is the class `light` on `<html>`, which overrides only the colour variables. Write a colour as a variable, never as a value, so both themes stay in step. Every text colour holds 4.5:1 on its surface and every control edge 3:1, in both.
- `public/theme.js` sets the class before the first paint, so the page does not flash. It is a separate file because the content security policy refuses inline scripts. A test runs it and `isLight` in `src/ui/theme.ts` on the same cases, so the two cannot drift.
- The browser bar follows the device (`theme-color` has one value per scheme), not the choice made here.

The header shows the owner's name from authentik, with initials in the avatar. Until the owner signs in again after the update, it shows `VE_OWNER_DISPLAY_NAME`.

| Meaning | Color |
|---|---|
| Selected navigation, links, primary action | blue |
| HOLD and publication lock | amber |
| Healthy and completed | green |
| QC and processing | light blue |

A color always repeats a word or an icon with a text label.

## Views

| Menu | Shows | Actions |
|---|---|---|
| Ringkasan | Counts, Studio work that is not a job yet, active jobs, the pipeline of one job, workers, what needs attention, latest audit events | Retry or cancel a held task |
| Jobs | Jobs, job detail with its task graph | Cancel a job or a task |
| Studio | Studio Videos; a Video page with a "Langkah berikutnya" panel (what happens now, who it waits for), tabs for the script, storyboard, assets, scenes, voice, tasks, Produksi (TTS voice, renderer), and Terbit (QC result, publication decision, upload and its link, published metadata) | Approve or ask to revise the script, promote a shadow Video, approve the send, retry tasks, repackage, decide and hand off publication |
| Inventaris | Every editorial package in numbered pages, whole rows open the item; the item has a summary, the "Langkah berikutnya" panel (a Studio Video links to its Studio page), tabs for history, metadata, and links | none |
| Task Graph | Stages and dependencies of a chosen job | Retry, cancel |
| Workers | Status, heartbeat age, CPU, memory, capabilities | none |
| Artifacts | Artifact records and files | none |
| QC & Approval | Outputs of Git Videos: the output, QC findings, decisions. Hidden while there are none; a Studio Video's output is decided on its Terbit tab, and an old `#/qc/<id>` link to one moves there | Approve or reject per destination, hand off |
| Audit Log | History | none |
| Pengaturan | Intake, notifications, publishing destinations, backup password, execution values, theme | Edit settings and credentials, connect destinations |

**Unduh MP4** saves the selected promoted video from Studio → Terbitkan or Studio → Produksi → Rincian → Berkas hasil. The filename includes the title and the first eight characters of the artifact ID. Downloading leaves QC and publication unchanged.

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

The dev server binds to `127.0.0.1` and forwards `/api` to the API on `127.0.0.1:8000`. Sign-in needs the owner authentication settings with `VE_OWNER_PUBLIC_ORIGIN` and the redirect URI pointing at the origin you browse to. Run the checks with `make dashboard-check`.

## Deployment

The [ingress image](../../infrastructure/docker/ingress.Dockerfile) builds the dashboard, and [Caddy](../../docs/architecture/ingress.md) serves it on the same origin as the API. Sign-in ends on it.

Both LAN and remote access require application authentication, and remote access also uses Cloudflare Access (identity model). Do not expose the dashboard through public port forwarding.
