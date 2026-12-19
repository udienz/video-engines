"""Adaptation: an acquired resource becomes a validated asset or a style preset, or a proposal.

Two deterministic outcomes, both built from the same registry the owner uses by hand:

* a media candidate (raster, SVG, model, audio) is imported by the import pipeline, so it gets the
  immutable version, the technical validation, the source row and the review an uploaded asset
  gets — nothing new;
* a style candidate becomes a versioned preset: a typed declaration of the parameters it exposes,
  their bounds, the dependency hashes it was read from, the licence evidence and the renderer
  features it needs. The preset is registered as a version with format ``style`` so approval,
  preview and the demand resolver keep working unchanged.

A resource whose use would need running its code (a build script, a hook, an animation programme)
is never adapted: it becomes a development proposal with the reason, and the job asks the owner.

Nothing here calls a model and nothing executes the source.
"""

from __future__ import annotations

import io
import json
from typing import Any, cast

from ve_api.visual_assets.discovery import ASSET_SUFFIXES, reserved_mark, reuse_verdict
from ve_contracts import compose_scene_v2 as scene2

STYLE_SCHEMA_VERSION = 1
STYLE_FORMAT = "style"

# The server-side declaration of a style parameter. It is the contract the model output and the
# dashboard both read; nothing may add a key here without widening this table.
STYLE_PARAMETERS: dict[str, dict[str, Any]] = {
    "ground": {
        "type": "string",
        "enum": ["paper", "sand", "slate", "cream", "noir"],
        "default": "paper",
    },
    "ink": {
        "type": "string",
        "enum": ["charcoal", "ink", "sepia", "navy", "wine"],
        "default": "charcoal",
    },
    "accent": {
        "type": "string",
        "enum": ["amber", "coral", "teal", "olive", "plum"],
        "default": "amber",
    },
    "layers": {"type": "integer", "min": 2, "max": 8, "default": 4},
    "heading_scale": {"type": "number", "min": 0.8, "max": 1.6, "default": 1.0},
    "motion_speed": {"type": "number", "min": 0.25, "max": 2.0, "default": 1.0},
    "grain": {"type": "number", "min": 0.0, "max": 1.0, "default": 0.2},
    "radius": {"type": "integer", "min": 0, "max": 48, "default": 8},
    "seed": {"type": "integer", "min": 0, "max": 1_000_000, "default": 7},
}
STYLE_CAPABILITIES = ("2d", "compose@2", "parameters", "motion")

# What a preset asks the worker for, from the renderer capability contract. The worker decides the
# backend; a deployment without HyperFrames still draws the preset on Remotion.
REQUIRED_FEATURES = ("2d", "compose@2")

PALETTE = {
    "paper": (244, 240, 232),
    "sand": (226, 213, 190),
    "slate": (44, 51, 58),
    "cream": (252, 248, 238),
    "noir": (18, 18, 20),
    "charcoal": (42, 42, 46),
    "ink": (22, 30, 48),
    "sepia": (92, 68, 46),
    "navy": (28, 44, 78),
    "wine": (92, 32, 46),
    "amber": (222, 148, 48),
    "coral": (226, 108, 88),
    "teal": (46, 134, 132),
    "olive": (116, 128, 52),
    "plum": (118, 64, 122),
}
BUILD_SUFFIXES = (".js", ".mjs", ".ts", ".tsx", ".py", ".sh", ".exe", ".dll", ".so")


class AdaptationError(ValueError):
    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail or {}


def is_style_candidate(path: str | None, fmt: str | None, notes: str | None = None) -> bool:
    """A style is a declared document, never a picture or a model."""
    if fmt is not None:
        return False
    name = (path or "").rsplit("/", 1)[-1].lower()
    return (
        name.endswith((".md", ".json", ".txt", ".yaml", ".yml")) or "style" in (notes or "").lower()
    )


def unsupported(path: str | None) -> str | None:
    """The code for a resource whose use would mean running its code, else None."""
    name = (path or "").rsplit("/", 1)[-1].lower()
    if name.endswith(BUILD_SUFFIXES):
        return "visual.acquire.executable_resource"
    return None


def media_format(path: str | None, declared: str | None) -> str | None:
    if declared:
        return declared
    name = (path or "").rsplit("/", 1)[-1].lower()
    for suffix, fmt in ASSET_SUFFIXES.items():
        if name.endswith(suffix):
            return fmt
    return None


def proposal(path: str | None, code: str, message: str) -> dict[str, Any]:
    """An actionable development proposal: what the resource is, why it is not adapted."""
    return {
        "kind": "development_proposal",
        "path": path,
        "code": code,
        "message": message,
        "next_action": (
            "ask for a declarative version of this style, or add a renderer feature and reopen "
            "the acquisition"
        ),
    }


def preset_document(
    *,
    style: str,
    parameters: dict[str, Any],
    name: str,
    description: str,
    license_id: str | None,
    license_url: str | None,
    attribution: str | None,
    source_url: str,
    source_ref: str | None,
    source_digest: str,
    dependencies: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate the mapped parameters against the declaration and freeze the preset."""
    unknown = sorted(set(parameters) - set(STYLE_PARAMETERS))
    if unknown:
        raise AdaptationError(
            "visual.style.parameter_unsupported",
            f"The style names parameters this deployment does not declare: {', '.join(unknown)}",
            {"parameters": unknown, "declared": sorted(STYLE_PARAMETERS)},
        )
    values: dict[str, Any] = {}
    for key, spec in STYLE_PARAMETERS.items():
        candidate = parameters.get(key, spec["default"])
        try:
            values[key] = scene2.check_value(candidate, spec, f"style.{key}")
        except ValueError as exc:
            raise AdaptationError(
                "visual.style.parameter_invalid", str(exc), {"parameter": key}
            ) from exc
    declared = scene2.declarations(STYLE_PARAMETERS)
    mark = reserved_mark(f"{name} {description} {style}")
    if mark:
        raise AdaptationError(
            "visual.style.reserved_mark",
            f"The style names a reserved mark: {mark}",
            {"mark": mark},
        )
    reusable, refusal = reuse_verdict(license_id)
    if not reusable:
        raise AdaptationError(
            refusal or "visual.license_unknown",
            "This style states no licence this deployment may reuse",
            {"license_id": license_id},
        )
    return {
        "schema_version": STYLE_SCHEMA_VERSION,
        "kind": "visual.style-preset",
        "style": style[:128],
        "name": name[:200],
        "description": description[:1000],
        "parameters": declared,
        "values": values,
        "capabilities": list(STYLE_CAPABILITIES),
        "required_features": list(REQUIRED_FEATURES),
        "renderers": {"requested": "auto", "verified": ["remotion", "hyperframes"]},
        "license": {"id": license_id, "url": license_url, "attribution": attribution},
        "source": {
            "url": source_url,
            "ref": source_ref,
            "digest": source_digest,
        },
        "dependencies": dependencies or [],
    }


def swatch(document: dict[str, Any], *, width: int = 1080, height: int = 1920) -> bytes:
    """A deterministic picture of the preset: ground, layered blocks and the accent band."""
    from PIL import Image, ImageDraw

    values = document.get("values") or {}
    ground = PALETTE.get(str(values.get("ground")), PALETTE["paper"])
    ink = PALETTE.get(str(values.get("ink")), PALETTE["charcoal"])
    accent = PALETTE.get(str(values.get("accent")), PALETTE["amber"])
    layers = int(values.get("layers", 4))
    radius = int(values.get("radius", 8))
    grain = float(values.get("grain", 0.2))
    seed = int(values.get("seed", 7))
    image = Image.new("RGB", (width, height), ground)
    draw = ImageDraw.Draw(image)
    step = height // (layers + 2)
    for index in range(layers):
        offset = (seed * (index + 3)) % max(1, width // 6)
        top = step * (index + 1)
        box = (offset, top, width - offset // 2, min(height - 8, top + step - 12))
        tone = tuple(min(255, channel + 8 * index) for channel in ink)
        draw.rounded_rectangle(box, radius=radius, fill=tone)
    band = int(height * 0.14)
    draw.rectangle((0, height - band, width, height), fill=accent)
    pixels = image.load() if grain > 0 else None
    for y in range(0, height, 4):
        for x in range(0, width, 4):
            if pixels is None:
                break
            noise = ((x * 7 + y * 13 + seed) % 17) - 8
            r, g, b = cast(tuple[int, int, int], pixels[x, y])
            pixels[x, y] = (
                max(0, min(255, r + int(noise * grain))),
                max(0, min(255, g + int(noise * grain))),
                max(0, min(255, b + int(noise * grain))),
            )
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def preset_json(document: dict[str, Any]) -> bytes:
    return json.dumps(document, ensure_ascii=False, sort_keys=True).encode()
