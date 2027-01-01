"""Packing a published model keeps its colours, its textures and the way they are mapped."""

from __future__ import annotations

import io
import json
import struct
from typing import Any

import pytest
from PIL import Image

from ve_api.visual_assets import glb as glb_models
from ve_api.visual_assets import packs
from ve_contracts import model as contract

OBJ = """mtllib my kit.mtl
v 0 0 0
v 1 0 0
v 1 1 0
v 0 1 0
vt 0 0
vt 2 0
vt 2 0.75
usemtl Leaf Green
f 1 2 3
usemtl Wood
f 1/1 3/3 4/2
"""
MTL = """newmtl Leaf Green
Kd 0.5 1 0
newmtl Leaf Red
Kd 1 0 0
newmtl Wood
Kd 0 0 0
map_Kd my wood.png
"""


def png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(out, format="PNG")
    return out.getvalue()


def read(glb: bytes) -> tuple[dict[str, Any], bytes]:
    length = struct.unpack_from("<I", glb, 12)[0]
    return json.loads(glb[20 : 20 + length]), glb[28 + length :]


def glb(document: dict[str, Any], binary: bytes) -> bytes:
    head = json.dumps(document).encode()
    head += b" " * (-len(head) % 4)
    return (
        struct.pack("<4sII", b"glTF", 2, 28 + len(head) + len(binary))
        + struct.pack("<II", len(head), 0x4E4F534A)
        + head
        + struct.pack("<II", len(binary), 0x004E4942)
        + binary
    )


@pytest.mark.parametrize(
    ("header", "red"),
    [("# Created by Kenney\n", 0.214041), ("# Blender MTL File: 'a.blend'\n", 0.5)],
)
def test_an_obj_keeps_each_material_and_its_texture_mapping(header: str, red: float) -> None:
    mtl = (header + MTL).encode()
    files = {"kit/a.obj": OBJ.encode(), "kit/my kit.mtl": mtl, "kit/my wood.png": png()}
    document, binary = read(packs.build(files, "kit/a.obj").body)
    green, wood = (m["pbrMetallicRoughness"] for m in document["materials"])
    # The glTF factor is linear. Blender writes Kd that way, others write the display colour.
    assert green["baseColorFactor"] == pytest.approx([red, 1, 0, 1])
    # A texture replaces Kd: exporters leave Kd black beside a texture.
    assert wood["baseColorTexture"] == {"index": 0}
    assert "baseColorFactor" not in wood
    primitives = document["meshes"][0]["primitives"]
    assert [p["material"] for p in primitives] == [0, 1]
    # Each face names its own texture coordinate; V runs the other way, and tiling survives.
    accessor = document["accessors"][primitives[1]["attributes"]["TEXCOORD_0"]]
    offset = document["bufferViews"][accessor["bufferView"]]["byteOffset"]
    assert struct.unpack_from("<6f", binary, offset) == (0, 1, 2, 0.25, 2, 1)


@pytest.mark.parametrize(
    ("transform", "beside", "code"),
    [
        ({"texCoord": 0}, True, None),
        ({"offset": [0, 0], "scale": [1, 1], "rotation": 0}, True, None),
        ({"scale": [2, 2]}, True, "glb.extension"),
        ({"texCoord": 0}, False, "glb.external"),
    ],
)
def test_a_glb_with_a_plain_transform_and_a_texture_beside_it(
    transform: dict[str, Any], beside: bool, code: str | None
) -> None:
    binary = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0) + struct.pack("<6f", 0, 0, 1, 0, 0, 1)
    name = "KHR_texture_transform"
    model = glb(
        {
            "asset": {"version": "2.0"},
            "extensionsUsed": [name],
            "extensionsRequired": [name],
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0}],
            "meshes": [
                {"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "material": 0}]}
            ],
            "materials": [
                {
                    "pbrMetallicRoughness": {
                        "baseColorTexture": {"index": 0, "extensions": {name: transform}}
                    }
                }
            ],
            "textures": [{"source": 0}],
            "images": [{"uri": "Textures/colormap.png"}],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC2"},
            ],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": 36},
                {"buffer": 0, "byteOffset": 36, "byteLength": 24},
            ],
            "buffers": [{"byteLength": len(binary)}],
        },
        binary,
    )
    files = {"kit/a.glb": model}
    if beside:
        files["kit/Textures/colormap.png"] = png()
    if code:
        with pytest.raises(packs.PackError) as refused:
            packs.build(files, "kit/a.glb")
        assert refused.value.code == code
        return
    document, _ = read(packs.build(files, "kit/a.glb").body)
    assert "extensionsUsed" not in document
    assert document["images"][0]["mimeType"] == "image/png"
    assert "uri" not in document["images"][0]


def jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), "orange").save(out, format="JPEG")
    return out.getvalue()


def painted_triangles(nodes: int) -> bytes:
    """One orange textured triangle drawn once per node, the nodes one metre apart."""
    chunks = [
        struct.pack("<9f", 0, 0, 0, 2, 0, 0, 0, 2, 0),
        struct.pack("<9f", 0, 0, 1, 0, 0, 1, 0, 0, 1),
        struct.pack("<6f", 0, 0, 1, 0, 0, 1),
        struct.pack("<3H", 0, 1, 2),
        jpeg(),
    ]
    views, binary = [], b""
    for chunk in chunks:
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(chunk)})
        binary += chunk + b"\0" * (-len(chunk) % 4)
    return glb(
        {
            "asset": {"version": "2.0"},
            "extensionsUsed": ["KHR_materials_specular", "KHR_materials_emissive_strength"],
            "scenes": [{"nodes": list(range(nodes))}],
            "nodes": [{"mesh": 0, "translation": [float(i), 0.0, 0.0]} for i in range(nodes)],
            "meshes": [
                {
                    "primitives": [
                        {
                            "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                            "indices": 3,
                            "material": 0,
                        }
                    ]
                }
            ],
            "materials": [
                {
                    "name": "paint",
                    "pbrMetallicRoughness": {
                        "baseColorTexture": {"index": 0},
                        "metallicFactor": 0.25,
                        "roughnessFactor": 0.5,
                    },
                    "emissiveFactor": [0.1, 0.2, 0.3],
                    "extensions": {
                        "KHR_materials_specular": {"specularFactor": 0.6},
                        "KHR_materials_emissive_strength": {"emissiveStrength": 2.0},
                    },
                }
            ],
            "textures": [{"source": 0}],
            "images": [{"mimeType": "image/jpeg", "bufferView": 4}],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
                {"bufferView": 2, "componentType": 5126, "count": 3, "type": "VEC2"},
                {"bufferView": 3, "componentType": 5123, "count": 3, "type": "SCALAR"},
            ],
            "bufferViews": views,
            "buffers": [{"byteLength": len(binary)}],
        },
        binary,
    )


def test_a_glb_with_many_nodes_a_jpeg_and_shading_extensions_is_flattened() -> None:
    body = packs.build({"kit/paint.glb": painted_triangles(300)}, "kit/paint.glb").body
    document, binary = read(body)
    assert document["nodes"] == [{"mesh": 0}]
    assert "extensionsUsed" not in document
    paint = document["materials"][0]
    assert "extensions" not in paint
    assert paint["pbrMetallicRoughness"] == {
        "baseColorTexture": {"index": 0},
        "metallicFactor": 0.25,
        "roughnessFactor": 0.5,
    }
    assert paint["emissiveFactor"] == [0.1, 0.2, 0.3]
    image = document["images"][0]
    assert image["mimeType"] == "image/png"
    view = document["bufferViews"][image["bufferView"]]
    assert binary[view["byteOffset"] :][:8] == b"\x89PNG\r\n\x1a\n"
    primitive = document["meshes"][0]["primitives"][0]
    spot = document["accessors"][primitive["attributes"]["POSITION"]]
    assert spot["count"] == 900
    # Every node's translation reached its vertices: 299 m for the last node, plus its triangle.
    assert spot["min"] == [0.0, 0.0, 0.0] and spot["max"] == [301.0, 2.0, 0.0]
    assert contract.validate(body) == 300


def test_a_glb_within_the_node_limit_keeps_its_nodes() -> None:
    body = packs.build({"kit/paint.glb": painted_triangles(2)}, "kit/paint.glb").body
    document, _ = read(body)
    assert document["nodes"] == [
        {"mesh": 0, "translation": [0.0, 0.0, 0.0]},
        {"mesh": 0, "translation": [1.0, 0.0, 0.0]},
    ]


@pytest.mark.parametrize(
    ("sparse", "mode", "code"),
    [(True, 4, "glb.sparse"), (False, 1, "glb.primitive_mode")],
)
def test_a_large_glb_whose_geometry_the_flatten_cannot_read_is_refused(
    sparse: bool, mode: int, code: str
) -> None:
    document, binary = read(painted_triangles(300))
    if sparse:
        document["accessors"][0]["sparse"] = {
            "count": 1,
            "indices": {"bufferView": 3, "componentType": 5123},
            "values": {"bufferView": 0, "componentType": 5126},
        }
    document["meshes"][0]["primitives"][0]["mode"] = mode
    with pytest.raises(packs.PackError) as refused:
        packs.build({"kit/paint.glb": glb(document, binary)}, "kit/paint.glb")
    assert refused.value.code == code


@pytest.mark.parametrize(
    ("source", "required", "code"),
    [
        ("KHR_materials_transmission", True, "glb.extension"),
        ("KHR_materials_specular", True, "glb.extension"),
        ("KHR_draco_mesh_compression", True, "glb.compressed"),
        ("KHR_materials_transmission", False, "pack.not_renderable"),
    ],
)
def test_a_glb_with_an_extension_beyond_shading_refinements_is_refused(
    source: str, required: bool, code: str
) -> None:
    binary = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0) + struct.pack("<3H", 0, 1, 2) + b"\0\0"
    document: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "extensionsUsed": [source],
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
        "materials": [{"name": "paint", "extensions": {source: {}}}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 36},
            {"buffer": 0, "byteOffset": 36, "byteLength": 6},
        ],
        "buffers": [{"byteLength": len(binary)}],
    }
    if required:
        document["extensionsRequired"] = [source]
    model = glb(document, binary)
    with pytest.raises(packs.PackError) as refused:
        packs.build({"kit/a.glb": model}, "kit/a.glb")
    assert refused.value.code == code


def test_a_glb_with_more_images_than_one_import_holds_says_how_many() -> None:
    model = glb(
        {
            "asset": {"version": "2.0"},
            "images": [{"uri": f"texture{i}.png"} for i in range(9)],
            "buffers": [{"byteLength": 4}],
        },
        b"\0\0\0\0",
    )
    with pytest.raises(packs.PackError) as refused:
        packs.build({"kit/a.glb": model}, "kit/a.glb")
    assert refused.value.code == "glb.images"
    assert refused.value.detail == {"images": 9, "limit": 8}


def test_a_pack_in_one_glb_gives_each_object_alone_with_only_its_own_data() -> None:
    binary = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0) + struct.pack("<9f", *[5] * 9)
    view = {"buffer": 0, "byteLength": len(binary), "byteStride": 12}
    accessor = {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}
    placed = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 40, 0, 0, 1]
    pack = glb(
        {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(binary)}],
            "bufferViews": [view],
            "accessors": [accessor, {**accessor, "byteOffset": 36}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": i}}]} for i in (0, 1)],
            "nodes": [
                {"name": "nature", "children": [1, 2, 3]},
                {"name": "oak_01_7", "children": [4], "matrix": placed},
                {"name": "oak_02_8", "children": [5]},
                {"name": "rock_01_9", "children": [6]},
                {"mesh": 0},
                {"mesh": 0},
                {"mesh": 1},
            ],
            "scenes": [{"nodes": [0]}],
        },
        binary,
    )
    # Numbered variants of one object are offered once.
    assert glb_models.members(pack) == ["oak.glb", "rock.glb"]
    document, body = read(packs.build({"rock.glb": glb_models.member(pack, "rock.glb")}).body)
    assert len(document["meshes"]) == 1 and len(body) == 36
    assert struct.unpack("<3f", body[:12]) == (5, 5, 5)
    oak, _ = read(glb_models.member(pack, "oak.glb"))
    assert oak["nodes"][1]["matrix"][12:15] == [0, 0, 0]
    with pytest.raises(packs.PackError):
        glb_models.member(pack, "car.glb")
