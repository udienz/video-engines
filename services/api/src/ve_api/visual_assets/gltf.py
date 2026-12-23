"""Packing a published glTF into the one file a render worker accepts.

A source such as Poly Haven or ambientCG publishes a ``.gltf`` whose buffer and textures are
separate files. The renderer contract reads a self-contained GLB and refuses anything that names a
file outside its own bytes, so an acquisition of such a source would otherwise import a model that
can never be drawn. This module performs the bounded conversion the contract allows: one buffer,
images embedded as PNG buffer views, no animation, no skin, no extension, no external URI.

The packer is deterministic: the same input bytes produce the same output bytes, so the digest the
import records is reproducible. It never fetches anything, never executes the source, and refuses
a document it cannot convert with a stable code instead of writing a partial model.
"""

from __future__ import annotations

import io
import json
import struct
from typing import Any

from PIL import Image

from ve_contracts.model import MAX_MODEL_BYTES

GLB_MAGIC = b"glTF"
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942
MAX_IMAGES = 8
MAX_IMAGE_EDGE = 1024
MAX_BYTES = MAX_MODEL_BYTES
# Sections a static triangle model may not carry: an animation or a skin would need a rig the
# renderer does not run, and an extension would add behaviour the contract does not read.
FORBIDDEN = ("animations", "skins", "extensionsUsed", "extensionsRequired", "extras")


class PackError(ValueError):
    """The document cannot become a self-contained model. ``code`` is stable for the owner."""

    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _align(length: int, to: int = 4) -> int:
    return (length + to - 1) // to * to


def _uri_path(document: dict[str, Any], uri: str) -> str:
    if uri.startswith("data:"):
        raise PackError("gltf.embedded", "The model already embeds this file")
    if "://" in uri or uri.startswith("//"):
        raise PackError("gltf.external_url", "The model names a remote file")
    parts = uri.split("/")
    if any(part in ("..", "") for part in parts) or uri.startswith("/"):
        raise PackError("gltf.unsafe_path", "The model names an unsafe file path")
    return uri


def _png(data: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            width, height = image.size
            if width > MAX_IMAGE_EDGE or height > MAX_IMAGE_EDGE:
                raise PackError(
                    "gltf.texture_too_large",
                    "A texture is larger than the render contract allows",
                    {"width": width, "height": height, "limit": MAX_IMAGE_EDGE},
                )
            out = io.BytesIO()
            image.convert("RGB").save(out, format="PNG", optimize=True)
            return out.getvalue()
    except PackError:
        raise
    except (OSError, ValueError) as exc:
        raise PackError(
            "gltf.texture_unreadable", "A texture cannot be read", {"error": type(exc).__name__}
        ) from exc


def _refuse_extensions(node: Any, path: str) -> None:
    if isinstance(node, dict):
        if "uri" in node and path != "buffers" and path != "images":
            raise PackError("gltf.external", "The model names a file from outside its bytes")
        if "extensions" in node or "extras" in node:
            raise PackError("gltf.extension", "The model carries an extension the renderer skips")
        for key, value in node.items():
            _refuse_extensions(value, f"{path}.{key}" if path else key)
    elif isinstance(node, list):
        for item in node:
            _refuse_extensions(item, path)


def pack(files: dict[str, bytes], main: str) -> bytes:
    """Return a self-contained GLB built from ``main`` and the files it names."""
    try:
        document = json.loads(files[main].decode("utf-8"))
    except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackError("gltf.unreadable", "The model document cannot be read") from exc
    if not isinstance(document, dict):
        raise PackError("gltf.unreadable", "The model document is not an object")
    version = str((document.get("asset") or {}).get("version", ""))
    if not version.startswith("2."):
        raise PackError("gltf.version", "The model is not glTF 2")
    for section in FORBIDDEN:
        if section in document:
            raise PackError(
                "gltf.not_static",
                f"Only a static model can be bound: {section} is present",
                {"section": section},
            )
    _refuse_extensions(document, "")
    buffers = document.get("buffers") or []
    if len(buffers) != 1:
        raise PackError("gltf.buffers", "The model must name exactly one buffer")
    buffer_uri = _uri_path(document, str(buffers[0].get("uri") or ""))
    try:
        binary = files[buffer_uri]
    except KeyError as exc:
        raise PackError(
            "gltf.buffer_missing",
            "The model names a buffer that is not in the source",
            {"path": buffer_uri},
        ) from exc
    if int(buffers[0].get("byteLength") or len(binary)) != len(binary):
        raise PackError("gltf.buffer_length", "The declared buffer length is not the file's")
    body = bytearray(binary)
    images = document.get("images") or []
    if len(images) > MAX_IMAGES:
        raise PackError("gltf.textures", "The model carries more textures than allowed")
    # The first buffer view list is the model's own; embedded images append to it.
    views = list(document.get("bufferViews") or [])
    for image in images:
        uri = _uri_path(document, str(image.get("uri") or ""))
        try:
            raw = files[uri]
        except KeyError as exc:
            raise PackError(
                "gltf.texture_missing",
                "The model names a texture that is not in the source",
                {"path": uri},
            ) from exc
        png = _png(raw)
        offset = _align(len(body))
        body.extend(b"\0" * (offset - len(body)))
        body.extend(png)
        image.pop("uri", None)
        image["mimeType"] = "image/png"
        image["bufferView"] = len(views)
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(png)})
    if not images:
        pass
    body.extend(b"\0" * (_align(len(body)) - len(body)))
    document["bufferViews"] = views
    document["buffers"] = [{"byteLength": len(body)}]
    payload = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    payload += b" " * (_align(len(payload)) - len(payload))
    total = 12 + 8 + len(payload) + 8 + len(body)
    if total > MAX_BYTES:
        raise PackError("gltf.too_large", "The packed model is larger than the limit")
    out = bytearray()
    out.extend(GLB_MAGIC)
    out.extend(struct.pack("<II", 2, total))
    out.extend(struct.pack("<II", len(payload), JSON_CHUNK))
    out.extend(payload)
    out.extend(struct.pack("<II", len(body), BIN_CHUNK))
    out.extend(body)
    return bytes(out)
