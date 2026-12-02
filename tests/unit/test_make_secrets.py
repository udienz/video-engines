"""scripts/make_secrets.py: idempotent, never prints a value, derives a consistent Redis ACL."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import stat
import sys
from pathlib import Path
from types import ModuleType
from urllib.parse import unquote, urlsplit

import pytest


def load() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "make_secrets.py"
    spec = importlib.util.spec_from_file_location("make_secrets", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["make_secrets"] = module
    spec.loader.exec_module(module)
    return module


MAKE = load()


def run(directory: Path, *args: str) -> int:
    return int(MAKE.main(["--dir", str(directory), "--dev", *args]))


def read(directory: Path, name: str) -> str:
    return (directory / name).read_text().strip()


def test_it_creates_one_file_per_internal_secret(tmp_path: Path) -> None:
    assert run(tmp_path, "--nodes", "n1,n2") == 0
    names = {p.name for p in tmp_path.iterdir()}
    assert names == {
        "postgres_password",
        "ve_database_url",
        "ve_credential_key",
        "redis_admin_password",
        "ve_redis_url_orchestrator",
        "ve_redis_url_n1",
        "ve_redis_url_n2",
        "ve_node_token_n1",
        "ve_node_token_n2",
        "redis_acl",
        "local.env",
    }


def test_a_second_run_changes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(tmp_path)
    before = {p.name: p.read_text() for p in tmp_path.iterdir()}
    capsys.readouterr()
    run(tmp_path)
    assert {p.name: p.read_text() for p in tmp_path.iterdir()} == before
    assert "created" not in capsys.readouterr().out


def test_it_prints_names_and_never_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(tmp_path)
    out = capsys.readouterr().out
    assert "created  postgres_password" in out
    for p in tmp_path.iterdir():
        for line in p.read_text().splitlines():
            for word in line.replace("@", " ").replace(":", " ").split():
                if len(word) >= 20 and not word.startswith(("postgresql", "redis")):
                    assert word not in out, p.name


def test_rotating_one_secret_replaces_only_that_one(tmp_path: Path) -> None:
    run(tmp_path)
    before = {p.name: p.read_text() for p in tmp_path.iterdir()}
    run(tmp_path, "--rotate", "ve_node_token_dev-node")
    after = {p.name: p.read_text() for p in tmp_path.iterdir()}
    changed = {n for n in before if before[n] != after[n]}
    assert changed == {"ve_node_token_dev-node"}


def test_rotating_the_database_password_updates_the_url_that_embeds_it(tmp_path: Path) -> None:
    run(tmp_path)
    old = read(tmp_path, "postgres_password")
    run(tmp_path, "--rotate", "postgres_password")
    new = read(tmp_path, "postgres_password")
    assert new != old
    assert unquote(urlsplit(read(tmp_path, "ve_database_url")).password or "") == new


def test_the_acl_holds_hashes_only_and_matches_the_url_passwords(tmp_path: Path) -> None:
    run(tmp_path, "--nodes", "n1")
    acl = read(tmp_path, "redis_acl")
    users = {line.split()[1]: line for line in acl.splitlines() if line.startswith("user ")}
    assert set(users) == {"default", "admin", "orchestrator", "agent-n1"}
    assert "user default off" in acl
    for name, url_file in (
        ("orchestrator", "ve_redis_url_orchestrator"),
        ("agent-n1", "ve_redis_url_n1"),
    ):
        password = unquote(urlsplit(read(tmp_path, url_file)).password or "")
        assert f"#{hashlib.sha256(password.encode()).hexdigest()}" in users[name]
        assert password not in acl and ">" not in users[name]  # no cleartext password syntax
    agent = users["agent-n1"]
    assert "~dramatiq:ve.dispatch.n1 " in agent and "dispatch.n2" not in agent
    assert "+@all" not in agent and "-@dangerous" in agent


def test_adding_a_node_extends_the_acl_without_touching_other_secrets(tmp_path: Path) -> None:
    run(tmp_path, "--nodes", "n1")
    before = read(tmp_path, "ve_redis_url_n1")
    run(tmp_path, "--nodes", "n1,n2")
    assert read(tmp_path, "ve_redis_url_n1") == before
    assert "user agent-n2 " in read(tmp_path, "redis_acl")


def test_files_are_readable_in_dev_mode_and_local_env_is_private(tmp_path: Path) -> None:
    run(tmp_path)
    assert stat.S_IMODE((tmp_path / "ve_database_url").stat().st_mode) == 0o444
    assert stat.S_IMODE((tmp_path / "local.env").stat().st_mode) == 0o600
    local = read(tmp_path, "local.env")
    assert "VE_TEST_REDIS_URL=redis://admin:" in local and "@127.0.0.1:56379/0" in local


@pytest.mark.skipif(os.geteuid() == 0, reason="root may use strict mode")
def test_strict_mode_refuses_to_run_without_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert MAKE.main(["--dir", str(tmp_path)]) == 2
    assert "needs root" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_a_bad_node_name_is_refused(tmp_path: Path) -> None:
    assert run(tmp_path, "--nodes", "Bad_Node") == 2
    assert list(tmp_path.iterdir()) == []


def test_external_secrets_are_prompted_without_echo_and_never_printed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answers = iter(["oidc-secret-value-123", "", "tunnel-token-value-456"])  # the second is skipped
    prompts: list[str] = []

    def fake_getpass(prompt: str = "") -> str:
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(MAKE.getpass, "getpass", fake_getpass)  # getpass never echoes the input
    assert run(tmp_path, "--external") == 0
    assert read(tmp_path, "oidc_client_secret") == "oidc-secret-value-123"
    assert read(tmp_path, "cloudflare_tunnel_token") == "tunnel-token-value-456"
    assert not (tmp_path / "ve_notify_telegram_bot_token").exists()  # empty input skips
    out = capsys.readouterr().out
    assert "created  oidc_client_secret" in out
    assert "oidc-secret-value-123" not in out and "tunnel-token-value-456" not in out
    assert len(prompts) == 3

    asked: list[str] = []
    monkeypatch.setattr(MAKE.getpass, "getpass", lambda prompt="": asked.append(prompt) or "")
    run(tmp_path, "--external")
    assert len(asked) == 1  # only the skipped Telegram token is asked for again
