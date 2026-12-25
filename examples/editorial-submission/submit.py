#!/usr/bin/env python3
"""Send a finished editorial package to Video Engines Studio. Python 3.9 or later, no packages.

    export VE_API=https://<host>/api VE_TOKEN_FILE=~/.config/video-engines/token
    python3 submit.py capabilities
    python3 submit.py topics --preset science-short
    python3 submit.py upload DIR
    python3 submit.py pack DIR --request request.json > package.json
    python3 submit.py preflight package.json
    python3 submit.py submit package.json --key <one key per package>
    python3 submit.py status <submission_id>

``pack`` reads every .md and .json file below DIR (topics/, families/, videos/, ...) and adds the
hashes. DIR/pictures.json lists the pictures, when there are any: ``file`` (a JPEG or PNG, relative
to DIR), ``scene_id``, ``type`` and where it comes from. ``upload`` sends those files; do it before
the preflight, and again after you change one.

The token is read from a file, so it never appears in the process list. The exit code is 0 when the
server accepted the call and a preflight found no problem, else 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

MEDIA = {".md": "text/markdown", ".json": "application/json"}
RETRY = (429, 502, 503, 504)


def pictures(folder: Path) -> list[tuple[Path, dict]]:
    """Every picture DIR/pictures.json lists: its file, and what the package says about it."""
    listing = folder / "pictures.json"
    if not listing.is_file():
        return []
    found = []
    for item in json.loads(listing.read_text(encoding="utf-8")):
        path = folder / item.pop("file")
        found.append((path, {**item, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}))
    return found


def pack(folder: Path, request: dict, source: dict | None = None) -> dict:
    files = []
    for path in sorted(folder.rglob("*")):
        if path == folder / "pictures.json":
            continue
        if path.suffix in MEDIA and path.is_file():
            body = path.read_text(encoding="utf-8")
            files.append(
                {
                    "path": path.relative_to(folder).as_posix(),
                    "sha256": hashlib.sha256(body.encode()).hexdigest(),
                    "media_type": MEDIA[path.suffix],
                    "body": body,
                }
            )
    package = {"schema_version": 1, "request": request, "files": files}
    if shown := [item for _path, item in pictures(folder)]:
        package["pictures"] = shown
    return {**package, "source": source} if source else package


def call(
    method: str,
    path: str,
    body: bytes | None = None,
    key: str | None = None,
    kind: str = "application/json",
) -> tuple[int, dict]:
    """One API call. A lost answer or a busy server is retried: the key makes that safe."""
    base = os.environ["VE_API"].rstrip("/")
    if not base.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        raise SystemExit("VE_API must be an https address: the token travels with every call")
    token = Path(os.environ["VE_TOKEN_FILE"]).expanduser().read_text().strip()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": kind}
    if key:
        headers["Idempotency-Key"] = key
    context = ssl.create_default_context(cafile=os.environ.get("VE_CA_FILE"))
    address = f"{base}/v1/studio/editorial{path}"
    for attempt in range(4):
        if attempt:
            time.sleep(5 * attempt)
        call_ = urllib.request.Request(  # noqa: S310 - the scheme was checked above
            address, data=body, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(  # noqa: S310
                call_, timeout=180, context=context
            ) as answer:
                return answer.status, json.load(answer)
        except urllib.error.HTTPError as exc:
            if exc.code in RETRY and attempt < 3:
                continue
            text = exc.read().decode(errors="replace")
            try:
                return exc.code, json.loads(text)
            except ValueError:
                return exc.code, {"error": {"code": f"http.{exc.code}", "message": text[:300]}}
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 3:
                raise SystemExit(f"{address}: {exc}") from None
    raise AssertionError


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("capabilities")
    titles = sub.add_parser("topics")
    for name in ("language", "format", "preset", "after"):
        titles.add_argument(f"--{name}")
    sub.add_parser("upload").add_argument("folder", type=Path)
    packing = sub.add_parser("pack")
    packing.add_argument("folder", type=Path)
    packing.add_argument("--request", type=Path, required=True)
    packing.add_argument("--agent", help="what the server records as the sender's own name")
    sub.add_parser("preflight").add_argument("package", type=Path)
    sending = sub.add_parser("submit")
    sending.add_argument("package", type=Path)
    sending.add_argument("--key", required=True)
    sub.add_parser("status").add_argument("submission_id")
    args = parser.parse_args()

    if args.command == "pack":
        request = json.loads(args.request.read_text(encoding="utf-8"))
        made = pack(args.folder, request, {"agent": args.agent} if args.agent else None)
        print(json.dumps(made, ensure_ascii=False, indent=2))
        return 0
    if args.command == "upload":
        for path in dict.fromkeys(path for path, _item in pictures(args.folder)):
            kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            status, answer = call("POST", "/pictures", path.read_bytes(), kind=kind)
            print(json.dumps({"file": str(path), **answer}, ensure_ascii=False))
            if status >= 300:
                return 1
        return 0
    if args.command == "topics":
        wanted = {k: getattr(args, k) for k in ("language", "format", "preset", "after")}
        query = urllib.parse.urlencode({k: v for k, v in wanted.items() if v})
        status, answer = call("GET", f"/topics?{query}")
    elif args.command == "preflight":
        status, answer = call("POST", "/preflight", args.package.read_bytes())
    elif args.command == "submit":
        status, answer = call("POST", "/submissions", args.package.read_bytes(), args.key)
    elif args.command == "status":
        status, answer = call("GET", f"/submissions/{urllib.parse.quote(args.submission_id)}")
    else:
        status, answer = call("GET", "/capabilities")
    print(json.dumps(answer, ensure_ascii=False, indent=2))
    return 0 if status < 300 and answer.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
