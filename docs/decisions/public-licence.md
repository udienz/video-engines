# Licence of This Repository

- Status: We decided this on 2026-12-17. The owner approved MIT for our own code, conditional on
  the third-party audit below; publishing the repository is still the owner's decision.
- Date: 2026-12-17
- Scope: the licence of this repository's own source, and what it means for the components it
  installs and ships

## Decision

Our own code is MIT (`LICENSE` at the repository root). Third-party components keep their own
licences: they are installed as dependencies or fetched from pinned revisions, not relicensed, and
the images ship them unmodified. Nothing here changes what a user of those components owes their
authors.

## Inventory, measured on 2026-12-17

The Python list comes from the running `api` image (`importlib.metadata`, 39 distributions); the
Node and model entries from the render node image.

| Component | Licence | Note |
|---|---|---|
| This repository | MIT | `LICENSE` |
| The rest of the Python environment | MIT (16), BSD (11), Apache-2.0 (1), PSF (1) | `fastapi`, `sqlalchemy`, `pydantic`, `uvicorn`, `httpx`, the AWS and Redis clients |
| `psycopg`, `psycopg-binary` | LGPL-3.0 | installed, unmodified |
| `dramatiq` | LGPL-3.0 | installed, unmodified |
| `certifi` | MPL-2.0 | installed, unmodified |
| `hyperframes` 0.10.11 | Apache-2.0 | Node dependency of the render worker |
| `remotion` and `@remotion/*` 4.0.549 | Remotion Licence | see below |
| Libra-TTS (code) | Apache-2.0 | `ekambrar100/Libra-TTS`, pinned commit |
| Libra-TTS (weights) | Apache-2.0 | `Ekam/Libra-TTS`, pinned revision, checksummed |
| Qwen3-TTS base model | Apache-2.0 | the model Libra is built on |
| F5-TTS Indonesia v2 | see the model card | only built with `WITH_F5=1`; not in the production image |
| Piper voice `id_ID-news_tts-medium` | MIT | local draft voice, not in the production image |

LGPL and MPL dependencies are compatible with an MIT repository: they are separate, unmodified
packages, and the images carry their licence files.

## Remotion

Remotion is not open source under a permissive licence. Its licence grants free use to individuals
and to companies below its size threshold, and requires a company licence above it. Because the
render image bundles Remotion, anyone who builds and runs that image is using Remotion, and a
company above the threshold needs its own licence to do so. Our MIT grant covers our code and
cannot extend to Remotion, so this stays a note for anyone reusing the project rather than
something we can resolve here.

## What remains before the repository is public

1. A sanitized candidate: no secrets, no acceptance data, no production dumps.
2. A secret scan over the full history, not only the current tree.
3. A fresh clone that installs and runs the tests without the private editorial checkout.
4. The owner's explicit authorization to change the repository visibility.

The candidate release is kept private until then.
