"""Offline M1 comparison. See the Sculta decision for inputs and limitations."""

import hashlib
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, TextIO

import psutil  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2] / "workers/render/remotion"


def measure(
    label: str, cmd: list[str], cwd: Path, files: list[Path], source: TextIO | None = None
) -> None:
    print("load", os.getloadavg())
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.monotonic()
    peak = 0
    with subprocess.Popen(cmd, cwd=cwd, stdin=source) as proc:  # noqa: S603
        root = psutil.Process(proc.pid)
        while proc.poll() is None:
            rss = 0
            for child in [root, *root.children(recursive=True)]:
                try:
                    rss += child.memory_info().rss
                except psutil.NoSuchProcess:
                    continue
            peak = max(peak, rss)
            time.sleep(0.001 if source else 0.05)
        if proc.returncode:
            raise RuntimeError(label)
    elapsed = time.monotonic() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    print(
        label,
        round(elapsed, 3),
        round(300 / elapsed, 2) if source is None else "-",
        round(peak / 2**20, 1) if peak else "unmeasured",
        round(cpu * 100 / elapsed, 1),
        flush=True,
    )
    for path in files:
        with path.open("rb") as stream:
            print(
                path.name,
                path.stat().st_size,
                hashlib.file_digest(stream, "sha256").hexdigest(),
                flush=True,
            )


def main(base: Path) -> None:
    print("run seconds fps peak_MiB CPU%")
    for name, shape in [("ring", "torus_knot"), ("assembly", "box")]:
        for tool, cmd, outputs in [
            (
                "native",
                ["./sculta", "eval", "--no-fs", "--strict", "--scene", "--out", "x.glb", "-"],
                ["x.glb"],
            ),
            ("wasm", ["node", "alpha.mjs"], ["alpha.png"]),
        ]:
            with (base / f"{name}.sculta").open() as source:
                measure(name + tool, cmd, base, [base / x for x in outputs], source)
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            public = work / "public"
            public.mkdir()
            (public / "asset.png").write_bytes((base / "alpha.png").read_bytes())
            with wave.open(str(public / "silence.wav"), "wb") as audio:
                audio.setparams((1, 2, 48000, 0, "NONE", ""))
                audio.writeframes(bytes(12 * 96000))
            arms: list[tuple[str, dict[str, Any]]] = [
                ("A", dict(template="orbit_object@1", params={"shape": shape})),
                ("B", dict(image="asset.png")),
            ]
            for arm, visual in arms:
                shot = dict(
                    start=0, frames=300, transition="cut", fade=0, motion="slow_push", **visual
                )
                scene = dict(
                    id="one",
                    frames=300,
                    narration=" ",
                    screenText="",
                    audio="silence.wav",
                    images=[],
                    shots=[shot],
                )
                props = work / "props.json"
                props.write_text(
                    json.dumps(dict(width=1080, height=1920, fps=25, title="", scenes=[scene]))
                )
                out = base / f"{name}{arm}.mp4"
                measure(
                    name + arm,
                    [
                        "node_modules/.bin/remotion",
                        "render",
                        "src/index.tsx",
                        "Bundle",
                        str(out),
                        f"--props={props}",
                        f"--public-dir={public}",
                        "--concurrency=2",
                        "--log=warn",
                        *(["--gl=swangle"] if arm == "A" else []),
                    ],
                    ROOT,
                    [out],
                )


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
