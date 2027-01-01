# footage

Downloads the stock photos and clips that the control plane searched for. The package (`ve_worker_footage`) is a pull worker on the [Worker Gateway](../../docs/architecture/worker-gateway.md#footage-calls) with the capability `media.footage`. Decided in MVP Footage Worker on the Dell Node.

It holds one bearer token and nothing else: no database, Redis, store, vault, or provider key. Search, the 24-hour cache, rate limits, and license filtering stay in the control plane (`VE_FOOTAGE_MODE=remote`). Start it with `python -m ve_worker_footage` and the [worker settings](../../packages/worker-sdk/README.md) (`VE_TRANSPORT=gateway`).

## What it does for one request

1. Claims the oldest searched request (`GET /v1/footage/next`) and renews its lease while it works.
2. For each item, takes the hits in the given order and downloads the first rendition of each that fits the size limit, until three files are kept.
3. Sends each file to the Gateway, which checks the bytes itself and takes the author and license from the saved hit. A file the Gateway refuses is skipped; a full item stops the item.
4. Reports every item (with a failure code when it kept nothing) and closes the request.

## Rules it keeps

| Rule | Where |
|---|---|
| Only HTTPS URLs on the hosts the claim names for the hit's provider | `download.py` |
| No redirect is followed | `download.py` |
| A file above the item's size limit is never kept | `download.py` |
| A replaced or closed claim (`footage.stale`) stops the request and reports nothing more | `runtime.py` |

## Capability

`media.footage` version `1` is `validated` when a provider CDN (`images.pexels.com` or `cdn.pixabay.com`) answers from this host, and `failed` with `footage.egress_blocked` otherwise. It is checked again with every worker heartbeat.

## Failure codes it reports for an item that kept nothing

`footage.no_result` (nothing to download or nothing accepted), `footage.provider_error` (the provider did not answer), `footage.rate_limited` (a provider answered 429).

## Not yet

The container image and the `worker-footage` service in the Dell node compose file come with the cutover. Not run against Pexels or Pixabay. Release validation builds the image and runs the worker's startup, telemetry and capability paths offline under a read-only root (no enrolled token or provider egress in CI).
