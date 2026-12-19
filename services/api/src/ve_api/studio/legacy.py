"""Read-only import of the Videos that live in video-editorial's Git, so Studio can show them.

    python -m ve_api.studio.legacy import --repo <checkout> --sha <commit> \
        [--dry-run] [--report <file>]

Nothing is guessed. A Video whose files do not say what Studio needs (front matter, a known status,
a preset for its brand and format) is skipped and listed in the report with the reason. The import
is idempotent: a document gets a new version only when its content changed, an asset is stored once
per content, and a Video already owned by Studio is never touched. Records made here have
``owner = git``; ``adopt`` is what hands one to Studio.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import mimetypes
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, text

from ve_api import SERVICE_NAME
from ve_api.studio import ingest, scenes
from ve_api.studio.editorial import front_matter
from ve_api.studio.workflow import latest_video_documents
from ve_orchestrator import artifacts
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging

log = logging.getLogger(SERVICE_NAME)
SYSTEM = audit.Actor("system", "studio-legacy-import")
# The legacy status words and what they mean in Studio. Anything else is reported, not mapped.
STATUS_MAP = {"READY_FOR_HANDOFF": "approved_for_handoff", "DRAFT": "draft"}
SKIPPED_DIRS = ("handoffs/intake/",)  # receipts of what was sent belong to intake, not to Studio


@dataclass
class VideoReport:
    video_id: str
    outcome: str = "imported"  # imported | skipped
    reasons: list[str] = field(default_factory=list)
    documents: int = 0
    assets: int = 0
    scenes: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass
class Report:
    sha: str
    dry_run: bool
    videos: list[VideoReport] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "sha": self.sha,
            "dry_run": self.dry_run,
            "imported": [v.video_id for v in self.videos if v.outcome == "imported"],
            "skipped": {v.video_id: v.reasons for v in self.videos if v.outcome == "skipped"},
            "notes": {v.video_id: v.notes for v in self.videos if v.notes},
            "documents": sum(v.documents for v in self.videos),
            "assets": sum(v.assets for v in self.videos),
            "scenes": sum(v.scenes for v in self.videos),
        }


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _topic_index(repo: Path) -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for path in sorted((repo / "topics").glob("TOP-*.md")):
        data = front_matter(_read(path) or "")
        key = data.get("topic_id") or data.get("id", "")  # older files name the topic `id`
        if key.startswith("TOP-"):
            found[key] = {
                **data,
                "topic_id": key,
                "_path": f"topics/{path.name}",
                "_alias": "" if data.get("topic_id") else "id",
            }
    return found


def _files(root: Path, base: str) -> list[tuple[str, Path]]:
    out = []
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()):
        rel = f"{base}/{path.relative_to(root).as_posix()}"
        inner = path.relative_to(root).as_posix()
        if path.name in ingest.IGNORED_NAMES or any(inner.startswith(d) for d in SKIPPED_DIRS):
            continue
        out.append((rel, path))
    return out


def plan_video(
    repo: Path, video_dir: Path, topics: dict[str, dict[str, str]], presets: set[str]
) -> tuple[VideoReport, dict[str, Any] | None]:
    """What to import for one Video folder, or why not. Reads files only."""
    name = video_dir.name
    report = VideoReport(name)
    manifest = _read(video_dir / "VIDEO.md")
    video = front_matter(manifest or "")
    if not video:
        report.outcome, report.reasons = "skipped", ["VIDEO.md is missing or has no front matter"]
        return report, None
    problems = [
        f"VIDEO.md lacks {k}"
        for k in ("video_id", "family_id", "language", "format", "edition")
        if not video.get(k)
    ]
    if video.get("video_id") and video["video_id"] != name:
        problems.append(f"video_id {video['video_id']!r} differs from its folder")
    if video.get("status") not in STATUS_MAP:
        problems.append(f"status {video.get('status')!r} has no Studio equivalent")
    family_dir = repo / "families" / name.rsplit("_", 3)[0]
    family = front_matter(_read(family_dir / "FAMILY.md") or "")
    if not family:
        problems.append("the Family has no FAMILY.md front matter")
    elif family.get("family_id") != video.get("family_id"):
        problems.append("VIDEO.md and FAMILY.md name different families")
    topic = topics.get(family.get("topic_id", "")) if family else None
    if family and topic is None:
        problems.append(f"topic {family.get('topic_id')!r} has no file under topics/")
    preset = f"{topic.get('brand_id')}-{video.get('format')}" if topic else ""
    if topic and preset not in presets:
        problems.append(f"no preset {preset!r} for this brand and format")
    if problems:
        report.outcome, report.reasons = "skipped", problems
        return report, None
    if topic and topic.get("_alias"):
        report.notes.append("the topic file names itself `id:`, not `topic_id:`")
    if not (video_dir / "storyboard.md").is_file():
        report.notes.append("no storyboard.md")
    if not (video_dir / "scenes.json").is_file():
        report.notes.append("no scenes.json")
    return report, {
        "video": video,
        "family": family,
        "topic": topic,
        "preset": preset,
        "dir": video_dir,
        "family_dir": family_dir,
    }


def _put_document(conn: Connection, scope: ingest.Placed, rel: str, body: str, media: str) -> bool:
    sha = hashlib.sha256(body.encode()).hexdigest()
    last = conn.execute(
        text(
            "SELECT version, body_sha256 FROM studio_document WHERE scope_type = :t "
            "AND scope_id = :i AND path = :p ORDER BY version DESC LIMIT 1"
        ),
        {"t": scope.scope_type, "i": scope.scope_id, "p": rel},
    ).one_or_none()
    if last is not None and last.body_sha256 == sha:
        return False
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES (:t, :i, :p, :v, :k, :m, :b, :h, :by)"
        ),
        {
            "t": scope.scope_type,
            "i": scope.scope_id,
            "p": rel,
            "v": 1 if last is None else last.version + 1,
            "k": scope.kind,
            "m": media,
            "b": body,
            "h": sha,
            "by": f"{SYSTEM.type}:{SYSTEM.id}",
        },
    )
    return True


def _put_asset(
    conn: Connection,
    engine: Engine,
    store: Any,
    settings: StorageSettings,
    scope: ingest.Placed,
    rel: str,
    path: Path,
) -> bool:
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    media = mimetypes.guess_type(path.name)[0]
    found = artifacts.find_asset(conn, settings.provider, sha, ingest.ASSET_ARTIFACT_TYPE)
    if found is None:
        upload = store.upload(settings.max_artifact_bytes)
        try:
            upload.write(data)
            measured = upload.seal()
            found = artifacts.register_asset(
                engine,
                settings,
                upload,
                measured,
                artifact_type=ingest.ASSET_ARTIFACT_TYPE,
                media_type=media,
                actor=SYSTEM,
            )
        finally:
            upload.abort()
    if conn.execute(
        text(
            "SELECT 1 FROM studio_asset WHERE scope_type = :t AND scope_id = :i AND path = :p "
            "AND artifact_id = :a AND superseded_by IS NULL"
        ),
        {"t": scope.scope_type, "i": scope.scope_id, "p": rel, "a": found.artifact_id},
    ).first():
        return False
    new_id = conn.execute(
        text(
            "INSERT INTO studio_asset (scope_type, scope_id, asset_id, artifact_id, path, role, "
            "provenance) VALUES (:t, :i, :aid, :a, :p, 'asset', CAST(:pr AS jsonb)) RETURNING id"
        ),
        {
            "t": scope.scope_type,
            "i": scope.scope_id,
            "aid": f"{rel}@{sha[:12]}",
            "a": found.artifact_id,
            "p": rel,
            "pr": json.dumps({"source": "git-import"}),
        },
    ).scalar_one()
    conn.execute(
        text(
            "UPDATE studio_asset SET superseded_by = :n WHERE scope_type = :t AND scope_id = :i "
            "AND path = :p AND superseded_by IS NULL AND id <> :n"
        ),
        {"n": new_id, "t": scope.scope_type, "i": scope.scope_id, "p": rel},
    )
    return True


def _store_files(
    conn: Connection,
    engine: Engine,
    store: Any,
    settings: StorageSettings,
    files: list[tuple[str, Path]],
    report: VideoReport,
) -> None:
    for rel, path in files:
        try:
            placed = ingest.place(rel)
        except Exception:  # a path outside the allowed folders
            report.notes.append(f"{rel}: outside the folders Studio keeps, not imported")
            continue
        if placed.is_asset:
            if path.stat().st_size > settings.max_artifact_bytes:
                report.notes.append(f"{rel}: larger than the artifact limit, not imported")
                continue
            report.assets += _put_asset(conn, engine, store, settings, placed, rel, path)
            continue
        body = _read(path)
        if body is None or len(body.encode()) > ingest.MAX_DOCUMENT_BYTES:
            report.notes.append(
                f"{rel}: not text or over {ingest.MAX_DOCUMENT_BYTES} bytes, not imported"
            )
            continue
        media = "application/json" if path.suffix == ".json" else "text/markdown"
        report.documents += _put_document(conn, placed, rel, body, media)


def _import_one(
    engine: Engine,
    store: Any,
    settings: StorageSettings,
    repo: Path,
    sha: str,
    unit: dict[str, Any],
    report: VideoReport,
) -> None:
    video, family, topic = unit["video"], unit["family"], unit["topic"]
    with engine.begin() as conn:
        owned = conn.execute(
            text("SELECT owner FROM studio_video WHERE video_id = :v"), {"v": video["video_id"]}
        ).scalar_one_or_none()
        if owned == "studio":
            report.outcome, report.reasons = "skipped", ["already owned by Studio"]
            return
        taken = conn.execute(
            text("SELECT family_id FROM studio_family WHERE family_slug = :s"),
            {"s": family["family_slug"]},
        ).scalar_one_or_none()
        if taken not in (None, family["family_id"]):
            report.outcome, report.reasons = (
                "skipped",
                [f"slug {family['family_slug']!r} belongs to another family"],
            )
            return
        conn.execute(
            text(
                "INSERT INTO studio_topic (topic_id, title, brand_id, owner) "
                "VALUES (:t, :title, :b, 'git') ON CONFLICT DO NOTHING"
            ),
            {
                "t": topic["topic_id"],
                "title": topic.get("title", topic["topic_id"]),
                "b": topic["brand_id"],
            },
        )
        conn.execute(
            text(
                "INSERT INTO studio_family (family_id, family_slug, title, topic_id, series_id, "
                "episode_number, owner) VALUES (:i, :s, :title, :t, :ser, :ep, 'git') "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "i": family["family_id"],
                "s": family["family_slug"],
                "title": family.get("title", family["family_slug"]),
                "t": topic["topic_id"],
                "ser": family.get("series_id"),
                "ep": int(family["episode_number"])
                if family.get("episode_number", "").isdigit()
                else None,
            },
        )
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                "preset_key, mode, owner, editorial_status, video_revision) "
                "VALUES (:v, :f, :l, :fmt, :e, :p, "
                "'manual', 'git', :s, :r) ON CONFLICT (video_id) DO UPDATE SET "
                "editorial_status = :s, video_revision = :r, updated_at = now()"
            ),
            {
                "v": video["video_id"],
                "f": family["family_id"],
                "l": video["language"],
                "fmt": video["format"],
                "e": video["edition"],
                "p": unit["preset"],
                "s": STATUS_MAP[video["status"]],
                "r": int(video["video_revision"])
                if video.get("video_revision", "").isdigit()
                else 1,
            },
        )
        files = (
            _files(unit["dir"], f"videos/{unit['dir'].name}")
            + _files(unit["family_dir"], f"families/{unit['family_dir'].name}")
            + [(topic["_path"], repo / topic["_path"])]
        )
        _store_files(conn, engine, store, settings, files, report)
        report.scenes = scenes.sync_scenes(
            conn, video["video_id"], latest_video_documents(conn, video["video_id"])
        )
        audit.record(
            conn,
            actor=SYSTEM,
            action="studio.legacy.imported",
            entity_type="studio_video",
            entity_id=video["video_id"],
            after={"sha": sha, "documents": report.documents, "assets": report.assets},
        )


def import_repo(
    engine: Engine,
    store: Any,
    settings: StorageSettings,
    repo: Path,
    sha: str,
    *,
    dry_run: bool,
    only: str | None = None,
) -> Report:
    report = Report(sha, dry_run)
    with engine.connect() as conn:
        presets = {
            r[0] for r in conn.execute(text("SELECT preset_key FROM studio_preset WHERE active"))
        }
    topics = _topic_index(repo)
    for video_dir in sorted(p for p in (repo / "videos").iterdir() if p.is_dir()):
        if only is not None and video_dir.name != only:
            continue
        one, unit = plan_video(repo, video_dir, topics, presets)
        report.videos.append(one)
        if unit is None:
            continue
        if dry_run:
            files = _files(video_dir, "videos/x") + _files(unit["family_dir"], "families/x")
            one.notes.append(f"{len(files)} files would be read")
            continue
        _import_one(engine, store, settings, repo, sha, unit, one)
    return report


def adopt(
    engine: Engine, store: Any, settings: StorageSettings, repo: Path, sha: str, video_id: str
) -> dict[str, Any]:
    """Import the Video once more from ``sha`` (so no Git edit is lost), then hand it to Studio.

    The Video goes back to review in assisted mode with its script gate pending; from there the
    owner can ask for changes, which runs a revise task, and approve to package and send a new
    revision. The caller adds the id to video-editorial's ``config/studio-owned.txt`` afterwards.
    """
    from ve_api.studio import workflow
    from ve_orchestrator.errors import ConflictError, NotFoundError
    from ve_orchestrator.execution.transitions import utcnow

    report = import_repo(engine, store, settings, repo, sha, dry_run=False, only=video_id)
    if not report.videos:
        raise NotFoundError("No such Video folder in the checkout", code="studio.video_not_found")
    if report.videos[0].outcome != "imported":
        raise ConflictError(
            "The Video could not be imported: " + "; ".join(report.videos[0].reasons),
            code="studio.adopt_not_importable",
        )
    with engine.begin() as conn:
        busy = conn.execute(
            text(
                "SELECT 1 FROM studio_task WHERE video_id = :v "
                "AND status IN ('queued', 'claimed', 'hold')"
            ),
            {"v": video_id},
        ).first()
        if busy:
            raise ConflictError("The Video has open tasks", code="studio.adopt_busy")
        conn.execute(
            text(
                "UPDATE studio_video SET owner = 'studio', mode = 'assisted', "
                "editorial_status = 'in_review', updated_at = now(), "
                "gate_policy = CAST(:g AS jsonb) WHERE video_id = :v"
            ),
            {"v": video_id, "g": json.dumps({"mode": "assisted", "adopted_from": sha})},
        )
        workflow.open_script_review(conn, video_id, "assisted", utcnow())
        audit.record(
            conn,
            actor=SYSTEM,
            action="studio.legacy.adopted",
            entity_type="studio_video",
            entity_id=video_id,
            after={"sha": sha},
        )
    return {"video_id": video_id, "owner": "studio", "sha": sha}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_api.studio.legacy")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("import", help="import the Videos of a video-editorial checkout")
    run.add_argument("--repo", required=True, type=Path)
    run.add_argument("--sha", required=True, help="the commit the checkout is at")
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--report", type=Path, help="also write the report here as JSON")
    take = sub.add_parser("adopt", help="hand one imported Video to Studio")
    take.add_argument("--repo", required=True, type=Path)
    take.add_argument("--sha", required=True)
    take.add_argument("--video", required=True)
    args = parser.parse_args(argv)
    configure_logging(SERVICE_NAME)
    try:
        engine = make_engine(load_settings(DatabaseSettings).database_url.get_secret_value())
        settings = load_settings(StorageSettings)
    except ConfigurationError as exc:
        log.error(exc.message, extra={"fields": {"code": exc.code, **exc.details}})
        return 2
    if args.command == "adopt":
        done = adopt(engine, settings.store(), settings, args.repo, args.sha, args.video)
        print(json.dumps(done))
        return 0
    result = import_repo(
        engine, settings.store(), settings, args.repo, args.sha, dry_run=args.dry_run
    ).as_dict()
    text_out = json.dumps(result, indent=2, ensure_ascii=False)
    if args.report:
        args.report.write_text(text_out + "\n", encoding="utf-8")
    print(text_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
