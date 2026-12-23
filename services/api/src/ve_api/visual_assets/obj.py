"""Packing a published OBJ into the one file a render worker accepts.

ambientCG publishes its 3D models as an OBJ with a material library and separate textures. The
renderer contract reads a self-contained GLB, so an acquisition of such a model would otherwise
import bytes nothing can draw. The conversion is bounded the way the contract is: one buffer, one
mesh of triangles, one material whose base colour texture is embedded as a PNG buffer view, no
group hierarchy, no material library, no external URI.

The packer is deterministic (the same bytes give the same GLB), never fetches anything, and
refuses a document it cannot convert with a stable code instead of writing a partial model.
"""

from __future__ import annotations

import json
import struct
from typing import Any

from ve_api.visual_assets.gltf import BIN_CHUNK, GLB_MAGIC, JSON_CHUNK, PackError, _align, _png
from ve_contracts.model import MAX_MODEL_BYTES

MAX_VERTICES = 150_000
MAX_TRIANGLES = 50_000
MAX_MATERIALS = 8
COLOR_KEYS = ("map_kd", "map_ka", "map_ke")


def _index(token: str, length: int) -> int:
    """OBJ indices are 1-based and may be negative, which counts back from the end."""
    value = int(token)
    value = length + value if value < 0 else value - 1
    if not 0 <= value < length:
        raise PackError("obj.index", "The model names a vertex it does not declare")
    return value


def _material_library(
    files: dict[str, bytes], name: str, used: list[str]
) -> dict[str, dict[str, str]]:
    """The materials the model actually uses: ``name`` -> texture key -> file name.

    A published library routinely declares materials the model never selects, so the bound counts
    what the model uses rather than what the file lists; the rest is never read.
    """
    try:
        text = files[name].decode("utf-8", "replace")
    except KeyError as exc:
        raise PackError("obj.material_missing", "The model names a material file it lacks") from exc
    wanted = set(used)
    found: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        key = parts[0].lower()
        if key == "newmtl" and len(parts) >= 2:
            current = found.setdefault(parts[1], {}) if parts[1] in wanted else None
        elif current is not None and len(parts) >= 2 and key in COLOR_KEYS:
            current[key] = parts[-1]
    return found


def _triangles(
    lines: list[str], positions: list[tuple[float, float, float]], uvs: list[tuple[float, float]]
) -> list[tuple[int, int, int]]:
    """Faces become triangles; a polygon fans from its first corner, which is stable."""
    out: list[tuple[int, int, int]] = []
    for line in lines:
        corners = [token.split("/") for token in line.split()[1:]]
        if len(corners) < 3:
            continue
        try:
            indices = [_index(corner[0], len(positions)) for corner in corners]
        except ValueError as exc:
            raise PackError("obj.index", "The model names a vertex it does not declare") from exc
        for step in range(1, len(indices) - 1):
            out.append((indices[0], indices[step], indices[step + 1]))
        if len(out) > MAX_TRIANGLES:
            raise PackError("obj.too_many_triangles", "The model has more triangles than allowed")
    if not out:
        raise PackError("obj.no_faces", "The model declares no triangles")
    return out


def _read(files: dict[str, bytes], main: str) -> dict[str, Any]:
    try:
        text = files[main].decode("utf-8", "replace")
    except KeyError as exc:
        raise PackError("obj.missing", "The model document is not in the source") from exc
    positions: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    faces: list[str] = []
    libraries: list[str] = []
    used: list[str] = []
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        key = parts[0].lower()
        try:
            if key == "v" and len(parts) >= 4:
                positions.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif key == "vt" and len(parts) >= 3:
                uvs.append((float(parts[1]), float(parts[2])))
            elif key == "f":
                faces.append(line)
            elif key == "mtllib" and len(parts) >= 2:
                libraries.append(parts[-1])
            elif key == "usemtl" and len(parts) >= 2 and parts[1] not in used:
                used.append(parts[1])
                if len(used) > MAX_MATERIALS:
                    raise PackError("obj.materials", "The model uses more materials than allowed")
        except ValueError as exc:
            raise PackError("obj.unreadable", "A line of the model is not a number") from exc
        if len(positions) > MAX_VERTICES:
            raise PackError("obj.too_many_vertices", "The model has more vertices than allowed")
    if not positions:
        raise PackError("obj.no_vertices", "The model declares no vertices")
    return {
        "positions": positions,
        "uvs": uvs if len(uvs) == len(positions) else None,
        "triangles": _triangles(faces, positions, uvs),
        "libraries": libraries[:1],
        "used": used,
    }


def _glb(document: dict[str, Any], body: bytearray) -> bytes:
    body.extend(b"\0" * (_align(len(body)) - len(body)))
    document["buffers"] = [{"byteLength": len(body)}]
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")
    payload += b" " * (_align(len(payload)) - len(payload))
    total = 12 + 8 + len(payload) + 8 + len(body)
    if total > MAX_MODEL_BYTES:
        raise PackError("obj.too_large", "The packed model is larger than the limit")
    out = bytearray(GLB_MAGIC)
    out.extend(struct.pack("<II", 2, total))
    out.extend(struct.pack("<II", len(payload), JSON_CHUNK))
    out.extend(payload)
    out.extend(struct.pack("<II", len(body), BIN_CHUNK))
    out.extend(body)
    return bytes(out)


def pack(files: dict[str, bytes], main: str) -> bytes:
    """Return a self-contained GLB built from ``main`` and the files it names."""
    read = _read(files, main)
    parent = main.rsplit("/", 1)[0] if "/" in main else ""
    positions: list[tuple[float, float, float]] = read["positions"]
    uvs: list[tuple[float, float]] | None = read["uvs"]
    triangles: list[tuple[int, int, int]] = read["triangles"]
    body = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    attributes: dict[str, int] = {}

    def add_view(data: bytes, target: int | None = None) -> int:
        start = _align(len(body))
        body.extend(b"\0" * (start - len(body)))
        body.extend(data)
        view: dict[str, Any] = {"buffer": 0, "byteOffset": start, "byteLength": len(data)}
        if target is not None:
            view["target"] = target
        views.append(view)
        return len(views) - 1

    positions_bytes = b"".join(struct.pack("<3f", *value) for value in positions)
    attributes["POSITION"] = len(accessors)
    accessors.append(
        {
            "bufferView": add_view(positions_bytes, 34962),
            "componentType": 5126,
            "count": len(positions),
            "type": "VEC3",
            "min": [min(value[axis] for value in positions) for axis in range(3)],
            "max": [max(value[axis] for value in positions) for axis in range(3)],
        }
    )
    if uvs is not None:
        uvs_bytes = b"".join(
            struct.pack("<2f", *(min(1.0, max(0.0, axis)) for axis in value)) for value in uvs
        )
        attributes["TEXCOORD_0"] = len(accessors)
        accessors.append(
            {
                "bufferView": add_view(uvs_bytes, 34962),
                "componentType": 5126,
                "count": len(uvs),
                "type": "VEC2",
            }
        )
    narrow = len(positions) <= 65535
    indices = b"".join(
        struct.pack("<H" if narrow else "<I", corner)
        for triangle in triangles
        for corner in triangle
    )
    indices_accessor = len(accessors)
    accessors.append(
        {
            "bufferView": add_view(indices, 34963),
            "componentType": 5123 if narrow else 5125,
            "count": len(triangles) * 3,
            "type": "SCALAR",
        }
    )
    material: dict[str, Any] = {
        "pbrMetallicRoughness": {"metallicFactor": 0.0, "roughnessFactor": 1.0}
    }
    document: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {"primitives": [{"attributes": attributes, "indices": indices_accessor, "mode": 4}]}
        ],
        "accessors": accessors,
        "bufferViews": views,
        "materials": [material],
        "textures": [],
        "images": [],
        "samplers": [],
    }
    document["meshes"][0]["primitives"][0]["material"] = 0
    library: dict[str, dict[str, str]] = {}
    for name in read["libraries"]:
        target = f"{parent}/{name}".lstrip("/") if parent else name
        library = _material_library(files, target, read["used"])
    texture = (library.get(read["used"][0] if read["used"] else "") or {}).get("map_kd")
    if texture:
        target = f"{parent}/{texture}".lstrip("/") if parent else texture
        raw = files.get(target)
        if raw is not None:
            png = _png(raw)
            view = add_view(png)
            document["images"].append({"mimeType": "image/png", "bufferView": view})
            document["textures"].append({"source": 0, "sampler": 0})
            document["samplers"].append(
                {"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}
            )
            material["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
    return _glb(document, body)
