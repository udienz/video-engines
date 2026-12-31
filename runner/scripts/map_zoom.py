"""Map zoom clip: a camera move from a wide region down to one place, built from open data only.

Sources, all usable commercially with credit (see ``credits``):

* Sentinel-2 L2A true colour (10 m) from the public ``sentinel-cogs`` bucket, drawn over the relief;
* Copernicus DEM GLO-30 (30 m) for relief near the place;
* Terrarium elevation tiles (land relief and sea depth) for the wide levels.

No key, no account, no Google. The render is deterministic for one ``Site``, one scene date and one
cache. A failure raises ``MapZoomError`` with a stable ``reason``; the caller shows the scene's
picture instead, so a missing map never holds a video.

The heavy libraries (numpy, rasterio, OpenCV, Pillow) are imported on first use, so the module loads
on a worker image without them and ``available`` says whether a render can run.
"""

from __future__ import annotations

import logging
import math
import os
import re
import subprocess
import tempfile
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from importlib import import_module
from pathlib import Path
from typing import Any

log = logging.getLogger("map_zoom")

WORLD = 40075016.6856  # circumference in Web Mercator metres
LEVELS = tuple(range(5, 15))  # map levels used for the zoom; 256 px tiles
COG_BUCKET = "https://sentinel-cogs.s3.us-west-2.amazonaws.com"
COPERNICUS = "https://copernicus-dem-30m.s3.amazonaws.com"
TERRARIUM = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium"
MAX_CLOUD = 0.005  # share of cloud, shadow or cirrus pixels around the place that is accepted
SEARCH_MONTHS = 14  # how far back a clear scene is looked for
LAND_RAMP = (
    (0, (62, 104, 58)),
    (150, (112, 140, 72)),
    (500, (170, 160, 98)),
    (1200, (150, 112, 74)),
    (2200, (120, 92, 80)),
    (3200, (200, 190, 180)),
    (4500, (250, 250, 250)),
)
SEA_RAMP = (
    (-7000, (14, 36, 84)),
    (-3000, (24, 66, 120)),
    (-500, (44, 112, 160)),
    (0, (84, 160, 190)),
)


class MapZoomError(Exception):
    """A map could not be made. ``reason`` is a stable code for logs and the scene note."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


@dataclass(frozen=True)
class Site:
    """The place to zoom to and what to say about it."""

    lon: float
    lat: float
    labels: tuple[str, str, str] = ("", "", "")  # shown at the wide, middle and close stage
    start_km: float = 5200.0  # picture width at the start
    end_km: float = 11.0  # picture width at the end
    start_lon: float | None = None  # centre of the first picture; defaults to the place
    start_lat: float | None = None


@dataclass(frozen=True)
class Look:
    width: int = 1080
    height: int = 1920
    fps: int = 30
    seconds: float = 9.0
    label_y: float = 0.81  # fraction of the height where the label sits
    credit_y: float = 0.97


@dataclass
class Scene:
    """The satellite scene chosen for the place."""

    scene_id: str  # for example S2A_49MGM_20250923_0_L2A
    tci_url: str
    cloud: float
    on: date = field(default_factory=date.today)


# ---- pure geometry -----------------------------------------------------------------------------


def utm_zone(lon: float) -> int:
    return int((lon + 180) // 6) % 60 + 1


def utm_xy(lon: float, lat: float, zone: int | None = None) -> tuple[float, float]:
    """WGS84 UTM easting and northing in metres (Krueger series, millimetre accurate here)."""
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    n = f / (2 - f)
    big_a = a / (1 + n) * (1 + n**2 / 4 + n**4 / 64)
    alpha = (n / 2 - 2 * n**2 / 3 + 5 * n**3 / 16, 13 * n**2 / 48 - 3 * n**3 / 5, 61 * n**3 / 240)
    lam = math.radians(lon - ((zone or utm_zone(lon)) * 6 - 183))
    phi = math.radians(lat)
    e = math.sqrt(f * (2 - f))
    t = math.sinh(math.atanh(math.sin(phi)) - e * math.atanh(e * math.sin(phi)))
    xi = math.atan2(t, math.cos(lam))
    eta = math.atanh(math.sin(lam) / math.hypot(t, math.cos(lam)))
    x = eta + sum(
        alpha[j] * math.cos(2 * (j + 1) * xi) * math.sinh(2 * (j + 1) * eta) for j in range(3)
    )
    y = xi + sum(
        alpha[j] * math.sin(2 * (j + 1) * xi) * math.cosh(2 * (j + 1) * eta) for j in range(3)
    )
    easting = 500000 + k0 * big_a * x
    northing = k0 * big_a * y + (10000000 if lat < 0 else 0)
    return easting, northing


def mgrs_tile(lon: float, lat: float) -> tuple[int, str, str]:
    """Sentinel-2 tile of a place: UTM zone, latitude band and the two-letter 100 km square."""
    bands = "CDEFGHJKLMNPQRSTUVWX"
    band = bands[min(max(int((lat + 80) // 8), 0), 19)]
    zone = utm_zone(lon)
    easting, northing = utm_xy(lon, lat)
    columns = ("ABCDEFGH", "JKLMNPQR", "STUVWXYZ")[(zone - 1) % 3]
    rows = "ABCDEFGHJKLMNPQRSTUV"
    column = columns[int(easting // 100000) - 1]
    row = rows[(int(northing // 100000) + (5 if zone % 2 == 0 else 0)) % 20]
    return zone, band, column + row


def world_xy(lon: float, lat: float) -> tuple[float, float]:
    """Longitude and latitude as fractions of the Web Mercator world, 0 to 1."""
    x = (lon + 180) / 360
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2
    return x, y


def world_ll(x: float, y: float) -> tuple[float, float]:
    return x * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y))))


def ease(t: float) -> float:
    return t * t * t * (t * (6 * t - 15) + 10)


class Camera:
    """Fly-to move: the offset of the place shrinks with the width, so the picture ends on it."""

    def __init__(self, site: Site, look: Look) -> None:
        self.look = look
        self.frames = max(2, round(look.fps * look.seconds))
        self.px, self.py = world_xy(site.lon, site.lat)
        sx, sy = world_xy(
            site.start_lon if site.start_lon is not None else site.lon,
            site.start_lat if site.start_lat is not None else site.lat,
        )
        self.sx, self.sy = sx, sy
        scale = WORLD * math.cos(math.radians(site.lat))
        self.w0 = site.start_km * 1000 / scale
        self.w1 = site.end_km * 1000 / scale

    def at(self, frame: int) -> tuple[float, float, float]:
        """Centre x, centre y and picture width in world units."""
        t = ease(frame / (self.frames - 1))
        width = math.exp(math.log(self.w0) * (1 - t) + math.log(self.w1) * t)
        k = width / self.w0
        return self.px + (self.sx - self.px) * k, self.py + (self.sy - self.py) * k, width

    def need(self, width: float) -> float:
        """Map level at which one source pixel is one picture pixel."""
        return math.log2((self.look.width / width) / 256)

    def bracket(self, width: float) -> tuple[int, float]:
        n = self.need(width)
        lo = int(min(max(math.floor(n), LEVELS[0]), LEVELS[-1] - 1))
        return lo, min(max(n - lo, 0.0), 1.0)

    def regions(self) -> dict[int, tuple[float, float, float, float]]:
        """For each level, the world box that every frame using it needs."""
        out: dict[int, tuple[float, float, float, float]] = {}
        for frame in range(self.frames):
            cx, cy, width = self.at(frame)
            lo, _ = self.bracket(width)
            half_w, half_h = width / 2 * 1.08, width / 2 * self.look.height / self.look.width * 1.08
            box = (cx - half_w, cy - half_h, cx + half_w, cy + half_h)
            for level in (lo, lo + 1):
                old = out.get(level)
                out[level] = (
                    box
                    if old is None
                    else (
                        min(old[0], box[0]),
                        min(old[1], box[1]),
                        max(old[2], box[2]),
                        max(old[3], box[3]),
                    )
                )
        return out


# ---- credits and scene choice ------------------------------------------------------------------


def credits(scene: Scene | None) -> list[str]:
    """Credit lines for the picture and the video description."""
    # The licence of the Copernicus DEM words the notice for modified data and asks for the disclaimer;
    # the terrain tiles ask for each provider's line, listed in full at the address.
    lines = [
        "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space "
        "GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.",
        "The organisations in charge of the Copernicus programme by law or by delegation do not incur "
        "any liability for any use of the Copernicus WorldDEM-30.",
        "Terrain tiles: SRTM and GMTED2010 data courtesy of the U.S. Geological Survey; ETOPO1 data "
        "U.S. National Oceanic and Atmospheric Administration. All sources: "
        "https://github.com/tilezen/joerd/blob/master/docs/attribution.md",
    ]
    if scene is not None:
        lines.insert(0, f"Contains modified Copernicus Sentinel data {scene.on.year}.")
    return lines


def short_credit(scene: Scene | None) -> str:
    sentinel = f"Copernicus Sentinel-2 ({scene.on.year}), " if scene else ""
    return f"{sentinel}Copernicus DEM GLO-30, Terrarium (SRTM, ETOPO1)"


def _get(url: str, timeout: float = 30.0) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 (fixed https hosts)
        data: bytes = response.read()
    return data


def list_scene_ids(tile: tuple[int, str, str], year: int, month: int) -> list[str]:
    zone, band, square = tile
    prefix = f"sentinel-s2-l2a-cogs/{zone}/{band}/{square}/{year}/{month}/"
    body = _get(f"{COG_BUCKET}/?list-type=2&prefix={prefix}&delimiter=/").decode()
    return sorted(set(re.findall(r"/(S2\w+_L2A)/", body)))


def scene_url(tile: tuple[int, str, str], scene_id: str, name: str) -> str:
    zone, band, square = tile
    year, month = scene_id.split("_")[2][:4], str(int(scene_id.split("_")[2][4:6]))
    return (
        f"{COG_BUCKET}/sentinel-s2-l2a-cogs/{zone}/{band}/{square}/{year}/{month}/{scene_id}/{name}"
    )


def candidate_tiles(site: Site) -> list[tuple[int, str, str]]:
    """The tile of the place first, then the tiles within 7 km of it.

    A place near the edge of a tile (or of a UTM zone) has an incomplete window in that tile, and
    the neighbour holds the whole window. Tiles overlap by about 10 km, so one of them is complete.
    """
    dlat = 7000 / 111320
    dlon = dlat / max(math.cos(math.radians(site.lat)), 0.2)
    spots = [(0, 0), (dlon, 0), (-dlon, 0), (0, dlat), (0, -dlat)]
    return list(
        dict.fromkeys(mgrs_tile(site.lon + a, min(max(site.lat + b, -80), 80)) for a, b in spots)
    )


def pick_scene(
    site: Site,
    today: date | None = None,
    *,
    lister: Callable[[tuple[int, str, str], int, int], list[str]] = list_scene_ids,
    probe: Callable[[tuple[int, str, str], str, Site], tuple[float, float]] | None = None,
) -> Scene:
    """The newest scene with full data around the place and at most ``MAX_CLOUD`` cloud.

    ``probe(tile, scene_id, site)`` returns (valid share of 12 km, cloud share of 40 km); the default
    reads the scene classification band. A scene that does not cover the place has a valid share
    near 0. Raises ``map.no_scene`` when none qualifies and ``map.data_unavailable`` when every
    probe failed to read, which is a network or library problem and not a place without imagery.
    """
    today = today or date.today()
    check = probe or _probe_scl
    best: tuple[float, str, date, tuple[int, str, str]] | None = None
    probed = failed = 0
    year, month = today.year, today.month
    for _ in range(SEARCH_MONTHS):
        for tile in candidate_tiles(site):
            try:
                ids = lister(tile, year, month)
            except OSError as exc:
                raise MapZoomError("map.scene_list_failed", str(exc)) from exc
            for scene_id in reversed(ids):
                probed += 1
                try:
                    valid, cloud = check(tile, scene_id, site)
                except MapZoomError:
                    failed += 1
                    continue
                if valid < 0.99:
                    continue
                stamp = scene_id.split("_")[2]
                day = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8]))
                if best is None or (cloud, -day.toordinal()) < (best[0], -best[2].toordinal()):
                    best = (cloud, scene_id, day, tile)
        if best is not None and best[0] <= MAX_CLOUD:
            break
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    if best is None:
        if probed and failed == probed:
            raise MapZoomError("map.data_unavailable", f"all {probed} scene checks failed to read")
        raise MapZoomError("map.no_scene", "no Sentinel-2 scene covers the place with full data")
    return Scene(best[1], scene_url(best[3], best[1], "TCI.tif"), best[0], best[2])


def _probe_scl(tile: tuple[int, str, str], scene_id: str, site: Site) -> tuple[float, float]:
    """(valid share of 12 km, cloud share of 40 km) from the scene classification band."""
    np = import_module("numpy")
    rasterio = import_module("rasterio")
    windows = import_module("rasterio.windows")
    easting, northing = utm_xy(site.lon, site.lat, tile[0])
    try:
        with rasterio.open("/vsicurl/" + scene_url(tile, scene_id, "SCL.tif")) as src:
            row, col = src.index(easting, northing)
            # 40 km around the place, read at 80 m: the wide stages of the zoom show all of it
            data = src.read(
                1,
                window=windows.Window(col - 1000, row - 1000, 2000, 2000),
                out_shape=(500, 500),
                boundless=True,
                fill_value=0,
            )
    except Exception as exc:
        log.warning("map.scl_unreadable %s %s: %s", scene_id, type(exc).__name__, exc)
        raise MapZoomError("map.data_unavailable", f"{type(exc).__name__}: {exc}") from exc
    valid = float(
        (data[175:325, 175:325] > 0).mean()
    )  # the 12 km nearest the place must be complete
    seen = data > 0
    cloud = float((np.isin(data, (3, 8, 9, 10)) & seen).sum() / max(int(seen.sum()), 1))
    return valid, cloud


# ---- layers ------------------------------------------------------------------------------------


def available() -> bool:
    """True when the libraries a render needs can be imported."""
    try:
        for name in ("numpy", "rasterio", "cv2", "PIL"):
            import_module(name)
    except ImportError:
        return False
    return True


def _terrarium_tile(cache: Path, z: int, x: int, y: int) -> Any:
    np = import_module("numpy")
    image = import_module("PIL.Image")
    path = cache / f"t{z}_{x}_{y}.png"
    if not path.exists():
        path.write_bytes(_get(f"{TERRARIUM}/{z}/{x}/{y}.png", 60))
    rgb = np.asarray(image.open(path).convert("RGB")).astype(np.float32)
    return rgb[..., 0] * 256 + rgb[..., 1] + rgb[..., 2] / 256 - 32768


def _terrarium(cache: Path, level: int, x0: int, y0: int, w: int, h: int) -> Any:
    np = import_module("numpy")
    out = np.full((h, w), np.nan, np.float32)
    n = 2**level
    jobs = [
        (tx, ty)
        for tx in range(x0 // 256, (x0 + w - 1) // 256 + 1)
        for ty in range(y0 // 256, (y0 + h - 1) // 256 + 1)
        if 0 <= tx < n and 0 <= ty < n
    ]
    with ThreadPoolExecutor(8) as pool:
        tiles = list(pool.map(lambda j: _terrarium_tile(cache, level, *j), jobs))
    for (tx, ty), data in zip(jobs, tiles, strict=True):
        sx, sy = tx * 256 - x0, ty * 256 - y0
        ax, ay, bx, by = max(sx, 0), max(sy, 0), min(sx + 256, w), min(sy + 256, h)
        out[ay:by, ax:bx] = data[ay - sy : by - sy, ax - sx : bx - sx]
    return out


def _copernicus(
    res: float, x0: int, y0: int, w: int, h: int, lonlat: tuple[float, float, float, float]
) -> Any:
    np = import_module("numpy")
    rasterio = import_module("rasterio")
    warp = import_module("rasterio.warp")
    transform = import_module("rasterio.transform").from_origin(
        x0 * res - WORLD / 2, WORLD / 2 - y0 * res, res, res
    )
    out = np.full((h, w), np.nan, np.float32)
    lon0, lat0, lon1, lat1 = lonlat
    for lat in range(math.floor(lat0), math.floor(lat1) + 1):
        for lon in range(math.floor(lon0), math.floor(lon1) + 1):
            ns, ew = ("S" if lat < 0 else "N"), ("W" if lon < 0 else "E")
            name = f"Copernicus_DSM_COG_10_{ns}{abs(lat):02d}_00_{ew}{abs(lon):03d}_00_DEM"
            try:
                src = rasterio.open(f"/vsicurl/{COPERNICUS}/{name}/{name}.tif")
            except rasterio.errors.RasterioIOError:
                continue  # no tile over open sea
            with src:
                part = np.full((h, w), np.nan, np.float32)
                warp.reproject(
                    rasterio.band(src, 1),
                    part,
                    dst_transform=transform,
                    dst_crs="EPSG:3857",
                    resampling=warp.Resampling.bilinear,
                    dst_nodata=np.nan,
                )
                keep = ~np.isnan(part)
                out[keep] = part[keep]
    return out


def _satellite(scene: Scene, res: float, x0: int, y0: int, w: int, h: int) -> tuple[Any, Any]:
    np = import_module("numpy")
    cv2 = import_module("cv2")
    rasterio = import_module("rasterio")
    warp = import_module("rasterio.warp")
    transform = import_module("rasterio.transform").from_origin(
        x0 * res - WORLD / 2, WORLD / 2 - y0 * res, res, res
    )
    out = np.zeros((3, h, w), np.uint8)
    with rasterio.open("/vsicurl/" + scene.tci_url) as src:
        warp.reproject(
            rasterio.band(src, [1, 2, 3]),
            out,
            dst_transform=transform,
            dst_crs="EPSG:3857",
            resampling=warp.Resampling.bilinear,
            src_nodata=0,
            dst_nodata=0,
        )
    img = np.moveaxis(out, 0, -1).astype(np.float32) / 255
    alpha = (img.sum(-1) > 0).astype(np.float32)
    alpha = cv2.GaussianBlur(
        cv2.erode(alpha, np.ones((41, 41), np.uint8)), (0, 0), 25
    )  # soft edge at the scene border
    return img, alpha


def _ramp(z: Any, points: tuple[tuple[int, tuple[int, int, int]], ...]) -> Any:
    np = import_module("numpy")
    xs = [p[0] for p in points]
    return np.stack([np.interp(z, xs, [p[1][c] for p in points]) for c in range(3)], -1) / 255


def _mosaic(
    level: int, box: tuple[float, float, float, float], scene: Scene | None, cache: Path
) -> tuple[Any, tuple[int, int]]:
    """Shaded relief (and satellite colour near the place) for one level, in Web Mercator pixels."""
    np = import_module("numpy")
    cv2 = import_module("cv2")
    size = 256 * 2**level
    x0, y0 = int(box[0] * size), int(box[1] * size)
    w, h = int((box[2] - box[0]) * size) + 2, int((box[3] - box[1]) * size) + 2
    res = WORLD / size
    if level <= 9:
        z = _terrarium(cache, level, x0, y0, w, h)
    else:
        west, north = world_ll(box[0], box[1])
        east, south = world_ll(box[2], box[3])
        z = _copernicus(res, x0, y0, w, h, (west, south, east, north))
    if level >= 8:
        # Above level 7 Terrarium and Copernicus show coastal water as zero, and Copernicus has no
        # tile over open sea. Take the sea floor from level 7 wherever the surface is at sea level
        # or missing, so there is no flat patch or seam.
        deep = _terrarium(
            cache,
            7,
            int(box[0] * 256 * 128),
            int(box[1] * 256 * 128),
            int((box[2] - box[0]) * 256 * 128) + 2,
            int((box[3] - box[1]) * 256 * 128) + 2,
        )
        deep = cv2.resize(np.nan_to_num(deep), (w, h), interpolation=cv2.INTER_CUBIC)
        sea = np.isnan(z) | ((z <= 0.5) & (deep <= 1))
        z = np.where(sea, np.minimum(deep, -1), z)
    z = np.nan_to_num(z)
    lat = np.array([world_ll(0, (y0 + j) / size)[1] for j in range(h)])
    step = (res * np.cos(np.radians(lat)))[:, None]
    exaggeration = 4.0 if level <= 7 else 2.5 if level <= 11 else 1.6
    gy, gx = (
        np.gradient(z * exaggeration, axis=0) / step,
        np.gradient(z * exaggeration, axis=1) / step,
    )
    azimuth, altitude = math.radians(315), math.radians(42)
    slope, aspect = np.arctan(np.hypot(gx, gy)), np.arctan2(gy, -gx)
    shade = np.clip(
        math.sin(altitude) * np.cos(slope)
        + math.cos(altitude) * np.sin(slope) * np.cos(azimuth - aspect),
        0,
        1,
    )
    land = (z >= 0)[..., None]
    colour = np.where(land, _ramp(np.maximum(z, 0), LAND_RAMP), _ramp(np.minimum(z, 0), SEA_RAMP))
    colour = (
        colour
        * (0.55 + 0.75 * shade[..., None])
        * np.where(land, 1.0, 0.9 + 0.1 * shade[..., None])
    )
    if level >= 12 and scene is not None:
        img, alpha = _satellite(scene, res, x0, y0, w, h)
        alpha = alpha[..., None]
        colour = colour * (1 - alpha) + img * (0.55 + 0.8 * shade[..., None]) * 1.05 * alpha
    return np.clip(colour, 0, 1).astype(np.float32), (x0, y0)


# ---- render ------------------------------------------------------------------------------------


def _font(size: int, bold: bool = True) -> Any:
    font = import_module("PIL.ImageFont")
    return font.truetype(
        f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if bold else ''}.ttf", size
    )


def _caption(frame: Any, index: int, total: int, site: Site, look: Look, credit: str) -> Any:
    np = import_module("numpy")
    pil = import_module("PIL.Image")
    draw = import_module("PIL.ImageDraw")
    image = pil.fromarray((frame * 255).astype(np.uint8))
    pen = draw.Draw(image, "RGBA")
    t = index / (total - 1)
    for text, (a, b) in zip(site.labels, ((0.0, 0.30), (0.30, 0.62), (0.62, 1.01)), strict=True):
        fade = float(np.clip(min((t - a) / 0.04, (b - t) / 0.04), 0, 1))
        if text and fade > 0:
            pen.text(
                (look.width // 2, int(look.height * look.label_y)),
                text,
                font=_font(round(look.width * 0.08)),
                fill=(255, 255, 255, int(255 * fade)),
                anchor="mm",
                stroke_width=5,
                stroke_fill=(0, 0, 0, int(200 * fade)),
            )
    pen.text(
        (look.width // 2, int(look.height * look.credit_y)),
        credit,
        font=_font(round(look.width * 0.02), False),
        fill=(255, 255, 255, 230),
        anchor="mm",
        stroke_width=3,
        stroke_fill=(0, 0, 0, 200),
    )
    return np.asarray(image)


def render(
    site: Site,
    out: Path,
    *,
    look: Look | None = None,
    scene: Scene | None = None,
    cache: Path | None = None,
    check: Callable[[], None] | None = None,
) -> Scene | None:
    """Write the zoom clip (H.264, no audio) to ``out`` and return the scene that was used.

    ``check`` is called between steps and may raise to cancel the task. ``scene`` is picked
    automatically when it is not given. A place no Sentinel-2 tile covers (open sea, polar ice)
    gets a relief-only zoom and ``None`` is returned: the map still shows where the place is.
    """
    if not available():
        raise MapZoomError(
            "map.libraries_missing", "numpy, rasterio, opencv and Pillow are required"
        )
    np = import_module("numpy")
    cv2 = import_module("cv2")
    look = look or Look()
    cache = cache or Path(
        os.environ.get("VE_MAP_CACHE", str(Path(tempfile.gettempdir()) / "ve-map-cache"))
    )
    cache.mkdir(parents=True, exist_ok=True)
    try:
        if scene is None:
            try:
                scene = pick_scene(site)
            except MapZoomError as exc:
                if exc.reason != "map.no_scene":
                    raise
                log.info("map.relief_only: %s", exc)
        camera = Camera(site, look)
        mosaics = {}
        for level, box in sorted(camera.regions().items()):
            if check:
                check()
            mosaics[level] = _mosaic(level, box, scene, cache)
    except MapZoomError:
        raise
    except Exception as exc:
        raise MapZoomError("map.data_unavailable", f"{type(exc).__name__}: {exc}") from exc
    credit = short_credit(scene)
    command = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{look.width}x{look.height}",
        "-r",
        str(look.fps),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "17",
        "-preset",
        "medium",
        "-movflags",
        "+faststart",
        str(out),
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE)  # noqa: S603
    if process.stdin is None:
        raise MapZoomError("map.encode_failed", "ffmpeg has no input")
    try:
        for index in range(camera.frames):
            if check and index % 30 == 0:
                check()
            cx, cy, width = camera.at(index)
            lo, weight = camera.bracket(width)
            layers = []
            for level in (lo, lo + 1):
                image, (x0, y0) = mosaics[level]
                size = 256 * 2**level
                ratio = (look.width / width) / size
                matrix = np.array(
                    [
                        [ratio, 0, look.width / 2 - (cx * size - x0) * ratio],
                        [0, ratio, look.height / 2 - (cy * size - y0) * ratio],
                    ],
                    np.float32,
                )
                flags = cv2.INTER_LINEAR if ratio >= 1 else cv2.INTER_AREA
                layers.append(cv2.warpAffine(image, matrix, (look.width, look.height), flags=flags))
            frame = layers[0] * (1 - weight) + layers[1] * weight
            process.stdin.write(_caption(frame, index, camera.frames, site, look, credit).tobytes())
    finally:
        process.stdin.close()
        code = process.wait()
    if code != 0:
        raise MapZoomError("map.encode_failed", f"ffmpeg exited with {code}")
    return scene
