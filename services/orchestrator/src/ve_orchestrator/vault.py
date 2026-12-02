"""Authenticated encryption for service credentials.

Design: docs/decisions/mvp-managed-configuration.md. A credential is sealed with AES-256-GCM.
The credential's name is bound in as associated data, so a stored value cannot be moved to
another name. The key is the secret file ``ve_credential_key``: 32 random bytes, base64url.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from ve_shared.errors import ConfigurationError, VideoEnginesError

KEY_BYTES = 32
NONCE_BYTES = 12


class VaultUnavailableError(VideoEnginesError):
    """No encryption key is configured, so credentials can be neither stored nor read."""

    code = "credential.vault_unavailable"
    http_status = 503


class VaultOpenError(VideoEnginesError):
    """A stored credential does not open: wrong key, or the value was altered."""

    code = "credential.cannot_open"
    http_status = 500


class Vault:
    def __init__(self, key: SecretStr) -> None:
        text = key.get_secret_value().strip()
        try:
            raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        except (binascii.Error, ValueError):
            raw = b""
        if len(raw) != KEY_BYTES:
            raise ConfigurationError(
                "VE_CREDENTIAL_KEY must be 32 bytes encoded as base64url",
                details={"problems": [{"variable": "VE_CREDENTIAL_KEY", "type": "format"}]},
            )
        self._aead = AESGCM(raw)
        self.key_id = hashlib.sha256(b"ve-credential-key:" + raw).hexdigest()[:16]

    def seal(self, name: str, value: str) -> bytes:
        nonce = os.urandom(NONCE_BYTES)
        return nonce + self._aead.encrypt(nonce, value.encode(), name.encode())

    def open(self, name: str, sealed: bytes) -> str:
        try:
            return self._aead.decrypt(
                sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], name.encode()
            ).decode()
        except (InvalidTag, UnicodeDecodeError):
            raise VaultOpenError("A stored credential does not open with the current key") from None
