#!/usr/bin/env python3
"""Build the Studio runner release bundle (see ``runner/README.md``).

    python3 scripts/build_runner_bundle.py [--out dist] [--version NAME]

The build fails when a vendored file no longer matches ``runner/provenance.json``. That is the
point: the runner executes these files with the Studio token, so a silent edit in the bundle has to
be a deliberate provenance update rather than a drift nobody noticed.

The archive is reproducible: sorted members, fixed timestamps and owners, so the same tree always
produces the same sha256 and the release manifest can name it.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "runner"
PROVENANCE = BUNDLE / "provenance.json"
TREES = ("scripts", "schemas", "config", "templates", "prompts", "content")
HOST_FILES = ("run-runner.sh", "run-session.py", "python-deps.py")
EXTRA = ("README.md", "provenance.json")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bundle_files() -> list[Path]:
    """Every file of the bundle, in a stable order."""
    found = [BUNDLE / name for name in (*HOST_FILES, *EXTRA)]
    for tree in TREES:
        found += sorted(p for p in (BUNDLE / tree).rglob("*") if p.is_file())
    return [p for p in found if p.is_file() and "__pycache__" not in p.parts]


def engine_commit() -> str:
    try:
        out = subprocess.run(  # noqa: S603  (fixed argument list, no shell)
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],  # noqa: S607
            capture_output=True,
            check=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def check_provenance() -> dict[str, object]:
    """Fail when a vendored file drifted from the recorded digest."""
    doc: dict[str, object] = json.loads(PROVENANCE.read_text(encoding="utf-8"))
    recorded = doc.get("files")
    if not isinstance(recorded, dict):
        raise SystemExit("runner/provenance.json has no files map")
    drift = [
        path
        for path, digest in recorded.items()
        if not (BUNDLE / path).is_file() or sha256((BUNDLE / str(path)).read_bytes()) != digest
    ]
    vendored = {
        str(p.relative_to(BUNDLE))
        for tree in TREES
        for p in (BUNDLE / tree).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }
    missing = sorted(set(recorded) - vendored)
    unlisted = sorted(vendored - set(recorded))
    missing += [f"unlisted: {name}" for name in unlisted]
    if drift or missing:
        raise SystemExit(
            "the bundle no longer matches runner/provenance.json: "
            f"changed {drift or 'none'}, unlisted {missing or 'none'}"
        )
    return doc


def manifest(version: str, provenance: dict[str, object], files: list[Path]) -> dict[str, object]:
    return {
        "schema_version": 1,
        "bundle_version": version,
        "engine_commit": engine_commit(),
        "content_source": {
            "repository": provenance.get("source_repository"),
            "commit": provenance.get("source_commit"),
        },
        "needs": {"python": ">=3.11", "packages": ["jsonschema", "PyYAML"]},
        "files": {str(p.relative_to(BUNDLE)): sha256(p.read_bytes()) for p in files},
    }


def write_archive(version: str, files: list[Path], manifest_bytes: bytes, out_dir: Path) -> Path:
    target = out_dir / f"runner-bundle-{version}.tar.gz"
    buffer = io.BytesIO()
    # mtime=0 in the gzip header as well, or two builds of the same tree differ in their sha256.
    compressed = gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0)
    with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as tar:
        entries = [(p, str(p.relative_to(BUNDLE))) for p in files]
        entries.append((out_dir / "ignored", "manifest.json"))
        payloads = {str(p.relative_to(BUNDLE)): p.read_bytes() for p in files}
        payloads["manifest.json"] = manifest_bytes
        for _, name in sorted(entries, key=lambda item: item[1]):
            data = payloads[name]
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o755 if name.endswith(".sh") else 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            tar.addfile(info, io.BytesIO(data))
    compressed.close()
    target.write_bytes(buffer.getvalue())
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "dist"), help="output directory")
    parser.add_argument(
        "--version", default=None, help="bundle version; defaults to the engine commit"
    )
    args = parser.parse_args()

    provenance = check_provenance()
    files = bundle_files()
    version = args.version or engine_commit()[:12]
    doc = manifest(version, provenance, files)
    manifest_bytes = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    archive = write_archive(version, files, manifest_bytes, out_dir)
    digest = sha256(archive.read_bytes())
    (out_dir / f"runner-bundle-{version}.manifest.json").write_bytes(manifest_bytes)

    print(f"bundle    {archive}")
    print(f"sha256    {digest}")
    print(f"files     {len(files)}")
    print(f"engine    {doc['engine_commit']}")
    print(f"content   {provenance.get('source_commit')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
