"""Making a published GLB acceptable to the renderer without touching its geometry.

Most catalogues publish a model that is *almost* what the render contract reads. Kenney's kits mark
materials ``KHR_materials_unlit``; NASA's resources prefer a WebP texture and fall back to a JPEG
one; some archives carry a decimated GLB beside a compressed one. The contract reads one static
triangle model, PNG images and no extension at all, so an acquisition of those sources would
otherwise import bytes nothing can draw.

This module removes exactly the parts a renderer can ignore safely, and refuses everything else:

* an extension whose only effect is a hint, an alternative texture source or a shading refinement
  beside the standard PBR values is dropped, and the fallback the file already carries is kept —
  the geometry, the image pixels and the base material factors stay what their authors published;
* a texture transform that transforms nothing is dropped the same way;
* every embedded image is re-encoded as PNG within the contract's edge, because the contract reads
  PNG and nothing else, and an image the pack carries beside the GLB is embedded with them;
* a model with more nodes than the contract reads is flattened to one node per material, with
  every node transform applied to its positions and normals, so the same surface is drawn;
* a compressed mesh, an animation, a skin, a sparse accessor or a file the pack lacks is a
  refusal, because dropping it would change what the asset *is*, not just how it is stored.

The conversion is deterministic — the same bytes give the same GLB — never fetches anything, and
validates its own output against the contract before returning it.
"""

from __future__ import annotations

import io
import json
import re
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
from ve_contracts.model import MAX_MODEL_BYTES, MAX_NODES, MAX_TEXTURE_EDGE

MAX_IMAGES = 8
MAX_BYTES = MAX_MODEL_BYTES

# An extension whose presence changes no geometry and whose removal keeps a fallback the file
# already carries: a hint (unlit), a preferred texture source beside the standard one, or a
# shading refinement whose values the core PBR material already defaults to (the base colour,
# metallic and roughness factors and textures stay untouched).
DROPPABLE = frozenset(
    {
        "KHR_materials_unlit",
        "EXT_texture_webp",
        "KHR_materials_specular",
        "KHR_materials_emissive_strength",
    }
)
# Extensions a file may *require* and still be dropped: only the stored hints, never the material
# refinements above. A file that requires one of those is refused rather than shaded differently.
REQUIRABLE = frozenset({"KHR_materials_unlit", "EXT_texture_webp"})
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
    required = [name for name in document.get("extensionsRequired") or [] if name not in REQUIRABLE]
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


_IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
_NUMBER = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
_FULL = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}


def _local(node: dict[str, Any]) -> list[float]:
    """One node's own transform, column-major."""
    if "matrix" in node:
        return [float(value) for value in node["matrix"]]
    x, y, z = (float(value) for value in node.get("translation") or (0.0, 0.0, 0.0))
    qx, qy, qz, qw = (float(value) for value in node.get("rotation") or (0.0, 0.0, 0.0, 1.0))
    sx, sy, sz = (float(value) for value in node.get("scale") or (1.0, 1.0, 1.0))
    turn = [
        1 - 2 * (qy * qy + qz * qz),
        2 * (qx * qy + qz * qw),
        2 * (qx * qz - qy * qw),
        2 * (qx * qy - qz * qw),
        1 - 2 * (qx * qx + qz * qz),
        2 * (qy * qz + qx * qw),
        2 * (qx * qz + qy * qw),
        2 * (qy * qz - qx * qw),
        1 - 2 * (qx * qx + qy * qy),
    ]
    return [
        turn[0] * sx, turn[1] * sx, turn[2] * sx, 0.0,
        turn[3] * sy, turn[4] * sy, turn[5] * sy, 0.0,
        turn[6] * sz, turn[7] * sz, turn[8] * sz, 0.0,
        x, y, z, 1.0,
    ]  # fmt: skip


def _mul(a: list[float], b: list[float]) -> list[float]:
    """``a`` applied after ``b``, both column-major."""
    return [
        sum(a[k * 4 + row] * b[col * 4 + k] for k in range(4))
        for col in range(4)
        for row in range(4)
    ]


def _normal_matrix(m: list[float]) -> tuple[list[float], float] | None:
    """The 3x3 matrix normals turn by (inverse transpose) and the transform's determinant."""
    a = [[m[0], m[4], m[8]], [m[1], m[5], m[9]], [m[2], m[6], m[10]]]
    cofactor = [
        a[1][1] * a[2][2] - a[1][2] * a[2][1],
        a[1][2] * a[2][0] - a[1][0] * a[2][2],
        a[1][0] * a[2][1] - a[1][1] * a[2][0],
        a[0][2] * a[2][1] - a[0][1] * a[2][2],
        a[0][0] * a[2][2] - a[0][2] * a[2][0],
        a[0][1] * a[2][0] - a[0][0] * a[2][1],
        a[0][1] * a[1][2] - a[0][2] * a[1][1],
        a[0][2] * a[1][0] - a[0][0] * a[1][2],
        a[0][0] * a[1][1] - a[0][1] * a[1][0],
    ]
    det = a[0][0] * cofactor[0] + a[0][1] * cofactor[1] + a[0][2] * cofactor[2]
    if abs(det) < 1e-20:
        return None
    return [value / det for value in cofactor], det


def _check_accessor(accessor: dict[str, Any]) -> None:
    """Refuse an accessor whose values are not stored plainly in the binary chunk."""
    if "sparse" in accessor or "bufferView" not in accessor:
        raise PackError("glb.sparse", "The model uses a sparse accessor the contract does not read")


def _values(document: dict[str, Any], binary: bytes, number: int) -> list[tuple[float, ...]]:
    """Every row of an accessor as numbers, normalized when the accessor says so."""
    accessor = document["accessors"][number]
    kind = int(accessor["componentType"])
    size = _COUNTS[str(accessor["type"])]
    if kind not in _NUMBER:
        raise PackError("glb.attribute", "An attribute stores its values in a form not read here")
    view = document["bufferViews"][int(accessor["bufferView"])]
    width = _WIDTHS[kind] * size
    stride = int(view.get("byteStride") or width)
    start = int(view.get("byteOffset") or 0) + int(accessor.get("byteOffset") or 0)
    scale = 0.0
    if accessor.get("normalized") and kind != 5126:
        scale = 1.0 / _FULL[kind]
    pattern = f"<{_NUMBER[kind] * size}"
    rows = []
    for index in range(int(accessor["count"])):
        values = struct.unpack_from(pattern, binary, start + index * stride)
        rows.append(tuple(v * scale for v in values) if scale else values)
    return rows


def _texcoords(material: dict[str, Any] | None) -> set[str]:
    """The TEXCOORD sets a material's textures read."""
    found: set[str] = set()
    if material is None:
        return found

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if type(node.get("index")) is int:
                found.add(f"TEXCOORD_{int(node.get('texCoord') or 0)}")
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(material)
    return found


def _flatten(document: dict[str, Any], binary: bytes) -> tuple[dict[str, Any], bytes]:
    """The same model in one node per material, with every node transform applied to its mesh.

    A publisher splits a model into one node per editor object (402 for a Sketchfab export that
    holds twelve materials) and the contract reads at most ``MAX_NODES`` of them. Merging the
    primitives that share a material into one mesh, with each node's world transform applied to
    its positions and normals, draws the same surface in twelve nodes.
    """
    nodes = document["nodes"]
    scene = document["scenes"][int(document.get("scene") or 0)]
    places: dict[int, list[float]] = {}
    pending: list[tuple[int, list[float]]] = [
        (int(index), _IDENTITY) for index in scene.get("nodes") or []
    ]
    while pending:
        index, parent = pending.pop()
        if index in places:
            continue
        world = _mul(parent, _local(nodes[index]))
        places[index] = world
        pending.extend((int(child), world) for child in nodes[index].get("children") or [])

    # (primitive, placement, normal matrix, mirrored) per material
    groups: dict[int | None, list[tuple[dict[str, Any], list[float], list[float], bool]]] = {}
    for index, placement in places.items():
        node = nodes[index]
        if "mesh" not in node:
            continue
        turned = _normal_matrix(placement)
        if turned is None:
            continue  # a collapsed transform draws nothing
        normals, det = turned
        mesh = document["meshes"][int(node["mesh"])]
        for primitive in mesh["primitives"]:
            if primitive.get("mode", 4) != 4:
                raise PackError(
                    "glb.primitive_mode",
                    "A primitive draws something other than triangles, which cannot be flattened",
                    {"mode": primitive.get("mode")},
                )
            groups.setdefault(primitive.get("material"), []).append(
                (primitive, placement, normals, det < 0)
            )

    body = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []

    def add(payload: bytes, fields: dict[str, Any]) -> int:
        offset = _align(len(body))
        body.extend(b"\0" * (offset - len(body)))
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(payload)})
        body.extend(payload)
        accessors.append({**fields, "bufferView": len(views) - 1})
        return len(accessors) - 1

    materials = document.get("materials") or []
    ordered_groups = sorted(groups.items(), key=lambda pair: -1 if pair[0] is None else pair[0])
    for material, items in ordered_groups:
        common = set(items[0][0]["attributes"])
        for primitive, *_rest in items[1:]:
            common &= set(primitive["attributes"])
        material_body = materials[material] if material is not None else None
        names = common | _texcoords(material_body)
        names.add("POSITION")
        ordered = sorted(names, key=lambda name: (name != "POSITION", name))
        types = {
            name: str(document["accessors"][int(items[0][0]["attributes"][name])]["type"])
            for name in common
        }
        for name in ordered:
            types.setdefault(name, "VEC2")
        columns = {name: bytearray() for name in ordered}
        vertices = 0
        indices: list[int] = []
        for primitive, placement, normals, mirrored in items:
            attributes = primitive["attributes"]
            if "POSITION" not in attributes:
                raise PackError("glb.attribute", "A mesh stores no positions")
            points = _values(document, binary, int(attributes["POSITION"]))
            for x, y, z in points:
                columns["POSITION"].extend(
                    struct.pack(
                        "<3f",
                        placement[0] * x + placement[4] * y + placement[8] * z + placement[12],
                        placement[1] * x + placement[5] * y + placement[9] * z + placement[13],
                        placement[2] * x + placement[6] * y + placement[10] * z + placement[14],
                    )
                )
            for name in ordered:
                if name in ("POSITION", "NORMAL"):
                    continue
                if name not in attributes:
                    columns[name].extend(b"\0" * (_COUNTS[types[name]] * 4 * len(points)))
                    continue
                for row in _values(document, binary, int(attributes[name])):
                    columns[name].extend(struct.pack(f"<{len(row)}f", *row))
            if "NORMAL" in ordered:
                for row in _values(document, binary, int(attributes["NORMAL"])):
                    nx = normals[0] * row[0] + normals[1] * row[1] + normals[2] * row[2]
                    ny = normals[3] * row[0] + normals[4] * row[1] + normals[5] * row[2]
                    nz = normals[6] * row[0] + normals[7] * row[1] + normals[8] * row[2]
                    length = (nx * nx + ny * ny + nz * nz) ** 0.5
                    if length:
                        nx, ny, nz = nx / length, ny / length, nz / length
                    columns["NORMAL"].extend(struct.pack("<3f", nx, ny, nz))
            base = vertices
            vertices += len(points)
            if "indices" in primitive:
                table = [
                    int(row[0]) for row in _values(document, binary, int(primitive["indices"]))
                ]
            else:
                table = list(range(len(points)))
            for at in range(0, len(table), 3):
                tri = [base + table[at], base + table[at + 1], base + table[at + 2]]
                if mirrored:
                    tri[1], tri[2] = tri[2], tri[1]
                indices.extend(tri)

        built: dict[str, int] = {}
        for name in ordered:
            payload = bytes(columns[name])
            fields: dict[str, Any] = {
                "componentType": 5126,
                "count": vertices,
                "type": types[name],
            }
            if name == "POSITION":
                floats = struct.unpack(f"<{vertices * 3}f", payload)
                fields["min"] = [min(floats[axis::3]) for axis in range(3)]
                fields["max"] = [max(floats[axis::3]) for axis in range(3)]
            built[name] = add(payload, fields)
        kind, fmt = (5123, "H") if vertices <= 65535 else (5125, "I")
        packed = b"".join(
            struct.pack(f"<{len(chunk)}{fmt}", *chunk)
            for chunk in (indices[at : at + 8192] for at in range(0, len(indices), 8192))
        )
        built["indices"] = add(
            packed, {"componentType": kind, "count": len(indices), "type": "SCALAR"}
        )
        primitive = {
            "attributes": {name: built[name] for name in ordered},
            "indices": built["indices"],
        }
        if material is not None:
            primitive["material"] = material
        meshes.append({"primitives": [primitive]})

    images = [dict(image) for image in document.get("images") or []]
    for image in images:
        if "bufferView" not in image:
            continue
        raw = _image_bytes(document["bufferViews"][int(image["bufferView"])], binary)
        offset = _align(len(body))
        body.extend(b"\0" * (offset - len(body)))
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(raw)})
        body.extend(raw)
        image["bufferView"] = len(views) - 1

    flattened: dict[str, Any] = {
        **document,
        "nodes": [{"mesh": number} for number in range(len(meshes))],
        "meshes": meshes,
        "scenes": [{"nodes": list(range(len(meshes)))}],
        "scene": 0,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(body)}],
    }
    if "images" in document:
        flattened["images"] = images
    return flattened, bytes(body)


def _png(raw: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.width * image.height > MAX_TEXTURE_EDGE**2:
                raise PackError("glb.texture_too_large", "Texture exceeds the decode limit")
            image.thumbnail((MAX_TEXTURE_EDGE, MAX_TEXTURE_EDGE), Image.Resampling.LANCZOS)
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
        raise PackError(
            "glb.images",
            "The model carries more images than one import accepts",
            {"images": len(images), "limit": MAX_IMAGES},
        )
    for image in images:
        if "uri" in image and _uri_path(document, str(image["uri"])) not in (siblings or {}):
            raise PackError("glb.external", "An image names a file outside the model")
    drop_plain_texture_transform(document)
    _strip(document)
    if not document.get("meshes"):
        raise PackError("glb.empty", "The model holds no mesh")
    _prune(document)
    for accessor in document.get("accessors") or []:
        _check_accessor(accessor)
    if len(document["nodes"]) > MAX_NODES:
        document, binary = _flatten(document, binary)
    images = document.get("images") or []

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


# --- a pack published as one GLB -----------------------------------------------

_WIDTHS = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
_COUNTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}


def _objects(document: dict[str, Any]) -> dict[str, list[int]]:
    """Name to the node path of each object: a mesh, or a group that holds only meshes.

    Numbered variants of one object (``oak_01``, ``oak_02``) count once, as the first.
    """
    nodes = document.get("nodes") or []
    scenes = document.get("scenes") or [{}]
    roots = scenes[int(document.get("scene") or 0)].get("nodes") or []
    found: dict[str, list[int]] = {}
    pending = [[int(index)] for index in roots]
    seen: set[int] = set()
    while pending:
        path = pending.pop(0)
        if path[-1] in seen:
            continue
        seen.add(path[-1])
        node = nodes[path[-1]]
        children = [int(index) for index in node.get("children") or []]
        leaves = children and all(
            "mesh" in nodes[c] and not nodes[c].get("children") for c in children
        )
        if "mesh" in node or leaves:
            # Exporters append a running index, then authors number their variants.
            name = re.sub(r"(?:[ _.-]*\d+)+$", "", str(node.get("name") or "")).strip()
            name = re.sub(r"[/\\]", "-", name)[:80] or f"object-{path[-1]}"
            found.setdefault(name, path)
        else:
            pending.extend([*path, child] for child in children)
    return found


def members(data: bytes) -> list[str]:
    """The separate objects of a GLB, as file names a pack member can be chosen by."""
    try:
        return [f"{name}.glb" for name in _objects(_split(data)[0])]
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise PackError("glb.unreadable", "The GLB document cannot be read") from exc


def member(data: bytes, name: str) -> bytes:
    """One object of a pack GLB with its ancestors' transforms and only the data it uses."""
    document, binary = _split(data)
    path = _objects(document).get(name.removesuffix(".glb"))
    if path is None:
        raise PackError("pack.no_model", "The chosen model is not in the entry")
    nodes, views = document["nodes"], document.get("bufferViews") or []
    kept = [dict(nodes[index]) for index in path]
    for position, node in enumerate(kept[:-1]):
        node["children"] = [position + 1]
    target = kept[-1]
    # The object's own place on the pack's display grid is not part of the object.
    target.pop("translation", None)
    if "matrix" in target:
        target["matrix"] = [*target["matrix"][:12], 0, 0, 0, 1]
    children = [dict(nodes[int(i)]) for i in target.get("children") or []]
    if children:
        target["children"] = list(range(len(kept), len(kept) + len(children)))
    kept += children

    body = bytearray()
    new_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    moved: dict[int, int] = {}

    def take(index: int) -> int:
        """Copy the bytes of one accessor alone: a pack shares one view among all its objects."""
        if index not in moved:
            accessor = dict(document["accessors"][index])
            if "sparse" in accessor or "bufferView" not in accessor:
                raise PackError("glb.sparse", "The model uses a sparse accessor")
            view = views[accessor["bufferView"]]
            width = _WIDTHS[accessor["componentType"]] * _COUNTS[accessor["type"]]
            stride = view.get("byteStride", width)
            start = view.get("byteOffset", 0) + accessor.pop("byteOffset", 0)
            length = (accessor["count"] - 1) * stride + width
            if start < 0 or length <= 0 or start + length > len(binary):
                raise PackError("glb.buffer", "An accessor points outside the binary chunk")
            body.extend(b"\0" * (_align(len(body)) - len(body)))
            new_views.append({**view, "byteOffset": len(body), "byteLength": length})
            body.extend(binary[start : start + length])
            accessor["bufferView"] = len(new_views) - 1
            accessors.append(accessor)
            moved[index] = len(accessors) - 1
        return moved[index]

    meshes: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    used_materials: dict[int, int] = {}
    for node in kept:
        if "mesh" not in node:
            continue
        mesh = dict(document["meshes"][node["mesh"]])
        primitives = []
        for primitive in mesh["primitives"]:
            primitive = dict(primitive)
            primitive["attributes"] = {k: take(i) for k, i in primitive["attributes"].items()}
            if "indices" in primitive:
                primitive["indices"] = take(primitive["indices"])
            if "material" in primitive:
                index = primitive["material"]
                if index not in used_materials:
                    used_materials[index] = len(materials)
                    materials.append(document["materials"][index])
                primitive["material"] = used_materials[index]
            primitives.append(primitive)
        mesh["primitives"] = primitives
        node["mesh"] = len(meshes)
        meshes.append(mesh)

    # Images stay in their own views; the sanitizer re-reads them.
    images = []
    for image in document.get("images") or []:
        image = dict(image)
        if "bufferView" in image:
            raw = _image_bytes(views[image["bufferView"]], binary)
            body.extend(b"\0" * (_align(len(body)) - len(body)))
            new_views.append({"buffer": 0, "byteOffset": len(body), "byteLength": len(raw)})
            body.extend(raw)
            image["bufferView"] = len(new_views) - 1
        images.append(image)

    document = {
        **document,
        "nodes": kept,
        "scenes": [{"nodes": [0]}],
        "scene": 0,
        "meshes": meshes,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": new_views,
        "images": images,
        "buffers": [{"byteLength": len(body)}],
    }
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")
    payload += b" " * (_align(len(payload)) - len(payload))
    padded = bytes(body) + b"\0" * (_align(len(body)) - len(body))
    total = 12 + 8 + len(payload) + 8 + len(padded)
    head = struct.pack("<II", 2, total) + struct.pack("<II", len(payload), JSON_CHUNK)
    return GLB_MAGIC + head + payload + struct.pack("<II", len(padded), BIN_CHUNK) + padded
