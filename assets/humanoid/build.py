#!/usr/bin/env python3
"""Rebuild the Humanoid Low Poly v1 characters from source.

    python3 assets/humanoid/build.py --sculta /path/to/sculta --blender /path/to/blender [name ...]

Sculta 0.4.7 turns the parametric sources into a static GLB; Blender 4.5 LTS rigs, animates and
exports the final file. Both are authoring tools: nothing at render time calls either of them, and
a finished GLB never goes back through Sculta, which would drop its skeleton.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHARACTERS = {"male": "shirt", "female": "shirt", "boy": "tee", "girl": "tee"}


def parameters(source: str) -> dict:
    """The literal numbers and rows of a character file, which the rig shares with the geometry."""
    found = {}
    for name, value in re.findall(r"^([a-z]\w*) = ([\d\[(-].*)$", source, re.M):
        try:
            found[name] = ast.literal_eval(value)
        except ValueError:
            continue
    return found


def build(name: str, sculta: Path, blender: Path, out: Path) -> None:
    character = (HERE / "sculta" / f"{name}.sculta").read_text()
    source = "\n".join(
        [(HERE / "sculta" / "lib.sculta").read_text(), character]
        + [(HERE / "sculta" / f"{part}.sculta").read_text() for part in ("body", CHARACTERS[name])]
    )
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        (work / "source.sculta").write_text(source)
        (work / "params.json").write_text(json.dumps(parameters(character)))
        subprocess.run(  # noqa: S603  (fixed argument lists, never a shell)
            [
                sculta,
                "eval",
                "--scene",
                "--strict",
                "--no-fs",
                "--out",
                work / "static.glb",
                work / "source.sculta",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        subprocess.run(  # noqa: S603  (fixed argument lists, never a shell)
            [
                blender,
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python",
                HERE / "rig" / "rig_humanoid.py",
                "--",
                work / "static.glb",
                work / "params.json",
                out / f"humanoid-{name}-v1.glb",
                work / "rigged.blend",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        keep = HERE / "rig" / f"humanoid-{name}-v1.blend"
        keep.write_bytes((work / "rigged.blend").read_bytes())
    print(out / f"humanoid-{name}-v1.glb", (out / f"humanoid-{name}-v1.glb").stat().st_size)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("names", nargs="*", default=list(CHARACTERS))
    parser.add_argument("--sculta", required=True, type=Path)
    parser.add_argument("--blender", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=HERE)
    args = parser.parse_args()
    for name in args.names:
        build(name, args.sculta.resolve(), args.blender.resolve(), args.out.resolve())


if __name__ == "__main__":
    main()
