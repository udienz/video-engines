"""A terrain model and a relief map built from measured elevation, never from noise.

The input is a list of Terrain Tiles (Tilezen's "terrarium" PNG encoding on the AWS open data
bucket): land from SRTM and GMTED2010, sea floor from ETOPO1. The same tiles and the same settings
always give the same bytes. Heights are exaggerated by a factor the asset states; nothing else about
the shape is invented, and a tile from a source outside ``SOURCES`` is refused at curation.

Pure Python and Pillow: the API image has no numpy, and a grid of this size does not need it.
"""

from __future__ import annotations

import hashlib
import io
import math
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise

from PIL import Image

from ve_api.visual_assets import solids

TILES = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium"
TILE = 256
EARTH = 40_075_016.686  # metres around the equator, Web Mercator
CRS = "EPSG:3857"
# The public domain sources a tile over Indonesia is made of, and the credit each asks for.
SOURCES = {
    "srtm": "SRTM and GMTED2010 data courtesy of the U.S. Geological Survey",
    "gmted": "SRTM and GMTED2010 data courtesy of the U.S. Geological Survey",
    "etopo1": "ETOPO1: NOAA National Centers for Environmental Information",
}
GRID = 150  # most cells along the longer side: at most 45,000 surface triangles
MAX_TILES = 64
SIZE = 2.0  # the longer side of the model
SIDE = "#604a3e"
RAMP = (
    (-7000, (8, 24, 58)), (-4000, (14, 50, 104)), (-2000, (24, 84, 146)), (-200, (66, 143, 190)),
    (0, (142, 201, 221)), (1, (104, 148, 88)), (300, (139, 168, 98)), (900, (196, 184, 124)),
    (1800, (166, 124, 86)), (3000, (128, 98, 84)), (4000, (158, 146, 136)), (5000, (206, 200, 194)),
)  # fmt: skip


@dataclass(frozen=True)
class Area:
    """One region of the earth: west, south, east, north in degrees, and the tile zoom."""

    bbox: tuple[float, float, float, float]
    zoom: int
    exaggeration: float

    def pixels(self) -> tuple[int, int, int, int]:
        """Left, top, right, bottom in the pixel grid of the zoom level."""
        west, south, east, north = self.bbox
        size = TILE << self.zoom

        def across(lon: float) -> int:
            return round((lon + 180) / 360 * size)

        def down(lat: float) -> int:
            s = math.sin(math.radians(lat))
            return round((0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * size)

        return across(west), down(north), across(east), down(south)

    def tiles(self) -> list[tuple[int, int]]:
        left, top, right, bottom = self.pixels()
        found = [
            (x, y)
            for y in range(top // TILE, (bottom - 1) // TILE + 1)
            for x in range(left // TILE, (right - 1) // TILE + 1)
        ]
        if not 0 < len(found) <= MAX_TILES:
            raise ValueError(f"terrain.area: {len(found)} tiles; use another zoom")
        return found

    def urls(self) -> list[str]:
        return [f"{TILES}/{self.zoom}/{x}/{y}.png" for x, y in self.tiles()]

    def metres(self) -> float:
        """Ground size of one pixel at the middle latitude."""
        middle = math.radians((self.bbox[1] + self.bbox[3]) / 2)
        return EARTH / (TILE << self.zoom) * math.cos(middle)


def digest(tiles: list[bytes]) -> str:
    """One checksum for the whole input: the hash of every tile's hash, in reading order."""
    return hashlib.sha256(b"".join(hashlib.sha256(t).digest() for t in tiles)).hexdigest()


@dataclass(frozen=True)
class Heights:
    """Metres above sea level, row by row from the north-west corner."""

    width: int
    height: int
    values: array[float]

    def at(self, x: int, y: int) -> float:
        x, y = min(max(x, 0), self.width - 1), min(max(y, 0), self.height - 1)
        return self.values[y * self.width + x]


def read(area: Area, tiles: list[bytes]) -> Heights:
    """The elevation of the area, decoded from its tiles."""
    left, top, right, bottom = area.pixels()
    sheet = Image.new("RGB", (right - left, bottom - top))
    for (x, y), body in zip(area.tiles(), tiles, strict=True):
        with Image.open(io.BytesIO(body)) as tile:
            if tile.size != (TILE, TILE):
                raise ValueError("terrain.tile: a tile is not 256 by 256")
            sheet.paste(tile.convert("RGB"), (x * TILE - left, y * TILE - top))
    raw = sheet.tobytes()
    values = array(
        "f",
        (raw[i] * 256 + raw[i + 1] + raw[i + 2] / 256 - 32768 for i in range(0, len(raw), 3)),
    )
    return despike(Heights(sheet.width, sheet.height, values), area.metres())


def despike(heights: Heights, metres: float) -> Heights:
    """Replace the few samples a radar void left far above or below all their neighbours."""
    limit = max(150.0, 3 * metres)
    fixed = array("f", heights.values)
    around = [(x, y) for x in (-3, 0, 3) for y in (-3, 0, 3) if x or y]
    for y in range(heights.height):
        for x in range(heights.width):
            value = heights.at(x, y)
            if (
                abs(value - heights.at(x - 3, y)) <= limit
                or abs(value - heights.at(x + 3, y)) <= limit
            ):
                continue
            near = sorted(heights.at(x + i, y + j) for i, j in around)
            if not near[0] - limit <= value <= near[-1] + limit:
                fixed[y * heights.width + x] = (near[3] + near[4]) / 2
    return Heights(heights.width, heights.height, fixed)


def _colour(metres: float) -> tuple[float, float, float]:
    if metres <= RAMP[0][0]:
        return RAMP[0][1]
    for (low, a), (high, b) in pairwise(RAMP):
        if metres < high:
            k = (metres - low) / (high - low)
            return a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k
    return RAMP[-1][1]


def relief(heights: Heights, metres: float, exaggeration: float) -> bytes:
    """A shaded colour map, one pixel per elevation sample, lit from the north-west."""
    width, height, values = heights.width, heights.height, heights.values
    out = bytearray(width * height * 3)
    sun = (-0.5, -0.5, 0.7071)
    scale = exaggeration / (2 * metres)
    for y in range(height):
        up, down = max(y - 1, 0) * width, min(y + 1, height - 1) * width
        row = y * width
        for x in range(width):
            dx = (values[row + min(x + 1, width - 1)] - values[row + max(x - 1, 0)]) * scale
            dy = (values[down + x] - values[up + x]) * scale
            light = (-dx * sun[0] - dy * sun[1] + sun[2]) / math.sqrt(dx * dx + dy * dy + 1)
            shade = 0.45 + 0.78 * max(0.0, light)
            spot = (row + x) * 3
            for i, part in enumerate(_colour(values[row + x])):
                out[spot + i] = min(255, int(part * shade))
    image = Image.frombytes("RGB", (width, height), bytes(out))
    body = io.BytesIO()
    image.save(body, format="PNG", optimize=True)
    return body.getvalue()


def model(area: Area, heights: Heights, picture: bytes) -> bytes:
    """A solid block of terrain as a GLB: the measured surface, its cut sides and a flat base."""
    width, height = heights.width, heights.height
    step = max(width, height) / GRID
    columns, rows = max(2, round(width / step)) + 1, max(2, round(height / step)) + 1
    unit = SIZE / (max(width, height) * area.metres())  # model units per metre
    lift = unit * area.exaggeration
    half_x, half_z = width * area.metres() * unit / 2, height * area.metres() * unit / 2
    low = min(heights.values)
    base = -0.06 * SIZE
    xs = [round(c * (width - 1) / (columns - 1)) for c in range(columns)]
    ys = [round(r * (height - 1) / (rows - 1)) for r in range(rows)]
    grid = [[(heights.at(x, y) - low) * lift for x in xs] for y in ys]
    points, normals, uvs = array("f"), array("f"), array("f")
    index = array("I")

    def place(c: int, r: int) -> tuple[float, float]:
        return -half_x + 2 * half_x * c / (columns - 1), -half_z + 2 * half_z * r / (rows - 1)

    span_x, span_z = 2 * half_x / (columns - 1), 2 * half_z / (rows - 1)
    for r in range(rows):
        for c in range(columns):
            x, z = place(c, r)
            points.extend((x, grid[r][c], z))
            left, right = max(c - 1, 0), min(c + 1, columns - 1)
            above, below = max(r - 1, 0), min(r + 1, rows - 1)
            nx = -(grid[r][right] - grid[r][left]) / ((right - left) * span_x)
            nz = -(grid[below][c] - grid[above][c]) / ((below - above) * span_z)
            size = math.sqrt(nx * nx + 1 + nz * nz)
            normals.extend((nx / size, 1 / size, nz / size))
            uvs.extend((c / (columns - 1), r / (rows - 1)))
    for r in range(rows - 1):
        for c in range(columns - 1):
            a = r * columns + c
            index.extend((a, a + columns, a + 1, a + 1, a + columns, a + columns + 1))
    surface = len(index)

    def wall(cells: list[tuple[int, int]], normal: tuple[float, float, float]) -> None:
        start = len(points) // 3
        for c, r in cells:
            x, z = place(c, r)
            points.extend((x, grid[r][c], z, x, base, z))
            normals.extend(normal * 2)
            uvs.extend((0, 0, 0, 0))
        for i in range(len(cells) - 1):
            a = start + i * 2
            index.extend((a, a + 1, a + 2, a + 2, a + 1, a + 3))

    wall([(c, rows - 1) for c in range(columns)], (0, 0, 1))
    wall([(c, 0) for c in reversed(range(columns))], (0, 0, -1))
    wall([(columns - 1, r) for r in reversed(range(rows))], (1, 0, 0))
    wall([(0, r) for r in range(rows)], (-1, 0, 0))
    start = len(points) // 3
    for x, z in ((-half_x, -half_z), (half_x, -half_z), (half_x, half_z), (-half_x, half_z)):
        points.extend((x, base, z))
        normals.extend((0, -1, 0))
        uvs.extend((0, 0))
    index.extend((start, start + 1, start + 2, start, start + 2, start + 3))
    writer = solids.Writer("terrain")
    attributes = {
        "POSITION": writer.accessor(points, "VEC3", bounds=True),
        "NORMAL": writer.accessor(normals, "VEC3"),
        "TEXCOORD_0": writer.accessor(uvs, "VEC2"),
    }
    # The surface and the cut share their vertices: the block has no seam along its edge.
    for material, part in enumerate((index[:surface], index[surface:])):
        writer.primitives.append(
            {"attributes": attributes, "indices": writer.accessor(part, "SCALAR"),
             "material": material}
        )  # fmt: skip
    writer.materials = [
        {"name": "surface", "pbrMetallicRoughness": {
            "baseColorTexture": {"index": 0}, "metallicFactor": 0, "roughnessFactor": 1}},
        {"name": "cut", **solids.paint(SIDE)},
    ]  # fmt: skip
    writer.extra = {
        "textures": [{"source": 0, "sampler": 0}],
        "samplers": [{"wrapS": 33071, "wrapT": 33071}],
        "images": [{"bufferView": writer.view(picture), "mimeType": "image/png"}],
    }
    return writer.finish()


def build(area: Area, expected: str, fetch: Callable[[str], bytes]) -> tuple[bytes, bytes]:
    """The GLB and the relief map of an area, from tiles that must match ``expected``."""
    tiles = [fetch(url) for url in area.urls()]
    if digest(tiles) != expected:
        raise ValueError("terrain.source_changed: the elevation tiles are not the reviewed ones")
    heights = read(area, tiles)
    picture = relief(heights, area.metres(), area.exaggeration)
    return model(area, heights, picture), picture
