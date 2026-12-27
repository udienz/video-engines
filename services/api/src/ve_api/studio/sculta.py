"""Optional scene authoring on a generation-capable owner API host."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image

from ve_artifacts import IntegrityError, Measured, StagedMissingError, StorageError, object_key
from ve_contracts.model import MAX_MODEL_BYTES
from ve_orchestrator import artifacts
from ve_orchestrator.errors import UnprocessableError

VERSION = "0.5.1"
PINS = {
    "sculta": "d3bc1158380f010875fdbbeee04011630f69a3f8369b557be520b28473fac797",
    "alpha.mjs": "b8510ff0f4389c44edbd9cdda304a4ea7bcc8e657d8ea77a9f6749ebb2b45a6c",
    "package/lib/index.mjs": "eecd38c5bc1cb002d975226c5b183742c88e2f9a5ef33950736a6eb42202dc48",
    "package/lib/edge.mjs": "e0cb1523e63b132c67ea8aef970b1503c94714060780b6fcc742036b2e98266d",
    "package/wasm/sculta.wasm": "1392ba0f5ca80f8e6409fd5624d656767a8a93ff405be5dfcacc371529299416",
}
LIMIT = MAX_MODEL_BYTES
# Where the runtime image keeps the pinned binary; VE_SCULTA_HOME points elsewhere.
HOME = "/opt/video-engines/sculta"
BUILD_SECONDS = 15
# The reviewed recipes build in under a second with 25 MiB; the API container is small.
BUILD_MEMORY_BYTES = 512 * 1024 * 1024
MAX_ERROR_CHARS = 1500
MAX_LINT_LINES = 8
_EVAL = ["eval", "--no-fs", "--strict", "--scene", "--smooth", "35"]
_CONSUMED = re.compile(r"consumed helper part\(s\) \[([^\]]*)\]")


class BuildError(Exception):
    """A model-only build that did not work out; ``detail`` is what the engine said."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _binary() -> Path:
    path = Path(os.environ.get("VE_SCULTA_HOME") or HOME) / "sculta"
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest() != PINS["sculta"]:
            raise BuildError("sculta.unavailable", "the binary is not the pinned release")
    except OSError:
        raise BuildError("sculta.unavailable", "the pinned binary is not installed") from None
    return path


def _run(arguments: list[str], source: bytes, folder: str) -> tuple[bytes, bytes]:
    """What the engine printed, standard output and standard error."""
    command = [
        "/usr/bin/prlimit",
        "--cpu=8",
        f"--as={BUILD_MEMORY_BYTES}",
        f"--fsize={LIMIT}",
        "--core=0",
        "--",
        str(_binary()),
        *arguments,
    ]
    try:
        result = subprocess.run(  # noqa: S603
            command,
            input=source,
            cwd=folder,
            timeout=BUILD_SECONDS,
            env={},
            capture_output=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise BuildError("sculta.timeout", "the recipe takes too long; simplify it") from None
    except OSError:
        raise BuildError("sculta.unavailable", "the engine could not be started") from None
    if result.returncode:
        message = result.stderr.decode("utf-8", "replace")[-MAX_ERROR_CHARS:]
        raise BuildError("sculta.invalid_recipe", message or f"exit {result.returncode}")
    return result.stdout, result.stderr


def spec() -> str:
    """The language reference of the installed release, for the model that writes a recipe."""
    with tempfile.TemporaryDirectory() as folder:
        parts = [_run(["spec", *topic], b"", folder)[0] for topic in ([], ["patterns"])]
    return b"\n".join(parts).decode("utf-8", "replace")


def prepare(source: bytes) -> tuple[bytes, list[str]]:
    """The recipe as it is built, and what the engine's lint says about it.

    ``--scene`` exports every named part, also one that a later union already holds. Those are
    deleted, or the model would carry the same geometry twice.
    """
    with tempfile.TemporaryDirectory() as folder:
        out, err = _run(
            [*_EVAL, "--critique", "--profile", "visual", "--out", "model.glb", "-"], source, folder
        )
    consumed = _CONSUMED.search(err.decode("utf-8", "replace"))
    names = [name.strip() for name in consumed[1].split(",")] if consumed else []
    source += "".join(f'\ndel("{name}")' for name in names if name.isidentifier()).encode()
    report = out.decode("utf-8", "replace").splitlines()
    lint = [line for line in report if line.startswith("lint[")]
    return source, lint[:MAX_LINT_LINES]


def build(source: bytes, suffix: str) -> bytes:
    """The GLB of a recipe, or with ``png`` a four-view preview of it. No Node, no files read."""
    name = f"model.{suffix}"
    view = ["--view", "quad", "--size", "1024"] if suffix == "png" else []
    with tempfile.TemporaryDirectory() as folder:
        _run([*_EVAL, *view, "--out", name, "-"], source, folder)
        try:
            return (Path(folder) / name).read_bytes()
        except OSError:
            raise BuildError("sculta.invalid_recipe", "the recipe made no model") from None


def failure(reason: str) -> UnprocessableError:
    ref = uuid4().hex
    code = "sculta." + reason
    logging.getLogger(__name__).warning("%s correlation_id=%s", code, ref)
    action = {
        "busy": "Another generation is running. Retry shortly.",
        "invalid_geometry": "Correct the Sculta-Pipe source and retry.",
        "unavailable": "Check the pinned Sculta and Node installation and limits.",
        "timeout": "Simplify the geometry or check the execution limits.",
        "invalid_artifact": "Check the mesh and transparent preview dimensions.",
        "export_failed": "Check generation limits and artifact storage, then retry.",
    }[reason]
    return UnprocessableError(
        f"{code}. {action} You can keep the current picture or upload a still image. Ref {ref}",
        code=code,
    )


def generate(source: bytes, size: int) -> dict[str, bytes]:
    try:
        base = Path(os.environ["VE_SCULTA_HOME"])
        node = shutil.which("node")
        if (
            not base.is_absolute()
            or not node
            or any(
                hashlib.sha256((base / name).read_bytes()).hexdigest() != digest
                for name, digest in PINS.items()
            )
        ):
            raise failure("unavailable")
        timeout, cpu, memory = (
            int(os.environ.get("VE_SCULTA_" + key, default))
            for key, default in (
                ("TIMEOUT_SECONDS", "15"),
                ("CPU_SECONDS", "8"),
                ("MEMORY_MIB", "4096"),
            )
        )
        if min(timeout, cpu, memory) < 1:
            raise failure("unavailable")
        limits = [
            "/usr/bin/prlimit",
            f"--cpu={cpu}",
            f"--as={memory * 1024 * 1024}",
            f"--fsize={LIMIT}",
            "--core=0",
            "--",
        ]
        with tempfile.TemporaryDirectory() as folder:
            for command in (
                [
                    str(base / "sculta"),
                    "eval",
                    "--no-fs",
                    "--strict",
                    "--scene",
                    "--out",
                    "model.glb",
                    "-",
                ],
                [node, "--disable-wasm-trap-handler", str(base / "alpha.mjs"), str(size)],
            ):
                result = subprocess.run(  # noqa: S603
                    limits + command,
                    input=source,
                    cwd=folder,
                    timeout=timeout,
                    env={},
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
                if (result.returncode in (1, 3) and command[0] != node) or result.returncode == 3:
                    raise failure("invalid_geometry")
                if result.returncode:
                    raise failure("export_failed")
            files = {
                name: (Path(folder) / name).read_bytes() for name in ("model.glb", "alpha.png")
            }
    except subprocess.TimeoutExpired as exc:
        raise failure("timeout") from exc
    except (KeyError, ValueError, FileNotFoundError, PermissionError) as exc:
        raise failure("unavailable") from exc
    except OSError as exc:
        raise failure("export_failed") from exc
    try:
        with Image.open(io.BytesIO(files["alpha.png"]), formats=["PNG"]) as image:
            if (
                image.size != (size, size)
                or image.mode != "RGBA"
                or image.getchannel("A").getextrema() != (0, 255)
            ):
                raise failure("invalid_artifact")
    except (OSError, Image.DecompressionBombError) as exc:
        raise failure("invalid_artifact") from exc
    model = files["model.glb"]
    if model[:8] != b"glTF\x02\0\0\0" or int.from_bytes(model[8:12], "little") != len(model):
        raise failure("invalid_artifact")
    return files


def identity(source: bytes, size: int) -> dict[str, Any]:
    if not source.strip() or len(source) > 65536 or size not in (512, 1080):
        raise failure("invalid_geometry")
    data: dict[str, Any] = {
        "source": "sculta",
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "version": VERSION,
        "params": {"view": "iso", "size": size, "scene": True, "transparent": True, "strict": True},
    }
    data["cache_key"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return data


def publish(
    state: Any, actor: Any, name: str, data: bytes, *, artifact_type: str = "studio.asset"
) -> dict[str, Any]:
    store = state.store
    upload = store.upload(min(LIMIT, state.storage.max_artifact_bytes))
    try:
        upload.write(data)
        measured = upload.seal()
        asset = artifacts.register_asset(
            state.engine,
            state.storage,
            upload,
            measured,
            artifact_type=artifact_type,
            media_type={
                "model.glb": "model/gltf-binary",
                "alpha.png": "image/png",
                "provenance.json": "application/json",
            }[name],
            actor=actor,
        )
        key = object_key(asset.artifact_id)
        if not asset.created:
            try:
                store.verify(key, measured)
            except (StagedMissingError, IntegrityError):
                # register_asset matched this sealed upload by type, provider and SHA.
                upload.commit(key)
                store.verify(key, measured)
        return {
            "id": str(asset.artifact_id),
            "sha256": measured.sha256,
            "bytes": measured.size_bytes,
        }
    finally:
        upload.abort()


def resolve(
    state: Any, actor: Any, source: bytes, meta: dict[str, Any], cached: dict[str, Any] | None
) -> dict[str, Any]:
    try:
        if cached and all(cached.get(k) == v for k, v in meta.items()):
            try:
                for name in ("model.glb", "alpha.png", "provenance.json"):
                    ref = cached["outputs"][name]
                    state.store.verify(object_key(ref["id"]), Measured(ref["bytes"], ref["sha256"]))
                return cached
            except (KeyError, IntegrityError, StagedMissingError):
                pass
        files = generate(source, meta["params"]["size"])
        outputs = {name: publish(state, actor, name, data) for name, data in files.items()}
        result = {
            **meta,
            "outputs": outputs,
            "factuality_label": "konseptual",
            "license": "Sculta GPL-3.0-or-later, review source and output rights before sharing",
        }
        outputs["provenance.json"] = publish(
            state, actor, "provenance.json", json.dumps(result, sort_keys=True).encode()
        )
        return result
    except StorageError as exc:
        raise failure("export_failed") from exc
