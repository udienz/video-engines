"""Bounded glTF 2 subset. Never ask a browser to resolve an asset-supplied URI.

A model may carry clips that move whole nodes; skins need the rigged contract.
"""

from __future__ import annotations

import base64
import json
import math
import struct
from typing import Any


def require(ok: bool) -> None:
    if not ok:
        raise ValueError("model.invalid: use a bounded, self-contained static triangle model")


def at(items: list[Any], index: int) -> Any:
    require(type(index) is int and 0 <= index < len(items))
    return items[index]


# The one size limit for a 3D model, from import to the render worker.
MAX_MODEL_BYTES = 100 * 1024 * 1024
# The import preflight default (``max_texture_dimension``).
MAX_TEXTURE_EDGE = 4096
MAX_TRIANGLES = 50_000
MAX_IMAGES = 8
# One node per drawn object: a model over this is flattened per material before it is accepted
# (``ve_api.visual_assets.glb``), because 256 is all the renderer reads.
MAX_NODES = 256
# A rigged figure keeps its original detail (faces, hands, woven clothing) and its skin, hair and
# clothing maps instead of being decimated or stripped to fit the static model bounds.
MAX_RIGGED_TRIANGLES = 60_000
MAX_RIGGED_IMAGES = 16


def clean(value: Any) -> None:
    if isinstance(value, dict):
        require(not value.keys() & {"uri", "extensions", "sparse", "__proto__", "constructor"})
        for child in value.values():
            clean(child)
    elif isinstance(value, list):
        for child in value:
            clean(child)
    elif isinstance(value, (float, int)):
        require(math.isfinite(value) and abs(value) <= 2**32)


def validate(data: bytes, *, max_triangles: int = MAX_TRIANGLES) -> int:
    """Return the triangle count. Reject malformed data with a stable owner-facing error.

    ``max_triangles`` is the render budget the owner raised in the managed settings; the geometry
    bounds grow with it, and the default keeps the contract unchanged.
    """
    return _read(data, rigged=False, max_triangles=max_triangles)[1]


def validate_rigged(data: bytes) -> tuple[dict[str, Any], int, bytes]:
    """The same bounded subset with a skeleton and its clips (``ve_contracts.humanoid``)."""
    return _read(data, rigged=True)


def _read(
    data: bytes, *, rigged: bool, max_triangles: int = MAX_TRIANGLES
) -> tuple[dict[str, Any], int, bytes]:
    try:
        require(0 < len(data) <= MAX_MODEL_BYTES)
        if data.startswith(b"glTF"):
            version, size, n, kind = struct.unpack_from("<4I", data, 4)
            require(
                version == 2
                and size == len(data)
                and kind == 0x4E4F534A
                and n % 4 == 0
                and n <= (4 if rigged else 1) * 1024 * 1024
            )
            doc = json.loads(data[20 : 20 + n])
            length, kind = struct.unpack_from("<II", data, 20 + n)
            buf = data[28 + n :]
            require(kind == 0x004E4942 and length == len(buf))
        else:
            doc = json.loads(data.decode("utf8"))
            prefix = "data:application/octet-stream;base64,"
            uri = doc["buffers"][0].pop("uri")
            require(uri.startswith(prefix))
            buf = base64.b64decode(uri[len(prefix) :], validate=True)
        clean(doc)
        return doc, inspect_model(doc, buf, rigged=rigged, max_triangles=max_triangles), buf
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        OverflowError,
        RecursionError,
        struct.error,
    ) as exc:
        raise ValueError(
            "model.invalid: export static glTF 2 with embedded data and bounded geometry"
        ) from exc


def inspect_model(
    doc: dict[str, Any],
    buf: bytes,
    *,
    rigged: bool = False,
    max_triangles: int = MAX_TRIANGLES,
) -> int:
    require(doc["asset"]["version"] == "2.0" and len(doc["buffers"]) == 1)
    require(not doc.keys() & {"extensionsRequired", "extensionsUsed"})
    require(rigged or "skins" not in doc)
    # A clip needs its own accessors for every bone it moves; only the per-accessor and element
    # bounds (not the accessor count) grow with a static model's render budget.
    most = 16384 if rigged else 2048
    accessor_limit = 150_000 if rigged else max(150_000, 3 * max_triangles)
    elements_limit = 1_000_000 if rigged else max(1_000_000, 12 * max_triangles)
    length = doc["buffers"][0]["byteLength"]
    require(0 <= len(buf) - length <= 3)
    views = doc["bufferViews"]
    require(len(views) <= most)
    for view in views:
        offset = view.get("byteOffset", 0)
        require(view["buffer"] == 0 and 0 <= offset < offset + view["byteLength"] <= length)
    images = doc.get("images", [])
    require(len(images) <= (MAX_RIGGED_IMAGES if rigged else MAX_IMAGES))
    for image in images:
        view = at(views, image["bufferView"])
        start = view.get("byteOffset", 0)
        header = buf[start : start + 24]
        require(
            image["mimeType"] == "image/png" and header.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
        )
        require(all(0 < x <= MAX_TEXTURE_EDGE for x in struct.unpack_from(">II", header, 16)))
    textures = doc.get("textures", [])
    for texture in textures:
        at(images, texture["source"])
    materials = doc.get("materials", [])
    require(len(materials) <= 128)
    for material in materials:
        pbr = material.get("pbrMetallicRoughness", {})
        for field in ("metallicFactor", "roughnessFactor"):
            require(0 <= pbr.get(field, 1) <= 1)
        color = pbr.get("baseColorFactor", [1] * 4)
        require(len(color) == 4 and all(0 <= x <= 1 for x in color))
        for group in (material, pbr):
            for key, val in group.items():
                if key.endswith("Texture"):
                    at(textures, val["index"])
    accessors = doc["accessors"]
    require(len(accessors) <= most and sum(a["count"] for a in accessors) <= elements_limit)
    for a in accessors:
        view = at(views, a["bufferView"])
        fmt = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}[a["componentType"]]
        count = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, **({"MAT4": 16} if rigged else {})}[
            a["type"]
        ]
        width = struct.calcsize("<" + fmt * count)
        stride = view.get("byteStride", width)
        offset = a.get("byteOffset", 0)
        require(0 < a["count"] <= accessor_limit and width <= stride <= 252 and offset >= 0)
        require(offset + (a["count"] - 1) * stride + width <= view["byteLength"])
        start = view.get("byteOffset", 0) + offset
        if fmt == "f":
            for i in range(a["count"]):
                require(
                    all(
                        abs(x) < 1e7
                        for x in struct.unpack_from("<" + fmt * count, buf, start + i * stride)
                    )
                )
    totals = []
    for mesh in doc["meshes"]:
        total = 0
        for primitive in mesh["primitives"]:
            require(primitive.get("mode", 4) == 4 and "targets" not in primitive)
            if "material" in primitive:
                at(materials, primitive["material"])
            attrs = primitive["attributes"]
            pos = at(accessors, attrs["POSITION"])
            require(pos["type"] == "VEC3" and pos["componentType"] == 5126)
            for idx in attrs.values():
                require(at(accessors, idx)["count"] == pos["count"])
            count = pos["count"]
            if "indices" in primitive:
                indices = at(accessors, primitive["indices"])
                fmt = {5121: "B", 5123: "H", 5125: "I"}[indices["componentType"]]
                view = at(views, indices["bufferView"])
                require(indices["type"] == "SCALAR" and "byteStride" not in view)
                start = view.get("byteOffset", 0) + indices.get("byteOffset", 0)
                count = indices["count"]
                require(total + count <= accessor_limit)
                require(max(struct.unpack_from(f"<{count}{fmt}", buf, start)) < pos["count"])
            require(count % 3 == 0)
            total += count
        totals.append(total // 3)
    nodes = doc["nodes"]
    require(len(nodes) <= MAX_NODES and len(doc["scenes"]) == 1 and doc.get("scene", 0) == 0)
    pending = list(doc["scenes"][0]["nodes"])
    seen = set()
    triangles = 0
    while pending:
        idx = pending.pop()
        require(idx not in seen)
        seen.add(idx)
        node = at(nodes, idx)
        pending.extend(node.get("children", []))
        if "mesh" in node:
            triangles += at(totals, node["mesh"])
    cap = MAX_RIGGED_TRIANGLES if rigged else max_triangles
    require(len(seen) == len(nodes) and 0 < triangles <= cap)
    if not rigged:
        _node_clips(doc, nodes, accessors)
    return triangles


MAX_NODE_CLIPS = 4


def _node_clips(doc: dict[str, Any], nodes: list[Any], accessors: list[Any]) -> None:
    clips = doc.get("animations", [])
    require(len(clips) <= MAX_NODE_CLIPS)
    for clip in clips:
        for sampler in clip["samplers"]:
            at(accessors, sampler["input"])
            at(accessors, sampler["output"])
        for channel in clip["channels"]:
            at(clip["samplers"], channel["sampler"])
            at(nodes, channel["target"]["node"])
            require(channel["target"]["path"] in {"translation", "rotation", "scale"})
