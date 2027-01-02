"""Deterministic technical validation of an imported file. No model, no network, no guessing.

The check answers one question: may these bytes become a version at all, and if not, why. It reads
the bytes once, decides the format from the bytes themselves (never from the request), applies the
size and dimension bounds, and refuses the constructs that turn an asset into a program: a script
in an SVG, an external reference, a GLB that reaches the network, a zip where an image was
promised. The answer is recorded as a technical validation; a refusal is a quarantine, not a
silent drop.
"""

from __future__ import annotations

import io
import json
import struct
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from PIL import Image, ImageSequence, UnidentifiedImageError

from ve_contracts import humanoid

# What a manifest may name, and what the sniffer calls the same thing.
FORMATS: dict[str, tuple[str, str]] = {
    "png": ("image/png", "raster"),
    "jpeg": ("image/jpeg", "raster"),
    "jpg": ("image/jpeg", "raster"),
    "webp": ("image/webp", "raster"),
    "gif": ("image/gif", "raster"),
    "svg": ("image/svg+xml", "svg"),
    "glb": ("model/gltf-binary", "glb"),
    "gltf": ("model/gltf+json", "gltf"),
    "wav": ("audio/wav", "audio"),
    "mp3": ("audio/mpeg", "audio"),
    "m4a": ("audio/mp4", "audio"),
}
RASTER_SUFFIXES = frozenset({"png", "jpeg", "jpg", "webp", "gif"})
# Pieces of an SVG that make it a program rather than a drawing.
SVG_FORBIDDEN_TAGS = frozenset({"script", "foreignobject", "handler", "listener"})
SVG_FORBIDDEN_PREFIXES = ("javascript:", "vbscript:", "//")
GLB_MAGIC = b"glTF"
MAX_GLB_JSON_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class Validation:
    """What the check found: the format, whether it may be used, and the evidence."""

    format: str
    media_type: str
    result: str  # pass | warn | fail
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def safe(self) -> bool:
        return self.result != "fail"


def sniff(path: Path) -> str | None:
    """The format the bytes are, whatever the manifest claimed."""
    with path.open("rb") as handle:
        head = handle.read(16)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head.startswith(GLB_MAGIC):
        return "glb"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    stripped = head.lstrip()
    if stripped.startswith(b"<"):
        return "svg"
    if stripped.startswith(b"{"):
        return "gltf"
    return None


def inspect(
    path: Path,
    *,
    declared: str | None,
    max_bytes: int,
    max_pixels: int,
    max_texture: int,
    max_svg_bytes: int,
) -> Validation:
    """Check one file. A refusal carries the code a person can act on in ``detail['issue']``."""
    size = path.stat().st_size
    found = sniff(path)
    fmt = _canonical(declared) if declared else found
    if fmt is None:
        return _fail("format.unknown", "The bytes are not a supported asset format", bytes=size)
    media_type, family = FORMATS[fmt]
    if size > max_bytes:
        return _fail(
            "file.too_large",
            f"The file is larger than {max_bytes // 1024**2} MB",
            bytes=size,
            limit=max_bytes,
        )
    if (
        found is not None
        and _canonical(found) != fmt
        and not (family == "gltf" and found == "gltf")
    ):
        return _fail(
            "format.mismatch",
            "The bytes are not the format the manifest declares",
            declared=fmt,
            found=found,
        )
    if family == "raster":
        return _raster(path, fmt, media_type, max_pixels)
    if family == "svg":
        return _svg(path, media_type, max_svg_bytes)
    if family == "glb":
        return _glb(path, media_type, max_texture)
    if family == "gltf":
        return _gltf(path, media_type)
    if family == "audio":
        return _audio(path, fmt, media_type)
    return _fail("format.unsupported", "This format is not supported", format=fmt)


def _canonical(name: str | None) -> str | None:
    if name is None:
        return None
    cleaned = name.strip().lower().lstrip(".")
    if cleaned == "jpeg" or cleaned == "jpg":
        return "jpeg"
    return cleaned if cleaned in FORMATS else None


def _fail(issue: str, message: str, **detail: Any) -> Validation:
    return Validation(
        format=str(detail.pop("format", "")),
        media_type="application/octet-stream",
        result="fail",
        detail={"issue": issue, "message": message, **detail},
    )


def _raster(path: Path, fmt: str, media_type: str, max_pixels: int) -> Validation:
    try:
        with Image.open(path) as image:
            width, height = image.size
            frames = sum(1 for _ in ImageSequence.Iterator(image))
            if width * height > max_pixels:
                return _fail(
                    "image.too_large",
                    "The picture has more pixels than the limit",
                    width=width,
                    height=height,
                    limit=max_pixels,
                    format=fmt,
                )
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, EOFError) as exc:
        return _fail("image.unreadable", "The picture cannot be read", error=type(exc).__name__)
    return Validation(
        format=fmt,
        media_type=media_type,
        result="pass",
        detail={"width": width, "height": height, "frames": frames, "bytes": path.stat().st_size},
    )


def _svg(path: Path, media_type: str, max_svg_bytes: int) -> Validation:
    raw = path.read_bytes()
    if len(raw) > max_svg_bytes:
        return _fail("svg.too_large", "The drawing is larger than the SVG limit", bytes=len(raw))
    lowered = raw.lower()
    # ElementTree does not resolve external entities, but a document that declares one is still
    # not a drawing this pipeline accepts: refuse the construct before parsing.
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        return _fail("svg.entity", "The drawing declares an entity or a doctype")
    try:
        root = ElementTree.fromstring(raw)  # noqa: S314 - entity constructs refused above
    except ElementTree.ParseError as exc:
        return _fail("svg.unreadable", "The drawing is not valid XML", error=str(exc)[:200])
    for element in root.iter():
        tag = str(element.tag).rsplit("}", 1)[-1].lower()
        if tag in SVG_FORBIDDEN_TAGS:
            return _fail("svg.script", f"The drawing holds a {tag} element")
        for name, value in element.attrib.items():
            local = name.rsplit("}", 1)[-1].lower()
            if local.startswith("on"):
                return _fail("svg.handler", f"The drawing holds an {local} handler")
            if local in ("href", "src") and str(value).strip().lower().startswith(
                SVG_FORBIDDEN_PREFIXES
            ):
                return _fail("svg.external", "The drawing references an outside document")
            if local == "style" and "url(" in str(value).lower() and "http" in str(value).lower():
                return _fail("svg.external", "The drawing loads an outside stylesheet")
    detail: dict[str, Any] = {"bytes": len(raw)}
    for key in ("width", "height", "viewBox"):
        attribute = root.attrib.get(key)
        if attribute:
            detail[key] = attribute
    return Validation(format="svg", media_type=media_type, result="pass", detail=detail)


def _read_glb(path: Path) -> tuple[dict[str, Any], dict[str, Any]] | Validation:
    raw = path.read_bytes()
    if len(raw) < 20:
        return _fail("glb.unreadable", "The model is too short to hold a header")
    magic, version, length = struct.unpack_from("<4sII", raw, 0)
    if magic != GLB_MAGIC or version != 2:
        return _fail("glb.unreadable", "The model is not a version 2 GLB")
    if length != len(raw):
        return _fail(
            "glb.length",
            "The declared GLB length is not the file's",
            declared=length,
            bytes=len(raw),
        )
    chunk_length, chunk_type = struct.unpack_from("<II", raw, 12)
    if chunk_type != 0x4E4F534A:
        return _fail("glb.unreadable", "The first GLB chunk is not JSON")
    if chunk_length > MAX_GLB_JSON_BYTES or 20 + chunk_length > len(raw):
        return _fail("glb.json", "The GLB JSON chunk is unusable")
    try:
        document = json.loads(raw[20 : 20 + chunk_length].decode("utf-8").rstrip(" \x00"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _fail("glb.json", "The GLB JSON chunk cannot be read")
    if not isinstance(document, dict):
        return _fail("glb.json", "The GLB JSON chunk is not an object")
    return document, {"bytes": len(raw)}


def _texture_edge(raw: bytes, document: dict[str, Any]) -> int:
    """The longest side of any embedded texture. One that cannot be read is judged later."""
    start = 28 + struct.unpack_from("<I", raw, 12)[0]  # the binary chunk, after both headers
    longest = 0
    for image in document.get("images") or []:
        try:
            view = document["bufferViews"][image["bufferView"]]
            begin = start + view.get("byteOffset", 0)
            with Image.open(io.BytesIO(raw[begin : begin + view["byteLength"]])) as texture:
                longest = max(longest, *texture.size)
        except (LookupError, TypeError, OSError, ValueError):
            continue
    return longest


def _glb(path: Path, media_type: str, max_texture: int) -> Validation:
    read = _read_glb(path)
    if isinstance(read, Validation):
        return read
    document, detail = read
    edge = _texture_edge(path.read_bytes(), document)
    if edge > max_texture:
        return _fail(
            "texture.too_large",
            f"A texture of the model is {edge} pixels on its longest side; "
            f"the limit is {max_texture}",
            pixels=edge,
            limit=max_texture,
            format="glb",
        )
    found = _gltf_document(document, "glb", media_type, detail)
    clips = [str(c["name"]) for c in document.get("animations") or [] if c.get("name")]
    if clips and found.safe:
        # The clip names are what the model shows; the import records them as its actions.
        found = replace(found, detail={**found.detail, "animations": clips})
    if not found.safe or not humanoid.carries_rig(document):
        return found
    try:
        rig = humanoid.inspect(path.read_bytes())
    except ValueError as exc:
        # Stored and shown with its reason; it only cannot be chosen to draw a person.
        code, _, message = str(exc).partition(": ")
        report: dict[str, Any] = {"issue": code, "message": message}
        return replace(found, result="warn", detail={**found.detail, "humanoid": report})
    report = {
        "triangles": rig.triangles,
        "joints": rig.joints,
        "clips": rig.clips,
        "missing": rig.missing,
        "slots": rig.slots,
        "colours": rig.colours,
        "ignored_clips": rig.ignored_clips,
    }
    return replace(found, detail={**found.detail, "humanoid": report})


def _gltf(path: Path, media_type: str) -> Validation:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _fail("gltf.unreadable", "The model JSON cannot be read")
    if not isinstance(document, dict):
        return _fail("gltf.unreadable", "The model JSON is not an object")
    return _gltf_document(document, "gltf", media_type, {"bytes": path.stat().st_size})


def _gltf_document(
    document: dict[str, Any], fmt: str, media_type: str, detail: dict[str, Any]
) -> Validation:
    version = str((document.get("asset") or {}).get("version", ""))
    if not version.startswith("2."):
        return _fail("gltf.version", "The model is not glTF 2", format=fmt)
    for section in ("buffers", "images"):
        for index, entry in enumerate(document.get(section) or []):
            uri = str((entry or {}).get("uri", ""))
            if uri and not uri.startswith("data:"):
                return _fail(
                    "gltf.external",
                    "The model loads a file from outside its own bytes",
                    section=section,
                    index=index,
                )
    meshes = len(document.get("meshes") or [])
    if meshes == 0:
        return _fail("gltf.empty", "The model holds no mesh", format=fmt)
    detail = {
        **detail,
        "meshes": meshes,
        "nodes": len(document.get("nodes") or []),
        "materials": len(document.get("materials") or []),
    }
    return Validation(format=fmt, media_type=media_type, result="pass", detail=detail)


def _audio(path: Path, fmt: str, media_type: str) -> Validation:
    import wave

    detail: dict[str, Any] = {"bytes": path.stat().st_size}
    if fmt == "wav":
        try:
            with wave.open(str(path)) as clip:
                detail.update(
                    seconds=round(clip.getnframes() / max(clip.getframerate(), 1), 3),
                    channels=clip.getnchannels(),
                    rate=clip.getframerate(),
                )
        except (wave.Error, EOFError):
            return _fail("audio.unreadable", "The recording cannot be read")
    return Validation(format=fmt, media_type=media_type, result="pass", detail=detail)
