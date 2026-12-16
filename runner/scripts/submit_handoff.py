#!/usr/bin/env python3
"""Kirim satu paket Production Handoff yang sudah disetujui ke intake Video Engines.

Cara pakai dan kontraknya: docs/workflows/kirim-intake.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

APPROVED = "APPROVED_FOR_HANDOFF"
ELIGIBLE = ("AUTO_ACCEPT", "AUTHORIZED_OVERRIDE")
RETRY_STATUS = (502, 503, 504)
ATTEMPTS = 5
# The default Python-urllib agent is blocked (403, Cloudflare 1010) in front of the intake.
USER_AGENT = "video-editorial-submit/1.0"
TIMEOUT_SECONDS = 600


class SubmitError(Exception):
    pass


def request(method, url, token, body, headers, context):
    """Kirim satu permintaan dan ulangi galat sementara. `body` membuat isi baru tiap percobaan."""
    for attempt in range(1, ATTEMPTS + 1):
        data = body()
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT, **headers},
        )
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS, context=context) as reply:
                return reply.status, reply.read().decode(errors="replace")
        except urllib.error.HTTPError as exc:
            status, text = exc.code, exc.read().decode(errors="replace")
            if status not in RETRY_STATUS:
                return status, text
            problem = f"HTTP {status}: {text}"
        except OSError as exc:  # jaringan putus, timeout, koneksi ditolak
            problem = str(exc)
        finally:
            if hasattr(data, "close"):
                data.close()
        if attempt == ATTEMPTS:
            raise SubmitError(f"{method} {url} gagal setelah {ATTEMPTS} percobaan: {problem}")
        wait = 2**attempt
        print(f"{problem}; coba lagi dalam {wait} detik", file=sys.stderr)
        time.sleep(wait)


def upload_asset(base, token, path, context, artifact_type=None):
    if artifact_type:
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    elif path.suffix == ".zip":
        kind, artifact_type = "application/zip", "render.bundle"
    else:
        kind = mimetypes.guess_type(path.name)[0] or ""
        major = kind.split("/")[0]
        if major not in ("video", "image", "audio"):
            raise SubmitError(f"{path}: jenis berkas tidak dikenali (video, gambar, audio, zip)")
        artifact_type = f"media.{major}"
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    status, text = request(
        "PUT",
        f"{base}/v1/assets/{digest.hexdigest()}?artifact_type={artifact_type}",
        token,
        lambda: path.open("rb"),
        {"Content-Type": kind, "Content-Length": str(path.stat().st_size)},
        context,
    )
    if status not in (200, 201):
        raise SubmitError(f"upload {path} ditolak, HTTP {status}: {text}")
    return json.loads(text)["artifact_ref"]


def submit(base, token, package, decision, files, correlation_id=None, context=None):
    """Daftarkan berkas aset, isi artifact_ref, lalu kirim paket. Kembalikan (status, isi)."""
    # Diperiksa di sini supaya aset paket yang belum disetujui tidak ikut terunggah.
    if package.get("status") != APPROVED:
        raise SubmitError(f"status paket {package.get('status')!r}, bukan {APPROVED}")
    if decision.get("outcome") not in ELIGIBLE:
        raise SubmitError(f"outcome keputusan {decision.get('outcome')!r} tidak boleh masuk intake")
    assets = {asset["asset_id"]: asset for asset in package.get("assets", [])}
    unknown = sorted(set(files) - set(assets))
    if unknown:
        raise SubmitError(f"aset tidak ada di paket: {', '.join(unknown)}")
    missing = sorted(str(path) for path in files.values() if not path.is_file())
    if missing:
        raise SubmitError(f"berkas tidak ditemukan: {', '.join(missing)}")
    base = base.rstrip("/")
    for asset_id, path in files.items():
        assets[asset_id]["artifact_ref"] = upload_asset(base, token, path, context)
        print(f"aset {asset_id}: {assets[asset_id]['artifact_ref']}", file=sys.stderr)
    # Paket yang menyebut Videonya (send_handoff.as_v2) memakai kontrak intake versi 2.
    version = 2 if "video_revision" in package else 1
    document = {"schema_version": version, "package": package, "decision_record": decision}
    if correlation_id:
        document["correlation_id"] = correlation_id
    payload = json.dumps(document).encode()
    return request(
        "POST",
        f"{base}/v1/intake",
        token,
        lambda: payload,
        {"Content-Type": "application/json"},
        context,
    )


def asset_argument(value):
    asset_id, separator, path = value.partition("=")
    if not (asset_id and separator and path):
        raise argparse.ArgumentTypeError("bentuknya ASSET_ID=berkas")
    return asset_id, Path(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", required=True, help="alamat API, mis. https://host:8443/api")
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--package", required=True, type=Path, help="paket handoff (JSON)")
    parser.add_argument("--decision", required=True, type=Path, help="decision record (JSON)")
    parser.add_argument("--asset", action="append", default=[], type=asset_argument)
    parser.add_argument("--ca-file", help="sertifikat root ingress")
    parser.add_argument("--correlation-id")
    args = parser.parse_args(argv)
    try:
        status, text = submit(
            args.url,
            args.token_file.read_text().strip(),
            json.loads(args.package.read_text()),
            json.loads(args.decision.read_text()),
            dict(args.asset),
            args.correlation_id,
            ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None,
        )
    except (SubmitError, OSError, ValueError) as exc:
        print(f"gagal: {exc}", file=sys.stderr)
        return 1
    print(text)
    if status in (200, 201):
        return 0
    print(f"intake menolak, HTTP {status}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
