"""scripts/preflight.py: read-only host checks that name what is wrong and never print a secret."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest


def load() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "preflight.py"
    spec = importlib.util.spec_from_file_location("preflight", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["preflight"] = module
    spec.loader.exec_module(module)
    return module


PRE = load()
NODE = "dev-node"


def make_secrets(directory: Path, *, skip: str | None = None, mode: int = 0o400) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    names = list(PRE.INTERNAL_SECRETS) + [p.format(node=NODE) for p in PRE.NODE_SECRETS]
    for name in names:
        if name == skip:
            continue
        target = directory / name
        target.write_text("s3cret-value\n")
        os.chmod(target, mode)


def statuses(checks: list) -> dict[str, str]:
    return {check.name: check.status for check in checks}


def tools_ok() -> list:
    return [PRE.ok("docker", "fake")]


def run(tmp_path: Path, **overrides: object) -> list:
    env = tmp_path / ".env"
    if "env_text" in overrides:
        env.write_text(str(overrides.pop("env_text")))
    settings = {
        "secrets_dir": tmp_path / "secrets",
        "env_file": env,
        "node": NODE,
        "production": False,
        "render": False,
        "tools": tools_ok,
        "memory_mib": 16000,
        "disk_gib": 100.0,
    }
    settings.update(overrides)
    return PRE.run_checks(**settings)  # type: ignore[arg-type]


def test_clean_development_host_has_no_failure(tmp_path: Path) -> None:
    make_secrets(tmp_path / "secrets", mode=0o444)
    result = statuses(run(tmp_path, env_text="VE_ENVIRONMENT=dev\n"))
    assert "FAIL" not in result.values()


def test_missing_secret_is_named(tmp_path: Path) -> None:
    make_secrets(tmp_path / "secrets", skip="ve_credential_key")
    checks = run(tmp_path, env_text="VE_ENVIRONMENT=dev\n")
    failed = [c for c in checks if c.status == "FAIL"]
    assert any("ve_credential_key" in c.detail for c in failed)


def test_secret_value_is_never_reported(tmp_path: Path) -> None:
    make_secrets(tmp_path / "secrets")
    text = json.dumps(
        [c.__dict__ for c in run(tmp_path, env_text="VE_ENVIRONMENT=dev\n", production=True)]
    )
    assert "s3cret-value" not in text


def test_production_requires_prod_and_private_secret_files(tmp_path: Path) -> None:
    make_secrets(tmp_path / "secrets", mode=0o444)
    result = statuses(run(tmp_path, env_text="VE_ENVIRONMENT=dev\n", production=True))
    assert result["VE_ENVIRONMENT"] == "FAIL"
    assert result["secret modes"] == "FAIL"


def test_placeholder_and_wide_bind_fail(tmp_path: Path) -> None:
    make_secrets(tmp_path / "secrets")
    env = "VE_ENVIRONMENT=prod\nVE_NOTIFY_WEBHOOK_URL=https://change-me.example\nVE_INGRESS_BIND=0.0.0.0\n"
    result = statuses(run(tmp_path, env_text=env, production=True))
    assert result["placeholders"] == "FAIL"
    assert result["VE_INGRESS_BIND"] == "FAIL"


def test_missing_env_file_and_secrets_dir_fail(tmp_path: Path) -> None:
    result = statuses(run(tmp_path))
    assert result["env file"] == "FAIL"
    assert result["secrets directory"] == "FAIL"


def test_low_disk_fails_and_low_memory_warns(tmp_path: Path) -> None:
    make_secrets(tmp_path / "secrets")
    result = statuses(run(tmp_path, env_text="VE_ENVIRONMENT=dev\n", disk_gib=2.0, memory_mib=1000))
    assert result["disk"] == "FAIL"
    assert result["memory"] == "WARN"


@pytest.mark.parametrize(
    ("info", "memory", "architecture"),
    [
        ("16500000000 x86_64\n", "OK", "OK"),
        ("4100000000 aarch64\n", "WARN", "WARN"),  # Docker Desktop with its default share
        (None, "WARN", None),
    ],
)
def test_docker_says_how_much_memory_and_which_processor_it_has(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    info: str | None,
    memory: str,
    architecture: str | None,
) -> None:
    make_secrets(tmp_path / "secrets")
    monkeypatch.setattr(PRE, "run", lambda command: info)
    monkeypatch.setattr(PRE, "memory_total_mib", lambda: None)
    result = statuses(run(tmp_path, env_text="VE_ENVIRONMENT=dev\n", memory_mib=None))
    assert result["memory"] == memory
    assert result.get("processor") == architecture


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Docker version 27.3.1, build x", (27, 3, 1)), ("v2.29", (2, 29)), ("none", None)],
)
def test_version_of(text: str, expected: tuple[int, ...] | None) -> None:
    assert PRE.version_of(text) == expected


def test_exit_code_follows_failures(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = PRE.main(
        ["--secrets-dir", str(tmp_path / "none"), "--env-file", str(tmp_path / "none.env")]
    )
    assert code == 1
    assert "FAIL" in capsys.readouterr().out
