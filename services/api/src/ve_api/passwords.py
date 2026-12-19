"""Local credential hashing and passphrase policy (E-AUTH).

Argon2id with OWASP's minimum single-lane profile (19 MiB, 2 iterations, 1 lane). One hasher
instance is safe to share for verification; hashing is CPU/memory-bound and runs inside the
request, bounded by the API's low concurrency on PREPROD.
"""

from __future__ import annotations

from dataclasses import dataclass

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from argon2.low_level import hash_secret_raw

from ve_shared.errors import VideoEnginesError

PASSWORD_MIN_LENGTH = 15
PASSWORD_MAX_LENGTH = 1024

_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=19456,
    parallelism=1,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

# Baseline compromised/common phrases. Anything already this obvious is refused offline; a host
# operator may add a breach-list check before bootstrap, but the default policy never allows them.
COMMON_PASSWORDS = frozenset(
    {
        "passwordpassword",
        "password12345678",
        "changemechangeme",
        "letmeinletmein",
        "qwertyuiopqwerty",
        "123456789012345",
        "thisisapassword",
        "correcthorsebattery",
        "abcdefghijklmno",
        "iloveyouiloveyou",
    }
)


class PasswordPolicyError(VideoEnginesError):
    code = "auth.password_policy"
    http_status = 400

    def __init__(self, message: str, *, reason: str):
        super().__init__(message, details={"reason": reason})


@dataclass(frozen=True)
class PasswordIssue:
    reason: str
    message: str


def password_issue(
    password: str, *, login: str = "", display_name: str = ""
) -> PasswordIssue | None:
    """Return why a passphrase is unacceptable, or None when it passes policy."""
    if len(password) < PASSWORD_MIN_LENGTH:
        return PasswordIssue(
            "too_short", f"The passphrase must be at least {PASSWORD_MIN_LENGTH} characters long"
        )
    if len(password) > PASSWORD_MAX_LENGTH:
        return PasswordIssue(
            "too_long", f"The passphrase must be at most {PASSWORD_MAX_LENGTH} characters long"
        )
    lowered = password.lower()
    if len(set(password)) == 1:
        return PasswordIssue("repeated_character", "The passphrase cannot repeat one character")
    if lowered in COMMON_PASSWORDS:
        return PasswordIssue("common", "That passphrase is commonly used and is rejected")
    for token in (login, display_name):
        token = token.strip().lower()
        if len(token) >= 4 and token in lowered:
            return PasswordIssue(
                "contains_identity",
                "The passphrase cannot contain the login or display name",
            )
    return None


def validate_password(password: str, *, login: str = "", display_name: str = "") -> None:
    issue = password_issue(password, login=login, display_name=display_name)
    if issue is not None:
        raise PasswordPolicyError(issue.message, reason=issue.reason)


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        # Burn comparable work so a missing account and a wrong password look alike.
        hash_secret_raw(
            password.encode(),
            b"ve-dummy-salt-00",
            time_cost=2,
            memory_cost=19456,
            parallelism=1,
            hash_len=32,
            type=Type.ID,
        )
        return False
    try:
        return _HASHER.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True
