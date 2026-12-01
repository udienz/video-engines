"""Bearer tokens for services and workers, stored only as SHA-256.

A token is 32 random bytes, so a fast hash is enough: there is nothing to guess
or to brute-force from the stored value. The database never holds a usable token.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import tempfile
from pathlib import Path


def new_token(prefix: str) -> str:
    """``prefix`` labels the kind of token for humans; it is not part of the secret."""
    return prefix + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def write_secret(path: Path, token: str, owner_uid: int | None = None) -> None:
    """Write atomically with mode 0400, so a reader never sees a partial token."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".token-")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(token + "\n")
        os.chmod(tmp, 0o400)
        if owner_uid is not None:
            os.chown(tmp, owner_uid, -1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
