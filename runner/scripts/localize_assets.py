#!/usr/bin/env python3
"""Build the localized asset folder of a translated Video from its source Video.

Reads ``<target>/metadata/localization.json`` (a map from each source SVG file to the exact
source text and its translation), copies language-free assets (photos) unchanged, writes the
translated SVGs under a new asset ID, and writes ``<target>/assets/ASSET-MANIFEST.md`` with
sizes and SHA-256 hashes. Fails when a source string is missing from its SVG, so a changed
source is noticed instead of silently left in the wrong language.

Usage: python3 scripts/localize_assets.py <target_video_id> [--root <repo root>]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

ROW = re.compile(r"^\| (AST-[A-Z0-9-]+) \| `([^`]+)` \| (\d+) \| `([0-9a-f]{64})` \|(.*)$", re.M)


class LocalizeError(Exception):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def localize_svg(source: str, strings: dict[str, str]) -> str:
    """Replace each source string, which must occur as whole element text, by its translation."""
    out = source
    for original, translated in strings.items():
        needle = f">{escape(original)}<"
        if needle not in out:
            raise LocalizeError(f"text not found in the SVG: {original!r}")
        out = out.replace(needle, f">{escape(translated)}<")
    return out


def build(root: Path, target_video_id: str) -> dict[str, str]:
    """Write the assets of ``target_video_id``; return {asset_id: sha256} of every written row."""
    target = root / "videos" / target_video_id
    config = json.loads((target / "metadata" / "localization.json").read_text(encoding="utf-8"))
    manifest = root / config["source_manifest"]
    rows = {m[1]: m for m in ROW.finditer(manifest.read_text(encoding="utf-8"))}  # by asset ID
    suffix = config["asset_suffix"]
    lines = [
        f"# Asset manifest: {target_video_id}",
        "",
        f"Localized from `{config['source_manifest']}` by `scripts/localize_assets.py`. "
        "Photos are the source files unchanged; SVGs carry translated text under the same "
        f"asset ID with the suffix `{suffix}`.",
        "",
        "| Asset ID | File | Size (bytes) | SHA-256 | Note |",
        "|---|---|---|---|---|",
    ]
    written: dict[str, str] = {}
    for asset_id in config["assets"]:
        match = rows.get(asset_id)
        if match is None:
            raise LocalizeError(f"{asset_id} is not in {config['source_manifest']}")
        name = match[2]
        source = (manifest.parent / name).read_bytes()
        if _sha(source) != match[4] or len(source) != int(match[3]):
            raise LocalizeError(f"{asset_id}: the source file does not match its manifest checksum")
        strings = config["svg"].get(name)
        if strings is None:
            data, new_id, new_name, note = source, asset_id, name, "unchanged copy"
        else:
            data = localize_svg(source.decode("utf-8"), strings).encode("utf-8")
            new_id = asset_id + suffix
            new_name = Path(name).with_name(Path(name).stem + suffix.lower() + ".svg").name
            note = "translated text"
        (target / "assets" / new_name).write_bytes(data)
        written[new_id] = _sha(data)
        lines.append(f"| {new_id} | `{new_name}` | {len(data)} | `{_sha(data)}` | {note} |")
    (target / "assets" / "ASSET-MANIFEST.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("video_id")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    try:
        written = build(args.root, args.video_id)
    except (LocalizeError, OSError, KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for asset_id, digest in written.items():
        print(f"{asset_id}  {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
