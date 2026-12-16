#!/usr/bin/env python3
"""Submit a fixture package to the PREPROD control plane and follow it to the end.

Acceptance needs a package that costs nothing: the bundle is drawn from the SVGs this script
writes, the narration is one short sentence per scene, and the only work it starts is the
platform's own (Libra synthesis, render, QC). Nothing here reaches a provider, a destination, or
a person.

    python3 scripts/preprod_fixture.py --api http://127.0.0.1:29000 \
        --token-file secrets-preprod/ve_submitter_token --language id-ID
    python3 scripts/preprod_fixture.py ... --language en-US

It prints one JSON line per package it submits: the package ID, the workflow instance, and the
final stage, reason code, and output artifact the API reports.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

FPS = 30
WIDTH, HEIGHT = 1080, 1920

TEXT: dict[str, dict[str, Any]] = {
    "id-ID": {
        "package": "PH-ACCEPT-ID-001",
        "title": "Penerimaan PREPROD Bahasa Indonesia",
        "scenes": [
            {
                "id": "s1",
                "narration": "Langit terlihat biru karena udara menghamburkan cahaya biru.",
                "screen_text": "Langit biru",
                "colour": "#1c3f94",
            },
            {
                "id": "s2",
                "narration": "Cahaya biru tersebar paling kuat di atmosfer bumi.",
                "screen_text": "Hamburan cahaya",
                "colour": "#0f766e",
            },
        ],
    },
    "en-US": {
        "package": "PH-ACCEPT-EN-001",
        "title": "PREPROD acceptance in English",
        "scenes": [
            {
                "id": "s1",
                "narration": "The sky looks blue because air scatters blue light.",
                "screen_text": "A blue sky",
                "colour": "#1c3f94",
            }
        ],
    },
}


def svg(colour: str) -> bytes:
    """A still that renders without any outside file: a gradient and a disc."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}">'
        f'<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{colour}"/><stop offset="1" stop-color="#020617"/>'
        f"</linearGradient></defs>"
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="url(#g)"/>'
        f'<circle cx="{WIDTH // 2}" cy="{HEIGHT // 2}" r="240" fill="#e2e8f0" fill-opacity="0.85"/>'
        f"</svg>"
    ).encode()


def build_bundle(language: str, scenes: list[dict[str, Any]]) -> bytes:
    """A schema 1 bundle: one image per scene, every scene read by the voice."""
    import io
    import zipfile

    document: dict[str, Any] = {
        "schema_version": 1,
        "title": TEXT[language]["title"],
        "fps": FPS,
        "width": WIDTH,
        "height": HEIGHT,
        "language": language,
        "scenes": [],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for scene in scenes:
            name = f"images/{scene['id']}.svg"
            archive.writestr(name, svg(scene["colour"]))
            document["scenes"].append(
                {
                    "id": scene["id"],
                    "narration": scene["narration"],
                    "screen_text": scene["screen_text"],
                    "images": [name],
                }
            )
        archive.writestr("bundle.json", json.dumps(document, ensure_ascii=False))
    return buffer.getvalue()


def build_script(language: str, scenes: list[dict[str, Any]]) -> bytes:
    document = {
        "schema_version": 1,
        "language": language,
        "scenes": [{"id": scene["id"], "narration": scene["narration"]} for scene in scenes],
        "pronunciation": {},
    }
    return json.dumps(document, ensure_ascii=False).encode()


def call(method: str, url: str, token: str, body: bytes | None = None) -> Any:
    if not url.startswith(("http://", "https://")):
        raise SystemExit(f"refusing a non-HTTP address: {url}")
    request = urllib.request.Request(url, data=body, method=method)  # noqa: S310
    request.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        request.add_header("Content-Type", "application/octet-stream")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        raise SystemExit(f"{method} {url} failed: {error.code} {detail}") from None


def upload(api: str, token: str, artifact_type: str, data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()
    reply = call("PUT", f"{api}/v1/assets/{digest}?artifact_type={artifact_type}", token, data)
    return f"artifact:{reply['artifact_id']}@sha256:{digest}"


def package_document(
    package_id: str, revision: str, title: str, bundle: str, script: str
) -> dict[str, Any]:
    # One decision approves one revision: a second revision of the same package needs its own.
    ident = f"{package_id}-R{revision.replace('.', '-')}"
    return {
        "schema_version": 1,
        "package": {
            "id": package_id,
            "revision": revision,
            "status": "APPROVED_FOR_HANDOFF",
            "title": title,
            "package_revision": revision,
            "deliverable_id": f"DEL-{ident}",
            "assets": [
                {
                    "asset_id": "AST-BUNDLE",
                    "required": True,
                    "artifact_ref": bundle,
                    "role": "render-bundle",
                },
                {
                    "asset_id": "AST-SCRIPT",
                    "required": True,
                    "artifact_ref": script,
                    "role": "narration-script",
                },
            ],
            "decision": {
                "outcome": "AUTO_ACCEPT",
                "decision_id": f"DEC-{ident}",
                "policy_version": "balanced-0.1",
            },
        },
        "decision_record": {
            "decision_id": f"DEC-{ident}",
            "package_id": package_id,
            "package_revision": revision,
            "contract_version": "0.2.1-draft",
            "policy_version": "balanced-0.1",
            "rubric_version": "r1",
            "outcome": "AUTO_ACCEPT",
            "decided_at": "2026-12-17T00:00:00Z",
            "decided_by": "policy-evaluator",
        },
        "correlation_id": f"acceptance-{ident}",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:29000")
    parser.add_argument("--token-file", default="secrets-preprod/ve_submitter_token")
    parser.add_argument("--language", default="id-ID", choices=sorted(TEXT))
    parser.add_argument(
        "--revision",
        default="1.0",
        help="a revision is accepted once: a new content needs a new one",
    )
    parser.add_argument("--timeout", type=float, default=3600.0)
    parser.add_argument("--out", default="")
    options = parser.parse_args()

    api = options.api.rstrip("/")
    token = Path(options.token_file).read_text().strip()
    fixture = TEXT[options.language]
    scenes: list[dict[str, Any]] = fixture["scenes"]
    bundle = upload(api, token, "render.bundle", build_bundle(options.language, scenes))
    script = upload(api, token, "narration.script", build_script(options.language, scenes))
    package_id: str = fixture["package"]
    title: str = fixture["title"]
    document = package_document(package_id, options.revision, title, bundle, script)
    reply = call(
        "POST",
        f"{api}/v1/intake",
        token,
        json.dumps(document).encode(),
    )
    if reply.get("status") != "ACCEPTED":
        raise SystemExit(f"intake rejected: {json.dumps(reply, indent=2)}")
    instance = reply["workflow_instance_id"]
    deadline = time.monotonic() + options.timeout
    while True:
        status = call(
            "GET",
            (
                f"{api}/v1/intake/{document['package']['id']}"
                f"/{document['package']['package_revision']}"
            ),
            token,
        )
        # A passed video waits for the owner decision; PREPROD has no owner, so that is the
        # last stage this acceptance can reach.
        if status["status"] in {"done", "failed", "cancelled", "hold", "awaiting_approval"}:
            break
        if time.monotonic() > deadline:
            raise SystemExit(f"fixture did not finish in {options.timeout}s: {status}")
        time.sleep(10)
    line = {
        "language": options.language,
        "package": document["package"]["id"],
        "workflow_instance": instance,
        "status": status["status"],
        "stage": status.get("stage"),
        "reason_code": status.get("reason_code"),
        "output": status.get("output"),
        "stages": status.get("stages"),
    }
    print(json.dumps(line, ensure_ascii=False))
    if options.out:
        Path(options.out).write_text(json.dumps(line, ensure_ascii=False, indent=2))
    # PREPROD has no owner, so a passed video stops at ``awaiting_approval``; both are a pass.
    passed = (
        status["status"] in {"done", "awaiting_approval"} and status["stages"]["qc"] == "passed"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
