"""Packing a published OBJ into the one file a render worker accepts.

ambientCG publishes its 3D models as an OBJ with a material library and separate textures. The
renderer contract reads a self-contained GLB, so an acquisition of such a model would otherwise
import bytes nothing can draw. The conversion is bounded the way the contract is: one buffer, one
mesh with a primitive per material, each base colour (``Kd``) or its texture embedded as a PNG
buffer view, no group hierarchy, no material library, no external URI.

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
COLOR_KEYS = ("kd", "map_kd")
Corner = tuple[int, int | None]  # position and texture coordinate


def _factor(kd: str, linear: bool) -> list[float]:
    """``Kd`` as a glTF factor, which is linear. MTL names no colour space: Blender writes linear
    values, other exporters write the display (sRGB) colour."""
    try:
        values = [min(1.0, max(0.0, float(part))) for part in kd.split()]
    except ValueError:  # a spectral or CIE colour: keep the model, without a tint
        return [1.0, 1.0, 1.0, 1.0]
    rgb = values[:3] if len(values) >= 3 else values[:1] * 3
    if not linear:
        rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return [*(round(c, 6) for c in rgb), 1.0]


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
    """The materials the model actually uses: ``name`` -> ``kd``/``map_kd`` -> its value.

    A published library routinely declares materials the model never selects, so the bound counts
    what the model uses rather than what the file lists; the rest is never read.
    """
    try:
        text = files[name].decode("utf-8", "replace")
    except KeyError as exc:
        raise PackError("obj.material_missing", "The model names a material file it lacks") from exc
    wanted = set(used)
    exporter = "blender" if text.startswith("# Blender") else ""
    found: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        key = parts[0].lower()
        if key == "newmtl" and len(parts) >= 2:
            material = " ".join(parts[1:])
            current = (
                found.setdefault(material, {"exporter": exporter}) if material in wanted else None
            )
        elif current is not None and len(parts) >= 2 and key in COLOR_KEYS:
            # A texture name may hold spaces; options such as ``-s 1 1 1`` come before it.
            current[key] = parts[-1] if parts[1].startswith("-") else line.split(None, 1)[1].strip()
    return found


def _triangles(
    faces: list[tuple[str, str]], vertices: int, uvs: int, *, max_triangles: int = MAX_TRIANGLES
) -> dict[str, list[tuple[Corner, Corner, Corner]]]:
    """Faces become triangles per material; a polygon fans from its first corner."""
    out: dict[str, list[tuple[Corner, Corner, Corner]]] = {}
    total = 0
    for material, line in faces:
        tokens = [token.split("/") for token in line.split()[1:]]
        if len(tokens) < 3:
            continue
        try:
            corners: list[Corner] = [
                (
                    _index(token[0], vertices),
                    _index(token[1], uvs) if len(token) > 1 and token[1] else None,
                )
                for token in tokens
            ]
        except PackError:
            raise
        except ValueError as exc:
            raise PackError("obj.index", "The model names a vertex it does not declare") from exc
        group = out.setdefault(material, [])
        for step in range(1, len(corners) - 1):
            group.append((corners[0], corners[step], corners[step + 1]))
        total += len(corners) - 2
        if total > max_triangles:
            raise PackError("obj.too_many_triangles", "The model has more triangles than allowed")
    if not out:
        raise PackError("obj.no_faces", "The model declares no triangles")
    return out


def _read(
    files: dict[str, bytes], main: str, *, max_triangles: int = MAX_TRIANGLES
) -> dict[str, Any]:
    try:
        text = files[main].decode("utf-8", "replace")
    except KeyError as exc:
        raise PackError("obj.missing", "The model document is not in the source") from exc
    positions: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    faces: list[tuple[str, str]] = []
    material = ""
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
                faces.append((material, line))
            elif key == "mtllib" and len(parts) >= 2:
                named = line.split(None, 1)[1].strip()  # a file name may hold spaces
                libraries.append(named if named.lower().count(".mtl") == 1 else parts[-1])
            elif key == "usemtl" and len(parts) >= 2:
                material = " ".join(parts[1:])
                if material not in used:
                    used.append(material)
                if len(used) > MAX_MATERIALS:
                    raise PackError("obj.materials", "The model uses more materials than allowed")
        except ValueError as exc:
            raise PackError("obj.unreadable", "A line of the model is not a number") from exc
        if len(positions) > max(MAX_VERTICES, 3 * max_triangles):
            raise PackError("obj.too_many_vertices", "The model has more vertices than allowed")
    if not positions:
        raise PackError("obj.no_vertices", "The model declares no vertices")
    return {
        "positions": positions,
        "uvs": uvs,
        "triangles": _triangles(faces, len(positions), len(uvs), max_triangles=max_triangles),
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


def pack(files: dict[str, bytes], main: str, *, max_triangles: int = MAX_TRIANGLES) -> bytes:
    """Return a self-contained GLB built from ``main`` and the files it names."""
    read = _read(files, main, max_triangles=max_triangles)
    parent = main.rsplit("/", 1)[0] if "/" in main else ""
    positions: list[tuple[float, float, float]] = read["positions"]
    uvs: list[tuple[float, float]] = read["uvs"]
    library: dict[str, dict[str, str]] = {}
    for name in read["libraries"]:
        target = f"{parent}/{name}".lstrip("/") if parent else name
        library = _material_library(files, target, read["used"])
    body = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    primitives: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    textures: dict[str, int] = {}  # file name -> texture index, shared between materials

    def add_view(data: bytes, target: int | None = None) -> int:
        start = _align(len(body))
        body.extend(b"\0" * (start - len(body)))
        body.extend(data)
        view: dict[str, Any] = {"buffer": 0, "byteOffset": start, "byteLength": len(data)}
        if target is not None:
            view["target"] = target
        views.append(view)
        return len(views) - 1

    def add_accessor(data: bytes, target: int, **fields: Any) -> int:
        accessors.append({"bufferView": add_view(data, target), **fields})
        return len(accessors) - 1

    def add_texture(name: str) -> int | None:
        target = f"{parent}/{name}".lstrip("/") if parent else name
        if target not in textures and target in files:
            view = add_view(_png(files[target]))
            images.append({"mimeType": "image/png", "bufferView": view})
            textures[target] = len(images) - 1
        return textures.get(target)

    for name, triangles in read["triangles"].items():
        source = library.get(name, {})
        texture = add_texture(source["map_kd"]) if "map_kd" in source else None
        pbr: dict[str, Any] = {"metallicFactor": 0.0, "roughnessFactor": 1.0}
        if texture is not None:
            pbr["baseColorTexture"] = {"index": texture}
        elif "kd" in source:
            pbr["baseColorFactor"] = _factor(source["kd"], source["exporter"] == "blender")
        # A glTF vertex is one position with one texture coordinate, so a position two faces map
        # differently becomes two vertices.
        vertices: dict[Corner, int] = {}
        indices = [
            vertices.setdefault((at, uv if texture is not None else None), len(vertices))
            for triangle in triangles
            for at, uv in triangle
        ]
        points = [positions[at] for at, _ in vertices]
        attributes = {
            "POSITION": add_accessor(
                b"".join(struct.pack("<3f", *point) for point in points),
                34962,
                componentType=5126,
                count=len(points),
                type="VEC3",
                min=[min(point[axis] for point in points) for axis in range(3)],
                max=[max(point[axis] for point in points) for axis in range(3)],
            )
        }
        if texture is not None:
            # OBJ counts V up from the bottom of the image, glTF down from the top.
            pairs = [
                (0.0, 0.0) if uv is None else (uvs[uv][0], 1 - uvs[uv][1]) for _, uv in vertices
            ]
            attributes["TEXCOORD_0"] = add_accessor(
                b"".join(struct.pack("<2f", *pair) for pair in pairs),
                34962,
                componentType=5126,
                count=len(pairs),
                type="VEC2",
            )
        narrow = len(points) <= 65535
        primitives.append(
            {
                "attributes": attributes,
                "indices": add_accessor(
                    struct.pack(f"<{len(indices)}{'H' if narrow else 'I'}", *indices),
                    34963,
                    componentType=5123 if narrow else 5125,
                    count=len(indices),
                    type="SCALAR",
                ),
                "material": len(materials),
                "mode": 4,
            }
        )
        materials.append({"pbrMetallicRoughness": pbr})
    document: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": primitives}],
        "accessors": accessors,
        "bufferViews": views,
        "materials": materials,
        "textures": [{"source": index, "sampler": 0} for index in range(len(images))],
        "images": images,
        "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]
        if images
        else [],
    }
    return _glb(document, body)
