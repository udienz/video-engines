"""Turning the files one source entry names into the single model a render worker reads.

A built-in source publishes a model in whatever shape its authors chose: a GLB, a glTF beside its
buffer and textures, an OBJ with a material library, or a zip holding all of those. The renderer
contract reads one self-contained GLB with no external reference, so the acquisition needs one
deterministic step that makes that file — or refuses, with a code the owner can act on.

Nothing here fetches, executes, or writes a partial result: the bytes are already in hand and the
output is either a complete model or a refusal. A pack is bounded the way the contract is, so a
zip that expands past the import limit is refused rather than buffered.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from dataclasses import dataclass
from typing import Any

from ve_api.visual_assets import engines, gltf, obj
from ve_api.visual_assets import glb as normalizer
from ve_api.visual_assets.gltf import PackError as PackError
from ve_contracts import model

MODEL_SUFFIXES = (".glb", ".gltf", ".obj")
MODEL_PARTS = (*MODEL_SUFFIXES, ".mtl")
# Members a pack needs to describe itself; every other file in the archive is skipped.
IGNORED_SUFFIXES = (".usdc", ".usd", ".blend", ".fbx", ".lwo", ".3ds", ".stl", ".pdf", ".txt")
MAX_EXPANDED_BYTES = 128 * 1024 * 1024  # room for one model at its limit


@dataclass(frozen=True)
class Packed:
    """The model and the digests of every part it was built from."""

    body: bytes
    main: str
    dependencies: list[dict[str, Any]]


def _expand(archive: bytes, limits: Any) -> dict[str, bytes]:
    """Every member of a zip, bounded, with traversal and links refused."""
    found: dict[str, bytes] = {}
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as opened:
            for info in opened.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                if (
                    name.startswith("/")
                    or "\\" in name
                    or ":" in name
                    or name in found
                    or any(part in ("", ".", "..") for part in name.split("/"))
                ):
                    raise PackError("pack.traversal", "An archive member names an unsafe path")
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise PackError("pack.symlink", "An archive member is a link")
                total += info.file_size
                if total > MAX_EXPANDED_BYTES or info.file_size > limits.max_download_bytes:
                    raise PackError("pack.too_large", "The archive expands past the import limit")
                if name.lower().endswith(IGNORED_SUFFIXES):
                    continue
                found[name] = opened.read(name)
    except zipfile.BadZipFile as exc:
        raise PackError("pack.unreadable", "The archive cannot be read") from exc
    return found


def _choose(files: dict[str, bytes]) -> str:
    """The model document a pack is built from: the shortest GLB, else the shortest glTF/OBJ."""
    for suffix in (".glb", ".gltf", ".obj"):
        matches = sorted(
            (name for name in files if name.lower().endswith(suffix)),
            key=lambda name: (name.count("/"), len(name), name),
        )
        if matches:
            return matches[0]
    raise PackError("pack.no_model", "The pack carries no model file this engine can read")


def _relative(files: dict[str, bytes], main: str) -> dict[str, bytes]:
    """Files re-keyed relative to the document that names them, which is how a glTF reads them."""
    parent = main.rsplit("/", 1)[0] if "/" in main else ""
    if not parent:
        return dict(files)
    prefix = f"{parent}/"
    return {
        name[len(prefix) :]: body
        for name, body in files.items()
        if name.startswith(prefix) or name == main
    }


def build(
    files: dict[str, bytes],
    main: str | None = None,
    *,
    oversize: bool = False,
    max_triangles: int = model.MAX_TRIANGLES,
) -> Packed:
    """One self-contained GLB from the files a source entry names.

    Whatever shape the source published, the result is the one model the render contract accepts:
    a self-contained GLB with no extension, no animation and bounded geometry. A source that
    published a plain GLB is normalized first, because a publisher's export routinely carries a
    hint or a second texture format whose fallback is already in the file.

    ``max_triangles``: the render budget the owner set; the default keeps the contract limit.
    ``oversize``: hand back a model over the triangle budget unvalidated, for the optimizer.
    """
    if not files:
        raise PackError("pack.empty", "The entry names no file")
    # A source may hand over an archive instead of its members; expand it once, under the bounds.
    if len(files) == 1:
        only = next(iter(files.values()))
        if only[:2] == b"PK":
            if main in files and main.lower().endswith(".zip"):
                main = None
            files = _expand(only, _Limits(MAX_EXPANDED_BYTES))
    chosen = main or _choose(files)
    if chosen not in files:
        matches = [name for name in files if name.rsplit("/", 1)[-1] == chosen]
        if not matches:
            raise PackError("pack.no_model", "The chosen model is not in the entry")
        chosen = matches[0]
    lowered = chosen.lower()
    siblings: dict[str, bytes] | None = None
    if lowered.endswith(".glb"):
        body = files[chosen]
        if not body.startswith(b"glTF"):
            raise PackError("pack.unreadable", "The GLB is not a binary glTF document")
        siblings = _relative(files, chosen)
    elif lowered.endswith(".gltf"):
        body = gltf.pack(_relative(files, chosen), chosen.rsplit("/", 1)[-1])
    else:
        body = obj.pack(
            _relative(files, chosen), chosen.rsplit("/", 1)[-1], max_triangles=max_triangles
        )
    try:
        body = normalizer.sanitize(body, siblings)
        if not (oversize and engines.triangles(body) > max_triangles):
            model.validate(body, max_triangles=max_triangles)
    except PackError:
        raise
    except ValueError as exc:
        raise PackError(
            "pack.not_renderable",
            "The packed model does not fit what the renderer reads: "
            "a static triangle model within the geometry and size limits",
        ) from exc
    return Packed(
        body=body,
        main=chosen,
        dependencies=[
            {"path": name, "bytes": len(data), "sha256": _sha(data)}
            for name, data in sorted(files.items())
        ],
    )


@dataclass(frozen=True)
class _Limits:
    """The import bound a nested archive is expanded under."""

    max_download_bytes: int


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
