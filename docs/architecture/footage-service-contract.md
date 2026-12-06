# Footage Service Contract

The request and result documents of the footage service decided in [MVP Footage Service](../decisions/mvp-footage-service.md). This page is the contract only: the routes, the loop, the tables, and the credentials are built in [#184](https://github.com/udienz/video-engines/issues/184) and are not implemented yet.

The schemas are `footage-request.v1` and `footage-result.v1` in [contracts](../../packages/contracts/README.md). Editorial can build its client against them before the service exists.

## Routes (planned)

| Route | Body | Answer |
|---|---|---|
| `POST /v1/footage/requests` | `footage-request` | `footage-result` with status `pending`, or the stored result when the same body was sent before |
| `GET /v1/footage/requests/{request_id}` | none | `footage-result` |
| Download by `sha256` | none | The stored file, only for the submitter that asked |

All three use the submitter token. A submitter sees only its own requests. The submitter is never in the body.

## Request

One request covers the stock-footage shots of one package revision.

| Field | Meaning |
|---|---|
| `package_id`, `package_revision` | The package this footage is for |
| `round` | 0 for the first request, 1 and 2 for the new requests after a mismatch. Editorial enforces the limit of two; the engine records the number |
| `items[]` | 1 to 50 shots |
| `items[].id` | Editorial's key for the shot, unique within the request |
| `items[].media_type` | `photo` or `video`. Phase 1 fails a `video` item with `footage.video_unsupported` |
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
| `items[].candidates` | Present when found: 1 to 3, best first. Each has `sha256`, `provider`, `source_url`, `author`, `license`, `media_type`, `mime_type`, `width`, `height`, `size_bytes` |
| `items[].error` | Present when failed: a stable `code` and a `message` for people |

A candidate is at most 8 MiB, `image/jpeg` or `image/png`, so it fits the [render bundle](render-bundle.md#limits-and-trust). `source_url` is the picture's page at the provider and never carries a key.

Error codes: `footage.credential_missing`, `footage.rate_limited`, `footage.no_result`, `footage.provider_error`, `footage.video_unsupported`. The engine never substitutes another picture for a failed item.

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

## Not in the schema

- Uniqueness of item `id` values and the match between `status` and the item states: the service checks them.
- Judging whether a picture fits its shot, the score threshold, and the choice among candidates: editorial ([decision](../decisions/mvp-footage-service.md)).
