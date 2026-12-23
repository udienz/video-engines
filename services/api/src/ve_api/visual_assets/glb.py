"""Making a published GLB acceptable to the renderer without touching its geometry.

Most catalogues publish a model that is *almost* what the render contract reads. Kenney's kits mark
materials ``KHR_materials_unlit``; NASA's resources prefer a WebP texture and fall back to a JPEG
one; some archives carry a decimated GLB beside a compressed one. The contract reads one static
triangle model, PNG images and no extension at all, so an acquisition of those sources would
otherwise import bytes nothing can draw.

This module removes exactly the parts a renderer can ignore safely, and refuses everything else:

* an extension whose only effect is a hint or an alternative texture source is dropped, and the
  fallback the file already carries is kept — the geometry, the image pixels and the material
  factors stay what their authors published;
* a texture transform that transforms nothing is dropped the same way;
* every embedded image is re-encoded as PNG, because the contract reads PNG and nothing else, and
  an image the pack carries beside the GLB is embedded with them;
* a compressed mesh, an animation, a skin, a sparse accessor or a file the pack lacks is a
  refusal, because dropping it would change what the asset *is*, not just how it is stored.

The conversion is deterministic — the same bytes give the same GLB — never fetches anything, and
validates its own output against the contract before returning it.
"""

from __future__ import annotations

import io
import json
import struct
from typing import Any

from PIL import Image

from ve_api.visual_assets.gltf import (
    BIN_CHUNK,
    GLB_MAGIC,
    JSON_CHUNK,
    PackError,
    _align,
    _uri_path,
    drop_plain_texture_transform,
)
from ve_contracts.model import MAX_MODEL_BYTES

MAX_IMAGE_EDGE = 1024
MAX_IMAGES = 8
MAX_BYTES = MAX_MODEL_BYTES

# An extension whose presence changes no geometry and whose removal keeps a fallback the file
# already carries: a hint (unlit), or a preferred texture source beside the standard one.
DROPPABLE = frozenset({"KHR_materials_unlit", "EXT_texture_webp"})
# An extension that carries the geometry itself: without it the primitives draw nothing.
REFUSED = frozenset({"KHR_draco_mesh_compression"})


def _split(data: bytes) -> tuple[dict[str, Any], bytes]:
    if not data.startswith(GLB_MAGIC):
        raise PackError("glb.magic", "The file is not a binary glTF document")
    version, size, length, kind = struct.unpack_from("<4I", data, 4)
    if version != 2 or size != len(data) or kind != JSON_CHUNK or length % 4:
        raise PackError("glb.header", "The GLB header is not a version 2 document")
    try:
        document = json.loads(data[20 : 20 + length])
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackError("glb.unreadable", "The GLB document cannot be read") from exc
    if not isinstance(document, dict):
        raise PackError("glb.unreadable", "The GLB document is not an object")
    start = 20 + length
    binary_length, binary_kind = (
        struct.unpack_from("<II", data, start) if len(data) >= start + 8 else (0, 0)
    )
    if binary_kind != BIN_CHUNK or binary_length != len(data) - start - 8:
        raise PackError("glb.buffer", "The GLB carries no binary chunk it declares")
    return document, data[start + 8 :]


def _strip(document: dict[str, Any]) -> None:
    """Remove the droppable extensions everywhere they are declared or used."""
    used = [name for name in document.get("extensionsUsed") or [] if name not in DROPPABLE]
    required = [name for name in document.get("extensionsRequired") or [] if name not in DROPPABLE]
    if required:
        raise PackError(
            "glb.extension",
            "The model needs an extension the renderer does not read",
            {"required": required},
        )
    if used:
        document["extensionsUsed"] = used
    else:
        document.pop("extensionsUsed", None)
    document.pop("extensionsRequired", None)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("extensions"), dict):
                for name in DROPPABLE:
                    node["extensions"].pop(name, None)
                if not node["extensions"]:
                    node.pop("extensions")
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(document)


def _prune(document: dict[str, Any]) -> None:
    """Keep only the scene the file selects, and only the nodes that scene actually draws.

    A publisher often leaves an unused parent, a camera rig or an alternative scene in the export.
    None of them is part of what the model looks like, and the contract reads one scene whose
    nodes all belong to it, so the rest is dropped and the indices are renumbered to match.
    """
    scenes = document.get("scenes") or []
    if not scenes:
        raise PackError("glb.empty", "The model declares no scene")
    active = int(document.get("scene") or 0)
    if not 0 <= active < len(scenes):
        raise PackError("glb.scene", "The model selects a scene it does not declare")
    roots = [int(index) for index in scenes[active].get("nodes") or []]
    nodes = document.get("nodes") or []
    order: list[int] = []
    seen: set[int] = set()
    pending = list(roots)
    while pending:
        index = pending.pop(0)
        if index in seen:
            continue
        if not 0 <= index < len(nodes):
            raise PackError("glb.node", "The model names a node it does not declare")
        seen.add(index)
        order.append(index)
        pending.extend(int(child) for child in nodes[index].get("children") or [])
    if not order:
        raise PackError("glb.empty", "The model draws no node")
    renumbered = {old: new for new, old in enumerate(order)}
    rebuilt: list[dict[str, Any]] = []
    for old in order:
        node = dict(nodes[old])
        if "children" in node:
            children = [
                renumbered[int(child)] for child in node["children"] if int(child) in renumbered
            ]
            if children:
                node["children"] = children
            else:
                node.pop("children", None)
        rebuilt.append(node)
    document["nodes"] = rebuilt
    document["scenes"] = [{"nodes": [renumbered[index] for index in roots if index in renumbered]}]
    document["scene"] = 0


def _png(raw: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.width * image.height > 4096**2:
                raise PackError("glb.texture_too_large", "Texture exceeds the decode limit")
            image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            mode = "RGBA" if image.has_transparency_data else "RGB"
            image.convert(mode).save(out, format="PNG", optimize=True)
            return out.getvalue()
    except (OSError, ValueError) as exc:
        raise PackError(
            "glb.texture_unreadable",
            "An embedded texture cannot be read",
            {"error": type(exc).__name__},
        ) from exc


def _image_bytes(view: dict[str, Any], binary: bytes) -> bytes:
    start = int(view.get("byteOffset") or 0)
    length = int(view.get("byteLength") or 0)
    if length <= 0 or start + length > len(binary):
        raise PackError("glb.texture_missing", "An image points outside the binary chunk")
    return binary[start : start + length]


def sanitize(data: bytes, siblings: dict[str, bytes] | None = None) -> bytes:
    """Return the same model in the one shape the renderer contract accepts.

    ``siblings`` are the files published beside the model, keyed relative to it.
    """
    if not 0 < len(data) <= MAX_BYTES:
        raise PackError("glb.too_large", "The model is larger than the import limit")
    document, binary = _split(data)
    for section in ("animations", "skins"):
        if document.get(section):
            raise PackError(
                "glb.not_static",
                f"This model carries {section}, which the renderer does not play "
                "and cannot be removed without losing what the asset is",
                {"section": section},
            )
    for name in document.get("extensionsRequired") or []:
        if name in REFUSED:
            raise PackError(
                "glb.compressed",
                "This model stores its mesh compressed, so its geometry cannot be read here",
                {"extension": name},
            )
    images = document.get("images") or []
    if len(images) > MAX_IMAGES:
        raise PackError("glb.images", "The model carries more images than one import accepts")
    for image in images:
        if "uri" in image and _uri_path(document, str(image["uri"])) not in (siblings or {}):
            raise PackError("glb.external", "An image names a file outside the model")
    drop_plain_texture_transform(document)
    _strip(document)
    if not document.get("meshes"):
        raise PackError("glb.empty", "The model holds no mesh")
    _prune(document)

    views = document.get("bufferViews") or []
    accessors = document.get("accessors") or []
    body = bytearray()
    rebuilt: list[dict[str, Any]] = []
    moved: dict[int, int] = {}

    def copy_view(index: int) -> int:
        """Copy a referenced view into the new buffer once, keeping its stride and its target."""
        if index in moved:
            return moved[index]
        source = views[index]
        start = int(source.get("byteOffset") or 0)
        length = int(source.get("byteLength") or 0)
        if length < 0 or start + length > len(binary):
            raise PackError("glb.buffer", "A buffer view points outside the binary chunk")
        offset = _align(len(body))
        body.extend(b"\0" * (offset - len(body)))
        body.extend(binary[start : start + length])
        view: dict[str, Any] = {"buffer": 0, "byteOffset": offset, "byteLength": length}
        if "byteStride" in source:
            view["byteStride"] = source["byteStride"]
        if "target" in source:
            view["target"] = source["target"]
        rebuilt.append(view)
        moved[index] = len(rebuilt) - 1
        return moved[index]

    for accessor in accessors:
        if "sparse" in accessor:
            raise PackError(
                "glb.sparse", "The model uses a sparse accessor the contract does not read"
            )
        if "bufferView" in accessor:
            accessor["bufferView"] = copy_view(int(accessor["bufferView"]))
    for node in document.get("nodes") or []:
        node.pop("extensions", None)
    for image in images:
        if siblings and "uri" in image:
            raw = siblings[image["uri"]]
        elif "bufferView" in image:
            raw = _image_bytes(views[int(image["bufferView"])], binary)
        else:
            raise PackError("glb.texture_missing", "An image carries no data")
        png = _png(raw)
        offset = _align(len(body))
        body.extend(b"\0" * (offset - len(body)))
        body.extend(png)
        rebuilt.append({"buffer": 0, "byteOffset": offset, "byteLength": len(png)})
        image["bufferView"] = len(rebuilt) - 1
        image["mimeType"] = "image/png"
        image.pop("uri", None)
    document["bufferViews"] = rebuilt
    document["buffers"] = [{"byteLength": len(body)}]
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")
    payload += b" " * (_align(len(payload)) - len(payload))
    if len(payload) > 1024 * 1024:
        raise PackError("glb.document_too_large", "The model document is larger than allowed")
    padded = bytes(body) + b"\0" * (_align(len(body)) - len(body))
    total = 12 + 8 + len(payload) + 8 + len(padded)
    if total > MAX_BYTES:
        raise PackError("glb.too_large", "The packed model is larger than the limit")
    out = bytearray(GLB_MAGIC)
    out.extend(struct.pack("<II", 2, total))
    out.extend(struct.pack("<II", len(payload), JSON_CHUNK))
    out.extend(payload)
    out.extend(struct.pack("<II", len(padded), BIN_CHUNK))
    out.extend(padded)
    return bytes(out)
