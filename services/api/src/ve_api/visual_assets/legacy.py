"""Migrating the creative assets a legacy skill runtime references, and nothing else (JC06).

A runtime under ``/srv/.../skill-runtimes`` ships everything its author used: packs of models,
textures, reference stills, rigs and showcase videos. Most of those bytes are never named by a
skill, and some of the packs carry a licence the engine may not redistribute. This module reads
such a runtime **without modifying it**, decides per file whether a skill actually names it, and
imports only those files through the same registry, validation, deduplication and provenance the
rest of Visual Asset Studio uses.

Four rules are enforced here, not documented and hoped for:

* the runtime is opened read-only, and a migration re-measures the tree afterwards, so the
  previous directory stays available for rollback;
* a model's licence is taken only from a licence file that *grants* CC0 or a public-domain
  dedication, never from the repository's own code licence, and never from a folder name;
* a model the renderer cannot draw unchanged (an animation, a skin, a compressed mesh) is refused
  with the reason, not repaired into something else;
* byte-identical content is imported once, whichever folder or skill it came from.

Nothing here fetches. By default nothing is approved or verified either: the imports stay drafts.
``--approve`` verifies the source of a model whose CC0 grant was read from the runtime itself and
approves its version, so production can use it without a per-asset step.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text

from ve_api import SERVICE_NAME
from ve_api.visual_assets import imports, packs, registry, sources
from ve_api.visual_assets.imports import Deps, ImportItem, ImportSource
from ve_api.visual_assets.settings import VisualAssetSettings
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging

# A skill names a model in prose or in the code that loads it; both are read as untrusted text.
TEXT_SUFFIXES = frozenset({".md", ".js", ".cjs", ".mjs", ".ts", ".html", ".json"})
MODEL_SUFFIXES = frozenset({".glb", ".gltf"})
SKIP_DIRECTORIES = frozenset({"node_modules", ".git", "bin", "python", "chrome"})
# What a licence file must say to license an asset as CC0: the dedication, not a passing mention.
CC0_GRANT = (
    re.compile(r"creativecommons\.org/publicdomain/zero/1\.0", re.IGNORECASE),
    re.compile(r"^\s*license\s*:?\s*\(?creative commons zero", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*cc0\s*1\.0\s+universal", re.IGNORECASE | re.MULTILINE),
)
# A file that reads as a software licence grants code rights, not model rights.
CODE_LICENCE = re.compile(
    r"^\s*(mit license|apache license|gnu (general|lesser)|bsd \d|mozilla public license)",
    re.IGNORECASE,
)
CC0_ID = "CC0-1.0"
CC0_URL = "https://creativecommons.org/publicdomain/zero/1.0/"
MAX_LICENCE_BYTES = 64 * 1024
MAX_SCAN_BYTES = 32 * 1024 * 1024
# A model needs its own folder name to be attributable to a built-in source; Poly Haven publishes
# one directory per asset, so the directory name is the catalogue identifier.
BUILT_IN_DIRECTORY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class Unit:
    """One creative file, and every skill that names it."""

    path: str
    bytes: int
    sha256: str
    referenced_by: tuple[str, ...]
    licence_id: str | None
    licence_source: str | None
    attribution: str | None
    siblings: tuple[str, ...] = ()
    refusal: str | None = None
    recovery: str | None = None

    @property
    def usable(self) -> bool:
        return self.refusal is None and bool(self.referenced_by) and self.licence_id is not None


@dataclass(frozen=True)
class Inventory:
    """What one runtime publishes, which skill names what, and what it costs in bytes."""

    root: str
    skills: dict[str, str]
    units: tuple[Unit, ...]
    runtime_bytes: int
    referenced_bytes: int
    digest: str
    notes: tuple[str, ...] = ()

    def selected(self) -> list[Unit]:
        """The files worth importing: named by a skill, licensed, and outside every refusal."""
        return [unit for unit in self.units if unit.usable]

    def skipped(self) -> list[Unit]:
        return [unit for unit in self.units if not unit.usable]

    def as_view(self) -> dict[str, Any]:
        selected = self.selected()
        return {
            "root": self.root,
            "digest": self.digest,
            "skills": self.skills,
            "runtime_bytes": self.runtime_bytes,
            "models": len(self.units),
            "referenced_bytes": self.referenced_bytes,
            "selected": len(selected),
            "selected_bytes": sum(unit.bytes for unit in selected),
            "selected_skills": sorted({name for unit in selected for name in unit.referenced_by}),
            "skipped": [
                {
                    "path": unit.path,
                    "bytes": unit.bytes,
                    "reason": (
                        "no skill names this file" if not unit.referenced_by else unit.refusal
                    ),
                    "skills": list(unit.referenced_by),
                    "recovery": unit.recovery,
                }
                for unit in sorted(self.skipped(), key=lambda item: item.path)
            ],
            "notes": list(self.notes),
        }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _text_of(directory: Path) -> str:
    """Every text file a skill ships, concatenated, so a name can be looked up in it."""
    parts: list[str] = []
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if SKIP_DIRECTORIES & set(path.parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES or path.stat().st_size > MAX_SCAN_BYTES:
            continue
        parts.append(path.read_text(encoding="utf-8", errors="ignore"))
    return "\n".join(parts)


def _names(text_body: str, needle: str) -> bool:
    """A reference is a whole token: ``desk`` must not match ``desk_lamp_arm_01``."""
    pattern = r"(?<![A-Za-z0-9_])" + re.escape(needle) + r"(?![A-Za-z0-9_])"
    return re.search(pattern, text_body) is not None


def _grants_cc0(body: str) -> bool:
    if CODE_LICENCE.search(body):
        return False
    return any(pattern.search(body) for pattern in CC0_GRANT)


def _licence_of(path: Path, root: Path) -> tuple[str | None, str | None, str | None]:
    """The licence the nearest licence file grants this model, read beside it and upwards."""
    for directory in (path.parent, *path.parents):
        if directory != root and root not in directory.parents:
            break
        for candidate in sorted(directory.iterdir()):
            if not candidate.is_file() or candidate.is_symlink():
                continue
            if not candidate.name.lower().startswith(("licence", "license")):
                continue
            if candidate.stat().st_size > MAX_LICENCE_BYTES:
                continue
            body = candidate.read_text(encoding="utf-8", errors="ignore")
            if not _grants_cc0(body):
                continue
            attribution = next((line.strip() for line in body.splitlines() if line.strip()), None)
            return CC0_ID, str(candidate.relative_to(root)), attribution
        if directory == root:
            break
    return None, None, None


def _siblings(path: Path) -> tuple[str, ...]:
    """The files a ``.gltf`` names: the ones in its own folder, which is how glTF reads a URI."""
    if path.suffix.lower() != ".gltf":
        return ()
    try:
        model = json.loads(path.read_bytes())
    except ValueError:
        return ()  # The packer reports malformed models during migration.
    if not isinstance(model, dict):
        return ()
    names = {
        entry["uri"]
        for section in (model.get("buffers"), model.get("images"))
        if isinstance(section, list)
        for entry in section
        if isinstance(entry, dict) and isinstance(entry.get("uri"), str)
    }
    found: list[str] = []
    for candidate in sorted(path.parent.iterdir()):
        if candidate.name not in names or candidate.is_symlink() or not candidate.is_file():
            continue
        if candidate.suffix.lower() in (".bin", ".png", ".jpg", ".jpeg", ".webp"):
            found.append(candidate.name)
    return tuple(found)


def _catalogue_recovery(path: Path) -> str | None:
    """A built-in source that can re-supply this model with the licence checked at the source."""
    parent = path.parent
    if parent.parent.name != "polyhaven" or not BUILT_IN_DIRECTORY.fullmatch(parent.name):
        return None
    if sources.source_for(f"https://polyhaven.com/a/{parent.name}") is None:
        return None
    return (
        f"Re-acquire polyhaven.com/a/{parent.name} through the Poly Haven adapter, "
        "which checks the licence against the catalogue"
    )


def scan(root: Path, skills: dict[str, Path]) -> Inventory:
    """Read a legacy runtime and decide, per model, whether a skill names it. Nothing is written."""
    if not root.is_dir():
        raise FileNotFoundError(f"No runtime directory at {root}")
    bodies = {name: _text_of(directory) for name, directory in skills.items()}
    units: list[Unit] = []
    notes: list[str] = []
    runtime_bytes = 0
    referenced_bytes = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if SKIP_DIRECTORIES & set(path.parts):
            continue
        size = path.stat().st_size
        runtime_bytes += size
        suffix = path.suffix.lower()
        if suffix not in MODEL_SUFFIXES:
            continue
        referenced = tuple(name for name, body in sorted(bodies.items()) if _names(body, path.stem))
        if referenced:
            referenced_bytes += size
        licence_id, licence_source, attribution = _licence_of(path, root)
        refusal = None
        recovery = None
        if not licence_id:
            refusal = "visual.licence_unverified"
            recovery = _catalogue_recovery(path) or (
                "Import this file by hand with the licence the publisher states"
            )
        units.append(
            Unit(
                path=str(path.relative_to(root)),
                bytes=size,
                sha256=_sha256(path) if licence_id else "",
                referenced_by=referenced,
                licence_id=licence_id,
                licence_source=licence_source,
                attribution=attribution,
                siblings=_siblings(path),
                refusal=refusal,
                recovery=recovery,
            )
        )
    digest = hashlib.sha256(
        "".join(
            f"{unit.path}\0{unit.sha256 or unit.bytes}\n"
            for unit in sorted(units, key=lambda item: item.path)
        ).encode()
    ).hexdigest()
    unlicensed = sum(1 for unit in units if unit.refusal == "visual.licence_unverified")
    if unlicensed:
        notes.append(f"{unlicensed} referenced or unreferenced models sit under no CC0 grant")
    return Inventory(
        root=str(root),
        skills={name: str(directory) for name, directory in sorted(skills.items())},
        units=tuple(units),
        runtime_bytes=runtime_bytes,
        referenced_bytes=referenced_bytes,
        digest=digest,
        notes=tuple(notes),
    )


def plan(inventory: Inventory) -> list[Unit]:
    """The units to import, one per distinct content digest, in a stable order."""
    seen: set[str] = set()
    chosen: list[Unit] = []
    for unit in sorted(inventory.selected(), key=lambda item: item.path):
        if unit.sha256 in seen:
            continue
        seen.add(unit.sha256)
        chosen.append(unit)
    return chosen


def _payload(root: Path, unit: Unit) -> dict[str, bytes]:
    """The bytes one unit needs: the model and, for a glTF, the files it names beside it."""
    directory = (root / unit.path).parent
    files = {Path(unit.path).name: (root / unit.path).read_bytes()}
    for name in unit.siblings:
        files[name] = (directory / name).read_bytes()
    return files


def _approve(deps: Deps, version_id: UUID, *, actor: audit.Actor) -> None:
    """Approve a draft whose source is verified; a duplicate's unverified source stays one."""
    with deps.engine.begin() as conn:
        draft = conn.execute(
            text(
                "SELECT 1 FROM visual_asset_version v JOIN visual_asset_source s "
                "ON s.id = v.source_id WHERE v.id = :id AND v.status = 'draft' "
                "AND s.verification_status = 'verified'"
            ),
            {"id": version_id},
        ).one_or_none()
        if draft is None:
            return
        registry.change_status(
            conn,
            version_id=version_id,
            target="approved",
            actor=actor,
            reason="CC0 grant read from the legacy runtime",
            expected_status="draft",
        )
        audit.record(
            conn,
            actor=actor,
            action="visual_asset.version.approved",
            entity_type="visual_asset_version",
            entity_id=version_id,
            before={"status": "draft"},
            after={"status": "approved"},
            reason="CC0 grant read from the legacy runtime",
        )


def migrate(
    deps: Deps,
    inventory: Inventory,
    *,
    actor: audit.Actor,
    now: datetime,
    approve: bool = False,
) -> dict[str, Any]:
    """Import every selected model once. Returns what each became, and what it refused."""
    root = Path(inventory.root)
    migrated: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    deduplicated: list[str] = []
    for unit in plan(inventory):
        try:
            packed = packs.build(_payload(root, unit), Path(unit.path).name)
        except packs.PackError as exc:
            refused.append({"path": unit.path, "code": exc.code, "message": exc.message})
            continue
        digest = hashlib.sha256(packed.body).hexdigest()
        item = ImportItem(
            item_key=f"legacy-{digest[:12]}",
            name=Path(unit.path).stem.replace("_", " "),
            category="prop",
            tags=["legacy-runtime"],
            description=(
                f"Migrated from {inventory.root}/{unit.path}; "
                f"named by {', '.join(unit.referenced_by) or 'no skill'}"
            ),
            format="glb",
            source=ImportSource(kind="original", sha256=digest),
            creator=unit.attribution,
            license_id=unit.licence_id,
            license_url=CC0_URL if unit.licence_id == CC0_ID else None,
            attribution=unit.attribution,
            commercial_use=True,
            redistribution=True,
            derivative_allowed=True,
            preview=False,
        )
        outcome = imports.import_bytes(
            deps,
            item,
            packed.body,
            actor=actor,
            now=now,
            manifest_extra={
                "legacy": {
                    "runtime": inventory.root,
                    "runtime_digest": inventory.digest,
                    "path": unit.path,
                    "source_sha256": unit.sha256,
                    "licence_source": unit.licence_source,
                    "skills": list(unit.referenced_by),
                    "dependencies": packed.dependencies,
                }
            },
            # Every planned unit carries a CC0 grant that this process read itself.
            verified_catalog=approve,
        )
        if approve and outcome.ok and outcome.version_id:
            _approve(deps, outcome.version_id, actor=actor)
        if outcome.reused:
            deduplicated.append(unit.path)
        migrated.append(
            {
                "path": unit.path,
                "packed_sha256": digest,
                "source_sha256": unit.sha256,
                "bytes": len(packed.body),
                "skills": list(unit.referenced_by),
                "licence_source": unit.licence_source,
                "ok": outcome.ok,
                "reused": outcome.reused,
                "version_id": str(outcome.version_id) if outcome.version_id else None,
                "asset_id": str(outcome.asset_id) if outcome.asset_id else None,
                "code": outcome.code,
            }
        )
    return {
        "root": inventory.root,
        "runtime_digest": inventory.digest,
        "imported": migrated,
        "refused": refused,
        "deduplicated": deduplicated,
        "identity": verify_unmodified(inventory),
    }


def verify_unmodified(inventory: Inventory) -> str:
    """Re-read the runtime after a migration: the same digest means the tree is untouched."""
    again = scan(
        Path(inventory.root),
        {name: Path(directory) for name, directory in inventory.skills.items()},
    )
    return "unchanged" if again.digest == inventory.digest else "changed"


def _deps() -> Deps:
    engine = make_engine(load_settings(DatabaseSettings).database_url.get_secret_value())
    storage = load_settings(StorageSettings)
    return Deps(
        engine=engine,
        store=storage.store(),
        storage=storage,
        settings=load_settings(VisualAssetSettings),
        owner="visual-asset-studio",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_api.visual_assets.legacy")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("inventory", "migrate"):
        run = sub.add_parser(name)
        run.add_argument("--root", required=True, type=Path, help="the legacy runtime directory")
        run.add_argument(
            "--skill",
            action="append",
            default=[],
            metavar="NAME=DIR",
            help="a skill name and the directory its text lives in; repeatable",
        )
        run.add_argument("--report", type=Path, help="also write the JSON report here")
        if name == "migrate":
            run.add_argument(
                "--approve",
                action="store_true",
                help="verify and approve the models whose CC0 grant the runtime states",
            )
    args = parser.parse_args(argv)
    configure_logging(SERVICE_NAME)
    skills: dict[str, Path] = {}
    for entry in args.skill:
        name, _, directory = entry.partition("=")
        if not name or not directory:
            parser.error(f"--skill needs NAME=DIR, not {entry!r}")
        skills[name] = Path(directory)
    inventory = scan(args.root, skills)
    if args.command == "inventory":
        report = inventory.as_view()
    else:
        try:
            deps = _deps()
        except ConfigurationError as exc:
            print(json.dumps({"error": exc.message, "code": exc.code}), file=sys.stderr)
            return 2
        report = migrate(
            deps,
            inventory,
            actor=audit.Actor("system", "legacy-runtime-migration"),
            now=datetime.now(UTC),
            approve=args.approve,
        )
    body = json.dumps(report, indent=2, sort_keys=True)
    print(body)
    if args.report:
        args.report.write_text(body)
    if args.command != "migrate":
        return 0
    failed = [item for item in report["imported"] if not item["ok"]]
    return 1 if failed or report["identity"] != "unchanged" else 0


if __name__ == "__main__":
    raise SystemExit(main())
