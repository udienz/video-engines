# Third-Party Notices

Our own code is MIT (`LICENSE`). The images you build from this repository also contain the
components below, unmodified, under their own licences. Each installation fetches these parts from
their own sources at the pinned versions. The project also publishes the built images of a release to
`ghcr.io/udienz` (`.github/workflows/publish-images.yml`); they carry the same parts, so this list
and the licence texts it points to apply to those images too.

This list is a technical record, not legal advice. The reasoning and the first inventory are in
[Licence of This Repository](docs/decisions/public-licence.md).

## Read this before commercial use

**Remotion** draws the videos and is not open source. It is free for individuals and for companies
below the size in its licence; a larger company needs its own licence from
[remotion.dev](https://www.remotion.dev/license).

## Programs in the API image

They sit in `/opt/video-engines` and run as separate processes. On ARM64 the ones marked x86-64 are absent.

| Component | Version | Licence | Source | Processor |
|---|---|---|---|---|
| Sculta | 0.5.1 | GPL-3.0-or-later | [wrong-nebula/sculta](https://github.com/wrong-nebula/sculta), tag `v0.5.1` | x86-64 |
| Hullyeah | 0.4.0 | MIT | [wrong-nebula/hullyeah](https://github.com/wrong-nebula/hullyeah), tag `v0.4.0` | x86-64 |
| BoneDry | 0.2.0 | MIT | [wrong-nebula/bonedry](https://github.com/wrong-nebula/bonedry), tag `v0.2.0` | x86-64 |
| Clipen | 0.6.0 | MIT | [wrong-nebula/clipen](https://github.com/wrong-nebula/clipen), tag `v0.6.0` | x86-64 |
| RootCause | commit `3c993c50bb1a` | MIT | [wrong-nebula/rootcause](https://github.com/wrong-nebula/rootcause), built during installation | any |
| Jolteon | commit `69f0825a118a` | MIT | [wrong-nebula/jolteon](https://github.com/wrong-nebula/jolteon), built during installation | x86-64 |

Sculta's source for the installed version is at the tag above. Anyone who passes on an image that
contains it must also pass on its licence and that source.

## In the render and voice images

| Component | Licence |
|---|---|
| Remotion and `@remotion/*` | Remotion Licence, see above |
| HyperFrames (optional) | Apache-2.0 |
| Libra-TTS, code and weights, and its Qwen3-TTS base | Apache-2.0 |
| Piper voice `id_ID-news_tts-medium` | MIT; in the image only as a file, never used (Libra is the only voice) |
| Chrome Headless Shell | BSD-3-Clause and the licences Chromium lists |
| Plus Jakarta Sans (Latin subset, embedded in `scene-3d-label-font.js`; Bold TTF in `assets/fonts` for drawing labels) | SIL Open Font License 1.1 |

## In several images

| Component | Licence |
|---|---|
| FFmpeg, from Debian | GPL-2.0-or-later as Debian builds it |
| `psycopg`, `dramatiq` | LGPL-3.0 |
| `certifi` | MPL-2.0 |
| Other Python and Node packages | MIT, BSD, Apache-2.0, ISC, PSF; exact versions in `uv.lock` and the `package-lock.json` files |

Debian packages carry their terms in `/usr/share/doc/<package>/copyright` inside the image.
