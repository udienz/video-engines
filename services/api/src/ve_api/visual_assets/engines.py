"""The pinned engines beside Sculta: RootCause, Hullyeah, BoneDry, Jolteon and Clipen.

Each call is one bounded process (``prlimit``, a timeout, an empty environment) in its own
directory. The image build pins what goes in: release archives by SHA-256, and the two engines
without a release by source commit (``infrastructure/docker/python-service.Dockerfile``).

* RootCause builds plants and rocks from a recipe.
* Hullyeah shrinks a model that is over the render contract and bakes its textures onto it.
* BoneDry gives a model with named parts a looping motion clip.
* Jolteon renders a finished model: the preview the look judges, and the still a scene may show.
* Clipen draws a vector illustration from a script.

Sculta keeps its own wrapper (``studio/sculta.py``), which also serves manual uploads.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageStat

from ve_api.studio.sculta import BuildError
from ve_contracts import choreography
from ve_contracts.model import MAX_TRIANGLES

# Where the runtime image keeps the binaries; VE_ENGINES_HOME points elsewhere.
HOME = "/opt/video-engines/engines"
VERSIONS = {
    "rootcause": "3c993c50bb1a",
    "hullyeah": "0.4.0",
    "bonedry": "0.2.0",
    "jolteon": "69f0825a118a",
    "clipen": "0.6.0",
}
LICENSES = {"rootcause": "MIT", "hullyeah": "MIT", "bonedry": "MIT", "jolteon": "MIT",
            "clipen": "MIT"}  # fmt: skip
MAX_OUTPUT_BYTES = 100 * 1024 * 1024
MEMORY_BYTES = 1536 * 1024 * 1024
MAX_ERROR_CHARS = 1500
# Below the contract, so a later step that adds a few triangles stays inside it.
FIT_TRIANGLES = 45_000
# Larger models are scaled down for the render only.
MAX_RENDER_SPAN = 20.0
# How much the colours of an object may change when it is shrunk, of 255 (``appearance_change``).
# The baked mountain measured 5; the same one with its texture lost measured 36.
MAX_APPEARANCE_CHANGE = 15.0
POSES = 4  # moments of a clip that are looked at


def binary(name: str) -> Path:
    path = Path(os.environ.get("VE_ENGINES_HOME") or HOME) / name
    if not path.is_file() or not os.access(path, os.X_OK):
        raise BuildError("engine.unavailable", f"{name} is not installed")
    return path


def installed(name: str) -> bool:
    try:
        return bool(binary(name))
    except BuildError:
        return False


def digest(name: str) -> str:
    return hashlib.sha256(binary(name).read_bytes()).hexdigest()


def run(name: str, arguments: list[str], folder: str, seconds: int, nice: int = 0) -> str:
    """One engine process. Returns what it printed; a failure carries the end of that."""
    command = [
        *(["/usr/bin/nice", "-n", str(nice)] if nice else []),
        "/usr/bin/prlimit",
        f"--cpu={seconds * 4}",
        f"--as={MEMORY_BYTES}",
        f"--fsize={MAX_OUTPUT_BYTES}",
        "--core=0",
        "--",
        str(binary(name)),
        *arguments,
    ]
    try:
        result = subprocess.run(  # noqa: S603
            command,
            cwd=folder,
            timeout=seconds,
            env={},
            capture_output=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise BuildError(f"{name}.timeout", "it takes too long; simplify it") from None
    except OSError:
        raise BuildError("engine.unavailable", f"{name} could not be started") from None
    printed = (result.stdout + b"\n" + result.stderr).decode("utf-8", "replace")
    if result.returncode:
        raise BuildError(f"{name}.invalid_recipe", printed.strip()[-MAX_ERROR_CHARS:])
    return printed


def reference(name: str) -> str:
    """The language reference of the installed release, for the model that writes a script."""
    with tempfile.TemporaryDirectory() as folder:
        return run(name, ["spec"], folder, 30).strip()


def _read(folder: str, name: str, code: str) -> bytes:
    try:
        return (Path(folder) / name).read_bytes()
    except OSError:
        raise BuildError(code, "no output was written") from None


# --- GLB ----------------------------------------------------------------------------------------


def parse(data: bytes) -> tuple[dict[str, Any], bytes]:
    try:
        length = struct.unpack_from("<I", data, 12)[0]
        return json.loads(data[20 : 20 + length]), data[28 + length :]
    except (struct.error, ValueError):
        raise BuildError("model.invalid", "not a GLB") from None


def pack(doc: dict[str, Any], binary_chunk: bytes) -> bytes:
    head = json.dumps(doc, separators=(",", ":")).encode()
    head += b" " * (-len(head) % 4)
    body = binary_chunk + b"\0" * (-len(binary_chunk) % 4)
    total = 28 + len(head) + len(body)
    return b"".join(
        [
            struct.pack("<4sII", b"glTF", 2, total),
            struct.pack("<II", len(head), 0x4E4F534A),
            head,
            struct.pack("<II", len(body), 0x004E4942),
            body,
        ]
    )


def triangles(data: bytes) -> int:
    doc, _ = parse(data)
    totals = []
    for mesh in doc.get("meshes", []):
        count = 0
        for primitive in mesh["primitives"]:
            index = primitive.get("indices", primitive["attributes"]["POSITION"])
            count += doc["accessors"][index]["count"] // 3
        totals.append(count)
    return sum(totals[n["mesh"]] for n in doc.get("nodes", []) if "mesh" in n)


def without_rig(data: bytes) -> bytes:
    """A still model: skins and their weights taken out, shapes and textures kept."""
    doc, chunk = parse(data)
    if "skins" not in doc:
        return data
    del doc["skins"]
    doc.pop("animations", None)
    for node in doc.get("nodes", []):
        node.pop("skin", None)
    primitives = [p for mesh in doc.get("meshes", []) for p in mesh["primitives"]]
    for primitive in primitives:
        for key in [k for k in primitive["attributes"] if k.startswith(("JOINTS", "WEIGHTS"))]:
            del primitive["attributes"][key]
    # Drop what only the rig read, such as the bind matrices, and renumber the rest.
    used = sorted(
        {i for p in primitives for i in p["attributes"].values()}
        | {p["indices"] for p in primitives if "indices" in p}
    )
    new = {old: n for n, old in enumerate(used)}
    doc["accessors"] = [doc["accessors"][i] for i in used]
    for primitive in primitives:
        primitive["attributes"] = {k: new[i] for k, i in primitive["attributes"].items()}
        if "indices" in primitive:
            primitive["indices"] = new[primitive["indices"]]
    return pack(doc, chunk)


def blend_translucent(data: bytes) -> bytes:
    """A material written with an alpha below 1 is drawn see-through, not as a solid colour.

    The engines write the alpha into the colour, and a glTF viewer ignores it unless the material
    says ``BLEND``. Without this a water shell or a glass pane hides what it covers.
    """
    doc, chunk = parse(data)
    changed = False
    for material in doc.get("materials", []):
        colour = material.get("pbrMetallicRoughness", {}).get("baseColorFactor")
        if colour and len(colour) == 4 and colour[3] < 1 and "alphaMode" not in material:
            material["alphaMode"] = "BLEND"
            changed = True
    return pack(doc, chunk) if changed else data


def rootcause(recipe: str) -> bytes:
    """The GLB of a RootCause recipe."""
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "recipe.rcp").write_text(recipe, encoding="utf-8")
        run("rootcause", ["eval", "recipe.rcp", "--out", "glb", "--out-dir", "out"], folder, 300)
        made = sorted((Path(folder) / "out").glob("*.glb"))
        if not made:
            raise BuildError("rootcause.invalid_recipe", "the recipe made no model")
        return without_rig(max(made, key=lambda p: p.stat().st_size).read_bytes())


# --- Triangle budget ----------------------------------------------------------------------------

_WIDTH = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
_COUNT = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
_FORMAT = {5121: "B", 5123: "H", 5125: "I"}


def _foliage(doc: dict[str, Any], primitive: dict[str, Any]) -> bool:
    """Leaf cards: cut-out quads that edge collapse turns into nothing."""
    materials = doc.get("materials", [])
    index = primitive.get("material")
    return index is not None and materials[index].get("alphaMode") in {"MASK", "BLEND"}


def shrink_target(limit: int = MAX_TRIANGLES) -> int:
    """The face count a model over the render budget is shrunk to: 90 percent of the budget.

    At the default 50,000 budget this is ``FIT_TRIANGLES``: a margin below the limit, so a later
    step that adds a few triangles stays inside it.
    """
    return limit * 9 // 10


def fit(data: bytes, *, target: int = FIT_TRIANGLES, seconds: int = 300, nice: int = 0) -> bytes:
    """The same model with fewer triangles: Hullyeah, or card thinning for foliage."""
    doc, _ = parse(data)
    if any(_foliage(doc, p) for m in doc.get("meshes", []) for p in m["primitives"]):
        return thin(data, target)
    pipe = f'm = load("in.glb") | decimate(tris={target})'
    if doc.get("images"):
        # Edge collapse drops the texture coordinates, so the surface gets new ones and the
        # textures of the full model are baked onto it.
        pipe += " | uv_pack(angle=45, margin=0.01) | bake_maps(res=1024)"
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "in.glb").write_bytes(data)
        run(
            "hullyeah",
            ["eval", "--in", "in.glb", "-e", pipe, "--no-strict", "--out", "out.glb"],
            folder,
            seconds,
            nice,
        )
        return _read(folder, "out.glb", "hullyeah.invalid_recipe")


def lost_texture(data: bytes) -> bool:
    """Whether a textured surface has no usable texture coordinates: it shows one flat colour."""
    doc, chunk = parse(data)
    materials = doc.get("materials", [])
    for primitive in (p for m in doc.get("meshes", []) for p in m["primitives"]):
        index = primitive.get("material")
        pbr = materials[index].get("pbrMetallicRoughness", {}) if index is not None else {}
        if "baseColorTexture" not in pbr:
            continue
        number = primitive["attributes"].get("TEXCOORD_0")
        if number is None or len(set(_rows(doc, chunk, number))) < 3:
            return True
    return False


def appearance_change(before: bytes, after: bytes) -> float:
    """How far apart two models look: the mean colour difference (0 to 255) over the object."""
    sheets = []
    for data in (before, after):
        with Image.open(
            io.BytesIO(render(data, width=512, height=512, sheet=True, transparent=True))
        ) as sheet:
            # Premultiplied and small: a moved edge or a finer grain is not another look.
            sheets.append(
                sheet.convert("RGBA").convert("RGBa").resize((64, 64), Image.Resampling.LANCZOS)
            )
    covered = ImageStat.Stat(ImageChops.lighter(*(s.getchannel(3) for s in sheets))).sum[0] / 255
    if not covered:
        raise BuildError("jolteon.invalid_recipe", "the model cannot be seen")
    return sum(ImageStat.Stat(ImageChops.difference(*sheets)).sum[:3]) / 3 / covered


def _rows(doc: dict[str, Any], chunk: bytes, number: int) -> list[bytes]:
    accessor = doc["accessors"][number]
    view = doc["bufferViews"][accessor["bufferView"]]
    width = _WIDTH[accessor["componentType"]] * _COUNT[accessor["type"]]
    stride = view.get("byteStride") or width
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    return [
        chunk[at : at + width] for at in range(start, start + stride * accessor["count"], stride)
    ]


def _shells(indices: tuple[int, ...]) -> list[list[tuple[int, ...]]]:
    """Triangles grouped by the connected piece they belong to."""
    parent: dict[int, int] = {}

    def root(x: int) -> int:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for t in range(0, len(indices), 3):
        first = root(indices[t])
        parent[root(indices[t + 1])] = first
        parent[root(indices[t + 2])] = first
    pieces: dict[int, list[tuple[int, ...]]] = {}
    for t in range(0, len(indices), 3):
        pieces.setdefault(root(indices[t]), []).append(indices[t : t + 3])
    return list(pieces.values())


def _span(shell: list[tuple[int, ...]], points: list[tuple[float, ...]]) -> float:
    used = [points[i] for triangle in shell for i in triangle]
    return sum(((max(axis) - min(axis)) ** 2 for axis in zip(*used, strict=True)), 0.0)


def thin(data: bytes, target: int) -> bytes:
    """A plant within ``target`` triangles without edge collapse.

    Every n-th leaf card is kept and enlarged so the crown stays as full; the smallest twigs go
    first from the wood.
    """
    doc, chunk = parse(data)
    primitives = [p for m in doc["meshes"] for p in m["primitives"]]
    plans = []
    for primitive in primitives:
        accessor = doc["accessors"][primitive["indices"]]
        raw = b"".join(_rows(doc, chunk, primitive["indices"]))
        indices = struct.unpack(f"<{accessor['count']}{_FORMAT[accessor['componentType']]}", raw)
        points = [
            struct.unpack("<3f", r) for r in _rows(doc, chunk, primitive["attributes"]["POSITION"])
        ]
        plans.append((primitive, _shells(indices), points, _foliage(doc, primitive)))
    leaves = sum(len(t) for _, shells, _, leaf in plans if leaf for t in shells)
    wood = sum(len(t) for _, shells, _, leaf in plans if not leaf for t in shells)
    # Wood takes at most half the budget when leaves need the rest.
    wood_budget = max(target - leaves, min(wood, target // 2))
    leaf_budget = target - min(wood, wood_budget)

    body = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []

    def add(payload: bytes, like: dict[str, Any], count: int) -> int:
        views.append({"buffer": 0, "byteOffset": len(body), "byteLength": len(payload)})
        body.extend(payload + b"\0" * (-len(payload) % 4))
        keys = ("componentType", "type", "normalized")
        keep: dict[str, Any] = {k: like[k] for k in keys if k in like}
        accessors.append({**keep, "bufferView": len(views) - 1, "count": count})
        return len(accessors) - 1

    for primitive, shells, points, leaf in plans:
        grow = 1.0
        if leaf and leaves > leaf_budget:
            step = -(-leaves // max(leaf_budget, 1))
            shells = shells[::step]
            grow = min(step**0.5, 2.5)
        elif not leaf and wood > wood_budget:
            kept, total = [], 0
            for shell in sorted(shells, key=lambda s: _span(s, points), reverse=True):
                if total + len(shell) <= wood_budget:
                    kept.append(shell)
                    total += len(shell)
            shells = kept
        order: dict[int, int] = {}
        moved: dict[int, tuple[float, ...]] = {}
        for shell in shells:
            corners = {i for triangle in shell for i in triangle}
            centre = [
                sum(axis) / len(corners) for axis in zip(*(points[i] for i in corners), strict=True)
            ]
            for i in corners:
                moved[i] = tuple(c + (v - c) * grow for v, c in zip(points[i], centre, strict=True))
            for triangle in shell:
                for i in triangle:
                    order.setdefault(i, len(order))
        used = list(order)
        attributes = {}
        for name, number in primitive["attributes"].items():
            like = doc["accessors"][number]
            if name == "POSITION":
                payload = b"".join(struct.pack("<3f", *moved[i]) for i in used)
            else:
                rows = _rows(doc, chunk, number)
                payload = b"".join(rows[i] for i in used)
            attributes[name] = add(payload, like, len(used))
            if name == "POSITION":
                axes = list(zip(*(moved[i] for i in used), strict=True))
                accessors[-1]["min"] = [min(a) for a in axes]
                accessors[-1]["max"] = [max(a) for a in axes]
        flat = [order[i] for shell in shells for triangle in shell for i in triangle]
        primitive["attributes"] = attributes
        primitive["indices"] = add(
            struct.pack(f"<{len(flat)}I", *flat),
            {"componentType": 5125, "type": "SCALAR"},
            len(flat),
        )

    for image in doc.get("images", []):
        view = doc["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        payload = chunk[start : start + view["byteLength"]]
        views.append({"buffer": 0, "byteOffset": len(body), "byteLength": len(payload)})
        body.extend(payload + b"\0" * (-len(payload) % 4))
        image["bufferView"] = len(views) - 1
    doc["accessors"], doc["bufferViews"] = accessors, views
    doc["buffers"] = [{"byteLength": len(body)}]
    return pack(doc, bytes(body))


def within_contract(
    data: bytes, *, seconds: int = 300, nice: int = 0, max_triangles: int = MAX_TRIANGLES
) -> tuple[bytes, dict[str, Any]]:
    """The model as it can be rendered, and how it was shrunk when it was over the budget.

    ``max_triangles`` is the render budget from the managed settings. A model Hullyeah shrank must
    still look like the full one, or it is refused.
    """
    before = triangles(data)
    if before <= max_triangles:
        return data, {}
    doc, _ = parse(data)
    if any(_foliage(doc, p) for m in doc.get("meshes", []) for p in m["primitives"]):
        # Fewer, larger leaves never match pixel by pixel; the look judges the result.
        return fit(data, target=shrink_target(max_triangles)), {
            "optimizer": "leaf_thinning",
            "triangles_before": before,
        }
    smaller = fit(data, target=shrink_target(max_triangles), seconds=seconds, nice=nice)
    advice = f"; build it with at most {max_triangles} triangles and one material per surface"
    if lost_texture(smaller):
        raise BuildError("hullyeah.texture_lost", f"shrinking it lost its textures{advice}")
    change = round(appearance_change(data, smaller), 1)
    if change > MAX_APPEARANCE_CHANGE:
        raise BuildError("hullyeah.appearance_changed", f"shrinking it changed its colours{advice}")
    return smaller, {
        "optimizer": "hullyeah",
        "triangles_before": before,
        "appearance_change": change,
    }


def _floats(doc: dict[str, Any], chunk: bytes, number: int) -> list[tuple[float, ...]]:
    size = _COUNT[doc["accessors"][number]["type"]]
    return [struct.unpack(f"<{size}f", row) for row in _rows(doc, chunk, number)]


def _turn(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, float, float, float]:
    """The rotation ``b`` followed by ``a``, as glTF quaternions."""
    (x, y, z, w), (i, j, k, r) = a, b
    return (
        w * i + x * r + y * k - z * j,
        w * j - x * k + y * r + z * i,
        w * k + x * j - y * i + z * r,
        w * r - x * i - y * j - z * k,
    )


def _paths(doc: dict[str, Any], chunk: bytes) -> dict[str, tuple[float, ...]]:
    """How each named part travels through the first clip. Parts that move as one do so alike."""
    clip = doc["animations"][0]
    tracks: dict[int, dict[str, list[tuple[float, ...]]]] = {}
    for channel in clip["channels"]:
        values = _floats(doc, chunk, clip["samplers"][channel["sampler"]]["output"])
        tracks.setdefault(channel["target"]["node"], {})[channel["target"]["path"]] = values
    found = {}
    for number, track in tracks.items():
        turns = track.get("rotation", [(0, 0, 0, 1)])
        places = track.get("translation", [(0, 0, 0)])
        path: list[float] = []
        for n in range(8):
            q = turns[n * (len(turns) - 1) // 7]
            at = places[n * (len(places) - 1) // 7]
            x, y, z, w = _turn(q, (-turns[0][0], -turns[0][1], -turns[0][2], turns[0][3]))
            sign = -1 if w < 0 else 1
            moved = _turn(_turn((x, y, z, w), (*places[0], 0)), (-x, -y, -z, w))
            path += [sign * v for v in (x, y, z, w)]
            path += [at[axis] - moved[axis] for axis in range(3)]
        found[str(doc["nodes"][number].get("name"))] = tuple(path)
    return found


def places(data: bytes) -> dict[str, list[list[float]]]:
    """Where each part of a Sculta model really is: its lowest and highest x, y and z.

    In the coordinates of the recipe, which has z up where the GLB has y up.
    """
    doc, _ = parse(data)
    found = {}
    for node in doc["nodes"]:
        if "mesh" not in node or not node.get("name"):
            continue
        spots = [
            doc["accessors"][primitive["attributes"]["POSITION"]]
            for primitive in doc["meshes"][node["mesh"]]["primitives"]
        ]
        x, y, z = (min(spot["min"][axis] for spot in spots) for axis in range(3))
        i, j, k = (max(spot["max"][axis] for spot in spots) for axis in range(3))
        found[node["name"]] = [
            [round(v, 2) for v in low_high] for low_high in ((x, -k, y), (i, -z, j))
        ]
    return found


def _length(doc: dict[str, Any], chunk: bytes) -> float:
    """The seconds the first clip lasts."""
    samplers = doc["animations"][0]["samplers"]
    return float(max(_floats(doc, chunk, s["input"])[-1][0] for s in samplers))


def _overlaps(printed: str, doc: dict[str, Any], chunk: bytes) -> list[str]:
    """The pairs that collide: one moves against the other, and they overlap for a part of the clip.

    This is BoneDry's strict check without what belongs together. The flag itself also names parts
    that rest on each other (feet on their base) or turn inside each other all the time (a shaft
    in its bearing), so it would refuse nearly every detailed model. A contact that comes and goes,
    like a pestle in its mortar, is declared with ``contact_exclude`` and is not in the report.
    """
    try:
        report = json.JSONDecoder().raw_decode(printed[printed.index("{") :])[0]
        issues = report["lint"]["issues"]
        times: dict[tuple[str, str], set[float]] = {}
        for issue in issues:
            if issue.get("code") == "SWEPT_INTERPENETRATION" and issue.get("links"):
                pair = (str(issue["links"][0]), str(issue["links"][-1]))
                times.setdefault(pair, set()).add(issue["time_range"][0])
                step = issue["time_range"][1] - issue["time_range"][0]
    except (ValueError, KeyError, TypeError, IndexError):
        return []
    if not times:
        return []
    paths = _paths(doc, chunk)
    still = (0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0) * 8
    always = _length(doc, chunk) / step - 1.5  # the frames of the clip, give or take one

    def apart(one: str, other: str) -> bool:
        both = zip(paths.get(one, still), paths.get(other, still), strict=True)
        return any(abs(a - b) > 0.01 for a, b in both)

    crashes = [p for p, seen in times.items() if len(seen) < always and apart(*p)]
    return [" and ".join(pair) for pair in crashes[:12]]


def animate(data: bytes, script: str) -> tuple[bytes, list[str]]:
    """BoneDry: the model with one looping motion clip, and the parts that collide in it."""
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "in.glb").write_bytes(data)
        (Path(folder) / "motion.bd").write_text(script, encoding="utf-8")
        printed = run(
            "bonedry",
            ["eval", "--in", "in.glb", "--out", "out.glb", "--format", "glb", "motion.bd"],
            folder,
            120,
        )
        made = _read(folder, "out.glb", "bonedry.invalid_recipe")
    if parse(made)[0].get("skins"):
        made = without_rig(made)
    doc, chunk = parse(made)
    if not any(
        len(set(_rows(doc, chunk, sampler["output"]))) > 1
        for clip in doc.get("animations", [])
        for sampler in clip["samplers"]
    ):
        raise BuildError("bonedry.invalid_recipe", "nothing moves")
    return blend_translucent(made), _overlaps(printed, doc, chunk)


def pose(data: bytes, share: float) -> bytes:
    """The model standing still at ``share`` (0 to 1) of its first clip."""
    doc, chunk = parse(data)
    end = _length(doc, chunk)
    clip = doc.pop("animations")[0]
    for channel in clip["channels"]:
        sampler = clip["samplers"][channel["sampler"]]
        times = [row[0] for row in _floats(doc, chunk, sampler["input"])]
        at = min(range(len(times)), key=lambda i: abs(times[i] - share * end))
        if sampler.get("interpolation") == "CUBICSPLINE":
            at = 3 * at + 1  # the value between its two tangents
        node = doc["nodes"][channel["target"]["node"]]
        if "matrix" in node:
            raise BuildError("bonedry.invalid_recipe", "a moving part has a fixed matrix")
        node[channel["target"]["path"]] = list(_floats(doc, chunk, sampler["output"])[at])
    return pack(doc, chunk)


def motion_sheet(data: bytes) -> bytes:
    """Moments of the clip side by side, from one side and from one corner."""
    shots = []
    for azimuth in (0, 40):
        for n in range(POSES):
            still = pose(data, n / POSES)
            shots.append(render(still, width=512, height=512, azimuth=azimuth))
    sheet = Image.new("RGB", (512 * POSES, 1024))
    for n, shot in enumerate(shots):
        with Image.open(io.BytesIO(shot)) as image:
            sheet.paste(image.convert("RGB"), (n % POSES * 512, n // POSES * 512))
    out = io.BytesIO()
    sheet.save(out, format="PNG")
    return out.getvalue()


def _sized(data: bytes) -> bytes:
    """The model at a few units across: Jolteon's path tracer takes minutes on one of 1 km."""
    doc, chunk = parse(data)
    bounds = [
        doc["accessors"][p["attributes"]["POSITION"]]
        for m in doc.get("meshes", [])
        for p in m["primitives"]
    ]
    spans = [
        max(b["max"][axis] for b in bounds) - min(b["min"][axis] for b in bounds)
        for axis in range(3)
        if all("min" in b for b in bounds)
    ]
    if not spans or max(spans) <= MAX_RENDER_SPAN:
        return data
    scene = doc["scenes"][doc.get("scene", 0)]
    doc["nodes"].append({"scale": [4 / max(spans)] * 3, "children": scene["nodes"]})
    scene["nodes"] = [len(doc["nodes"]) - 1]
    return pack(doc, chunk)


def render(
    data: bytes,
    *,
    width: int,
    height: int,
    sheet: bool = False,
    transparent: bool = False,
    azimuth: int | None = None,
) -> bytes:
    """Jolteon: a path-traced PNG of the model, or a four-view sheet of it."""
    if sheet:
        view = ["--sheet", "4view", "--res", "512x512"]
    else:
        # At 1.2 the widest model already touched the sides of a portrait frame.
        view = ["--res", f"{width}x{height}", "--fill", "1.1"]
    if transparent:
        view.append("--transparent")
    if azimuth is not None:
        view += ["--az", str(azimuth), "--el", "12"]
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "in.glb").write_bytes(_sized(data))
        run(
            "jolteon",
            [
                "render",
                "in.glb",
                "--mode",
                "pt",
                "--spp",
                "24",
                "--env",
                "studio_soft",
                "--no-strict",
                "--out",
                "out.png",
                *view,
            ],
            folder,
            300,
        )
        return _read(folder, "out.png", "jolteon.invalid_recipe")


def with_moments(data: bytes, moments: list[dict[str, Any]]) -> bytes:
    """The model, carrying in its clip which stretch of it shows which movement."""
    doc, chunk = parse(data)
    if moments and doc.get("animations"):
        doc["animations"][0]["extras"] = {"moments": moments}
        return pack(doc, chunk)
    return data


# Labels are drawn in a bundled typeface, filled and dark, on a white rounded chip. Clipen's own
# font is a line font: strokes with open joints that read as stiff and broke on every curve.
LABEL_FONT = "PlusJakartaSans-Bold.ttf"
LABEL_INK, CHIP_FILL, CHIP_LINE = "#1e3a4c", "#ffffff", "#94a3b8"
CHIP_PAD_X, CHIP_PAD_Y = 24, 14
_LABEL_LINE = re.compile(
    r"^(?P<lead>[ \t]*)(?P<name>[A-Za-z_]\w*)\s*=\s*(?P<call>text\(.*?\))(?P<pipe>(?:\s*\|.*)?)$",
    flags=re.MULTILINE,
)


def label_font() -> Path | None:
    """The bundled label typeface: in the image, else beside the repository."""
    for folder in (
        Path("/opt/video-engines/assets/fonts"),
        Path(__file__).resolve().parents[5] / "assets" / "fonts",
    ):
        if (folder / LABEL_FONT).is_file():
            return folder / LABEL_FONT
    return None


def _lettered(script: str) -> str:
    """The script with the label typeface loaded and every label filled in dark ink."""
    font = label_font()
    if font is None or not _LABEL_LINE.search(script):
        return script
    script = _LABEL_LINE.sub(
        lambda m: f'{m["lead"]}{m["name"]} = {m["call"]} | fill("{LABEL_INK}") | no_stroke()',
        script,
    )
    declared = f'font("{font}")\n'
    board = re.search(r"^.*\bartboard\(.*$\n?", script, flags=re.MULTILINE)
    if board is None:
        return declared + script
    return script[: board.end()] + declared + script[board.end() :]


def _label_boxes(script: str, names: list[str]) -> tuple[float, dict[str, list[float]]]:
    """The artboard width and where Clipen puts each label of a lettered script (0 if unknown)."""
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "art.clp").write_text(script, encoding="utf-8")
        try:
            printed = run("clipen", ["inspect", "art.clp"], folder, 30)
            report = json.JSONDecoder().raw_decode(printed[printed.index("{") :])[0]
            return float(report["artboard"]["width"]), {
                shape["name"]: [float(v) for v in shape["bbox"]]
                for shape in report["shapes"]
                if shape.get("name") in names
            }
        except (BuildError, ValueError, KeyError, TypeError):
            return 0.0, {}


CHIP_GAP = 10


def _place_chips(
    boxes: dict[str, list[float]],
    movable: set[str],
    width: float,
    points: list[tuple[float, float]],
) -> dict[str, tuple[float, float]]:
    """How far each chip moves so none is cut off, stands on another, or covers a line end.

    ``boxes`` are the chips at rest. A chip only moves by the least distance that clears what it
    hit: the side margin, a chip placed before it, or the end of a guide line or arrow.
    """
    spot = {name: list(box) for name, box in boxes.items()}

    def slide(name: str, dx: float, dy: float) -> None:
        spot[name] = [
            spot[name][0] + dx,
            spot[name][1] + dy,
            spot[name][2] + dx,
            spot[name][3] + dy,
        ]

    for _ in range(4):
        for name in movable:
            x0, _y0, x1, _y1 = spot[name]
            if x0 < SIDE_MARGIN:
                slide(name, SIDE_MARGIN - x0, 0)
            elif width and x1 > width - SIDE_MARGIN:
                slide(name, width - SIDE_MARGIN - x1, 0)
            for px, py in points:
                a = spot[name]
                if a[0] < px < a[2] and a[1] < py < a[3]:
                    way = min(
                        (px - a[0] + 2, 0, 1), (a[2] - px + 2, 0, -1),
                        (py - a[1] + 2, 1, 1), (a[3] - py + 2, 1, -1),
                    )  # fmt: skip
                    move = way[0] * way[2]
                    slide(name, *((-move, 0) if way[1] == 0 else (0, -move)))
        for number, one in enumerate(spot):
            for other in list(spot)[:number]:
                if one not in movable and other not in movable:
                    continue
                mover = one if one in movable else other
                a, b = spot[mover], spot[other if mover == one else one]
                across = min(a[2], b[2]) - max(a[0], b[0]) + CHIP_GAP
                down = min(a[3], b[3]) - max(a[1], b[1]) + CHIP_GAP
                if across <= 0 or down <= 0:
                    continue
                above = (a[1] + a[3]) < (b[1] + b[3])
                side = (a[0] + a[2]) < (b[0] + b[2])
                if down <= across:
                    slide(mover, 0, -down if above else down)
                else:
                    slide(mover, -across if side else across, 0)
    return {
        name: (spot[name][0] - box[0], spot[name][1] - box[1])
        for name, box in boxes.items()
        if name in movable
    }


_AT = re.compile(r"(\bat\s*=\s*\(\s*)(-?\d+(?:\.\d+)?)(\s*,\s*)(-?\d+(?:\.\d+)?)")


def chipped(script: str) -> str:
    """The script with every label on a white rounded chip the size of its text.

    Text on a chip reads on any background and can never be lost in the picture behind it. A label
    whose size Clipen cannot report keeps a dark outline instead of a chip. Chips are then set
    apart: none is cut off by a side, stands on another, or covers the end of a line or arrow.
    """
    lettered = _lettered(script)
    if lettered == script:
        return script
    names = [m["name"] for m in _LABEL_LINE.finditer(lettered)]
    width, boxes = _label_boxes(lettered, names)
    plates = {
        name: [
            x0 - CHIP_PAD_X, y0 - CHIP_PAD_Y, x1 + CHIP_PAD_X, y1 + CHIP_PAD_Y
        ]
        for name, (x0, y0, x1, y1) in boxes.items()
    }  # fmt: skip
    call = {m["name"]: m["call"] for m in _LABEL_LINE.finditer(lettered)}
    movable = {name for name in plates if _AT.search(call[name])}
    points = [
        (float(m[key]), float(m[other]))
        for m in _LINE.finditer(lettered)
        for key, other in (("x1", "y1"), ("x2", "y2"))
    ]
    shift = _place_chips(plates, movable, width, points)

    def chip(m: re.Match[str]) -> str:
        box = plates.get(m["name"])
        if box is None:
            outlined = 'fill("#ffffff") | stroke("#0f172a", width=8)'
            return m[0].replace(f'fill("{LABEL_INK}") | no_stroke()', outlined)
        dx, dy = shift.get(m["name"], (0.0, 0.0))
        text_call = m["call"]
        if dx or dy:
            text_call = _AT.sub(
                lambda a: f"{a[1]}{float(a[2]) + dx:g}{a[3]}{float(a[4]) + dy:g}", text_call, 1
            )
        wide, high = box[2] - box[0], box[3] - box[1]
        plate = (
            f"{m['lead']}{m['name']}_chip = rect({wide:.1f}, {high:.1f}, "
            f"r={min(high / 2, 36):.1f}, at=({box[0] + dx:.1f},{box[1] + dy:.1f})) | "
            f'fill("{CHIP_FILL}") | stroke("{CHIP_LINE}", width=3)\n'
        )
        label = m[0].replace(m["call"], text_call, 1) if text_call != m["call"] else m[0]
        return plate + label

    return _LABEL_LINE.sub(chip, lettered)


def illustrate(script: str, *, width: int, height: int) -> bytes:
    """Clipen: the PNG of a drawing whose artboard is ``width`` by ``height``."""
    script = chipped(script)
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "art.clp").write_text(script, encoding="utf-8")
        run(
            "clipen",
            ["eval", "--fix", "--png", "out.png", "--size", f"{width}x{height}", "art.clp"],
            folder,
            60,
        )
        data = _read(folder, "out.png", "clipen.invalid_recipe")
    # Clipen stores the pixels uncompressed: over 8 MB a frame, more than a render bundle takes.
    packed = io.BytesIO()
    with Image.open(io.BytesIO(data)) as image:
        image.save(packed, "PNG")
    return packed.getvalue()


def label_problems(script: str) -> list[str]:
    """The labels of a drawing that stand on each other or run off the side, before any AI look.

    A label is a shape written ``name = text(...)``. Clipen reports where each one lies; two boxes
    that cross are unreadable, and a label closer than 40 px to a side is cut off when the frame
    is cropped. A drawing that cannot be inspected has no findings: the AI look still judges it.
    """
    labels = re.findall(r"^\s*([A-Za-z_]\w*)\s*=\s*text\(", script, flags=re.MULTILINE)
    if not labels:
        return []
    width, boxes = _label_boxes(_lettered(script), labels)
    if not width:
        return []
    found = []
    for name, (x0, _y0, x1, _y1) in boxes.items():
        if x0 < 40 or x1 > width - 40:
            found.append(f"label {name} runs off the side: keep every label 60 px from the edges")
    names = list(boxes)
    for number, one in enumerate(names):
        for other in names[number + 1 :]:
            a, b = boxes[one], boxes[other]
            crossing = (min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1]))
            if crossing[0] > 4 - 2 * CHIP_PAD_X and crossing[1] > 4 - 2 * CHIP_PAD_Y:
                found.append(f"labels {one} and {other} stand on each other: move one away")
    return found[:6]


# Where a label may stand, as shares of the frame: the headline covers the top and the caption the
# bottom. The side margin is in pixels, the drawing prompt's own "60 px from the edges".
SAFE_TOP, SAFE_BOTTOM, SIDE_MARGIN = 0.22, 0.70, 60
# A label that must move further than this share of the height is sent back to be drawn again.
MOST_MOVE = 0.12
GUIDE_REACH = 150
_NUMBER = r"-?\d+(?:\.\d+)?"
_LINE = re.compile(
    rf"(?P<head>\bline\s*\()\s*\(\s*(?P<x1>{_NUMBER})\s*,\s*(?P<y1>{_NUMBER})\s*\)\s*,"
    rf"\s*\(\s*(?P<x2>{_NUMBER})\s*,\s*(?P<y2>{_NUMBER})\s*\)"
)
_TEXT = re.compile(
    r"text\(\s*(?P<quote>[\"'])(?P<words>.*?)(?P=quote)(?P<rest>[^)]*?\bat=\(\s*"
    r"(?P<x>-?\d+(?:\.\d+)?)\s*,\s*(?P<y>-?\d+(?:\.\d+)?)\s*\)(?P<after>[^)]*))",
    flags=re.DOTALL,
)


def _label_box(match: re.Match[str]) -> tuple[float, float, float, float]:
    """The box a text() call covers at rest: about 0.7 of its size a letter, centred on ``at``."""
    rest = match["rest"] + match["after"]  # size and align come before or after at=(...)
    size = re.search(r"\bsize=(\d+(?:\.\d+)?)", rest)
    size_px = float(size[1]) if size else 48.0
    x, y = float(match["x"]), float(match["y"])
    wide = 0.7 * size_px * len(match["words"])
    align = re.search(r"\balign=[\"'](\w+)", rest)
    left = (
        x - wide / 2 if not align or align[1] == "center" else x if align[1] == "left" else x - wide
    )
    return left, y - size_px * 0.6, left + wide, y + size_px * 0.6


def _moved(
    box: tuple[float, float, float, float], state: dict[str, float], pivot: list[float]
) -> tuple[float, float, float, float]:
    """The box after a layer state (scaled and turned about its pivot, then moved): its bounds."""
    turn, scale = math.radians(state["turn"]), state["scale"]
    corners = [(box[i], box[j]) for i in (0, 2) for j in (1, 3)]
    out = []
    for cx, cy in corners:
        rx, ry = (cx - pivot[0]) * scale, (cy - pivot[1]) * scale
        out.append(
            (
                pivot[0] + state["dx"] + rx * math.cos(turn) - ry * math.sin(turn),
                pivot[1] + state["dy"] + rx * math.sin(turn) + ry * math.cos(turn),
            )
        )
    xs, ys = [c[0] for c in out], [c[1] for c in out]
    return min(xs), min(ys), max(xs), max(ys)


def keep_labels_safe(
    script: str,
    *,
    width: int,
    height: int,
    states: list[dict[str, float]] | None = None,
    pivot: list[float] | None = None,
) -> tuple[str, list[str]]:
    """Move each label of a layer into the safe zone, in every state the layer takes.

    ``states`` are the layer's states over the shot (none for a still drawing). The label box at
    rest is carried through each state; the script's ``at=(x, y)`` is shifted by what sticks out of
    the side margins or the 22% to 70% band. Whatever would have to move more than ``MOST_MOVE`` of
    the height, or cannot fit the band at all, is named instead and left alone: the drawing is
    sent back to be drawn again. A label the text() pattern does not read is not touched.
    """
    still = dict(dx=0.0, dy=0.0, turn=0.0, scale=1.0, opacity=1.0)
    moments = [*(states or []), still]
    centre = pivot or [width / 2, height / 2]
    top, bottom = SAFE_TOP * height, SAFE_BOTTOM * height
    problems: list[str] = []
    moved_labels: list[tuple[tuple[float, float, float, float], list[float]]] = []

    def fix(match: re.Match[str]) -> str:
        box = _label_box(match)
        shift = [0.0, 0.0]
        for _ in range(3):  # a scale or a turn makes one pass inexact
            moved = [
                _moved(
                    (box[0] + shift[0], box[1] + shift[1], box[2] + shift[0], box[3] + shift[1]),
                    state,
                    centre,
                )
                for state in moments
            ]
            left = min(m[0] for m in moved)
            right = max(m[2] for m in moved)
            high = min(m[1] for m in moved)
            low = max(m[3] for m in moved)
            if right - left > width - 2 * SIDE_MARGIN or low - high > bottom - top:
                problems.append(f"label {match['words']!r} is too large to stay in the safe zone")
                return match[0]
            over = max(state["scale"] for state in moments)  # a scaled layer magnifies a shift
            sideways = (
                SIDE_MARGIN - left if left < SIDE_MARGIN else min(0.0, width - SIDE_MARGIN - right)
            )
            upwards = top - high if high < top else min(0.0, bottom - low)
            if not sideways and not upwards:
                break
            shift = [shift[0] + sideways / over, shift[1] + upwards / over]
        if abs(shift[1]) > MOST_MOVE * height or abs(shift[0]) > MOST_MOVE * width:
            problems.append(
                f"label {match['words']!r} stands outside the safe zone (side margin "
                f"{SIDE_MARGIN} px, {SAFE_TOP:.0%} to {SAFE_BOTTOM:.0%} of the height) in the "
                "movement: draw it nearer the middle"
            )
            return match[0]
        if not shift[0] and not shift[1]:
            return match[0]
        moved_labels.append((box, shift))
        x, y = float(match["x"]) + shift[0], float(match["y"]) + shift[1]
        head = match[0][: match.start("x") - match.start()]
        tail = match[0][match.end("y") - match.start() :]
        return f"{head}{x:g}, {y:g}{tail}"

    script = _TEXT.sub(fix, script)
    return _follow_labels(script, moved_labels), problems[:6]


def _follow_labels(
    script: str, moved: list[tuple[tuple[float, float, float, float], list[float]]]
) -> str:
    """Carry the end of a guide line that touches a moved label along with the label.

    An end within ``GUIDE_REACH`` px of exactly one moved label's box at rest moves by that
    label's shift; the other end stays. An end near two moved labels is left alone.
    """

    def gap(x: float, y: float, box: tuple[float, float, float, float]) -> float:
        gap_x = max(box[0] - x, 0.0, x - box[2])
        gap_y = max(box[1] - y, 0.0, y - box[3])
        return float((gap_x**2 + gap_y**2) ** 0.5)

    def hits(x: str, y: str) -> list[tuple[int, float]]:
        found = [(i, gap(float(x), float(y), box)) for i, (box, _) in enumerate(moved)]
        return [(i, d) for i, d in found if d <= GUIDE_REACH]

    def follow(m: re.Match[str]) -> str:
        first, second = hits(m["x1"], m["y1"]), hits(m["x2"], m["y2"])
        # Only the end nearer to the label moves, so a short arrow is not dragged by both ends.
        if len(first) == 1 and len(second) == 1 and first[0][0] == second[0][0]:
            if first[0][1] <= second[0][1]:
                second = []
            else:
                first = []
        ends = []
        for x, y, found in ((m["x1"], m["y1"], first), (m["x2"], m["y2"], second)):
            if len(found) != 1:
                ends.append(f"({x},{y})")
                continue
            dx, dy = moved[found[0][0]][1]
            ends.append(f"({float(x) + dx:g},{float(y) + dy:g})")
        return f"{m['head']}{ends[0]},{ends[1]}"

    if not moved:
        return script
    return _LINE.sub(follow, script)


def draw_layers(
    scripts: list[tuple[str, str]], *, background: str, width: int, height: int
) -> list[bytes]:
    """One PNG per layer, back to front, with the margins of ``choreography.margins`` around it.

    The first one is painted on ``background``. Coordinates still count from the frame's corner.
    """
    x, y = choreography.margins(width, height)
    wide, high = width + 2 * x, height + 2 * y
    made = []
    for number, (name, script) in enumerate(scripts):
        if "artboard(" in script:
            raise BuildError("clipen.invalid_recipe", f"layer {name}: leave out artboard()")
        paint = "none" if number else background
        board = f'artboard(w={wide}, h={high}, at=({-x},{-y}), bg="{paint}")\n'
        try:
            made.append(illustrate(board + script, width=wide, height=high))
        except BuildError as exc:
            raise BuildError(exc.code, f"layer {name}: {exc.detail}") from None
    return made


def _placed(layer: Image.Image, state: dict[str, float], pivot: list[float]) -> Image.Image:
    """One layer in one state: scaled and turned (clockwise) about its pivot, moved, faded."""
    turn, scale = math.radians(state["turn"]), state["scale"]
    cos, sin = math.cos(turn) / scale, math.sin(turn) / scale
    x, y = pivot[0] + state["dx"], pivot[1] + state["dy"]
    # Pillow asks where in the source each target pixel comes from.
    back = (cos, sin, pivot[0] - cos * x - sin * y, -sin, cos, pivot[1] + sin * x - cos * y)
    shown = layer.transform(
        layer.size, Image.Transform.AFFINE, back, resample=Image.Resampling.BILINEAR
    )
    shown.putalpha(shown.getchannel("A").point(lambda a: round(a * state["opacity"])))
    return shown


def compose_layers(layers: list[bytes], drawing: dict[str, Any], moment: int) -> bytes:
    """The whole drawing at the start (``moment`` 0) or at the height of a beat."""
    state = choreography.states(drawing)[moment]
    left, top = choreography.margins(drawing["width"], drawing["height"])
    canvas: Image.Image | None = None
    for data, layer in zip(layers, drawing["layers"], strict=True):
        with Image.open(io.BytesIO(data)) as image:
            shown = _placed(
                image.convert("RGBA"),
                state[layer["name"]],
                [layer["pivot"][0] + left, layer["pivot"][1] + top],
            )
        canvas = shown if canvas is None else Image.alpha_composite(canvas, shown)
    assert canvas is not None  # noqa: S101 - check_drawing asks for two layers
    out = io.BytesIO()
    frame = canvas.crop((left, top, left + drawing["width"], top + drawing["height"]))
    frame.convert("RGB").save(out, format="PNG")
    return out.getvalue()


def drawing_sheet(layers: list[bytes], drawing: dict[str, Any]) -> bytes:
    """The start of the drawing and the height of each beat, side by side."""
    shots = []
    for moment in range(len(choreography.states(drawing))):
        with Image.open(io.BytesIO(compose_layers(layers, drawing, moment))) as image:
            image.thumbnail((640, 640))
            shots.append(image.copy())
    width, height = shots[0].size
    sheet = Image.new("RGB", (width * len(shots), height))
    for n, shot in enumerate(shots):
        sheet.paste(shot, (n * width, 0))
    out = io.BytesIO()
    sheet.save(out, format="PNG")
    return out.getvalue()
