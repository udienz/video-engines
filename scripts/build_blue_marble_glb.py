"""Prepare the restricted Blue Marble derivative from pinned NASA bytes."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import struct
from pathlib import Path
from typing import Any

from PIL import Image

from ve_contracts.model import validate

SOURCE_SHA = "99f5faad74efe985fbf1714c8be7296ca9999759a1215b65f99b7f1df278dde5"


def build(source: Path) -> bytes:
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA:
        raise ValueError("Blue Marble source SHA-256 differs from the NASA manifest")
    image_bytes = io.BytesIO()
    with Image.open(io.BytesIO(raw)) as image:
        image.convert("RGB").resize((1024, 512), Image.Resampling.LANCZOS).save(
            image_bytes, format="PNG", compress_level=9
        )
    vertices: list[float] = []
    uv: list[float] = []
    indices: list[int] = []
    rings, meridians = 24, 48
    for row in range(rings + 1):
        phi = math.pi * row / rings
        for col in range(meridians + 1):
            theta = math.tau * col / meridians
            vertices.extend(
                (-math.cos(theta) * math.sin(phi), math.cos(phi), math.sin(theta) * math.sin(phi))
            )
            uv.extend((col / meridians, row / rings))
    for row in range(rings):
        for col in range(meridians):
            a = row * (meridians + 1) + col
            b = a + meridians + 1
            if row:
                indices.extend((a, b, a + 1))
            if row < rings - 1:
                indices.extend((a + 1, b, b + 1))
    # At the equator the order above yields outward normals.
    parts = [
        struct.pack(f"<{len(vertices)}f", *vertices),
        struct.pack(f"<{len(uv)}f", *uv),
        struct.pack(f"<{len(indices)}H", *indices),
        image_bytes.getvalue(),
    ]
    views: list[dict[str, Any]] = []
    binary = bytearray()
    for part in parts:
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(part)})
        binary.extend(part)
        binary.extend(b"\0" * (-len(binary) % 4))
    doc = {
        "asset": {"version": "2.0", "copyright": "Blue Marble: NASA Earth Observatory"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "Earth"}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": views,
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(vertices) // 3,
                "type": "VEC3",
                "min": [-1, -1, -1],
                "max": [1, 1, 1],
            },
            {"bufferView": 1, "componentType": 5126, "count": len(uv) // 2, "type": "VEC2"},
            {"bufferView": 2, "componentType": 5123, "count": len(indices), "type": "SCALAR"},
        ],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 0, "TEXCOORD_0": 1},
                        "indices": 2,
                        "material": 0,
                    }
                ]
            }
        ],
        "materials": [
            {
                "pbrMetallicRoughness": {
                    "baseColorTexture": {"index": 0},
                    "metallicFactor": 0,
                    "roughnessFactor": 1,
                }
            }
        ],
        "textures": [{"source": 0}],
        "images": [{"bufferView": 3, "mimeType": "image/png"}],
    }
    header = json.dumps(doc, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    glb = (
        struct.pack("<4s4I", b"glTF", 2, 28 + len(header) + len(binary), len(header), 0x4E4F534A)
        + header
        + struct.pack("<II", len(binary), 0x004E4942)
        + binary
    )
    validate(glb)
    return glb


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = build(args.source)
    with args.output.open("xb") as stream:
        stream.write(result)
    print(len(result), hashlib.sha256(result).hexdigest())
