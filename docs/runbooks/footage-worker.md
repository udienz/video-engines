# Footage worker on the Dell node

Moves the footage downloads off the development VM. Decision: [MVP Footage Worker on the Dell Node](../decisions/mvp-footage-worker-on-dell.md). The VM keeps the search (provider keys, cache, rate limits); the Dell worker only downloads and holds no key.

## Switch on

1. Release the control plane first, as in [Temporary VPS](temporary-vps.md#update): back up, build `api`, `orchestrator`, `footage`, and `worker-gateway`, and start them. `api` brings `migrate` up, which applies migration 0005 (saved hits, a claim generation, the states `searched` and `downloading`). The footage process stays in its default mode, `local`, so nothing changes yet.
2. Enroll the worker on the VM and copy its token to the Dell without printing it:

   ```bash
   compose exec -T worker-gateway python -m ve_worker_gateway.enroll enroll \
     --node dell-node --name dell-footage --token-file /tmp/dell-footage-token
   ```

   The token is a file with mode 0400 under `/etc/video-engines-node/worker-footage/ve_worker_token` on the Dell, owner uid 10001, like the other workers. Never `cat` it.
3. On the Dell, build the image from the same commit and add the service to the node compose file:

   ```bash
   docker build -f infrastructure/docker/python-service.Dockerfile \
     --build-arg SERVICE_PACKAGE=ve-worker-footage --build-arg SERVICE_MODULE=ve_worker_footage \
     -t video-engines/worker-footage:dev .
   ```

   ```yaml
   worker-footage:
     image: video-engines/worker-footage:dev
     restart: unless-stopped
     networks: [uplink, ve-gateway]
     mem_limit: 256m
     cpus: 1
     environment:
       VE_LOG_LEVEL: ${VE_LOG_LEVEL:-INFO}
       VE_SECRETS_DIR: /run/worker-token
       VE_TRANSPORT: gateway
       VE_GATEWAY_URL: http://ve-prod-gateway:8100
       VE_SCRATCH_DIR: /var/lib/ve-scratch
       VE_HEALTH_FILE: /tmp/worker-alive
     volumes:
       - /etc/video-engines-node/worker-footage:/run/worker-token:ro
       - /var/lib/ve-scratch/footage:/var/lib/ve-scratch
   ```

   Create `/var/lib/ve-scratch/footage` owned by uid 10001 before the first start.
4. Check the worker registered and its capability is `validated`:

   ```sql
   SELECT w.name, w.state, c.capability, c.status FROM worker w
   JOIN worker_capability c ON c.worker_id = w.id WHERE c.capability = 'media.footage';
   ```

5. Turn the VM footage process to remote mode with `VE_FOOTAGE_MODE=remote` (an override file or the `footage` service environment) and start it again. From then on the VM searches and the Dell downloads.
6. Send one real request through intake and read its result. A request that ends `done` with candidates, and a Dell worker log line `request closed`, is the proof. Record it in the issue.

## Switch back

Set `VE_FOOTAGE_MODE=local` and start `footage` again. A request that was `searched` or `downloading` is not lost: the loop returns a `downloading` request whose worker went quiet to `searched` after ten minutes, and a request searched more than an hour ago to `pending`. Stop `worker-footage` on the Dell first so it does not claim a request the VM no longer expects.

## Rotate or revoke the token

`enroll --rotate` issues a new token and revokes the old ones; `revoke --node dell-node --name dell-footage` revokes them all. Copy a new token as in step 2 and restart the worker.

## What to watch

- `worker.state` of `dell-footage` is `ONLINE` with a fresh `last_heartbeat_at`.
- No `footage_request` stays in `searched` for more than a few minutes while the worker is online, and none stays in `downloading` for more than ten.
- The worker reports `footage.egress_blocked` when the Dell cannot reach `images.pexels.com` or `cdn.pixabay.com`; fix the network, not the worker.

## Photos that editorial chose, and adding a provider with a key

Answers to [#247](https://github.com/udienz/video-engines/issues/247), read from the code at `origin/main` `de1056c` (2026-12-12). Nothing here was run: it is a reading of the code and of the tests that cover it. File and line references are to that commit.

### How a photo reaches a render node

- **The bundle carries it.** `scripts/build_bundle.py` in `udienz/video-editorial` reads each image named by the asset manifest from the editorial repository, checks size and SHA-256 against the manifest row, and writes it into the zip as `assets/<file name>` (`build`, lines 183 to 222). That holds for version 1 and for versions 2, 3, and 4, which differ only in `bundle.json`.
- **The worker unpacks only what the bundle names.** `ve_worker_render.bundle.unpack` (`bundle.py:211`) reads the files that `bundle.json` points at, accepts `.svg`, `.png`, and `.jpg` only (`IMAGE_SUFFIXES`, line 54; `.jpeg` is refused), at most 8 MiB each (line 41), and writes them as `image0.jpg`, `image1.png`, and so on (`image_name`, lines 240 to 249). The decision about the file type is by suffix; the worker does not look at the bytes of an image.
- **The worker fetches nothing.** The render adapter accepts exactly two input slots, `bundle` and `narration` (`workers/render/src/ve_worker_render/adapter.py:136`), and stages them from the artifact store (`packages/worker-sdk/src/ve_worker/adapter.py:81`). The workflow declares no other input (`config/workflows/production-render.json`). `workers/render/src` contains no HTTP client; the only `https://` string is a check on the music licence field (`music.py:64`). The Remotion composition loads every picture with `staticFile` (`workers/render/remotion/src/index.tsx:50` and `:85`). The render worker README says the worker network has no route outside (`workers/render/README.md:117`); we did not check that on the Dell.
- **Conclusion for a photo editorial stored in Git:** the render node needs nothing beyond the bundle. A photo that is not in the bundle cannot be rendered.

### Does a render node ever fetch an asset by ID or SHA-256?

Not today. The only fetch is the staging of the two declared inputs by the artifact the task is pinned to. Intake pins assets to those inputs by role (`services/orchestrator/src/ve_orchestrator/instance_inputs.py:42` to `:74`), and the roles the code uses are `render-bundle` and `narration-script` (`services/api/src/ve_api/intake.py:83`, `services/api/src/ve_api/studio/ingest.py:25` to `:32`); `master` is documented for the master workflow. A photo outside the bundle has no role that any render workflow reads. The footage service keeps the photos it fetched itself as artifacts of type `footage.photo` (`footage.py:52`, `:277`), and editorial downloads them from `GET /v1/footage/candidates/{sha256}` (`services/api/src/ve_api/footage.py:88`) before it builds the bundle. So even those reach a render node inside the bundle.

Fetching by ID or SHA-256 from Artifact Storage, with a fallback to the source URL and a SHA-256 check, is therefore not built and not needed for the case in #247. It would need a new render input slot and a new bundle version; [Render Bundle](../architecture/render-bundle.md#why-one-bundle) says a new kind of input becomes a new bundle version. We have no case that needs it: the limit that could force it is the bundle's 8 MiB per image, and the four photos of TOP-LANGIT-001 are centre-cropped derivatives of 23 KB to 198 KB.

### Does intake register and serve photos?

- **Intake is blind to file type.** `_asset_problem` (`intake.py:226`) checks the reference format, that the artifact is `PROMOTED` in this store, the SHA-256, and the stored bytes. It does not read the artifact type or media type. A photo, an SVG, and an MP4 pass the same way. Only the asset a workflow input selects by role is also checked against its declared `artifact_type` (`instance_inputs.py:66`).
- **Serving.** Nothing in intake serves a photo to a worker. The rendered package carries two assets, the render bundle and the narration script (`services/api/src/ve_api/studio/handoff.py`, `UnexpectedAssetsError`); any other file a Studio session reports is stored as `studio.asset` for sessions to download, not for render nodes (`ingest.py:23`, `materialize.py`).
- **Credit.** The engine builds the credit block only for pictures it downloaded itself: it hashes every file in the bundle and looks the hashes up in `footage_candidate` (`footage_credits.py:78` to `:129`; decision in [MVP Footage Service](../decisions/mvp-footage-service.md)). A Wikimedia or NASA photo that editorial put in the bundle has no entry there, so it gets no credit line from the engine. Its credit must be written by editorial into the description.

### What is proven and what is not

| Claim | Evidence | Level |
|---|---|---|
| A `.png` or `.jpg` in a bundle is extracted under a generated name and handed to Remotion | `tests/unit/test_render_bundle.py:580` (a PNG is extracted as `image0.png`, with placeholder bytes) and the code above | Tested, unit |
| Photos of several aspect ratios are cropped to the picture area, not stretched | `render-bundle.md`, implementation status step 2: a command-line render on a development host, 2026-12-05 | Development validated, not through the worker |
| A photo chosen by editorial (Wikimedia, NASA) renders through the worker in the stack on the target host | Nothing in the repository | Not proven. Needs one bundle with a real `.jpg` rendered by `worker-render` on the Dell |
| Intake accepts a package whose bundle holds such a photo | The bundle is one opaque asset to intake (`intake.py:226`) | Follows from the code, not run with a photo |

### Checklist for a provider that needs an API key

The columns say what the code already guarantees today and what it does not. Pexels and Pixabay are the only providers (`footage_providers.py:342`, the `provider` enum in `footage-request.v1` and `footage-result.v1`), so a new one also needs a change to both schemas (the enum) and a class like `Pexels`.

| Checklist line | Guaranteed by code | Not guaranteed |
|---|---|---|
| The key lives only in the control plane; the worker and the editorial repo never hold it; it is never printed | The key is read from the vault in the footage process only (`footage.py:515`, `credentials.read`); a claim carries URLs and hosts, no key (`footage_remote.py:85` to `:112`); the worker settings and code have no key (`runtime.py:1` to `:5`, `download.py:1` to `:7`); a failed call is reported by code, never by the library's message (`footage_providers.py:109` to `:128`); tests `test_no_key_reaches_a_row_a_response_or_a_notification` and `test_a_network_failure_does_not_quote_the_url_or_the_key`; editorial scripts do not name the key variables (`tests/test_footage_engine.py:270` in `video-editorial`) | A new provider that puts its key in the URL (as Pixabay does) must be added to the redaction tests by hand; nothing forces it |
| Download hosts are listed in the claim, HTTPS only, no redirects, size limit per item | `DOWNLOAD_HOSTS` (`footage_providers.py:356`) is copied into the claim (`footage_remote.py:109`); the worker refuses a URL that is not HTTPS or whose host is not in the claim, follows no redirect, and stops at `max_bytes` (`download.py:34` to `:53`); a provider missing from `DOWNLOAD_HOSTS` gets an empty host list, so nothing is fetched; tests `test_a_url_off_the_claimed_hosts_or_without_https_is_never_fetched`, `test_redirects_are_not_followed`, `test_a_file_above_the_limit_is_not_kept` | The limit is per media type (8 MiB photo, 40 MiB clip, `footage_providers.py:20`), not per provider. The probe in `runtime.py:24` names only the Pexels and Pixabay CDNs |
| A provider that is missing or has no key is skipped and reported as a fact; no scraping, no login | A provider without a key is left out of the search (`footage.py:341` to `:347`); if none has a key the item fails with `footage.credential_missing`, and the owner gets one message a day (`footage.py:543` to `:552`); test `test_a_missing_key_fails_the_item_and_notifies_the_owner_once`. Every provider is an official API call; there is no scraping code | When another provider still works, the result does not say that a provider was skipped: only the owner message does. A provider name not in the provider table is dropped silently (`wanted`, `footage.py:342`). Whether a provider's terms forbid automated reuse or need a login is a human check in the [decision](../decisions/mvp-footage-service.md); no code tests it |
| Licence, holder, source URL, and credit line come with every candidate; a missing field refuses the candidate | The result schema requires `source_url`, `author`, and `license` on every candidate (`footage-result.v1.schema.json:64`); a hit with no page URL on the provider's own site is dropped (`footage_providers.py:186`, `:293`); a licence outside the request's allowlist is dropped (`footage.py:372`); test `test_a_license_outside_the_allowlist_is_dropped` | The licence is the provider's fixed id (`Pexels.license_id`, `Pixabay.license_id`), not read from the answer. A missing author becomes `Unknown author` (`footage_providers.py:193`, `:300`) and the candidate is kept, so "a missing field refuses it" holds for the page URL only. The credit line is not in the result; the engine builds it at publish time from stored provenance (`footage_credits.py:136`), and only for pictures it fetched |
