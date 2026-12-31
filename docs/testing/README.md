# Testing

- [Test matrix](test-matrix.md): each kind of test, where it runs, and what it does not prove.
- [Fault scenarios](fault-scenarios.md): what is injected, what must happen, and the test that proves it.
- [Catalog model shrink](catalog-model-shrink/README.md): PREPROD evidence for shrinking an over-budget catalog model.
- [Visual coverage of a scene](scene-visual-coverage/README.md): PREPROD evidence for image-only, model-only and mixed Videos with the image providers down.
- [TikTok destination card](zernio-tiktok-destination-ui/README.md): browser evidence for the TikTok, YouTube and Instagram destination cards in Studio at desktop, tablet and mobile sizes.
- Commands: [Lingkungan Developer](../development.md), and the profiles below.

## Profiles

Every profile is an existing `make` target; nothing here is a second test runner.

| Profile | Command | Contents | Needs |
|---|---|---|---|
| Fast | `make test-fast` | ruff, mypy, unit and contract tests | nothing but the workspace |
| Integration | `make test-integration-ci` | the integration tests of a release tag: no `ffmpeg`, no `maintenance` | PostgreSQL and Redis (`VE_TEST_*`) |
| Integration, complete | `make test-integration` | every integration test, FFmpeg ones included | PostgreSQL, Redis, FFmpeg |
| Acceptance | `release-validation.yml`, or `make up` then `make smoke` on a host | the real topology, render, ingress, worker boundaries | Docker, and for the host variant a machine |
| Maintenance | `make test-maintenance` | legacy import, backfill, and Studio history (marker `maintenance`) | PostgreSQL and Redis (`VE_TEST_*`) |

Ordinary pull requests run Fast, the migrations, and the integration test files they change. A
`v*` tag runs all of Integration, Acceptance and Maintenance. A test moved to Maintenance is kept, not deleted: the behavior still has a regression
test, it just no longer costs every pull request minutes of database work.

## Markers

| Marker | Meaning |
|---|---|
| `integration` | needs a real PostgreSQL and Redis |
| `ffmpeg` | needs the `ffmpeg` and `ffprobe` programs; CI does not install them, so run these locally before a pull request |
| `maintenance` | legacy compatibility; runs in release validation and `make test-maintenance` |
