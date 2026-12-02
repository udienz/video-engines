"""Credential encryption: round trip, name binding, a wrong key, and key validation."""

from __future__ import annotations

import base64
import importlib.util
import sys
from pathlib import Path

import pytest
from pydantic import SecretStr

from ve_orchestrator.vault import Vault, VaultOpenError
from ve_shared.errors import ConfigurationError


def make_key(byte: int = 1) -> SecretStr:
    return SecretStr(base64.urlsafe_b64encode(bytes([byte]) * 32).decode())


def test_a_value_opens_with_the_key_that_sealed_it() -> None:
    vault = Vault(make_key())
    sealed = vault.seal("destination:youtube-science", "refresh-token-value")
    assert b"refresh-token-value" not in sealed
    assert vault.open("destination:youtube-science", sealed) == "refresh-token-value"


def test_sealing_the_same_value_twice_gives_different_bytes() -> None:
    vault = Vault(make_key())
    assert vault.seal("a", "v") != vault.seal("a", "v")


def test_a_sealed_value_does_not_open_under_another_name() -> None:
    vault = Vault(make_key())
    sealed = vault.seal("destination:one", "v")
    with pytest.raises(VaultOpenError):
        vault.open("destination:two", sealed)


def test_a_sealed_value_does_not_open_with_another_key_or_after_a_change() -> None:
    sealed = Vault(make_key(1)).seal("a", "v")
    with pytest.raises(VaultOpenError):
        Vault(make_key(2)).open("a", sealed)
    altered = sealed[:-1] + bytes([sealed[-1] ^ 1])
    with pytest.raises(VaultOpenError):
        Vault(make_key(1)).open("a", altered)


def test_the_key_id_tells_keys_apart_without_revealing_them() -> None:
    assert Vault(make_key(1)).key_id != Vault(make_key(2)).key_id
    assert Vault(make_key(1)).key_id == Vault(make_key(1)).key_id
    assert base64.urlsafe_b64encode(bytes([1]) * 32).decode() not in Vault(make_key(1)).key_id


@pytest.mark.parametrize("bad", ["", "not base64!", base64.urlsafe_b64encode(b"short").decode()])
def test_a_key_of_the_wrong_shape_is_refused_without_echoing_it(bad: str) -> None:
    with pytest.raises(ConfigurationError) as caught:
        Vault(SecretStr(bad))
    assert bad not in str(caught.value) or bad == ""


def test_the_key_make_secrets_writes_is_accepted(tmp_path: Path) -> None:
    path = Path(__file__).resolve().parents[2] / "scripts" / "make_secrets.py"
    spec = importlib.util.spec_from_file_location("make_secrets_vault", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["make_secrets_vault"] = module
    spec.loader.exec_module(module)
    vault = Vault(SecretStr(module.credential_key()))
    assert vault.open("n", vault.seal("n", "ok")) == "ok"
