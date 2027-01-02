# Studio

The Studio is the single editorial catalog and queue for Videos with `owner = studio` (decision). It is the `ve_api.studio` subpackage of the API and uses the same PostgreSQL. Videos with `owner = git` are a read-only archive of the old Git catalog; a Video is never in both.

This page describes what is built. Shots are tracked in milestone M12.

## Pictures and 3D models

Studio videos never show shapes drawn from code, in any visual style (decided 26 December 2026). Every
scene shows a photo, an AI picture, or a registered 3D model file (GLB). Boxes, balls, built-in
figures, diagrams and procedural templates stay out; a low-poly GLB is allowed.

A session chooses `visual.type` per scene: `photo`, `model`, `render`, `vector` or `ai_image`. General
and illustrative natural environments (a mountain, valley, dune field, vegetation, rocks) are `model` or
`render` scenes; named real places and documentary evidence use authentic pictures. A `model` or
`render` scene names its object in `visual-requirements.json` and keeps an AI picture as its background and fallback. The rest
is automatic:

1. Approving the script looks for each object: the library, then the free catalogs, then a model
   generated with Sculta ([how](visual-acquire.md#pencarian-otomatis-untuk-permintaan)). The package
   waits for that at most `visual.model3d.wait_minutes` (45), written on the gate as `model_wait`,
   and `visual.model3d.generate_minutes` (20) more, once, for a model being generated. A search that
   ends without a model releases the Video at once. So does a catalog model that first has to be
   shrunk ([how](visual-acquire.md#pencarian-otomatis-untuk-permintaan)). A `render` scene also waits for the still of its
   own model ([rules](visual-acquire.md#still-untuk-scene-render)); other scenes and Videos do not.
   A model the need itself names is taken; one that only a synonym names, or whose words do not show a
   detail the need asks for, is looked at first, as every catalog model is
   ([details](visual-acquire.md#pencarian-otomatis-untuk-permintaan)).
   An illustration an AI drew is also judged as a stranger would see it, without its labels. One that
   is not recognisable, or could be taken for something indecent, goes back to its author
   (`model.misread`), at most three times like every refused recipe.
   A drawing that moves is judged on all its states side by side, because the wanted picture also
   names what is there before the movement.
2. Packaging fills and judges each scene on its own ([rules](#visual-coverage-of-a-scene)).
   `library_models.py` then places each frozen GLB: size and camera from the model's own outline (the camera starts wide and pushes in, and a slab such as terrain is seen from higher up), clear
   of the headline and the caption, lit and with a shadow in front of the blurred scene picture. A
   still GLB whose choreography only asks it to rotate turns rigidly about its thinnest axis with a
   fixed camera (face-on along the axis of a flat model, so a ring's turn shows), at the beat's
   `rpm` or `visual.model3d.spin_rpm` (5.6). A
   `photo` scene and the styles `cartoon-2d` and `cartoon-2.5d` show no model.
   A Video shows at most about three minutes of 3D (`MAX_MODEL_WORDS`), because a render without a GPU
   that runs out of time would hold the Video; its later scenes keep their pictures.
3. A model that cannot be read or drawn costs its scene the model, and the scene shows its picture:
   the package prints the reason, and the render worker draws the picture and reports
   `render.models_shown_as_pictures`.

`studio_package.py` ignores storyboard drawings and 3D template plans. Sections below that describe
`compose`, story templates or scene decks apply only to bundles made before this and to development
fixtures.

### Visual coverage of a scene

First the runner asks Studio to look at the chosen photos (`POST
/v1/studio/runner/attempts/{id}/photo-looks/{sha256}`, answered by the vision route). A photo with a
headline, watermark, logo or slide labels laid over it, or one that plainly shows another thing than
its scene's `search_terms` (a stone for "ice cube"), is set aside, so steps 1 to 3 below find the scene
another picture and the photo's credit goes too. The photo stays when they find none, when a shot
sets `evidence_required`, and when no picture reader answers: the look never holds a package. The
runner prints what it saw. Words that belong to the photographed place, such as a road sign, are fine.

Packaging (`runner/scripts/studio_package.py`) judges every scene on its own. In this order:

1. A `vector` or `render` scene gets the drawing or still Studio sent with the package.
2. A scene without a picture gets the library AI picture it chose, or one from the image router: the
   primary provider, then the fallback. The first picture is asked for alone, the others three at a
   time. A provider that answers 401, 402 or 403, or reports a spent budget, is not asked again in
   that run; 429 and 503 are retried a bounded number of times.
3. A scene still without one gets the approved picture Asset Studio bound to that same scene (never
   a `photo` scene).
4. It may then borrow the picture of the nearest scene about the same thing: a visual requirement or
   binding lists both, or both ask for the same `visual.picture`. A `photo` scene borrows only from a
   `photo` scene.
5. A scene with an approved 3D model of its own needs no picture. `photo` and `vector` scenes and the
   cartoon styles show no model.
6. A scene still without anything shows the picture of the nearest scene that has one, unless
   `studio.package.nearby_picture` is off. A `photo` scene, and a scene with a shot that sets
   `evidence_required`, never does: the picture would claim something about another place or event.
   Named places and evidence are `photo` scenes by the writing rules, so they hold.

The scenes of step 6 are written to `package/borrowed.json` and stored in the `pre_handoff` report.
The review (`borrowed_pictures`) names them, and asks the owner to watch the video first when they
are more than 20% of the scenes. A retry of the package keeps the pictures already paid for.

A scene left with nothing holds the package with one line per scene: what the providers answered and
why no model applies. Add a picture to the scene or approve a model for it, or restore an image
provider, then retry the package task. A scene whose model turns out unreadable and that has no
picture holds it the same way (gate `completeness`, with the model's reason).

### Visual integrity report (never blocks)

The `pre_handoff` report states what the package really shows, so a plan or a manifest is never
read as proof. None of these entries holds a package; each names a scene and a stable reason.

- `fallbacks` (from `package/fallbacks.json`): a scene whose chosen visual was replaced
  (`fallback.no_drawing`, `fallback.no_still`, `fallback.photo_replaced`), kept although a look
  refused it (`fallback.refused_photo_kept`), or whose refusal described older bytes
  (`fallback.qa_stale`). A replaced picture is `checked` only when Studio looked at those bytes.
- `limitations`: a need that asks for movement or for a GLB and has no shown entry in
  `models.json` or `moving.json`. Model delivery and motion delivery are checked separately: a
  moving vector drawing never stands in for a model, and a model/render scene whose moving entry
  is shown counts as delivering its GLB. A requirement with non-empty `actions` is checked even
  when optional and whatever its resolution; a GLB need is checked when it asks for `glb` and was
  bound or made. Studio checks the entire revision before listing the first 100 findings.
  If there are more, `limitations_omitted` counts the additional findings. Each entry carries
  a `status`:
  - `limitation`: the delivery is missing and nothing replaced it (`models.not_in_render`,
    `motion.not_shown`).
  - `fallback`: the scene recorded a replacement in `package/fallbacks.json`
    (`fallback.no_drawing`, `fallback.no_still`, and the other reasons above); the fallback reason
    is kept as `substitute`. It is reported as a fallback, never as a delivery or a success.
  - `unverified`: the runner report named only the scene, and more than one requirement in that
    scene needs the same delivery (`models.scene_level_only`, `motion.scene_level_only`), so the
    evidence cannot say which one was shown. A report naming `requirement_keys` resolves each
    need by its own key.
- `visual_notes`: a need the scenes already show whose demand is paused or failed.

An empty `visual-requirements.json` is valid (a Video may need nothing), but it does not hide the
assets the scenes declare: those are still read as optional needs. A sidecar with a few broken
items is repaired item by item, and the repairs are audited (`studio.visual_requirements.repaired`).
A replaced picture for the same asset ref replaces its manifest row, never adds a second one.
The package report proves what the package contains, not the visual quality of the final MP4: the
report does not re-run media checks, and it cannot tell whether a shown model looks right; that
stays with the owner's review of the video.

## Built in S1: requests, presets, credentials

A request asks Studio to make a video: `{input_type, input_text, preset_key, mode?, language?, overrides?}` (contract `studio-request.v1`). `input_type` is `brief` or `raw_script`; the text is stored exactly as given and cannot change (database trigger). A `develop` task carries `facts` in `.studio/task.json`: `given` for a raw script or a request a person made, whose facts the session takes as they are, and `check` for a brief a schedule or an agent wrote. `runner/scripts/find_facts.py` looks facts up in one step.

| Route | Caller | Notes |
|---|---|---|
| `GET /v1/owner/studio/presets` | owner session | Active presets and visual style labels |
| `POST /v1/owner/studio/preflight` | owner session, CSRF | Preview an effective request without creating a task |
| `POST /v1/studio/preflight` | token, scope `request` | Same preview with automatic mode enforced |
| `POST /v1/owner/studio/requests` | owner session, CSRF | Mode defaults to the preset's `gate_policy`; the dashboard form sends `automatic` unless the owner picks another mode |
| `GET /v1/owner/studio/requests/{id}` | owner session | |
| `POST /v1/studio/requests` | token, scope `request` | Mode is forced to `automatic`; `assisted` or `manual` is 422 `studio.mode_not_allowed` |
| `GET /v1/studio/requests/{id}` | token, scope `request` | |
| `/v1/studio/editorial/*` | token, scope `editorial_submit` | Takes a finished editorial package instead of a request to write one ([Editorial Submission](editorial-submission.md)) |

Preflight takes the request body without an idempotency key. It returns the effective
dimensions, fps, language, seconds, style, recognized cartoon skill and blockers.
An empty blocker list means the known request checks passed. It does not reserve a
worker or guarantee runtime availability. Explicit animation styles use a compatible
render profile and live worker capabilities. Studio, agent requests and the schedule
use the same managed 2D switch (Settings > Video); resetting it restores the
host default, false when unset. The independent 2.5D worker check does not use it.

The dashboard builds its style cards from the active preset's `visual_styles`.
Changing a field clears the previous plan. **Periksa produksi** runs preflight
again. The automatic option leaves the style override unset. Explicit selections
keep the API's availability labels and pass through the same checks.

The **Skill produksi** selector lists what `GET /v1/owner/studio/production-skills`
returns: every skill whose frontmatter says `user-invocable: true`, system and custom
together, with its description, compatible styles, origin and version. System skills
come from the bundle and are verified against `runner/provenance.json` (internal
workflow skills such as `video-qa` stay out); a system skill whose installed bytes no
longer match its pinned digest is listed as unavailable. Custom skills come from the
owner's skill library (Pengaturan > Skill): those that are enabled and whose current
version was validated. Automatic (the default) follows `ve-explainer` when the installed
bundle provides it, pinned like an explicit choice, except for a `storytelling-*` preset or a finished script (`raw_script`), which follow the shorter `video-write` when it is verified and fits the style (`studio_skills.automatic`); a bundle without it sends no
`production_skill` override and follows the existing `video-write` workflow. The selector is
independent of the visual style; preflight refuses a skill whose frontmatter `styles` does not
include the chosen style, an unknown, disabled, removed or internal skill, and an unverified
skill with `studio.visual_conflict`, never replacing the choice with another skill.

**Skills repository.** With `studio.skills.repo_url` (Pengaturan; default `https://github.com/udienz/video-skills` outside a development stack, empty turns sync off), the Studio
recovery loop fetches `skills/<name>/` of that GitHub repository every `studio.skills.sync_minutes`
(15) and installs each skill like an import: validated, pinned, enabled when it passes. The source is
`{"kind": "repo", ...}` with a content hash, so an unchanged folder is skipped. An enabled repository
skill replaces the bundle skill of the same name in the catalogue and in the skills list; removing or
disabling it brings the bundle skill back. A folder that fails validation, or an unreachable repository,
leaves the previous version running; `GET /v1/owner/skills/sync/status` shows the last result and
`POST /v1/owner/skills/sync` checks now. A skill the owner removed stays removed, and one the owner disabled stays disabled when its folder changes (the owner's explicit choice is never replaced). Skills marked `user-invocable: false` are skipped (the runner
bundle carries the workflow skills). A change reaches the next task without a video-engines deploy; a
task already queued keeps the digest it pinned.
A chosen skill is pinned by its `SKILL.md` digest in
`input.visual_plan.skill`/`skill_digest` (plus `skill_version` for a custom skill) and
stored on `studio_video.production_skill`, `production_skill_digest` and
`production_skill_version` so revision, packaging and retry keep it. `.studio/task.json`
carries the pin to the editor session, which follows the named skill instead of
`video-write`. A system skill's supporting files (references, scripts) travel beside
`SKILL.md` in the runner bundle's content tree, with every file pinned in
`runner/provenance.json`. For a custom skill the materialize manifest also carries every file of
the pinned version into `.claude/skills/<name>/`, addressed by version and digest, so
a later edit, disable or removal never changes what a queued or historical task sees.

## Custom skills

System skills travel in the runner bundle and stay read-only. A custom skill is the
same package (`SKILL.md` and supporting files), managed from the dashboard:
create, import (GitHub URL, ZIP or `SKILL.md`), edit, update from source, validate,
enable/disable, remove, version history and rollback. Every edit stores a new immutable
version (`studio_skill_version`); each file is an artifact in the artifact store and
the version manifest lists them. Validation reads the package as data: frontmatter
fields, injection markers, scripts, dependency files and install commands are reported
as findings, `hooks` is an error, and nothing in a package is executed by the API.
Enabling requires a validated current version; a new version that fails validation
disables the skill instead of leaving the old version active. Removal sets
`removed_at` and disables the skill; the rows and artifacts stay so a task that pinned
the version still materializes it. Creating the same name again revives it, keeping its
versions and continuing the numbering. Custom names cannot collide with a system skill.

### Readiness

A package that merely parses is not ready. Validation also proves the bytes it will
later deliver and the requirements it declares, in this order, and stores the result as
`validation.readiness` beside the findings:

| Check | How it is answered |
|---|---|
| `package` | Every file is read back from the artifact store and its size and SHA-256 are compared with the version manifest |
| `loader` | The package is materialized into a scratch folder and read by the runner's skill loader, which is the only reader a session uses |
| `assets` | Every `asset:<slug>` is pinned to the newest approved, licensed, verified version, its stored bytes are re-measured and re-inspected, and a package file that would shadow the pin is refused |
| `capabilities` | Every other declared name is proven by an `ONLINE` worker whose capability row is `validated` and whose heartbeat is inside the lease |
| `templates` | Every `template:<name>` is advertised by a live render worker, read from the `templates` and `renderer_templates` details the render adapter reports |

Dependencies are resolved before they are reported, so a resolvable one never blocks an
import: an asset requirement is pinned automatically to the approved version that
already exists, and a capability that the installed workers already prove counts as
available. The pin is written into the version metadata (`asset_versions`), so the same
bytes travel with the version and a later revocation is visible rather than silently
replaced.

Readiness is a statement about the running system, not only about the stored package, so
`GET /v1/owner/skills/{name}` asks the registries again: a worker that stops proving a
capability makes the skill unready without its stored version changing, and the detail
names the worker and adapter version that answers each requirement (`renderer (render
v1)`). The stored record keeps what was true when the version was checked, and the
history shows it per version. Validating a package whose requirements now answer yes
activates it (unless the owner disabled it), because importing a skill and having it
ready to use is one action. Enabling or rolling back re-checks readiness and refuses with
`skill.not_validated` while a declared requirement is still missing, so a skill cannot be
selected on the strength of an old answer.

| Endpoint (`/v1/owner/skills`) | Does |
|---|---|
| `GET /` | System skills (protected) and the custom library with status, origin, version and readiness |
| `GET /{name}` | One skill: files of the current version with content, all versions, and live readiness |
| `POST /` | Create from `SKILL.md` and supporting text files; audit `skill.version.created` |
| `POST /import` | Import from a GitHub URL, ZIP (base64) or `SKILL.md`; refuses a URL that resolves inside the network |
| `PUT /{name}` | Edit: a new version, audit `skill.version.created` |
| `POST /{name}/update` | Fetch the stored URL source again; a changed package becomes a new version |
| `POST /{name}/validate` | Re-run validation and readiness on the current version; audit `skill.validated` |
| `POST /{name}/enable`, `/{name}/disable` | Toggle selection; 422 `skill.not_validated` until validated and every requirement answers yes; audit `skill.enabled`/`skill.disabled` |
| `POST /{name}/rollback` | Move the current pointer to a validated version that is ready now; audit `skill.rolled_back` |
| `DELETE /{name}` | Remove (disable and set `removed_at`, keep versions); audit `skill.removed` |

A system skill refuses every mutation with 409 `skill.system_protected`.

At handoff, `cartoon-2d` and `cartoon-2.5d` use the isolated
`production-render-animation` workflow; the latter requires `story-run-2.5d@1`
in every scene. Each style sends a render profile with an explicit template allowlist.
`full-3d` uses `production-render-3d`.

The render bundle decides which worker may draw it, whatever the video's style is
called. Every bundle that declares the animation profile names a template, and the
first one becomes a required worker capability on the render task, so a worker that
reports only the generic animation capability cannot claim it, and neither can a
worker whose image lacks that template. The worker must be online and advertise each
selected template before the package is sent. Reading the bundle only for cartoon
styles let a full 3D video whose bundle used `compose@1` be claimed by an image
without Compose, which then failed with `render.bundle_invalid` after the claim.

The dashboard serves silent development excerpts from `public/styles`. The
2D example uses the Danau Toba SVG scene. The 2.5D example uses the Timun Mas
rice field and forest render. Each poster comes from its clip. Opening a sample
loads the video on demand without creating a request or starting a render.
Reduced motion leaves playback paused. The automatic option has no single
visual treatment, and full 3D has no verified sample.

Change the preset for orientation, language for narration, or
`overrides.target_duration_seconds` for length. Keep `overrides.content_category`
separate from `overrides.visual_style`. The deterministic checks cover known aliases,
common explicit format, duration and language phrases, and editorial direction.
Raw script text is content. Use explicit controls for ambiguous prose.
A duration or language in the brief fills a field the request left out, clamped to the preset's
bounds, and is stored as the request's language and `overrides.target_duration_seconds`. A field
the request does set wins. Both are reported in `notes` of the plan and of the created request,
and never block. A brief that asks for another orientation or visual style is still a blocker.
Creation repeats the checks after replay detection. A 422 `studio.visual_conflict`
creates no task, so callers can correct the request and retry the same key.
New develop tasks store `input.visual_plan` and `input.input_type` in the runner
manifest to preserve the selected settings.

Every `.studio/task.json` carries `limit_seconds`, the longest narration the render accepts now
(600 seconds for a short format, the owner's long limit for a long one). `studio_check.py` refuses
a narration estimated more than 10% past it, so the session shortens it before the voice is made.
Missing the asked length stays advice. It also carries `model_triangles`, the owner's setting
`visual.model3d.max_render_triangles` (default 50000): `build_bundle.py` writes it to `bundle.json`
only when it is above the default, so the render worker validates static 3D models against the
budget the owner set.

`GET /v1/owner/studio/presets` gives each preset's `min_seconds` and `max_seconds`, and marks as
`preselected` the one a new form opens on: the owner's last used preset, else a short one.

For creation, `Idempotency-Key` is required (1 to 128 characters of `A-Za-z0-9._:-`). The same key and body again is a 200 replay with `replayed: true` and creates nothing. The same key with another body is 409 `studio.idempotency_conflict`. A new request answers 201, stores one `studio_task(kind=develop, status=queued)`, and writes the audit event `studio.request.created`. Nothing processes the task yet; the queue and runner protocol arrive in S2.

### Presets

`python -m ve_api.studio.presets sync --from <dir> --sha <commit of this repository>` loads `runner/config/presets/*.json` (contract `studio-preset.v1`). A repeat sync with the same files changes nothing; a preset whose file is gone becomes inactive. A new installation does not need it: see [First start](#first-start).

### Credentials

Tokens start with `vsr_`, are stored as SHA-256, and carry one scope: `runner`, `request` or `editorial_submit`. The owner makes and revokes `editorial_submit` tokens in Settings > Intake. `make studio-runner` writes the runner token for the dev topology. For other tokens: `python -m ve_api.studio.credentials enroll --name <name> --scope request|runner|editorial_submit --token-file <path>`; `revoke --name <name>` revokes them. A revoked or unknown token is 401; the wrong scope is 403.

### First start

A new installation needs no loading step (`ve_api.seed`). At every start, and right after `python -m ve_api.bootstrap init`, the API adds what the database never had:

- the shipped presets;
- the submitter and inventory credentials named `studio`. Studio sends in its own process, so their tokens are not written anywhere;
- the shipped workflow definitions, with `intake.workflow_key` = `production-master` and `intake.render_workflow_key` = `production-render`. This waits for an owner, because a workflow is shown only to the owner it belongs to: `VE_OWNER_SUBJECT`, otherwise the first local owner. It is skipped when an intake workflow is already named in Settings or the environment.

It never touches a row that exists, so a preset the owner deactivated, a credential they revoked and a setting they changed stay that way. A newer version of a shipped file is still taken with `presets sync` and `make publish-workflow`. `VE_SEED_DEFAULTS=0` turns it off. A failure is logged as `installation defaults deferred to the next start` and does not stop the API.

## Built in S2: the editorial queue and the runner protocol

A runner is a non-AI process with a `runner` token. It claims a task, keeps a lease, fetches the files of the Video, uploads assets, and finishes the attempt. All routes are under `/v1/studio/runner` and use the contracts `studio-claim.v1` (the answer to a claim) and `studio-complete.v1` (the body of `complete`).

| Route | Behavior |
|---|---|
| `POST /claim?kinds=&wait=` | Claims the next `queued` task of the given kinds (default all) by priority and age, with `FOR UPDATE SKIP LOCKED`. Long-polls up to `wait` seconds (at most 30); 204 when there is none. The answer lists the files to place in the workdir (`materialize`) |
| `POST /attempts/{id}/heartbeat` | `{generation}`; extends the lease by 120 s. Answers `cancel_requested` |
| `GET /attempts/{id}/files/{sha256}?generation=` | The bytes of one file of the claim's list |
| `PUT /attempts/{id}/assets/{sha256}` | Upload one asset before `complete`; headers `X-VE-Generation` and `X-VE-Path`. Stored as artifact type `studio.asset` through the same code as `PUT /v1/assets` (`ve_api/asset_store.py`) |
| `POST /attempts/{id}/complete` | `{generation, files, usage, reports}`; checks and stores the files, marks the task `succeeded` |
| `POST /attempts/{id}/fail` | `{generation, failure_class, reason_code, detail}` |

State rules (`ve_api/studio/queue.py`):

- The lease is 120 seconds. A lease that ran out is closed as `retryable` (`lease.expired`) when the next `claim` or `heartbeat` runs; there is no timer.
- A task has a time limit, told to the runner in the claim: `develop`, `revise` and `translate` take the owner setting `studio.session.limit_minutes` (30, 45, 60 or 90; default 60), `package` and `discover` 15 min. The runner enforces it.
- `generation` is the attempt number. A call with the generation of an attempt that is closed or replaced is 409 `attempt.stale`.
- `retryable` goes back to `queued` with `not_before` of 2, 4, then at most 10 minutes. `input` and `fatal` go to `hold`, and so does a task that used all its `max_attempts` (2; `package` gets 3 when S4 creates it).

What `complete` accepts (`ve_api/studio/ingest.py`):

- Paths are relative, use `/`, have no empty, `.` or `..` segment, and start with `videos/<id>/`, `families/<slug>/`, `topics/`, `research/`, `concepts/`, or `story-treatments/`. Anything else is 422 `studio.path_invalid`.
- A file under `assets/` of a Video or Family (other than `ASSET-MANIFEST.md` and `assets/src/`) is an asset and must have been uploaded; every other file is a document of at most 2 MiB whose `body` matches its `sha256`.
- A task with a Video writes only to that Video and its Family (422 `studio.scope_not_allowed` otherwise). A package from outside goes through the same rules, with one difference: other content under a stored topic-level path is 409 `studio.document_conflict`. A task without a Video (`develop`, `discover`) may only create scopes that do not exist yet, at most one Video and one Family. The same rule applies to the path of an asset upload. A topic-level file is the exception for `develop` and `revise`: a new Family may join a Topic that already exists, and a revision may touch its Topic's text, so a topic-level path that is already stored is left exactly as it is (counted as `unchanged`) and only a new path is stored.
- A document gets a new version only when its content differs from its latest version; the same content again changes nothing.
- Documents of a Video are scoped `video`, of a Family `family` (by slug), and the topic-level folders `topic` (by file name).

## Built in S4: identity, gates, package, and handoff

The path of an automatic Video, from a develop task to intake:

1. **Develop completes** (`workflow.after_develop`). Studio reads `VIDEO.md` and `FAMILY.md` of the task's files and creates the identity in the same transaction: `studio_topic`, `studio_family`, `studio_video` (status `in_review`), and binds the task and the request to the Video. The `video_id` must equal `<family_slug>_<lang>_<format>_<edition>` and the files must sit in the folders of that Video and Family; an existing Video or Family is refused (422 `studio.scope_not_allowed`, a retryable `studio.duplicate_slug` when a develop task repeats a Family slug or Video id, or 409 `studio.identity_conflict`). Studio also checks that every scene's narration in `scenes.json` appears in `deliverable.md` exactly (422 `studio.narration_mismatch`).

   Develop and revise validate the stored lifecycle documents before advancing. Studio derives missing
   storyboard rows from the current scenes and preserves authored rows. A missing or invalid handoff,
   deliverable or review note for the handoff revision returns `studio.documents_incomplete` with the
   file paths and reasons. The attempt's changes roll back. Package submission uses the same inventory,
   including on Videos imported before the completion check was introduced.
2. **Script gate.** Mode `automatic`: the gate is `auto` and a `package` task is queued (status `approved`). Other modes: the gate is `pending` and waits for the owner (S5).
3. **Package completes.** A runner builds the package without AI (editorial `studio_package.py`) and completes with the bundle and the narration script as assets (`package/render-bundle.zip`, `package/narration-script.json`) and `reports` holding `gates` (the editorial `evaluate_gates` result), `package`, and `decision`. Studio repeats its own checks (both assets exist, narration still matches). The pre-handoff gate is `auto` only when the editorial outcome is `AUTO_ACCEPT` and the checks pass; otherwise the Video is `on_hold` (`gate.pre_handoff_failed`) and nothing is sent. A build that the editorial gates stop writes `gates.json` and no package, so the gate report says `no package was built: editorial gates HOLD` together with the failing gate and its reason, and it does not ask for a bundle that was never made. In mode `manual` the gate waits for the owner.
4. **Send** (`handoff.send`, after the transaction commits). Studio sets what it must own: `package_revision` = `<video_revision>.<next_package_seq>`, the artifact references of the two assets, the `brand_id` of the Video's preset (it picks the channel; a report that names another brand holds the Video with `studio.brand_mismatch`), and a decision record decided by `studio-policy`. The owner's corrections win over the report: `studio_video.target_platforms` replaces `package.target_platforms` when it is set, and `animation.visual_style` reads `studio_video.visual_style` before the request overrides. A platform with no ready destination is recorded (`studio.destination.pending` audit event, `studio.destination_pending` notification) but does not stop the send: publication still needs a ready destination and the owner's approval. It then calls `ve_api.intake.submit` in process as `system:studio` with the submitter credential named `studio` (`make studio-credentials`). Accepted: status `approved_for_handoff` and `next_package_seq` + 1. Sending again with the same revision is an intake replay, so a crash between intake and the status update is safe. Rejected: `on_hold` with the intake codes in the gate report.

Trust boundary: the editorial gate outcome comes from the runner, which runs the pinned editorial code under the `runner` credential; a Claude session holds no credential. Studio does not take the package on trust beyond that. It rebuilds who the package is about (id, family, topic, language, format, edition, revisions) from its own records, accepts exactly the two assets it stored and sets their references itself, and refuses a `video_id` that intake or the inventory already knows (409 `studio.identity_conflict`). A report that lists other assets holds the Video (`studio.package_assets_invalid`). The inventory is not written for an item another producer created.

`GET /v1/owner/studio/videos` filters by `status`, `mode` and `q`, pages with `page` and `page_size` (at most 100, default 25), and orders by `sort` (`title`, `mode`, `status`, `updated`, default `updated`) with `order` (default `desc`).

`progress` on each row and on the Video's detail says where the Video stands: a `step` (`script`, `visual`, `package`, `render`, `qc`, `publish`), a `state` (`queued`, `working`, `waiting_owner`, `held`, `failed`, `rejected` when the owner refused the finished video), the worker's `phase` while it narrates or renders, and `elapsed_seconds` since the state began. It is null once the Video is published or closed. `ve_api.studio.progress` derives it from the open task, else the pending gate, else the production of the latest package. There is no percentage because no worker measures one for these steps. `GET /v1/owner/studio/in-progress` lists at most 20 pieces of Studio work that are not an engine job yet, including a request whose Video does not exist until its first script is written (`video_id` null); such a row carries the `task_id` to cancel it with. The answer also has `runner` (`last_seen_at`, `silent`): the runner's claim and heartbeat calls are recorded, and it is silent after 600 seconds without one.

`GET /v1/owner/studio/held-tasks` leaves out held tasks that a newer task or revision replaced. It takes `page_size` up to 200.

The Studio page has four tabs, kept in the address as `?tab=`: `video` (the default, with the requests still being written), `tertahan` (held tasks that never became a Video), `produksi` and `biaya`.

Every status change is reported to the inventory as producer `studio` (same authority as `video_editorial`; migration `0014`), when an inventory credential named `studio` exists. `GET /v1/owner/studio/videos/{video_id}` shows the Video, its gates, tasks, latest documents, and the production status read from the same function as `GET /v1/videos/{id}`.

Not copied into Studio: files named `.gitkeep` and `topics/README.md`, which come with the editorial checkout.

## Built in S5: the owner's screens and actions

The dashboard section `#/studio` has three views: **Buat Video** (`#/studio/baru`; one input-type dropdown changes the label and help text; the form sends an `Idempotency-Key` made once per form, so a double click makes one Video), the **list** (filters by status and mode, search, pages of 25), and the **Video page** with the tabs Ringkasan, Naskah (original input, versions, a line diff between two versions), Storyboard (scenes from `scenes.json`), Aset, Scene, Suara, Task, Produksi, and Terbit. `#/studio/<id>?tab=<key>` opens a tab directly.

The Video page draws `progress` as a row of steps, and the list shows it in the column Langkah berjalan. Requests without a Video are listed above the list, and the overview (Ringkasan) shows all in-progress Studio work above the jobs.

Above the tabs, the **Langkah berikutnya** panel says in one sentence what is happening, who the Video waits for (Anda, Runner Studio, Video Engines, the Git catalogue, or nobody), and shows only the actions that apply. One pure function computes it from the editorial status, the pending gate of the current revision, the open and held tasks, the shadow flag, the owner, and the latest package's production status (`apps/dashboard/src/ui/nextStep.ts`, tested per status). The inventory pages of a Video and of a package show the same panel; for a Studio Video they link to its Studio page, and for a Git Video they say that the work happens in its Git catalogue until its package reaches the engine.

**Produksi** first offers **Gaya dan tujuan Video ini** (`Corrections`, from `GET /videos/{id}/corrections`): the visual style and the publishing platforms of the Video, each from the server's own list, with the reset that goes back to what the request or the package said. It is the way out of a hold about a style nobody draws or a platform nothing can reach, without starting a new Video. It then shows the TTS engine, model, and voice and the renderer, from `GET /v1/owner/studio/videos/{id}/production-info`: what the latest render recorded in its output's provenance (`renderer`, `narration`), otherwise the `media.tts` task parameters of the production's workflow version (or, before any package was sent, of the active version of the workflow intake would start: `intake.render_workflow_key`, else `intake.workflow_key`) and the `renderer` field of the Video's current `render-bundle.zip` (`bundle.json`, default `remotion`). Before the first package is sent, a complete voice profile of the [production settings](#production-settings) wins over the workflow's. It also shows why Remotion drew a Video that asked for HyperFrames (`renderer.reason`: `clips`, `size`, or `scale`), the models of the Video's AI pictures (`image_models`), and the state of the owner's voice setting (`voice_setting`: `none`, `set`, `incomplete`, or `invalid`; the last two are not applied).

**Terbitkan** gathers what used to need the QC menu: the QC result, the publication decision, the handoff, the upload state with its YouTube link, and the published metadata. It reuses the QC view filtered to the Video (`GET /v1/owner/reviews?video_id=`) and the publication metadata view. The QC menu (`#/qc`) asks only for outputs of Videos Studio does not own (`studio=false`), is left out of the sidebar while it has none, and moves a `#/qc/<artifact>` link of a Studio Video to that Video's Terbit tab.

Owner routes under `/v1/owner/studio` (session and CSRF like every owner write; each change is one transaction with an audit event):

| Route | What it does |
|---|---|
| `GET /videos`, `GET /videos/{id}` | List with `status`, `mode`, `q`, `page`; detail with gates, tasks, latest documents, assets, and the production status |
| `GET /videos/{id}/document?path=&version=` | One document version and the list of versions |
| `POST /videos/{id}/gates/script_review` | `approve` queues the `package` task; `request_changes` (notes required) stores `metadata/review-notes.md` as a new document version, queues a `revise` task, and sets `revision_required`; `reject` requires nonblank `notes` and closes the Video. After an owner rejection, `request_changes` starts a new revision for manual script review. While the Video needs revision, fresh notes can replace a failed or cancelled revision task. Its history stays intact. The action also works after the script passed by itself (see [Autonomy](#autonomy-stop_at-and-the-schedule-switch)) |
| `GET /videos/{id}/documents` and `PUT /videos/{id}/document` | **Berkas editorial** lists the lifecycle gaps. The owner can repair the listed editable paths. The write requires `expected_version` from the inventory (`null` for an absent file), rejects stale edits with `studio.document_stale`, and requeues a document-related package hold when the set is complete and visuals are ready. |
| `POST /videos/{id}/gates/pre_handoff` | Mode `manual` only: `approve` sends the package kept in the gate report, `reject` requires a nonblank `reason` and closes the Video |
| `POST /videos/{id}/tasks` | Build the package again (status `approved` or `on_hold`, script approved, no open package task) |
| `POST /tasks/{id}/retry`, `/cancel` | Retry a task on hold with a nonblank `reason`. The audit event keeps the previous hold reason and attempt count. Cancel a queued task or one on hold. A task the runner holds can be cancelled only while it belongs to a request without a Video; the runner's later result is refused |
| `POST /tasks/{id}/suggest` | Read-only. For a task on hold, returns `source` (`ai` or `default`), a `summary`, and a `note` the owner can use as the retry reason. `ai` comes from the acquisition router target (`visual.acquire.router_*` and its credential); a router that is unconfigured, unreachable, or answers outside the schema returns the fixed default for the task kind with `fallback_code`, never an error. The audit event `studio.task.suggested` keeps the source and model |
| `POST /videos/{id}/autofix` | One-click repair of a held Video. Derives the storyboard, adds a missing `deliverable_id` (from the handoff, the scenes, else the Video id), and, only when no editorial document is still missing, clears a package gate hold and queues the package again and puts the held tasks back with one more attempt. Returns `fixed`, `repackaged`, `requeued_tasks`, and `remaining` (each gap with its hint). Audited as `studio.autofix.applied`. A closed or sent Video gets 409 |
| `POST /videos/{id}/abandon` | Close an open Video, cancel what is queued, and cancel its engine productions still running |
| `POST /videos/{id}/promote` | Turn a shadow Video in review into a real one (removes `gate_policy.shadow`, audit event `studio.video.promoted`); 409 `studio.not_shadow` or `studio.not_promotable` otherwise. The script gate stays pending |
| `GET /videos/{id}/production-info` | The TTS voice and renderer of the latest production (Produksi tab) |
| `PUT /videos/{id}/tts-override` | Choose a Libra voice for this Video, stored in `studio_video.tts_override`; `engine: null` clears it. Unsupported engines are refused with `studio.tts_invalid_engine`. Its package uses it instead of the global `studio.tts.*` profile |
| `GET /videos/{id}/corrections` | The style and the publishing targets of this Video with the availability of each one now: every correctable style with the label the create form uses, and one entry per ready-or-not destination of the Video's brand. `editable` is false, with `locked_because`, once the Video is sent or closed |
| `PUT /videos/{id}/visual-style` | Correct the style of this Video, stored in `studio_video.visual_style`; `visual_style: null` goes back to the style its first request chose. An unknown style is refused with `studio.style_unknown` and the valid list, a style no online worker draws with `studio.style_unavailable` and the available ones, and a sent or closed Video with `studio.corrections_locked`. The next package uses it, so a Video held for a style it cannot draw continues with its script, narration, and assets |
| `PUT /videos/{id}/target-platforms` | Correct the platforms this Video asks for, stored in `studio_video.target_platforms`; an empty list or `null` goes back to the platforms the package report carries. A platform without a destination of the Video's brand is refused with `studio.target_platform_invalid` and the valid ones. The correction replaces the report's list, which is how a package rejected for an invalid target continues with the same Video |
| `POST /videos/{id}/tasks` with `kind: render` | Render again: builds and sends the package again from `approved_for_handoff` too (the pre-handoff gate is asked again), so the voice and render tasks run with the Video's voice. The global default stays Libra |
| `POST /videos/{id}/scenes/{scene}/regenerate` with `generator: ai` | A `scene_visual` task whose input says `generator: ai`: make the picture with the image router (AI first) |
| `GET /production-skills` | The user-invocable production skills the Create form and the schedules may choose: system and custom together (available flag, digest, compatible styles, origin, version) |
| `POST /schedules/{key}/production-skill` | Choose the production skill a fired schedule requests (`production_skill: null` or `"auto"` returns to Automatic), audit `studio.schedule.production_skill`; an unknown skill is 422 `studio.production_skill_unknown`, an unverified one 422 `studio.production_skill_unverified` |

A gate decision only applies to a gate that is still `pending` (409 `studio.gate_not_pending` otherwise), so a second click or a second tab cannot decide twice. A finished `revise` task checks the narration again and returns the Video to `in_review` with the same gate pending.

## Built in S6: schedules that make Videos on their own

`studio_schedule` rows fire themselves; there is no timer in the engine. Every claim first calls `schedule.fire_due`: for each active schedule whose `next_fire_at` has come, it queues one `discover` task (with the preset, the mode, the `shadow` flag, the `production_skill`, and `existing_titles`, the titles of every Topic and Family) and moves `next_fire_at` to the next occurrence of its cron (five fields, in the configured IANA timezone, default Asia/Jakarta, `studio/cron.py`). A missed occurrence is not made up.

Resume-First holds an occurrence back only while the same schedule has work a runner will pick
up (`queued` or `claimed` of its own requests). The existing queue resumes tasks in priority and
age order, using the stored documents and assets. A Video that waits for the owner — a picture to
choose, a script review, a note, a retry — is reported as `studio.schedule.owner_pending` and
never freezes later occurrences; a hold is not retried without limit, so resolve its cause and
use the task retry action. A request without a Video, or a rejected or superseded Video, no
longer blocks discovery. Work from another schedule or an unrelated manual request does not block
this schedule. The skip logs `studio.schedule.resume_pending` and leaves `last_fired_at` unchanged.

The backlog limit stops a schedule nobody watches: `studio.schedule.backlog_limit` (setting, 3
when empty) is the most Videos one schedule leaves open before it stops starting topics, and the
skip logs `studio.schedule.backlog_full`. It counts everything of that schedule that has not
reached intake and is not closed, so a Video waiting for the owner occupies a slot until the owner
finishes or abandons it.
A schedule also starts nothing while a part every Video needs is missing: a voice, render or QC
worker that never reported to this installation, or no saved AI connection for the script. The
topic and script would cost tokens for a Video that cannot be finished, or be held at once. The skip logs `studio.schedule.setup_missing` with the missing parts, and the schedule
page names each part with a link to its guide. A worker that is only off does not stop it. The next
occurrence fires once the part has reported.
After intake accepts the package, production continues through the ordinary Video Engines
jobs while the scheduler may start another topic at its next occurrence. No content PR or
Git sender is involved; Git remains the source for runner code, prompts and policy.

A runner session writes one brief to `research/briefs/`. On completion, `workflow.after_discover` takes its `title` (front matter or first heading) and creates a request from it, idempotent per `schedule:<key>:<slot>` (the slot is the occurrence's local time, because a schedule may fire several times a day), with `studio_request.schedule_key` and `shadow` set. The Video then follows the normal path.

A `develop` or `revise` attempt that fails with `scenes.invalid`, `result.invalid` or `claim.unsourced` (the session reported `{"outcome": "needs_human", "cause": "unsourced_claim"}`) gets one repair run per reason: Studio stores `input.repair = {reason_code, errors}` on the task, raises `max_attempts` by one and queues it again, and the prompt tells the session to fix exactly those errors, or to remove or soften the unsourced claim. When the documents were refused (`scenes.invalid`), the runner hands their text back with the failure (up to 400,000 characters, no assets) and the repair run finds them in its workspace, so it corrects them instead of writing them again; they upload even when unchanged. A second failure for the same reason holds the task for the owner. Unsafe input and policy violations are never repaired. The audit event is `studio.task.repair_granted`.

A title that equals an existing Topic or Family title (case and punctuation ignored) makes the task fail as `retryable` with `studio.duplicate_topic`; the title is added to `existing_titles` and the task runs once more. A second repeat leaves it in `hold`.

A develop task without a Video carries `existing_slugs`, the bounded list of existing Family slugs and Video ids. A session that reuses one of them in its files makes `complete` fail as `retryable` with `studio.duplicate_slug` before anything is stored; the repeated name is added to `existing_slugs` and the task runs once more, with the same name excluded. A second repeat leaves it in `hold`. Nothing is stored from the refused attempt, so no duplicate Video or Family is created.

A shadow schedule makes Videos that stop at `script_review` even in `automatic` mode (`gate_policy.shadow`), and the owner's approve returns 409 `studio.shadow_video`: they exist to be compared with the old scheduler, never to be sent. The Video page says so in a banner and offers "Jadikan video nyata" instead of the approval: `POST .../promote` removes the shadow flag in one transaction with an audit event, and the owner then approves the script like any other Video, under the same cost limits and gates. The guard on approve stays.

Studio Schedules manages independent schedules with daily, weekly or five-field cron recurrence.
The owner can edit or duplicate a schedule, pause and resume future occurrences, run one now, or
archive it while retaining the occurrence, request and video history. Run Now accepts an operation
UUID for retries and uses the same discover queue and backlog limit. Each queued occurrence keeps
its editorial instructions, topic selection, language, skill and production choices. A shadow
occurrence stops at script review. Publication still requires the existing authorization.
Migration `0035` adds optional schedule configuration and an archive timestamp.
The CLI remains available for existing installations.

## Built in I02: editorial profiles

An editorial profile is a reusable set of choices the owner applies to a manual Video or a
schedule: category, editorial instructions, target duration, visual style, production skill,
destination, language, and mode. It stands on one active preset, which supplies the brand, the
format, and the frame; the profile never replaces the preset contract.

`studio_profile` holds `profile_key` (a server-generated `p_` key, never derived from the title),
`title`, `preset_key`, `configuration` (`{}` when empty), `archived_at`, and the timestamps. A
request and a schedule may record the `profile_key` they were made from; the column is nullable,
so nothing made before I02 changes appearance.

| Endpoint | What it does |
|---|---|
| `GET /v1/owner/studio/profiles` | Every profile, archived last, with `preset_active` |
| `POST /v1/owner/studio/profiles` | Create one; the key is generated here |
| `PUT /v1/owner/studio/profiles/{key}` | Edit one; a rejected edit changes nothing |
| `POST /v1/owner/studio/profiles/{key}/duplicate` | Copy it under a new key and the title `… (salinan)` |
| `POST /v1/owner/studio/profiles/{key}/archive` | Keep the row, refuse new work, audit `studio.profile.archived` |
| `POST /v1/owner/studio/profiles/{key}/restore` | Clear `archived_at`, audit `studio.profile.restored` |

One resolver serves both admission paths. The owner create and preflight endpoints take an
optional `profile_key` query parameter; a schedule carries its `profile_key` in its body. The
effective settings are the preset defaults, then the profile configuration, then the explicit
request or schedule values, and they are validated by the same preflight contracts as a request
without a profile. A profile is refused with 404 `studio.profile_not_found`, 422
`studio.profile_archived`, 422 `studio.profile_preset_inactive` (the preset sync deactivated the
base), or 422 `studio.profile_preset_mismatch` when the body names another preset. A value in a
profile is checked before it is stored: unknown keys are rejected by the strict contract,
`target_duration_seconds` outside the format's bounds with `studio.duration_out_of_bounds`, an
unsupported language with `studio.language_unsupported`, a destination that is not ready for the
profile's brand with `studio.destination_unavailable`, and a skill that is not installed or not
verified with `studio.production_skill_unknown` or `studio.production_skill_unverified`.
Archiving is preferred over deleting because schedules and requests may still point at the row.

A profile snapshots work, never rewrites it. The request stores the effective settings in its
`overrides` and the `profile_key` it came from; a schedule stores the resolved configuration in
its own row. Editing, archiving, or duplicating a profile changes neither, and
`POST /v1/owner/studio/schedules/{key}/profile` is the explicit reapply: it keeps the values only
the schedule owns (`display_name`, `specific_topic`, `timezone`), revalidates, audits
`studio.schedule.profile_applied`, and never activates a paused schedule. A schedule without a
profile answers 409 `studio.schedule_no_profile`.

`sync_presets` reads and writes only `studio_preset`. A profile whose base preset the editor's
file set no longer carries stays exactly as it is and refuses new work until the preset returns or
the owner moves it; the sync never deactivates, rewrites, or deletes a profile.

The Dashboard manages profiles in Settings → Produksi. Create Video and Studio Schedules offer the
active profiles as an optional selector: choosing one fills the fields the form still lets the
owner change, sends `profile_key`, and never submits by itself. A profile that names voice,
caption style, or renderer is refused: those have per-Video owners (the voice profile, the
workflow's caption style, and the renderer the bundle picks), so this contract waits for a
downstream consumer rather than storing a value nothing reads.

Migration `0036` adds `studio_profile` and the nullable `profile_key` columns; both are additive
and leave existing rows unchanged.

## Built in I03: the content calendar

`GET /v1/owner/studio/calendar` answers what every schedule will do next and what it already did.
It is a read-only projection over rows that already exist — `studio_schedule` for the recurrence,
`studio_task` for the occurrences the scheduler queued, `studio_request` and `studio_video` for the
production each one reached — and it adds no table of its own.

| Field | Comes from |
|---|---|
| `schedules` | Every schedule, active or paused, with its cron, timezone, mode, shadow, archive time, planned topic and `next_fire_at` |
| `upcoming` | Each active schedule's next occurrences, from `cron.next_after`, bounded by `upcoming_days` (1–90) |
| `fired` | Schedule `discover` tasks inside the bounded date range, joined to the request and Video they produced |
| `manual_actuals` | Independent requests at their real `created_at`, with request and linked Video language/format distinguished |
| `publications` | Publication records with the actual `publication.published` audit timestamp |
| `horizon` | The explicit range (at most 365 days) or default `upcoming_days`/`history_days` window |

An occurrence is joined to the task that fired it by the scheduler's own idempotency identity,
`schedule:<key>:<slot>` with the slot in the schedule's local time, so a fired occurrence can never
show up twice. A manual run is one whose slot starts with `manual-`, and it is reported as
`kind: "manual"` rather than as a cron occurrence.

Nothing is invented. An upcoming occurrence carries `planned_topic` only when the schedule itself
fixes one (`specific_topic`); a discovery slot stays `null` until a runner writes the brief. A
fixed topic that already exists as a title is reported as a `duplicate_topic` conflict, because
`workflow.after_discover` will refuse it when the occurrence fires; a finished occurrence that
made no request is reported as `missing_request`. Both come from stored rows, not from guesses.

A paused or archived schedule contributes no upcoming occurrences but stays in `schedules`. A cron
that does not parse or a timezone that does not load is logged and read as Asia/Jakarta rather than
failing the response. The Dashboard's Kalender page shows month, week and agenda periods with
previous/next/today navigation and server-backed schedule, category, language, format, status and
profile filters. Manual requests remain actual-only; publication time is taken from the actual
publication event, never from a planned date. Owner navigation is GET-only.

Each manual request in the calendar also carries the `task_status` of its newest task and the `hold_reason` when it is held.

## Built in S7: read-only import and adoption of Git Videos

Studio links to the editorial source and opens a GitHub issue form to request adoption. Opening the form leaves ownership unchanged. Studio checks ownership under a row lock before editing the Video and returns 409 `studio.git_owned` for Git records.

The Videos of the old Git catalogue were imported once with `owner = git` and stay a read-only archive; Studio refuses changes to them (`studio.git_owned`). The import and adoption code (`ve_api.studio.legacy`) was removed on 2026-12-31, after we confirmed it was no longer used.

## Built in S8: scene-level pictures

After final publication, scene reads remain available. Upload, selection, locking and regeneration
return `409 studio.video_final` for a finalized Video. Create a new Video to change the visuals.

`studio_scene` keeps one row per scene of a Family (brief, strategy, position). `sync_scenes` fills it from `scenes.json` and `ASSET-MANIFEST.md` after every develop, revise, and import: the brief is the scene's `visual_brief`, or the role text of its first manifest row; the strategy is the first shot kind of `video.visual_plan`. A changed brief marks a locked picture `stale_upstream`; the picture stays and the owner decides.

A `studio_asset` row with `candidate_of` set is an option for the picture in use, not part of the Video. Materialize and the package skip options. Two things add options: a `scene_visual` task (the owner's "regenerate", with optional notes) and an upload. A `scene_visual` task may write only plain PNG, JPEG, or WebP files directly under `videos/<id>/assets/candidates/<scene>/`; anything else fails the task (`studio.scope_not_allowed`).

The owner's screen is the Scene tab (`GET /v1/owner/studio/videos/{id}/scenes`). Choosing an option (`POST .../scenes/{scene}/choose`) writes the picture under a new name (`<stem>-<sha8><ext from the media type>`), supersedes the old one, replaces that asset's row in `ASSET-MANIFEST.md` as a new document version, and queues a package task when the Video was already `approved` or `approved_for_handoff`. The narration is reused (`tts.reused`). A locked picture is never replaced (409 `studio.asset_locked`); only Studio-owned Videos change (409 `studio.git_owned`).

Uploads (`POST .../scenes/{scene}/upload`, raw body, 15 MB; a GLB model 100 MB) are checked by magic bytes, sized from the header before decoding (at most 40 million pixels, 64 to 8192 on a side), and re-encoded to PNG without metadata with Pillow. SVG and video are refused. We used Pillow because the API image has no ffmpeg; the plan said ffmpeg. `GET /v1/owner/studio/assets/{id}/content` serves a picture with `nosniff` and `Content-Security-Policy: sandbox; default-src 'none'`.

The option records the task id, the brief, and the notes, and since the [production settings](#production-settings) also the model and prompt of an AI image (`provenance.generator = ai`, `model`, `prompt`), matched by SHA-256 from `reports.images` of `complete`. Pictures made before that, or by a runner that does not report them, have none, and the Produksi tab says "Tidak tercatat".

## Built in S9: the voice profile and the pronunciation lexicon

A preset may name a voice profile in `defaults.voice` (`StudioVoiceProfile`): `engine` (`f5`, `libra`, `piper`), `model`, and `voice` for Libra or `nfe` for F5 and Piper (a Piper profile carries the lowest `nfe`, which its parameter model requires and Piper ignores), checked the same way as the render worker's `TtsParameters`. The Video page shows it on the Suara tab. The preset's profile is a record, not a switch: the voice a render speaks comes from the workflow (`production-render`, Libra voice `nina` by default), because task parameters belong to the workflow definition and an instance cannot override them (issue #272). The owner's voice profile in the [production settings](#production-settings) is applied, for all presets, by publishing a copy of the render workflow.

The Family has a pronunciation lexicon: a Studio document `families/<slug>/lexicon.json` (`kind lexicon`), edited with `PUT /v1/owner/studio/videos/{id}/lexicon` (at most 500 entries of 80 characters; whole-word, case-insensitive unless `case` is true). `runner/scripts/lexicon.py` applies it, after the language's own `config/lexicon/<lang>.json`, only when it builds `narration.script`. The deliverable, the captions, and the on-screen text keep the original spelling. A changed lexicon changes the script bytes, so the audio is made again and the pictures are not; an approved Video gets a package task at once.

The voice preview (Suara tab, "Dengarkan"): `POST /v1/owner/studio/videos/{id}/voice-preview` takes a text of at most 300 characters, applies the Family's lexicon, and starts a workflow instance with one `media.tts` task. A task's parameters belong to its workflow definition and an instance cannot override them, so each voice profile gets its own published definition, `studio-voice-<hash of the profile>` (publishing the same profile again is the same version). `GET .../voice-previews/{instance}` gives the state and `GET .../audio` streams the first WAV of the `audio.narration` zip. One preview of a Video runs at a time, and the same text and voice are reused (`tts.reused`). Studio does not run a voice: a render worker with the TTS capability must be attached to the stack. The dev stack has none, so the instance was created and queued with the right parameters but no synthesis ran there (see the report in "Menunggu owner").

Background music is built after S9 (below). Sound effects are not built.

ST4 (narration granularity): the render worker already speaks sentence by sentence and writes one WAV per scene; only the reuse key covers the whole script. See `docs/studio-st4-report-2026-12-12.md` in the workspace for the measurement.

## Built in S10: more languages

`POST /v1/owner/studio/videos/{id}/languages` queues a `translate` task on an approved Studio Video; the task input names the language. The session writes only the new Video (`videos/<family_slug>_<lang>_<format>_<edition>/`): the source and the Family stay as they are, and the API refuses a write anywhere else. `workflow.after_translate` checks the identity (same Family, the requested language, the same scene IDs in the same order), creates the Video with the source's preset and mode, and opens its script gate like any new Video. A translation links its own assets to the scenes but never rewrites a brief.

We did not move the pictures to the Family scope (the plan said we would). Files are stored by hash, so a picture copied unchanged into the new Video is the same artifact and costs no storage and no `scene_visual` task; only an asset with text in it becomes a new file. Moving the scope would have changed the S8 screens and the package of every existing Video for no gain. `GET .../languages` lists the Family's Videos and the translations in progress; the Video page has a "Tambah bahasa" form.

## Built in S11: the cost ledger and its limits

`studio_cost` (migration `0017`, append-only) stores what a finished attempt reported: the session's `total_cost_usd` and the image generator's `image_cost_usd`. `generate_image.py` appends the owner's price per image (`VE_IMAGE_COST_USD`, because the router reports none; the runner sets it from `studio.image.price_usd` in the claim) to `.studio/image-costs.jsonl` and `studio_client.py` sums it. Amounts must be finite and between 0 and 1000.

Migration `0022` adds two columns to the ledger: `engine` (which CLI did the work) and `basis` (`actual` when the CLI reported the amount, `estimated` when it came from measured history, `unknown` when the CLI reported none). A session row is now always written, zero with `basis = 'unknown'`, so an attempt whose engine reports no cost is visible instead of missing; a failed claim still records nothing.

Every claim carries a `budget` block: the day's limit, what is left of it, and the average actual cost per engine over the last 30 days. The runner does not choose an engine: the model comes from the saved chat routes. See [the runner bundle](../../runner/README.md).

Three managed settings (group Studio) hold the limits, all empty by default: `studio.cost.daily_usd` (all AI tasks, per UTC day), `studio.cost.preset_daily_usd` (per preset, per UTC day), and `studio.cost.video_usd` (per Video, in total). A claim skips AI tasks (`discover`, `develop`, `revise`, `translate`, `scene_visual`) that a limit covers; the task stays `queued` and runs when the limit is raised or the day ends. `package` takes no AI and is never held back. The owner gets one notification per scope per day (`studio.cost_limit`).

Many routers report no price, so a limit in dollars never sees those sessions. The Biaya page therefore shows an estimate beside the dollars (`estimated_idr` per day and per format): the tokens of the sessions without a price times `studio.token.price_idr`. Two more settings count tokens, in millions, input and output together: `studio.token.daily_million` (all AI tasks, per UTC day; empty: no limit) and `studio.token.video_million` (per Video, in total; empty: 12, about twice the 90th percentile of a short Video). `0` means no limit. The tokens are read from the stored `usage` of finished attempts, so a failed attempt, which reports none, is not counted. A limit is checked before a task starts; it does not stop a running one. The Studio cost tab lists the limits that are used up, and the Video page says that its task waits for one (`over_limit`). `GET /v1/owner/studio/costs` and the Studio list show today's spend, the last seven days, and the limits; the Video page shows its own cost.

Every engine reports its use under the same names: `input_tokens` (without the cache), `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens`, and `num_turns` for the steps. A session stopped by the deadline after it wrote its result keeps what it had reported. OpenCode reports from before 2026-12-31 have the cache inside `input_tokens` and no steps; their total is still right. From these reports `GET /v1/owner/studio/costs` returns `usual`: per task kind and Video format the median and 90th percentile of tokens, the median steps and time, and how many tasks needed another attempt, over the last 30 days. A group with fewer than three reports is left out. The cost tab shows the table, and the create form shows the line for writing a script of the chosen format. `estimated_idr` uses `studio.token.price_idr` and is empty when a provider reported a price.

## Built in S12: closing the Git write path (code only)

Video Studio is the only way to make a Video (2026-12-24). The `/video` skills need only a video-engines checkout or the runner bundle: outside a Studio task they make a Studio request (`studio_client.py request`, a token with scope `request`), and inside one they write the Video files in the task workspace.

## After S12: speaking only the changed scenes, and background music

Both are owner decisions we then built (ST4 and ST14 in `KEPUTUSAN.md`, 2026-12-12), in one pull request.

**ST4, narration granularity.** We measured it first (per-scene audio is identical to audio from the whole script; one changed scene costs 16.2% of a whole narration). We then chose a spoken-scene cache in the TTS worker over a per-scene `reuse_key` and `narration.script` version 2, because nothing in a contract needs to change: [narration lifecycle](narration-lifecycle.md), "A script with some scenes changed". It is off until `VE_RENDER_SCENE_CACHE_DIR` names a persistent folder, and only Libra uses it.

**ST14, background music.** One track per Video, no sound effects, no music library on the platform. The Suara tab uploads the track with its license (`PUT /v1/owner/studio/videos/{id}/music`, raw bytes, license and levels in the query; `GET` and `DELETE` too). The audio is the Studio asset `videos/<id>/assets/music/<name>` and `music.json` is a versioned document that names it by SHA-256; replacing or removing the track supersedes the old asset and repackages an approved Video. `studio_package.py` builds a render bundle of version 4 from them, and the render worker mixes the track under the narration after the render ([render bundle, version 4](render-bundle.md)). Removing the music writes `{}`, which the producer reads as "none".

## Built in S13: visual requirements, demands, and frozen bindings

A session now says what its Video must show, not which asset to use. Beside `scenes.json` it writes
`videos/<video_id>/visual-requirements.json` (contract `visual-requirements@1`): one entry per
subject, prop, place or texture with `requirement_key`, `concept`, `category`, the `scene_ids` that
need it, and the `features`, `actions`, `projection`, `style`, `factuality` and `preferred_formats`
an asset must support. Nothing in the document is an asset name, an asset ID or a file: an unknown
subject is a description like any other, so no Video Idea is refused for naming an asset the
registry does not have. A sidecar that does not parse is recorded (`studio.visual_requirements_invalid`)
and skipped; it never fails the session that wrote it.

The engine keeps one row per requirement and revision in `visual_requirement`. `sync_requirements`
runs after develop, translate and revise: a readable sidecar replaces the revision's requirements, a
removed need deletes its row and reconciles the demand it pointed at. A session that writes no sidecar
keeps working: its scene `assets` become requirements with `source = scenes` and `required = false`,
so nothing a Video already declares suddenly holds its package.

### The resolver, in one fixed order

For each required entry the resolver tries, in this order: nothing (a scene lock is the scene's own
mechanism), then the best **approved** version, then an existing pending demand for the same
compatibility fingerprint, then a new demand. Reuse is decided by compatibility, never by name:
the category must match, every declared feature must be in the version's vocabulary (asset tags and
manifest tags, features, capabilities), every declared action must be in the version's capabilities,
a declared projection must match the version's, a `documentary` requirement refuses a stylised
version, a `preferred_formats` list must contain the version's format, a declared style must match
the version's manifest style or vocabulary, and a licence that forbids commercial use or derivatives
is incompatibility. A version with a failed validation is never reused. Among the compatible ones the
resolver prefers an exact tag match and then more declared matches; ties fall to the older asset.

Word matching cannot reach a model without descriptive tags (one migrated from a legacy skill
runtime carries only the migration tag) or a brief in another language. For full 3D the shortlist
therefore also lists every other compatible model with its `name` and `asset:<slug>`, models named
by the brief or sharing words with it first, at most 24 entries in all. The authoring session judges
whether a scene shows that subject. A requirement is satisfied by such a model only when it declares
`asset:<slug>` and the asset's own category; rights, projection, format, declared actions and
validation still apply. `actions` lists movement of parts that the narration explains, and may name
a rigid rotation of the whole object ("ring spins about its axis"), which a still GLB satisfies: the
scene's choreography turns it with a `spin` motion. A GLB that stands still never satisfies a need
with any other `actions`, also when it is named this way: the shortlist entry says what a model's
parts do in `actions` (empty: it stands still), and the engine
[generates a moving one](visual-acquire.md#aset-buatan-enam-engine) or the scene keeps its picture. A
flat picture ignores `actions`: the composition moves it whole. A model nothing asks for is not bound, and the procedural object stays. When the
model replaces the object, the primitives parented to it are that subject's procedural stand-in and
are dropped with their motions; figures, labels and other bound subjects stay on it.

A discovery, authoring or translation session is told how long it has and to write `.studio/result.json` as soon as the gates
accept (a discovery: as soon as its brief is written). A session stopped by the deadline after it wrote that file is collected as finished work and
still passes every gate; one stopped before it fails as `opencode.timeout`. A discovery researches for 11 of its
15 minutes. If it has no result by then, the runner starts one short session in the same worktree that
writes the brief from the pages in `.studio/facts/`, without fetching new ones.

A requirement may declare no `features` at all. The category alone then decides nothing: every
approved model of that category would be "compatible", so a requirement for a wall painting reused
a chair and the gate reported success while the wrong subject was frozen into the package.
Automatic reuse therefore needs one positive signal from the requirement and the asset itself —
a declared feature, or a word the asset carries (its name, tags or manifest vocabulary) appearing
in the requirement's `concept`. An owner who attaches or approves a version for a demand makes that
choice explicitly, so their decision is not filtered by this rule.

The catalog files every rigid object as `prop`. A session may also say `object`, `subject`,
`structure`, `vehicle` or `item`; those find the same models, but a requirement without `features`
then needs a whole name or tag of the model in its `concept`, because one shared word is too weak.

### Every need is made

The engine never turns a need into an optional one. A need with no catalog model is `made` when each
of its scenes shows something of its own: a composition with an object other than a label, an asset,
or a chosen photo or generated picture. The reason says whether an object carries the
`requirement_key`; without that the engine only knows that the scene has a picture, not that the
picture shows this need. A `made` need holds nothing. A need that a scene shows nothing for, or that
a shot binds as a file, stays required and is reported as missing.

With `VE_VISUAL_ASSET_DEMANDS_ENABLED` on, a `made` need that a 3D model could serve also gets a
demand, for later Videos; the Video keeps its drawing. The coordinator then
[searches the free catalogs](visual-acquire.md#pencarian-otomatis-untuk-permintaan) once per demand.

An incompatible version is never substituted for a compatible one, and a lower-quality primitive is
never used to fill the gap: the requirement keeps waiting, with the reason recorded
(`features:green dress`, `actions:run`, `projection:flat`, `factuality`, `format:glb`, `licence`,
`validation_failed`). A requirement the session itself marked optional, with nothing compatible and
no scene that shows it, becomes `optional_missing` and blocks nothing.

### Demands are shared, and one approval resumes every Video

A demand is identified by a **compatibility fingerprint**: the normalised concept, category,
projection, style, sorted features and actions, factuality and formats. Two Videos asking for the same
thing share one demand (a partial unique index keeps one open demand per fingerprint), and two
different needs are never merged even when they read alike. A demand is `open`, `paused`,
`satisfied` or `cancelled`; its `waiting_reason` says what is missing.

The owner fulfils it by attaching a version (`POST .../demands/{id}/candidates`), approving a
candidate (`POST .../demands/candidates/{id}/decision`), or satisfying it directly
(`POST .../demands/{id}/satisfy`). Every path runs the same compatibility check, so an incompatible
attach is refused with `visual.asset_incompatible` and its reason. Satisfying a demand marks it
`satisfied`, re-resolves every linked requirement, and resumes each Video whose gate is automatic.
Resuming is idempotent: a Video with a `package` task already `queued` or `claimed` is not queued
again, and a second approval of the same candidate is refused with `visual.demand_not_open`, so a
lost or duplicated event cannot produce two packages. A demand whose fulfilling version is later
quarantined or deprecated reopens (`visual.demand_stale_version`) and is searched for again by itself,
and its requirements wait instead of pointing at a version the registry no longer trusts. A demand that no requirement points
at any more is cancelled rather than left pending.

### The package waits, and then pins exact versions

`enqueue_package` asks the gate first. While a required requirement of the current revision is not
resolved, no `package` task is created: the gate report of `script_review` carries
`visual_wait` with the blocked requirements, their reasons and their demand IDs
(`studio.visuals_pending`), the Video stays `in_review`, and the owner sees exactly what waits and
how to fulfil it. This is what replaced an unexplained `HOLD`: a missing picture is now a demand the
owner can act on.

When the gate passes, `freeze` writes one `visual_binding` row per resolved requirement: the exact
asset, version, artifact, SHA-256, size, format, the version's files with their own artifact IDs and
hashes, and the scenes it serves. The same list becomes a versioned document
`videos/<video_id>/visual-bindings.json`. Freezing the same revision twice is a no-op, and a binding
is only rewritten when its version changes.

Materialize copies the frozen files from artifact storage into the runner's input at
`.studio/visual-assets/<requirement_key>/<path>` and writes `.studio/visual-bindings.json`, each file
pinned by its SHA-256 like every other material. A version whose bytes are one file — a `.glb`, a
`.png` registered without a file list — freezes that file as its own `primary` entry, so a binding
never names a version whose bytes the package does not carry. A render never fetches an asset from
the source it was imported from. Before the handoff, a package built with a version that is
no longer `approved` is [made again without it](visual-acquire.md#pencarian-otomatis-untuk-permintaan),
and `verify` stops the package when its artifact is gone, or an artifact's bytes no longer match the frozen
hash, and the handoff reason names the requirement.

### The owner's screens

`/v1/owner/visual-assets/demands` lists demands (search, state, category, priority, linked Video
counts; `limit` up to 100, `page` from 1, `sort` `concept`, `state`, `priority`, `videos`, `candidates` or `updated` with `order`, and the `total` of the filter), `.../demands/{id}` shows one with its specs, linked Videos, revisions, scenes and
candidates, `.../demands/{id}/manifest` exports a portable document a person or a worker can produce
the asset from, `.../demands/{id}/compatible` lists the category's approved versions with the reason
each cannot serve, and `.../videos/{id}/visual-requirements` returns a Video's requirements, its
blocked list and its frozen bindings. Pause, reopen, cancel and priority are separate routes, each
recording its reason in the audit trail. The dashboard's Asset Demands tab is the Demand Inbox and its
detail page; the Video page's "Visual" tab shows requirement progress, what waits, and a link to the
demand that unblocks it. Every action on those screens is the route above.

The Video detail the owner loads first carries the same blocked list as `visual_wait`: the requirement
key, its concept, the state, the reason, and the demand id. The Next Step reads it, so a Video whose
automatic gate passed and whose package waits says which visual is missing and links to the Visual
tab, instead of reporting that nothing is happening.

### The people of a story

A biped `figure` is drawn with a model the owner can replace. The approved characters ship with the release ([Humanoid Low Poly v1](../../assets/humanoid/README.md)); the API registers and approves them at start (`VE_VISUAL_SEED_HUMANOIDS`, default on). A version the owner withdrew stays withdrawn.

`GET /v1/owner/visual-assets/humanoids` lists the four characters with what draws them, every registered model with a skeleton, and why one cannot be chosen. `PUT .../humanoids/{character}` takes `{choice, colours}`:

| Setting | Value | Default |
|---|---|---|
| `studio.humanoid.<character>` | a version id, or `procedural` for the built-in figure | empty: the approved character |
| `studio.humanoid.<character>_colours` | `#rrggbb` per slot the model carries | empty: the model's own colours |

`<character>` is `man`, `woman`, `boy` or `girl`. The route checks a choice before storing it: approved, source and licence verified, stored bytes intact, skeleton and clips usable. The generic settings route refuses these keys (`setting.managed_elsewhere`). Sending `null` and no colours returns to the approved character.

Studio and Scheduler share one path. A package claim carries the models and colours in `.studio/task.json` (`humanoids`) with the files in `.studio/models/`, and `runner/scripts/casting.py` gives each person the owner's model first, then the approved one, then the built-in figure. One figure `id` keeps one model and one set of colours in all scenes. The choice is read when the package is claimed, so it reaches the next package and never a rendered video. The Video page names who drew each person and why a first choice was passed over.

### The gate is a feature flag, and it does not downgrade silently

Registry lookup runs regardless of the visual gate switches. `VE_VISUAL_ASSETS_ENABLED` turns the
waiting gate on. `VE_VISUAL_ASSET_DEMANDS_ENABLED` enables persistent demands: for a `made` need on its
own, and for a missing need when the gate is also on. Both default to on; an explicit `0` switches one off.
With the gate off, compatible approved assets are still reused and missing assets hold nothing. The same rules serve Studio and Scheduler through
`visuals.sync_requirements` and `visuals.gate`. Frozen bindings still undergo integrity validation.

A requirement is only satisfied by a version that has what the requirement asks for — the actions,
features, projection, format, style, factuality and category of the scene it serves. When an approved
version lacks one of those, the gate does not fall back to primitives or to an approximation: it
records a `capability_gap` (the channel, the missing values, and the recovery text) in the blocked
requirement, and the reason the owner reads names what is missing and where to ask for it
(`... (actions:run; attach an approved asset that supports the action 'run', or request one in Visual
Assets)`). A requirement the renderer cannot serve at all — an unsupported motion, a projection the
renderer does not draw — is refused the same way, with the capability named, never drawn anyway.
Assets that are optional are the only ones dropped, and only when the scene still reads without them.

### What this wave does not do

It does not generate an asset to fulfil a demand and does not match by embedding similarity: a person
approves the bytes that fulfil a demand, also when the catalog search found them. Requirements
derived from `scenes` stay optional by design, so old Videos keep their package without a library.
The gate only decides whether what is approved is enough. `compose@1` documents keep validating through the same module and render exactly as before;
`compose@2` is the additive template described in [Render bundle](render-bundle.md).

## Production settings

The group "Studio: Produksi" of the managed settings (dashboard Pengaturan: the Video, Suara and AI & Biaya pages) holds how Studio makes pictures, renders, and speaks. They live in the database only; an empty value uses the default.

| Setting | Default | Where it applies |
|---|---|---|
| `studio.image.base_url`, `studio.image.model`, credential `studio.image_api_key` | empty | The claim of a `develop`, `revise`, `translate`, or `scene_visual` task carries `production.image` (`base_url`, `model`, `api_key`, `strategy`, `price_usd`) once the three are set and the key opens |
| `studio.image.price_usd` | empty | The runner exports it as `VE_IMAGE_COST_USD`; the cost ledger (S11) takes it from the session's report as before |
| `studio.token.price_idr` | `230` | `production_view.py` multiplies it with the tokens of attempts that have no reported session price and returns `spend.estimated_idr`. Worked out on every read: it is not in `studio_cost`, does not count toward `studio.cost.*` (the token limits do count those sessions), and a new price also changes the estimates of older Videos. `0` gives no estimate |
| `studio.image.strategy` | `ai_first` | Sent with the image settings. The scene skills read it (`VE_IMAGE_STRATEGY`): with the router configured, `ai_first` (and any value other than `stock_first`) makes every scene that shows a subject, place, object, or event a picture from `generate_image.py`, and `compose@1` only for scenes that need exact labels, numbers, or a precise mechanism; `stock_first` searches stock before generating |
| `studio.image.fallback_base_url`, `studio.image.fallback_model`, credential `studio.image_fallback_api_key` | empty | A second provider the runner calls only for a scene the first one failed: `production.image.fallback` (`base_url`, `model`, `api_key`) travels in the claim when all three are set. Each scene tries the primary, then the fallback, then falls back to a drawn picture and a QA note |
| `studio.render.renderer` | `auto` (the first renderer the worker carries that can draw the bundle; a named one is never swapped) | The claim of a `package` task carries `production.renderer` |
| `studio.package.nearby_picture` | `true` | The claim of a `package` task carries `production.nearby_picture`; see [Visual coverage of a scene](#visual-coverage-of-a-scene) |
| `studio.tts.engine`, `model`, `voice` (Libra) | empty | Applied when Studio sends a package; the dashboard offers only the [supported values](#production-settings) |

**Image router and its key.** The key is an encrypted service credential, entered in the same tab and never returned (decision). Only a `runner` claim of a picture task carries it; it is not stored with the task and not audited or logged. The editorial runner (`studio_client.py image-env`) writes it to a 0600 file in the task's scratch folder for the session (`VE_IMAGE_URL`, `VE_IMAGE_MODEL`, `VE_IMAGE_KEY_FILE`, `VE_IMAGE_COST_USD`) and deletes it at the end; a claim without image settings leaves the session with its user's own variables. The optional second provider travels the same way (`VE_IMAGE_FALLBACK_URL`, `VE_IMAGE_FALLBACK_MODEL`, `VE_IMAGE_FALLBACK_KEY_FILE`) and is tried per scene only when the primary fails. "Uji koneksi" (`POST /v1/owner/image-router/test`) asks `GET {base_url}/models` from the API with the saved key and offers the model list as a dropdown; `?source=fallback` tests the second provider with its own address and key. The address must therefore be reachable from both the API and the runner host. `GET /v1/models` of the local provider advertises `capabilities.sizes`, and `generate_image.py` picks the size whose ratio matches the scene instead of asking for a square; a provider that answers HTTP 400 to `size` is retried once without it.

**Picture provenance.** `generate_image.py` appends `{sha256, model, prompt}` per image to `.studio/image-provenance.jsonl`; `collect` sends them as `reports.images` (at most 100; a model name of up to 100 characters, a prompt of up to 2000), and `complete` merges `generator`, `model`, and `prompt` into the provenance of the task Video's assets with that hash.

**Renderer.** `runner/scripts/build_bundle.py` writes the renderer into `bundle.json` (the producer chooses it, [render bundle](render-bundle.md#choosing-the-renderer)). HyperFrames is asked for only for a bundle without clips at 1080x1920; otherwise the bundle asks for `remotion` and records `renderer_requested` and `renderer_reason` (`clips` or `size`). The render worker falls back to Remotion itself when HyperFrames is asked for at a `scale` other than 1.0 or with clips and it offers Remotion, and records `renderer_fallback` in the output's provenance. A worker that offers Remotion but not HyperFrames (production today) renders a bundle that asks for HyperFrames with Remotion, so a Video never holds for it; the output's provenance records `renderer_requested` (`hyperframes`) and `renderer_fallback` (`unavailable`), and the Produksi tab shows "Remotion (diminta HyperFrames, tidak tersedia di worker)". Only a worker that offers neither the asked renderer nor Remotion, or a bundle that asks for `remotion` at a worker with HyperFrames alone, refuses with `render.renderer_unavailable`. To get HyperFrames drawing, enable it on the worker (`VE_RENDER_WITH_HYPERFRAMES=1`, `VE_RENDER_RENDERERS=remotion,hyperframes`).

We set the default to `hyperframes` because its path for a bundle without clips is exercised by the worker tests (`test_render_hyperframes_mux.py`, with a stand-in browser and real FFmpeg; FFmpeg tests run locally, not in CI) and it was measured on the target host. It is a default we chose, not confirmed by the owner: a real render comparison of both renderers on the Dell is still to be done, and switching back is one setting change.

**Voice.** Task parameters belong to a workflow definition, so `handoff.send` publishes a copy of the render workflow (`intake.render_workflow_key`, else `intake.workflow_key`) whose `media.tts` tasks have the owner's profile as parameters, named `studio-render-<hash of base key and profile>` (the same profile again is the same version), and intake starts that one. For Libra the task's parameters are `{"engine": "libra", "model": "Libra-TTS", "voice": "<voice>"}`, which `TtsParameters` of the render worker accepts. Without an owner subject, a base workflow without a voice task, or when the copy cannot be published (logged), the base workflow is used and the Produksi tab shows the voice the render really used. The voice runs only where a worker offers that engine (Libra needs `VE_RENDER_WITH_LIBRA=1` and `VE_RENDER_VOICE_ENGINE=libra`); a Libra task on an F5 worker fails with `tts.engine_unavailable`, never speaks F5.

**Long videos.** Studio reads the format from the Video record at handoff. For `long`, the derived workflow key ends in `-long` and `media.render` gets the owner setting `studio.render.long_limit_minutes` (10, 15 or 20 minutes of narration; default 15, not confirmed yet) as `max_seconds`, in place of the value of the base workflow. The limit is part of the derived key, so another limit is another workflow. This applies even without a voice override. Requests, schedules and profiles refuse a long target above the same setting and say where to change it. The orchestrator gives a render allowed past 600 seconds proportionally more time than the `render` time limit (15 minutes: 1.5 times), because rendering time follows the length of the video. A narration over the limit fails with `render.too_long`, whose detail holds `seconds` and `max_seconds`. A retry of that task keeps the limit of its workflow: raise the setting, then use "Render ulang" in the Produksi tab of the Video, which sends a new package. Short videos use the 600-second worker default. The renderer still expects vertical 1080×1920 input. A failed short job keeps its original limits and history. Create a separate long Video and run editorial checks again to preserve a longer story.

**Production voice values.** Production settings and options come from the active Libra worker contract; historical task and preset profiles remain readable for provenance and artifact reuse, but cannot be selected for new synthesis:

| Engine | Model (the only one) | Voice | `nfe` |
|---|---|---|---|
| `libra` | `Libra-TTS` | required: `nina`, `sofia`, `aliya`, `maya`, `omar`, `jon`, `bob`, `sam` | none |

`GET /v1/owner/production-options` gives the dashboard this list, so the dropdown is not a second copy. The same engine and model are enforced on save. A stored legacy engine is shown as invalid and is not applied; choose Libra to recover. Worker tasks with historical non-Libra parameters fail with `tts.engine_unavailable` before synthesis and never fall back. Libra reports unsupported script languages as `tts.language_unsupported` with the rejected language in task details.

**A stored value that no longer fits** (saved before these lists existed, for example the model of another engine) is not applied and not hidden: `voice_setting` is `invalid` (a model that is not the engine's) or `incomplete` (Libra without a voice), the Produksi tab of a Video says so, and Pengaturan, Suara shows the value as "Tidak valid: <value>, pilih ulang". A claim or a package send never fails because of it: the base workflow's voice is used until the owner picks again.

## Telegram messages about Studio Videos

The `notification` table and the senders of HOLD notifications also carry these kinds (Indonesian text, ids and reason codes only, never content; the link is `<VE_NOTIFY_DASHBOARD_BASE_URL>/#/studio/<video_id>`). Each row is written in the transaction of the event and has a `dedupe_key`, so a scheduler cycle or a replay never repeats a message.

| Kind | Written when | `dedupe_key` |
|------|--------------|--------------|
| `studio.video_accepted` | `handoff.send` moves the Video to `approved_for_handoff` (intake accepted the package; a replay writes nothing) | `studio-accepted:<video>:<package revision>` |
| `studio.video_failed`, source `task` | `queue._settle` puts a Studio task on `hold`: a fatal failure, or the last attempt failed or its lease expired. Only the reason code is sent, never the runner's detail | `studio-failed:task:<task>:<attempts>` |
| `studio.video_failed`, source `gate` | `workflow.hold`: the pre-handoff gate or the send to intake put the Video on hold | `studio-failed:gate:<video>:<revision>:<time>` |
| `studio.video_failed`, source `render` | A task of the render workflow of a Studio Video goes to HOLD. It replaces the plain `task.hold` message for that task (one message per event, now with the Video and its page); the 24-hour reminder stays `task.hold_reminder` and gains a `Video:` line. Task state `FAILED` has no transition into it, so HOLD is the only way a render fails | `hold:<task>:<time>` |
| `studio.video_published` | The upload of a Studio Video becomes `PUBLISHED`, by the publisher pass or by the owner resolving an uncertain upload. Other Videos send nothing | `studio-published:<publication>` |
| `studio.ready_to_publish` | The orchestrator pass finds an output of the latest package of a Studio Video that is `approved_for_handoff`, not final, and changed in the last 7 days, that passed QC, has no decision, and waits for the owner. The reason (`stop_at_ready`) is in the message | `studio-ready:<video>:<artifact>` |
| `studio.schedule_ran` | `schedule.fire_due` queues a `discover` task. It is sent at fire time (the topic is not known yet); one per occurrence | `schedule-ran:<schedule>:<slot>` |
| `studio.schedule_missed` | The orchestrator pass finds an active schedule whose `next_fire_at` is more than `VE_NOTIFY_SCHEDULE_MISSED_MINUTES` (default 30) in the past. A schedule fires only inside a runner claim, so this means no runner claimed. One per occurrence | `schedule-missed:<schedule>:<slot>` |
| `notify.test` | The owner pressed "Kirim pesan uji" | one random key per press |

`POST /v1/owner/notifications/test` (owner session and CSRF) builds the senders from the saved settings, writes a `notify.test` row, and delivers that row at once, so the owner sees the outcome (`sent`, `failed` with the error code, or `no_channel`, which writes no row). A failed test is not retried by the orchestrator. The audit event `notification.test` records the outcome and the channel names only, never the token or the chat id.

Defaults we chose, not confirmed yet: one message per event for failures, publications, and schedules. A daily summary that replaces the per-event schedule messages is not built.

## I04: editorial memory for discovery

A new discovery task carries a read-only `input.editorial_memory` snapshot in `.studio/task.json`.
The discovery prompt reads it in the existing session. Older tasks without the field still work.
Version 1 includes up to 40 Videos with current status, Topic, Family, taxonomy, series and episode,
20 accepted requests still awaiting development, and 20 explicit owner review decisions with reasons.
The query matches the preset brand, base language and format across schedules. It ranks the same
schedule first, then matching category and recent activity. Text excerpts stop at 512 characters
and string IDs at 200. Empty histories produce empty lists.

Review decisions apply to the reviewed Video. They give context for another angle on the same Topic,
not a Topic ban. Task failures, cancellations and superseded revisions do not create decisions.
The live title check still covers other schedules even when their records fall outside the snapshot.

## K01: production evidence per Video

The Produksi tab of the Studio page shows what each Video's production took
(`ve_api.studio.production_view`, read-only, no new table). Editorial stages come from
`studio_task` and its attempts, media stages from the task attempts of the workflows that intake
started for the Video's packages, money from `studio_cost` only, and recovery from
`audit_event`. Failure detail and audit `reason` text are not returned, only reason codes.

- A value nobody reported is shown as unknown, not zero. Sessions that failed report no cost, so
  they count as attempts without a recorded cost. Media workers report no model or price.
- Cost is `actual` or `estimated` as stored; the budget limits still sum every ledger row.
- Tokens come from the runner's per-session history, so the last session is not counted twice.
- Work of an older `video_revision`, or of a replaced workflow, stays in the attempt history and
  is left out of the stage totals. Money spent on it stays in the Video's cost.
- A replaced workflow's task stays in the stage totals when the current workflow reuses its
  output, such as the narration after a picture change.
- Production time runs from the first request to the completion of the current workflow,
  waiting included. A discovery that made no Video has no row here; its cost is in the daily total.

The runner client also forwards `engine` and `cost_basis` with an attempt's usage, so the ledger
names the engine for attempts finished by the updated runner bundle.

It also forwards `skill` (the production skill the request followed) and `marks`: `script_turn` and `script_tokens` are the step number and the tokens spent before the session first wrote `scenes.json`, read from the session's own events without another request. They show how much of a develop session goes before the script exists.

### What the installation still lacks

`GET /v1/owner/studio/setup` says for each part a Video needs whether it is `ready`, `offline`, `missing` or `unknown`; the create form and the overview list what is not ready with a link to where it is set up. `missing` means the part never reported to this installation: no runner ever asked for work, no worker ever declared `media.tts`, `media.render` or `media.qc`, or no AI connection (`studio.chat_routes`) is saved for the script, which the runner cannot replace with a setting of its own. Only that sets `can_create` to false, which turns off the **Buat Video** button before a script is paid for. `offline` worked here before, so a request waits in the queue. `unknown` is for the image provider, which is optional. The API itself still accepts a request: agents and schedules queue as before, and nothing here loses a request.

### Ready without help

`GET /v1/owner/studio/readiness` answers how often a Video gets ready to publish without anyone stepping in, and the overview shows it against the target of 90%. It covers the Studio Videos created in the last 30 days, those in progress and those given up included. A Video is ready when a production of it has finished, QC included. It counts as helped when, before that moment, a person retried or triggered a task, asked for a revision, applied a repair, edited a document, or changed a scene (`ve_api.studio.readiness.HELP_ACTIONS`). Approving the script and publishing are normal steps and do not count as help. `published` counts Videos with an upload that succeeded, private ones included.

## Autonomy: stop_at and the schedule switch

No human gate blocks a step that a machine can take, except the last one: every Studio Video waits for the owner before any publication, including a private upload (decision). A Video records where it stops in `gate_policy.stop_at`, set when development or translation creates it (`workflow.stop_at_for`, always `ready` now); a Video made earlier keeps its stored value, and publication reads it only to explain itself.

| Who asked, mode | `stop_at` | Script gate | Pre-handoff gate | Publication |
|---|---|---|---|---|
| Dashboard, translation, non-shadow schedule or request token, `automatic` | `ready` | auto | auto | owner |
| Anyone, `assisted` | `ready` | owner | auto | owner |
| Anyone, `manual` | `ready` | owner | owner | owner |
| Shadow schedule, any mode | `ready` | owner, approve refused (`studio.shadow_video`) | never reached | never |

A Video from before `stop_at` existed has none and is treated as `ready`. Git Videos (`owner = git`) are not affected: their uploads follow the destination's opt-in alone.

What enforces it:

- The orchestrator's candidate query for automatic uploads leaves out every Studio Video, so a Video that waits never fills a batch and holds back the others. `publication.auto_hand_off` refuses a Studio Video again with `auto.studio_waits_for_owner`. The database constraint on `AUTO_APPROVED`, the `approval.requires_owner` guard, and the forced private upload are unchanged.
- A Studio Video that reaches the publish approval waits there, the Video page says so ("Siap terbit, menunggu persetujuan"), and the owner gets one `studio.ready_to_publish` message.
- The setting `studio.publish.privacy` (group Studio) accepts only `private` (422 `studio.publish_privacy_not_allowed`). Making a video public or unlisted stays a person's decision in the Terbit tab.
- Cost limits (`studio.cost.*`) hold back the AI tasks of every Video, automatic or not. A Video waiting for the owner holds no queue slot: a claim takes the next queued task of any other Video.

**"Minta perubahan" after the script passed by itself.** `POST .../gates/script_review` with `request_changes` also applies to a Video in `approved`, `approved_for_handoff`, or `on_hold` whose script gate of the current revision is `auto`: the notes are stored, every open package task is cancelled (a running one too: its attempt is closed, so its late complete is refused as `attempt.stale`), a `revise` task is queued, and the Video becomes `revision_required`. When the revision finishes, the script passes by itself again and a new package follows, which intake takes as the next package revision. A Video already final on YouTube is refused (409 `studio.video_final`); one revision at a time (409 `studio.gate_not_pending`). A gate that waits for the owner (assisted, manual, a promoted shadow Video) keeps waiting after a revision.

**The schedule switch.** `GET /v1/owner/studio/schedules` lists the schedules with `stop_at` of their next Videos. `POST /v1/owner/studio/schedules/{key}/activate` clears the shadow flag (audit `studio.schedule.activated`) and `POST .../shadow` sets it again (`studio.schedule.shadowed`); both need the owner session and CSRF token and answer 409 `studio.schedule_unchanged` when nothing changes. Pengaturan > Penerbitan also shows a **Skill produksi** selector per schedule, defaulting to Otomatis. Turning a schedule real affects only the next occurrence: a `discover` task already queued keeps the flag it was queued with. Back to shadow also cancels a real `discover` task still queued; it cannot stop a topic search already running or a Video already made (the owner stops that one from its page; abandoning a Video cancels its running engine production). A real schedule runs from the topic to a package that waits for the owner's publish approval; nothing is uploaded without that approval. Before a runner session starts, `runner/run-runner.sh` checks that the selected skill's `SKILL.md` is materialized (bundle or `.claude/skills/<name>`) and matches the pinned digest; otherwise the task fails with `skill.unavailable` instead of silently using another skill. The dashboard shows the schedules in Pengaturan, Publikasi, and asks before turning one real: "Nyalakan jadwal sungguhan: video berikutnya dari jadwal ini akan berjalan sampai siap terbit dan menunggu persetujuan Anda". We do not turn any schedule real ourselves; the live schedule stays shadow until the owner presses the button.

Not built: an automatic upload as `unlisted` or `public` (see the decision record for what it would need), and a ready message for a `publish` Video whose destination has `auto_private` on but cannot upload (no credential, for example); that case is audited as `approval.auto_skipped`.

## Not built yet

Sound effects, music that changes per scene, a loudness check of the final mix, and everything that needs the host or production: the old timer and sender switch-off, the 30-day window, and the shadow period of S6. Nothing in S9 to S12 or ST4 and ST14 has been heard on the target host.

## Danau Toba development preview

On **Studio → Buat Video**, the **Buat Video** button under **Legenda Danau Toba** uses
an operator-selected [development bundle](render-bundle.md#development-profile-for-character-animation-v5).
It ignores the brief and creates no editorial request, intake or publishing job.
The owner session and CSRF checks are the same as for other Studio writes.

Use a separate development Compose project with its own secrets, ports and volumes.
Start from a working development dashboard with owner login. Build the ordinary
`video-engines/worker-render:dev` image from this revision first. The development
image reuses its Chromium and installs the locked local Three.js dependencies.
Prepare the ten-scene fixture in a fresh directory. The worker renders
layered SVG with Remotion at 1080 × 1920 and 30 fps. It aligns captions and
actions with the sentences spoken by Libra.

```sh
python workers/render/local/remotion/src/prototype/toba_score.py secrets/toba-score.wav
python scripts/story_preview.py config/examples/danau-toba-story.json secrets/toba \
  --score secrets/toba-score.wav
export VE_CHASE_INPUT_DIR="$PWD/secrets/toba"
```

Keep the project's existing owner login and port settings. Include the chase overlay last.
The following example assumes development OIDC is already configured.

```sh
chase_compose() {
  docker compose -p studio-chase-dev -f infrastructure/compose/compose.dev.yaml \
    -f infrastructure/compose/compose.oidc.yaml \
    -f infrastructure/compose/compose.chase-dev.yaml --profile render "$@"
}
chase_compose build worker-render
chase_compose up -d --no-build
chase_compose exec -T api python -m ve_api.workflows publish \
  --key studio-chase-dev --file - < config/workflows/studio-chase-dev.json
```

Use the API and dashboard from this revision. The overlay selects Libra TTS with Nina and dedicates
the render worker to `media.render.chase`. Keep other TTS engines out of this project.
The API requires the dev environment and the operator-mounted fixture directory.
GET and POST at `/v1/owner/studio/chase-preview` check the published definition
against the mounted copy and use scheduler eligibility for both tasks.
Only one preview may run at a time. Reload the page to see the latest run.
On success the player reads the promoted MP4 through the owner artifact endpoint.
The ordinary brief form and the production worker retain their existing limits.

### Two-scene preview

The [two-scene plan](../../config/examples/timun-mas-story.json) documents the
earlier prototype. Keep the Danau Toba fixture mounted for the current dashboard.

### Destination intent and task recovery

For Videos created directly or by a schedule, the owner correction endpoint requires
`target_platforms`. Its default stored value is SQL NULL. Sending JSON null resets the correction
and inherits the editorial package. An empty array explicitly renders without a destination.
Otherwise send distinct platform strings from the brand's destination registry. The unique
brand/platform pair identifies one destination; where the brand has none on a platform, the
destination for every brand is used. Read the options and readiness from corrections
and change or reset the selection in Production. A disabled destination remains an intention
until configured. It cannot be substituted or used for delivery. Missing targets can inherit
one ready, opted-in automatic route only under automatic policy. Replaying an accepted revision
retains its recorded targets. Publication still requires authorization.

Cancellation requires a nonblank reason up to 20,000 characters on both job screens.
Refresh the task after a conflict. An obsolete revision or a later success for the same
request, kind and input retires the original Studio task's retry and cancellation actions.

### No dead ends on a hold

A held task offers **Saran AI** next to Retry: it fills the reason with the suggested note and the
owner confirms the retry. The Studio session prompts (`studio-revise`, `studio-discover`,
`studio-translate`, `studio-scene_visual`) tell the session to take the closest reasonable
reading, state the assumption, and finish; `needs_human` stays for an unsourced core claim,
unsafe input, or a policy violation, with a one-click fix named in its reason.

The runner reports why `collect` or the package build failed: the last lines of the captured stderr
(secrets masked, at most 1500 characters) travel as the attempt's `detail`. A package attempt ends
with one of these codes:

| Code | Meaning | What happens next |
|---|---|---|
| `package.picture_missing` | A scene has no picture and may not borrow one | Held. Add a picture or approve a model, then retry |
| `package.invalid` | The Video's documents cannot be packaged; the detail names the field | Held. Correct the document or ask for a revision |
| `package.timeout` | The build ran out of time | Tried again by itself; pictures already made are kept |
| `package.error` | A fault of the build program | Held. Retry once, then report it with the detail |
