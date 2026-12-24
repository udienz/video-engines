"""Small 3D models computed from published measurements: globes, molecules and crystals.

A globe is a sphere that carries a published equirectangular map. A molecule is drawn from the
atom coordinates of its record (PubChem or the Protein Data Bank), a crystal from its measured
cell. The catalogue holds the numbers and names their record; this module only turns them into a
GLB. The same input gives the same bytes, so a version is identified by its digest as usual.
"""

from __future__ import annotations

import io
import json
import math
import struct
from array import array
from typing import Any

from PIL import Image

from ve_contracts.model import MAX_TEXTURE_EDGE

Point = tuple[float, float, float]
SIZE = 2.0  # the longest side of a model, in its own units

# The usual CPK colours, and radii that keep the bonds visible (a third of van der Waals).
ELEMENTS: dict[str, tuple[str, float]] = {
    "H": ("#f2f2f2", 0.36),
    "C": ("#4a4f57", 0.56),
    "N": ("#3b6fe0", 0.54),
    "O": ("#e0413b", 0.52),
    "P": ("#f08a24", 0.62),
    "S": ("#e8c93a", 0.62),
    "Na": ("#a779e0", 0.62),
    "Cl": ("#4cc25a", 0.82),
    "Fe": ("#d9622b", 0.8),
}
BOND = "#aab1bb"
CHAINS = ("#e0705a", "#4f8fe0", "#e8b04a", "#59b58a")


class Mesh:
    """Triangles grouped by colour. Every colour becomes one primitive with one material."""

    def __init__(self) -> None:
        self.parts: dict[str, tuple[array[float], array[float], array[int]]] = {}

    def add(self, colour: str, points: list[Point], normals: list[Point], index: list[int]) -> None:
        at, facing, order = self.parts.setdefault(colour, (array("f"), array("f"), array("I")))
        first = len(at) // 3
        for point in points:
            at.extend(point)
        for normal in normals:
            facing.extend(normal)
        order.extend(first + i for i in index)

    def ball(self, centre: Point, radius: float, colour: str, around: int = 12) -> None:
        rows = max(around // 2, 3)
        normals: list[Point] = []
        for r in range(rows + 1):
            down = math.pi * r / rows
            for c in range(around + 1):
                turn = 2 * math.pi * c / around
                flat = math.sin(down)
                normals.append((flat * math.cos(turn), math.cos(down), -flat * math.sin(turn)))
        points = [
            (centre[0] + n[0] * radius, centre[1] + n[1] * radius, centre[2] + n[2] * radius)
            for n in normals
        ]
        self.add(colour, points, normals, _grid(rows, around))

    def rod(self, start: Point, end: Point, radius: float, colour: str, around: int = 8) -> None:
        self.tube([start, end], radius, colour, around)

    def tube(self, path: list[Point], radius: float, colour: str, around: int = 8) -> None:
        points: list[Point] = []
        normals: list[Point] = []
        side: Point = (0.0, 0.0, 0.0)
        for i, here in enumerate(path):
            ahead = _unit(_minus(path[min(i + 1, len(path) - 1)], path[max(i - 1, 0)]))
            # Carry the previous frame along the path, so the tube does not twist between rings.
            side = _minus(side, _times(ahead, _dot(side, ahead)))
            if _dot(side, side) < 1e-6:
                side = _cross(ahead, (0.0, 1.0, 0.0) if abs(ahead[1]) < 0.9 else (1.0, 0.0, 0.0))
            side = _unit(side)
            other = _cross(ahead, side)
            for c in range(around + 1):
                turn = 2 * math.pi * c / around
                n = _plus(_times(side, math.cos(turn)), _times(other, math.sin(turn)))
                normals.append(n)
                points.append(_plus(here, _times(n, radius)))
        index = _grid(len(path) - 1, around)
        self.add(colour, points, normals, index)

    def glb(self, name: str) -> bytes:
        """The model centred on its origin, with its longest side ``SIZE`` units."""
        low = [min(min(at[i::3]) for at, _, _ in self.parts.values()) for i in range(3)]
        high = [max(max(at[i::3]) for at, _, _ in self.parts.values()) for i in range(3)]
        scale = SIZE / max(h - w for h, w in zip(high, low, strict=True))
        middle = [(h + w) / 2 for h, w in zip(high, low, strict=True)]
        writer = Writer(name)
        for colour, (at, facing, order) in self.parts.items():
            moved = array("f", ((v - middle[i % 3]) * scale for i, v in enumerate(at)))
            writer.primitive(moved, facing, order, material=paint(colour))
        return writer.finish()


def _minus(a: Point, b: Point) -> Point:
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def _plus(a: Point, b: Point) -> Point:
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


def _times(a: Point, k: float) -> Point:
    return a[0] * k, a[1] * k, a[2] * k


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Point, b: Point) -> Point:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def _unit(a: Point) -> Point:
    return _times(a, 1 / (math.sqrt(_dot(a, a)) or 1))


def _grid(rows: int, columns: int) -> list[int]:
    """Two triangles per cell of a (rows + 1) by (columns + 1) sheet, facing outwards."""
    index: list[int] = []
    for r in range(rows):
        for c in range(columns):
            a = r * (columns + 1) + c
            b = a + columns + 1
            index.extend((a, b, a + 1, a + 1, b, b + 1))
    return index


def paint(colour: str) -> dict[str, Any]:
    parts = [(int(colour[i : i + 2], 16) / 255) ** 2.2 for i in (1, 3, 5)]
    return {
        "pbrMetallicRoughness": {
            "baseColorFactor": [*parts, 1], "metallicFactor": 0, "roughnessFactor": 0.55,
        }
    }  # fmt: skip


class Writer:
    """One mesh as a self-contained GLB."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.body = bytearray()
        self.views: list[dict[str, int]] = []
        self.accessors: list[dict[str, Any]] = []
        self.primitives: list[dict[str, Any]] = []
        self.materials: list[dict[str, Any]] = []
        self.extra: dict[str, Any] = {}

    def view(self, data: bytes, target: int | None = None) -> int:
        self.body.extend(b"\0" * (-len(self.body) % 4))
        entry = {"buffer": 0, "byteOffset": len(self.body), "byteLength": len(data)}
        self.views.append(entry if target is None else {**entry, "target": target})
        self.body.extend(data)
        return len(self.views) - 1

    def accessor(self, values: array[Any], kind: str, bounds: bool = False) -> int:
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[kind]
        whole = values.typecode == "I"
        entry: dict[str, Any] = {
            "bufferView": self.view(values.tobytes(), 34963 if whole else 34962),
            "componentType": 5125 if whole else 5126, "count": len(values) // width, "type": kind,
        }  # fmt: skip
        if bounds:
            entry["min"] = [min(values[i::3]) for i in range(3)]
            entry["max"] = [max(values[i::3]) for i in range(3)]
        self.accessors.append(entry)
        return len(self.accessors) - 1

    def primitive(
        self, points: array[float], normals: array[float], index: array[int],
        *, material: dict[str, Any], uvs: array[float] | None = None,
    ) -> None:  # fmt: skip
        attributes = {
            "POSITION": self.accessor(points, "VEC3", bounds=True),
            "NORMAL": self.accessor(normals, "VEC3"),
        }
        if uvs is not None:
            attributes["TEXCOORD_0"] = self.accessor(uvs, "VEC2")
        self.materials.append(material)
        self.primitives.append(
            {"attributes": attributes, "indices": self.accessor(index, "SCALAR"),
             "material": len(self.materials) - 1}
        )  # fmt: skip

    def finish(self) -> bytes:
        document = {
            "asset": {"version": "2.0", "generator": "video-engines solids"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0, "name": self.name}],
            "meshes": [{"primitives": self.primitives}],
            "materials": self.materials,
            **self.extra,
            "accessors": self.accessors,
            "bufferViews": self.views,
            "buffers": [{"byteLength": len(self.body)}],
        }
        text = json.dumps(document, separators=(",", ":")).encode()
        text += b" " * (-len(text) % 4)
        self.body.extend(b"\0" * (-len(self.body) % 4))
        return b"".join(
            (struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(self.body)),
             struct.pack("<II", len(text), 0x4E4F534A), text,
             struct.pack("<II", len(self.body), 0x004E4942), bytes(self.body))
        )  # fmt: skip


def globe(name: str, picture: bytes) -> bytes:
    """A sphere that carries an equirectangular map, with north up and longitude 0 in front."""
    with Image.open(io.BytesIO(picture)) as image:
        if image.width != 2 * image.height:
            raise ValueError("solid.not_equirectangular: a globe needs a map twice as wide as high")
        image.thumbnail((MAX_TEXTURE_EDGE, MAX_TEXTURE_EDGE), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.convert("RGB").save(out, format="PNG", optimize=True)
    rows, columns = 64, 128
    points, uvs = array("f"), array("f")
    for r in range(rows + 1):
        down = math.pi * r / rows
        for c in range(columns + 1):
            east = 2 * math.pi * (c / columns - 0.5)  # the map runs from 180 W to 180 E
            points.extend(
                (math.sin(down) * math.sin(east), math.cos(down), math.sin(down) * math.cos(east))
            )
            uvs.extend((c / columns, r / rows))
    writer = Writer(name)
    writer.primitive(
        points, points, array("I", _grid(rows, columns)), uvs=uvs,
        material={"pbrMetallicRoughness": {
            "baseColorTexture": {"index": 0}, "metallicFactor": 0, "roughnessFactor": 1}},
    )  # fmt: skip
    writer.extra = {
        "textures": [{"source": 0, "sampler": 0}],
        "samplers": [{"wrapS": 10497, "wrapT": 33071}],
        "images": [{"bufferView": writer.view(out.getvalue()), "mimeType": "image/png"}],
    }
    return writer.finish()


def molecule(name: str, atoms: list[list[Any]], bonds: list[list[int]]) -> bytes:
    """Ball and stick. ``atoms`` are ``[element, x, y, z]`` in angstrom, ``bonds`` index pairs."""
    mesh = Mesh()
    around = 24 if len(atoms) <= 60 else 10 if len(atoms) <= 300 else 8
    for element, x, y, z in atoms:
        colour, radius = ELEMENTS[element]
        mesh.ball((x, y, z), radius, colour, around)
    for a, b in bonds:
        mesh.rod(_at(atoms[a]), _at(atoms[b]), 0.14, BOND, 10 if len(atoms) <= 60 else 6)
    return mesh.glb(name)


def ribbon(name: str, chains: list[list[Point]], atoms: list[list[Any]]) -> bytes:
    """A protein as one tube per chain through its alpha carbons, with ``atoms`` as balls."""
    mesh = Mesh()
    for i, chain in enumerate(chains):
        mesh.tube(_smooth([tuple(p) for p in chain]), 0.75, CHAINS[i % len(CHAINS)], 6)
    for element, x, y, z in atoms:
        colour, radius = ELEMENTS[element]
        mesh.ball((x, y, z), radius * 1.4, colour, 10)
    return mesh.glb(name)


def _smooth(path: list[Any], steps: int = 4) -> list[Point]:
    """Catmull-Rom through the points: the curve passes through every measured position."""
    out: list[Point] = []
    for i in range(len(path) - 1):
        p = [path[max(i - 1, 0)], path[i], path[i + 1], path[min(i + 2, len(path) - 1)]]
        for s in range(steps):
            t = s / steps
            x, y, z = (
                0.5
                * (
                    2 * p[1][k]
                    + (p[2][k] - p[0][k]) * t
                    + (2 * p[0][k] - 5 * p[1][k] + 4 * p[2][k] - p[3][k]) * t * t
                    + (3 * p[1][k] - p[0][k] - 3 * p[2][k] + p[3][k]) * t**3
                )
                for k in range(3)
            )
            out.append((x, y, z))
    out.append(tuple(path[-1]))
    return out


def _at(atom: list[Any]) -> Point:
    return float(atom[1]), float(atom[2]), float(atom[3])


def crystal(
    name: str, cell: list[float], basis: list[list[Any]], repeat: list[int], bond: float
) -> bytes:
    """A block of a crystal: ``cell`` edges in angstrom, atoms as fractions, bonds by distance."""
    atoms = [
        [element, (i + x) * cell[0], (j + y) * cell[1], (k + z) * cell[2]]
        for i in range(repeat[0] + 1)
        for j in range(repeat[1] + 1)
        for k in range(repeat[2] + 1)
        for element, x, y, z in basis
        if i + x <= repeat[0] and j + y <= repeat[1] and k + z <= repeat[2]
    ]

    def linked() -> list[list[int]]:
        return [
            [a, b]
            for a in range(len(atoms))
            for b in range(a + 1, len(atoms))
            if math.dist(_at(atoms[a]), _at(atoms[b])) <= bond
        ]

    # An atom at the cut edge that lost all but one neighbour hangs loose: leave it out.
    ends = [index for pair in linked() for index in pair]
    atoms = [atom for index, atom in enumerate(atoms) if ends.count(index) > 1]
    bonds = linked()
    return molecule(name, atoms, bonds)
