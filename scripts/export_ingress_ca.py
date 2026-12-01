#!/usr/bin/env python3
"""Export the ingress root certificate and print how to trust it on each device.

    python3 scripts/export_ingress_ca.py --out secrets/video-engines-root.crt
    python3 scripts/export_ingress_ca.py --container <name> --out root.crt

Caddy's internal CA signs the ingress certificate. A device trusts the ingress once it trusts
that root, one step per device (docs/decisions/mvp-lan-ingress.md). The root certificate is public;
its private key never leaves the Caddy data volume. Check the fingerprint on the device against the
one printed here before trusting it. Standard library and the docker CLI only.
"""

from __future__ import annotations

import argparse
import hashlib
import ssl
import subprocess
import sys
from pathlib import Path

ROOT_PATH = "/data/caddy/pki/authorities/local/root.crt"
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    ".env",
    "-f",
    "infrastructure/compose/compose.dev.yaml",
]


def fingerprint(pem: str) -> str:
    """SHA-256 of the DER certificate, as colon-separated hex (the form browsers show)."""
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def steps(path: Path, address: str, port: str) -> str:
    return f"""Trust the root on each device that will open https://{address}:{port}/ (once each).
Verify the fingerprint first; it must match the one above.

  Debian, Ubuntu (also covers curl and Python on that machine):
    sudo cp {path} /usr/local/share/ca-certificates/video-engines-root.crt
    sudo update-ca-certificates

  macOS:
    sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain {path}

  Windows (administrator prompt):
    certutil -addstore -f ROOT {path}

  iPhone and iPad: send the file to the device, open it, install the profile, then turn it on
    in Settings > General > About > Certificate Trust Settings.
  Android: Settings > Security > Encryption and credentials > Install a certificate >
    CA certificate.
  Firefox keeps its own store: Settings > Privacy and Security > View Certificates >
    Authorities > Import.

Remote access through Cloudflare needs none of this: browsers see Cloudflare's certificate.
"""


def export(out: Path, container: str | None) -> str:
    out.parent.mkdir(parents=True, exist_ok=True)
    if container:
        command = ["docker", "cp", f"{container}:{ROOT_PATH}", str(out)]
    else:
        command = [*COMPOSE, "cp", f"ingress:{ROOT_PATH}", str(out)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode != 0:
        raise SystemExit(
            "could not copy the root certificate: is the ingress running (make up)?\n"
            + result.stderr.strip()
        )
    return out.read_text()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--out", type=Path, default=Path("secrets/video-engines-root.crt"))
    parser.add_argument("--container", help="export from this container instead of Compose")
    parser.add_argument("--address", default="<ingress address>", help="shown in the instructions")
    parser.add_argument("--port", default="8443")
    args = parser.parse_args(argv)
    pem = export(args.out, args.container)
    try:
        print_fingerprint = fingerprint(pem)
    except ValueError:
        print("error: the exported file is not a PEM certificate", file=sys.stderr)
        return 1
    args.out.chmod(0o644)  # a public certificate, meant to be copied to devices
    print(f"Root certificate: {args.out}")
    print(f"SHA-256 fingerprint: {print_fingerprint}\n")
    print(steps(args.out, args.address, args.port))
    return 0


if __name__ == "__main__":
    sys.exit(main())
