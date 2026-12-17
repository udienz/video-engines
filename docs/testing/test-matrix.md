# Test Matrix

- Status: 2026-12-06. Maps each kind of test to where it lives, where it runs, and what it does **not** prove.
- Scope: this repository and its counterpart `video-editorial`. Fault scenarios have their own table: [Fault scenarios](fault-scenarios.md).

"Real" means the component is the real one; "mock" means a stand-in. A run with any mock is not a production end-to-end run and is never reported as one.

## Matrix

| Kind | Tests | Runs in | Real | Mock or absent |
|---|---|---|---|---|
| Unit | `tests/unit/` (engine), `tests/` with `unittest` (editorial) | `make test`; CI job `lint, types, tests`; editorial CI | Logic | Everything outside the unit |
| Contract | `tests/contract/test_contracts.py` and fixtures per contract (`artifact-ref`, `dispatch-message`, `footage-request`, `footage-result`, `intake-request`, `intake-result`, `qc-report`, `render-bundle`, `studio-claim`, `studio-complete`, `studio-preset`, `studio-request`, `workflow-definition`) | `make test`, CI | JSON Schema and Pydantic give the same verdict on every fixture | Peer repository's code |
| Bundle compatibility | Engine `tests/unit/test_render_bundle.py`, `tests/contract/fixtures/render-bundle/v3-clip.json`; editorial `tests/test_build_bundle_v2.py`, `tests/test_build_bundle_v3.py`, `tests/fixtures/render-bundle/v3-clip.json` | Both CIs | v1, v2, v3 accepted side by side; the editorial producer builds what the engine validator accepts | The two copies of `v3-clip.json` are compared by hand today; `scripts/check_contract_fixtures.py` in the workspace root (`claude-project`) compares them |
| Provider (mock) | `tests/unit/test_footage_providers.py`, `tests/integration/test_footage.py`; editorial `test_footage_providers.py`, `test_footage_engine.py`, `test_discover_footage.py`, `test_judge_footage.py` | CI | Request building, parsing, limits, host allowlist, redaction, rate limiting, cache | **The live Pexels and Pixabay APIs.** No test has called them |
| Credits and provenance | `tests/unit/test_footage_credits.py`, `tests/integration/test_footage.py` | CI | Join by SHA-256, "Video by" and "Photo by" text | Real approval page in a browser |
| Storage | Filesystem: `tests/integration/test_artifacts.py`; S3: `tests/unit/test_s3_store.py` | CI | Promotion, hash, marker, recovery; S3 signing, upload, integrity, pagination, and unavailable-server behavior against a fake S3 server | Live object-store operations and infrastructure backup policy |
| Worker recovery | `tests/integration/test_dispatch_recovery.py`, `test_dispatch_agent.py`, `test_worker_gateway.py`, `conformance/test_worker_conformance.py` | CI | Lease, fencing, duplicate and stale results, broker loss | Separate hosts: everything ran on one |
| Remote worker | `tests/integration/test_remote_transport.py` (Gateway routes), `tests/integration/conformance/test_remote_worker.py` (a worker without Redis, agent, or shared disk against a live Gateway), `tests/unit/test_remote_worker_sdk.py`, `tests/unit/test_artifact_store.py` (staged uploads), `tests/unit/test_benchmark_render.py` (the benchmark script, with a stub renderer) | CI integration (PostgreSQL); the live-worker test needs no Redis | Pull assignment, streamed transfer with hash and size checks, fencing on both routes, retries, shutdown, deadline, scratch check, SIGKILL of a worker process with lease recovery, a cut upload, duplicate delivery, capability mismatch, scratch cleanup | Another host or network: every process ran on one machine |
| Rendering | `tests/unit/test_render_adapter.py`, `test_render_hyperframes.py`, `tests/integration/test_render_clip.py`, `test_render_hyperframes_mux.py`, `test_render_output.py` (output inspection with real ffprobe); release-validation step "The render image renders a bundle offline at 1080x1920" | Release validation, local (`ffmpeg` marker) | Remotion in the image for a few seconds of video, FFmpeg clip preparation, the HyperFrames audio mux | HyperFrames' browser render (not in CI), a whole video, the target host |
| End-to-end (software) | `tests/integration/conformance/test_end_to_end.py`, `test_production_pipeline.py`, `test_media_pipeline.py` | CI | Intake, version pinning, DAG, FFmpeg transcode, artifacts, QC, approval, handoff | In `test_production_pipeline.py` for the render workflow: Remotion and Piper are replaced by fakes. No YouTube |
| QC | `tests/integration/test_media_qc.py` | Local (`ffmpeg` marker) | FFmpeg and ffprobe checks | Editorial QC of content |
| Publishing | `tests/unit/test_youtube_adapter.py`, `tests/integration/test_publishing.py`, `test_auto_private_handoff.py`, `test_publication_gate.py` | CI | Request shape, schedule, retries, gate, auto private rule | **YouTube itself.** Transport is a fake |
| Security | `test_worker_isolation.py`, `test_secrets_docker.py`, `test_ingress.py`, `test_vault.py`, `test_owner_auth.py`, `test_owner_routes.py`; ffmpeg demuxer and path tests in `test_render_bundle.py` | CI | Worker holds no database or Redis secret; read-only store; `/metrics` never forwarded; credentials sealed; input guards | A penetration test; the Cloudflare Access path |
| Host preflight | `tests/unit/test_preflight.py` | CI | The check script's decisions on fixtures | A real host |
| CI smoke | `make compose-config`, `make up`, `make smoke`, readiness through published ports, `make up-media`, render worker registration | Release validation (`release-validation.yml`) | The Compose topology boots; one echo task crosses scheduler, Redis, agent, Gateway, worker, store | Provider, YouTube, Telegram, tunnel, and any hardware |
| Maintenance | `tests/integration/test_studio_legacy.py`, `tests/integration/test_video_backfill.py`, marked `maintenance` | `make test-maintenance`; release validation, never an ordinary pull request | Read-only import of Git Videos and linking videos made before `video_id` existed | Reconciliation of legacy data, which the owner waived |
| Documentation | `make docs-check` | CI job `documentation check` | Links, anchors, orphans, archive rules | Whether the text is true |

## What no automated test proves

Each of these needs the owner's host or credentials; the open box is in the [MVP acceptance checklist](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/mvp-host-bringup.md#mvp-acceptance-checklist).

- A real provider response, and a real clip through the whole chain.
- A real YouTube upload, the `id` language code, `publishAt` for Shorts, and the thumbnail rules.
- A render of a five-minute video, its time and memory, on the Dell 5070.
- A Telegram message delivered.
- Two hosts running one cluster.
- Login on the LAN and Cloudflare Access paths.

## Running it

```bash
make check                 # lint, types, unit, contract, docs, as CI does
make test-integration      # needs Docker, PostgreSQL, Redis, FFmpeg; run once before opening a pull request
python3 -m unittest discover -s tests      # in video-editorial
python3 scripts/check_contract_fixtures.py # in the workspace root
python3 scripts/preflight.py               # on a host, before make up
```

The integration tests that need PostgreSQL do not run on a machine without it; CI runs them. Report a skipped test as skipped.
