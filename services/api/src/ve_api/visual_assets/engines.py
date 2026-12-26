"""The pinned engines beside Sculta: RootCause, Hullyeah, BoneDry, Jolteon and Clipen.

Each call is one bounded process (``prlimit``, a timeout, an empty environment) in its own
directory. The image build pins what goes in: release archives by SHA-256, and the two engines
without a release by source commit (``infrastructure/docker/python-service.Dockerfile``).

* RootCause builds plants and rocks from a recipe.
* Hullyeah shrinks a model that is over the render contract and bakes its colours back.
* BoneDry gives a model with named parts a looping motion clip.
* Jolteon renders a finished model: the preview the look judges, and the still a scene may show.
* Clipen draws a vector illustration from a script.

Sculta keeps its own wrapper (``studio/sculta.py``), which also serves manual uploads.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from ve_api.studio.sculta import BuildError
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


def binary(name: str) -> Path:
    path = Path(os.environ.get("VE_ENGINES_HOME") or HOME) / name
    if not path.is_file() or not os.access(path, os.X_OK):
        raise BuildError("engine.unavailable", f"{name} is not installed")
    return path


def digest(name: str) -> str:
    return hashlib.sha256(binary(name).read_bytes()).hexdigest()


def run(name: str, arguments: list[str], folder: str, seconds: int) -> str:
    """One engine process. Returns what it printed; a failure carries the end of that."""
    command = [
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


def fit(data: bytes, *, target: int = FIT_TRIANGLES) -> bytes:
    """The same model with fewer triangles: Hullyeah, or card thinning for foliage."""
    doc, _ = parse(data)
    if any(_foliage(doc, p) for m in doc.get("meshes", []) for p in m["primitives"]):
        return thin(data, target)
    pipe = f'm = load("in.glb") | decimate(tris={target})'
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "in.glb").write_bytes(data)
        run(
            "hullyeah",
            ["eval", "--in", "in.glb", "-e", pipe, "--no-strict", "--out", "out.glb"],
            folder,
            300,
        )
        smaller = _read(folder, "out.glb", "hullyeah.invalid_recipe")
    # Hullyeah keeps UVs and material names but not the textures.
    return with_textures(smaller, data)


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


def with_textures(data: bytes, original: bytes) -> bytes:
    """``data`` with the textured materials of ``original``, matched by material name."""
    doc, chunk = parse(data)
    source, source_chunk = parse(original)
    if not source.get("images"):
        return data
    textured = {m.get("name"): m for m in source.get("materials", [])}
    body = bytearray(chunk + b"\0" * (-len(chunk) % 4))
    views = doc.setdefault("bufferViews", [])
    images = []
    for image in source["images"]:
        view = source["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        views.append({"buffer": 0, "byteOffset": len(body), "byteLength": view["byteLength"]})
        body += source_chunk[start : start + view["byteLength"]]
        body += b"\0" * (-len(body) % 4)
        images.append({"mimeType": image["mimeType"], "bufferView": len(views) - 1})
    doc["images"], doc["textures"] = images, source.get("textures", [])
    if source.get("samplers"):
        doc["samplers"] = source["samplers"]
    doc["materials"] = [textured.get(m.get("name"), m) for m in doc.get("materials", [])]
    doc["buffers"][0]["byteLength"] = len(body)
    return pack(doc, bytes(body))


def within_contract(data: bytes) -> tuple[bytes, str | None]:
    """The model as it can be rendered, and how it was shrunk when it was over the budget."""
    if triangles(data) <= MAX_TRIANGLES:
        return data, None
    doc, _ = parse(data)
    cards = any(_foliage(doc, p) for m in doc.get("meshes", []) for p in m["primitives"])
    return fit(data), "leaf_thinning" if cards else "hullyeah"


def animate(data: bytes, script: str) -> bytes:
    """BoneDry: the model with one looping motion clip."""
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "in.glb").write_bytes(data)
        (Path(folder) / "motion.bd").write_text(script, encoding="utf-8")
        run(
            "bonedry",
            ["eval", "--in", "in.glb", "--out", "out.glb", "--format", "glb", "motion.bd"],
            folder,
            120,
        )
        made = _read(folder, "out.glb", "bonedry.invalid_recipe")
    if not parse(made)[0].get("animations"):
        raise BuildError("bonedry.invalid_recipe", "nothing moves")
    return without_rig(made) if parse(made)[0].get("skins") else made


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


def render(data: bytes, *, width: int, height: int, sheet: bool = False) -> bytes:
    """Jolteon: a path-traced PNG of the model, or a four-view sheet of it."""
    if sheet:
        view = ["--sheet", "4view", "--res", "512x512"]
    else:
        # The framing follows the height, so a portrait frame needs a larger factor.
        view = ["--res", f"{width}x{height}", "--fill", "1.2" if height > width else "0.85"]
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


def illustrate(script: str, *, width: int, height: int) -> bytes:
    """Clipen: the PNG of a drawing whose artboard is ``width`` by ``height``."""
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "art.clp").write_text(script, encoding="utf-8")
        run(
            "clipen",
            ["eval", "--fix", "--png", "out.png", "--size", f"{width}x{height}", "art.clp"],
            folder,
            60,
        )
        return _read(folder, "out.png", "clipen.invalid_recipe")
