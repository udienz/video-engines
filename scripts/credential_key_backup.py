#!/usr/bin/env python3
"""Seal and open the copy of ve_credential_key that is kept outside the secrets folder.

    credential_key_backup.py seal --key-file /secrets/ve_credential_key
        stdout: a new recovery code on the first line, then the sealed key (JSON, one line).
    credential_key_backup.py open --sealed backups/credential-key.enc
        stdin: the recovery code. stdout: the key.

The key is sealed with AES-256-GCM under a key derived from the recovery code with scrypt. The
code exists only on the screen that showed it; nothing stores it. ``seal`` never prints the key
and ``open`` prints it only to the pipe the caller redirects into a file. Runs in the API image,
where ``cryptography`` is installed.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I: the code is copied by hand
SCRYPT = {"n": 2**15, "r": 8, "p": 1}
CONTEXT = b"ve_credential_key.v1"


def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(24))
    return "-".join(raw[i : i + 4] for i in range(0, 24, 4))


def derive(code: str, salt: bytes, params: dict[str, int]) -> bytes:
    normal = code.strip().upper().replace("-", "").replace(" ", "")
    return hashlib.scrypt(
        normal.encode(),
        salt=salt,
        n=params["n"],
        r=params["r"],
        p=params["p"],
        maxmem=128 * 1024 * 1024,
        dklen=32,
    )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def seal(key: bytes, code: str) -> str:
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    sealed = AESGCM(derive(code, salt, SCRYPT)).encrypt(nonce, key, CONTEXT)
    return json.dumps(
        {
            "v": 1,
            "kdf": "scrypt",
            **SCRYPT,
            "salt": _b64(salt),
            "nonce": _b64(nonce),
            "ct": _b64(sealed),
        }
    )


def unseal(document: str, code: str) -> bytes:
    doc = json.loads(document)
    params = {name: int(doc[name]) for name in ("n", "r", "p")}
    key = derive(code, base64.b64decode(doc["salt"]), params)
    return AESGCM(key).decrypt(base64.b64decode(doc["nonce"]), base64.b64decode(doc["ct"]), CONTEXT)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seal").add_argument("--key-file", type=Path, required=True)
    sub.add_parser("open").add_argument("--sealed", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "seal":
        code = new_code()
        print(code)
        print(seal(args.key_file.read_bytes().strip(), code))
        return 0
    try:
        sys.stdout.buffer.write(unseal(args.sealed.read_text(), sys.stdin.readline()))
    except Exception:  # any failure means the code or the file is wrong
        print("the recovery code does not open this file", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
