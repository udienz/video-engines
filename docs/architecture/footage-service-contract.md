# Footage Service Contract

The request and result documents of the footage service decided in [MVP Footage Service](../decisions/mvp-footage-service.md), and how the service works. Photos are built in [#184](https://github.com/udienz/video-engines/issues/184); video clips in [#185](https://github.com/udienz/video-engines/issues/185). It has been tested against a fake provider only, never against Pexels or Pixabay.

The schemas are `footage-request.v1` and `footage-result.v1` in [contracts](../../packages/contracts/README.md). Editorial can build its client against them before the service exists.

## Routes

| Route | Body | Answer |
|---|---|---|
| `POST /v1/footage/requests` | `footage-request` | `footage-result` with status `pending` (HTTP 202), or the stored result when the same body was sent before (200) |
| `GET /v1/footage/requests/{request_id}` | none | `footage-result` |
| `GET /v1/footage/candidates/{sha256}` | none | The stored file, only for the submitter that asked |

All three use the submitter token. A submitter sees only its own requests and candidates; another submitter's id or hash is a 404. The submitter is never in the body. A body outside the contract, or with a repeated item `id`, is a 422 with code `footage.contract_invalid`; a body above 256 KiB is a 413.

## Request

One request covers the stock-footage shots of one package revision.

| Field | Meaning |
|---|---|
| `package_id`, `package_revision` | The package this footage is for |
| `round` | 0 for the first request, 1 and 2 for the new requests after a mismatch. Editorial enforces the limit of two; the engine records the number |
| `items[]` | 1 to 50 shots |
| `items[].id` | Editorial's key for the shot, unique within the request |
| `items[].media_type` | `photo` or `video` |
| `items[].min_seconds`, `items[].max_seconds` | Video items only, 1 to 120. The length a clip must have, as read from the file. Defaults 3 and 60. A photo item that sets either is refused |
| `items[].queries` | 1 to 5 queries, tried in order |
| `items[].licenses` | Allowlist of normalized license ids, such as `pexels-license` and `pixabay-content-license`. A result with another license is dropped |
| `items[].orientation` | `portrait`, `landscape`, `square`, or `any` |
| `items[].providers` | Provider order. On a tie the first provider wins |

The same body (compared in canonical form) returns the same stored result and does not search again. A new round changes the queries, so it is a new request.

The engine checks that item `id` values are unique; the schema cannot.

```json
{
  "schema_version": 1,
  "package_id": "PH-FRACTAL-004-001",
  "package_revision": "r3",
  "round": 0,
  "items": [
    {
      "id": "shot-007",
      "media_type": "photo",
      "queries": ["fractal pattern close up", "mandelbrot zoom"],
      "licenses": ["pexels-license", "pixabay-content-license"],
      "orientation": "portrait",
      "providers": ["pixabay", "pexels"]
    }
  ]
}
```

## Result

| Field | Meaning |
|---|---|
| `request_id` | Identifier of the stored request |
| `status` | `pending`, `running`, `done` (every item found), `partial` (some found, some failed), `failed` (every item failed) |
| `items[].state` | `pending`, `found`, or `failed` |
| `items[].candidates` | Present when found: 1 to 3, best first. Each has `sha256`, `provider`, `source_url`, `author`, `license`, `media_type`, `mime_type`, `width`, `height`, `size_bytes`, and for a video `duration_seconds` |
| `items[].error` | Present when failed: a stable `code` and a `message` for people |

A photo candidate is at most 8 MiB, `image/jpeg` or `image/png`. A video candidate is at most 40 MiB, `video/mp4`, with a `duration_seconds`. Both fit the [render bundle](render-bundle.md#limits-and-trust) (version 3 for clips). `source_url` is the picture's page at the provider and never carries a key.

Error codes: `footage.credential_missing`, `footage.rate_limited`, `footage.no_result`, `footage.provider_error`. `footage.video_unsupported` stays in the schema for older readers and is no longer produced. The engine never substitutes another picture or clip for a failed item.

```json
{
  "schema_version": 1,
  "request_id": "0b5f1a1e-6a4c-4d0e-9b57-3f2e8c1d7a90",
  "package_id": "PH-FRACTAL-004-001",
  "package_revision": "r3",
  "round": 0,
  "status": "partial",
  "items": [
    {
      "id": "shot-007",
      "state": "found",
      "candidates": [
        {
          "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          "provider": "pixabay",
          "source_url": "https://pixabay.com/photos/fractal-abstract-1234567/",
          "author": "SomeAuthor",
          "license": "pixabay-content-license",
          "media_type": "photo",
          "mime_type": "image/jpeg",
          "width": 1080,
          "height": 1920,
          "size_bytes": 412345
        }
      ]
    },
    {
      "id": "shot-012",
      "state": "failed",
      "error": {
        "code": "footage.no_result",
        "message": "No result for the queries after the license filter."
      }
    }
  ]
}
```

The fixtures in `tests/contract/fixtures/footage-request/` and `footage-result/` hold more valid and invalid documents.

## How it works

- **The loop.** A loop in the footage service (`ve_orchestrator.footage_service`, a process of its own in the control plane, because a worker never sees a credential) takes pending requests oldest first, a few per pass. A request taken and never finished (a restart) is taken again after 10 minutes. A request that raises goes back behind the others.
- **Keys.** `footage.pexels_api_key` and `footage.pixabay_api_key` are set in the dashboard like the other credentials. A key goes only to the provider's API host: Pexels in the `Authorization` header, Pixabay in the `key` parameter. No error, audit event, row, artifact, or response carries a key, and a failed call is reported by code, never by the library's message (which can quote the URL). A key the provider refuses is marked rejected in the dashboard.
- **Search.** Queries are tried in order, in the providers' order, until at least three licensed results exist. Results are ranked best of each provider first, so a tie in rank goes to the provider listed first. Provider answers are kept 24 hours in `footage_cache`, as the Pixabay terms require. Each provider has a call budget (Pexels 180 an hour, Pixabay 80 a minute) kept in the process; a used budget is `footage.rate_limited`.
- **Download.** Only from the provider's hosts, over HTTPS, without following a redirect. A rendition above the limit (8 MiB for a photo, 40 MiB for a clip) is skipped for a smaller one. The file type and size come from the bytes: PNG and JPEG for a photo; for a clip, the MP4 boxes give the size and length, and a file with no video track or no length is dropped. The file is stored as an artifact of type `footage.photo` or `footage.video`; the same bytes are one artifact.
- **Failures.** A missing key fails the item with `footage.credential_missing` and sends one Telegram message per provider per day. If another provider still works, a refused key is not the reason nothing was found. If the artifact store is down, the request goes back to the queue instead of failing.
- **Clips.** A `video` item searches Pexels (`/videos/search`) and Pixabay (`/api/videos/`, which has no orientation filter, so the engine filters by shape). A hit is kept when its license is allowed, its length is within `min_seconds` and `max_seconds`, and its shape fits `orientation`. The length is checked again from the downloaded file, not from the provider's word. Photo and video answers have separate cache keys. Credits say "Video by" for a clip. Not yet run against the real providers.

## Not in the schema

- Uniqueness of item `id` values and the match between `status` and the item states: the service checks them.
- Judging whether a picture fits its shot, the score threshold, and the choice among candidates: editorial ([decision](../decisions/mvp-footage-service.md)).
