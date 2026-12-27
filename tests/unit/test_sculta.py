"""Offline guards and recovery, without a Sculta installation or database."""

import hashlib
import subprocess
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PIL import Image

from ve_api.studio import sculta
from ve_artifacts import FilesystemStore, object_key
from ve_orchestrator.errors import UnprocessableError


def test_strict_and_limits_survive_retry(tmp_path, monkeypatch, caplog):
    source = b"ring = torus(1, 0.2)"
    monkeypatch.delenv("VE_SCULTA_HOME", raising=False)
    with pytest.raises(UnprocessableError, match=r"sculta\.unavailable"):
        sculta.generate(source, 512)
    monkeypatch.setenv("VE_SCULTA_HOME", str(tmp_path))
    monkeypatch.setenv("VE_SCULTA_TIMEOUT_SECONDS", "4")
    monkeypatch.setattr(sculta.shutil, "which", lambda _: "/bin/node")
    (tmp_path / "sculta").write_bytes(b"pinned")
    monkeypatch.setattr(sculta, "PINS", {"sculta": hashlib.sha256(b"pinned").hexdigest()})

    def run(cmd, **kw):
        assert kw["timeout"] == 4 and kw["input"] == source
        assert "--cpu=8" in cmd and "--as=4294967296" in cmd
        if "eval" in cmd:
            assert "--strict" in cmd and "--no-fs" in cmd
            if reason == "timeout":
                raise subprocess.TimeoutExpired(cmd, 4)
            if reason == "invalid_geometry":
                return SimpleNamespace(returncode=3)
            if reason == "export_failed":
                return SimpleNamespace(returncode=2)
            (Path(kw["cwd"]) / "model.glb").write_bytes(b"glTF\x02\0\0\0\x0c\0\0\0")
        else:
            image = Image.new("RGBA", (512, 512))
            if reason != "invalid_artifact":
                image.putpixel((0, 0), (1, 2, 3, 255))
            image.save(Path(kw["cwd"]) / "alpha.png")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(sculta.subprocess, "run", run)
    for reason in ("timeout", "invalid_geometry", "export_failed", "invalid_artifact"):
        with pytest.raises(UnprocessableError) as error:
            sculta.generate(source, 512)
        assert error.value.code == "sculta." + reason
        reason = None
        assert len(sculta.generate(source, 512)) == 2
    assert "correlation_id" in caplog.text and "torus" not in caplog.text


def test_the_model_build_runs_only_the_pinned_binary(tmp_path, monkeypatch):
    monkeypatch.setenv("VE_SCULTA_HOME", str(tmp_path))
    (tmp_path / "sculta").write_bytes(b"#!/bin/sh\nexit 0\n")
    with pytest.raises(sculta.BuildError) as error:
        sculta.build(b"x = 1", "glb")
    assert error.value.code == "sculta.unavailable"


def test_parts_a_union_already_holds_are_not_exported_twice(monkeypatch):
    note = b"NOTE: --scene includes 2 consumed helper part(s) [leg, seat]; prefix them"
    report = b"OK parts=3\nlint[WARN|FLOATING_SHELL]: last: 2 disconnected shells\n"
    monkeypatch.setattr(sculta, "_run", lambda *_: (report, note))
    source, lint = sculta.prepare(b"last = union([leg, seat])")
    assert source == b'last = union([leg, seat])\ndel("leg")\ndel("seat")'
    assert lint == ["lint[WARN|FLOATING_SHELL]: last: 2 disconnected shells"]


def test_cache_verifies_both_outputs_and_repairs_corruption(tmp_path, monkeypatch):
    store = FilesystemStore(tmp_path)
    store.initialize()
    state = SimpleNamespace(
        store=store, storage=SimpleNamespace(max_artifact_bytes=10000), engine=None
    )
    ids = {}
    calls = []

    def register(engine, settings, upload, measured, **kwargs):
        created = measured.sha256 not in ids
        key = ids.setdefault(measured.sha256, uuid4())
        if created:
            upload.commit(object_key(key))
        return SimpleNamespace(created=created, artifact_id=key)

    def generate(source, size):
        calls.append(size)
        return {"model.glb": b"model", "alpha.png": source}

    monkeypatch.setattr(sculta.artifacts, "register_asset", register)
    monkeypatch.setattr(sculta, "generate", generate)

    def resolve(cached=None, size=512, source=b"ring"):
        return sculta.resolve(state, None, source, sculta.identity(source, size), cached)

    first = resolve()
    assert first["version"] == sculta.VERSION and first["factuality_label"] == "konseptual"
    assert first["source_sha256"] == hashlib.sha256(b"ring").hexdigest()
    assert resolve(first) == first and calls == [512]
    path = store.object_path(object_key(first["outputs"]["alpha.png"]["id"]))
    path.chmod(0o600)
    path.write_bytes(b"oops")
    assert resolve(first) == first and path.read_bytes() == b"ring"
    assert resolve(first) == first and calls == [512, 512]
    assert resolve(first, 1080)["cache_key"] != first["cache_key"]
    assert resolve(first, source=b"box")["cache_key"] != first["cache_key"]
    assert calls == [512, 512, 1080, 512]
