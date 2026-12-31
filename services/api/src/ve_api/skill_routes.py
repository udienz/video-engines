"""The owner's skill library: create, import, edit, validate, enable, roll back, and remove.

System skills travel in the runner bundle and are read-only here. A custom skill is stored as
immutable versions: editing writes a new version, rollback moves the current pointer back, and
removal keeps every version so a queued or historical production still finds the one it pinned.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from ve_api import skill_lifecycle as lifecycle
from ve_api import skill_readiness, skill_repair
from ve_api.asset_store import store_bytes
from ve_api.owner_auth import CurrentOwner
from ve_api.visual_assets import skills as bundle_skills
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_persistence import audit

router = APIRouter(prefix="/v1/owner/skills", tags=["owner-skills"])

GITHUB = re.compile(
    r"^https://github\.com/([^/]+)/([^/]+?)(?:\.git)?(?:/tree/([^/]+)(?:/(.*))?)?/?$"
)
GITHUB_BLOB = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$")
MAX_FETCH_BYTES = 8 * 1024 * 1024


class SkillFileInput(BaseModel):
    path: Annotated[str, Field(min_length=1, max_length=400)]
    content: str


class SkillWrite(BaseModel):
    name: str | None = None
    skill_md: str | None = None
    files: list[SkillFileInput] = Field(default_factory=list)
    source: dict[str, Any] | None = None


class SkillImport(BaseModel):
    url: str | None = None
    zip_base64: str | None = None
    skill_md: str | None = None
    files: list[SkillFileInput] = Field(default_factory=list)
    name: str | None = None


class RollbackBody(BaseModel):
    version: Annotated[int, Field(ge=1)]


class SkillFileView(BaseModel):
    path: str
    bytes: int
    sha256: str
    content: str


class RequirementView(BaseModel):
    name: str
    kind: str
    status: str
    detail: str
    recovery: str


class RecoveryView(BaseModel):
    code: str
    message: str


class PinnedAssetView(BaseModel):
    """One registry asset a skill version pins, and the other skills that reuse it."""

    slug: str
    status: str
    version_id: str
    version: int | None = None
    sha256: str
    license: str | None = None
    format: str | None = None
    used_by: list[str] = Field(default_factory=list)


class ReadinessView(BaseModel):
    """What the engine checked, and what still stands between this version and use."""

    ready: bool
    checks: dict[str, str]
    requirements: list[RequirementView]
    recovery: list[RecoveryView]
    assets: list[PinnedAssetView] = Field(default_factory=list)


class SkillVersionView(BaseModel):
    version: int
    digest: str
    skill_md_sha256: str
    status: str
    findings: list[dict[str, str]]
    created_at: datetime
    source: dict[str, Any]
    repair: dict[str, Any] | None = None
    readiness: ReadinessView | None = None


class SkillSummary(BaseModel):
    name: str
    origin: str
    description: str
    enabled: bool
    removed: bool
    protected: bool
    user_invocable: bool
    styles: list[str]
    tags: list[str]
    current_version: int | None
    digest: str | None
    status: str
    source: dict[str, Any]
    readiness: ReadinessView | None = None


class SkillDetail(SkillSummary):
    files: list[SkillFileView] = Field(default_factory=list)
    versions: list[SkillVersionView] = Field(default_factory=list)


def _system_names(request: Request) -> set[str]:
    """Bundle skill names no custom skill has replaced (a synced skill may replace one)."""
    settings = request.app.state.settings
    names = {
        meta.name
        for meta in bundle_skills.skill_index(
            Path(str(settings.studio_skills_dir)),
            Path(str(settings.studio_skills_provenance)),
        )
    }
    with request.app.state.engine.connect() as conn:
        replaced = conn.scalars(
            text("SELECT name FROM studio_skill WHERE removed_at IS NULL AND name = ANY(:n)"),
            {"n": sorted(names)},
        ).all()
    return names - set(replaced)


def _system_summaries(request: Request) -> list[SkillSummary]:
    settings = request.app.state.settings
    root = Path(str(settings.studio_skills_dir))
    metas = bundle_skills.skill_index(root, Path(str(settings.studio_skills_provenance)))
    return [
        SkillSummary(
            name=meta.name,
            origin="system",
            description=meta.description,
            enabled=True,
            removed=False,
            protected=True,
            user_invocable=meta.user_invocable,
            styles=list(meta.styles),
            tags=list(meta.tags),
            current_version=None,
            digest=meta.digest,
            status="validated" if meta.trusted else "failed",
            source={"kind": "bundle"},
        )
        for meta in metas
    ]


def _row(conn: Connection, name: str) -> Any:
    return conn.execute(
        text(
            "SELECT s.name, s.enabled, s.current_version, s.source, s.removed_at, "
            "v.version, v.digest, v.skill_md_sha256, v.metadata, v.validation, "
            "v.source AS version_source, v.created_at FROM studio_skill s "
            "LEFT JOIN studio_skill_version v ON v.skill_name = s.name "
            "AND v.version = s.current_version WHERE s.name = :n"
        ),
        {"n": name},
    ).one_or_none()


def _summary(row: Any) -> SkillSummary:
    metadata = row.metadata or {}
    validation = row.validation or {}
    status = str(validation.get("status") or "pending")
    return SkillSummary(
        name=row.name,
        origin="custom",
        description=str(metadata.get("description") or ""),
        enabled=bool(row.enabled),
        removed=row.removed_at is not None,
        protected=False,
        user_invocable=bool(metadata.get("user_invocable", True)),
        styles=list(bundle_skills.production_styles(metadata)),
        tags=[str(tag) for tag in metadata.get("tags") or ()],
        current_version=row.current_version,
        digest=row.skill_md_sha256,
        status=status,
        source=lifecycle.source_view(row.source),
        readiness=(
            _readiness_view(validation.get("readiness") or {}, status)
            if row.current_version is not None
            else None
        ),
    )


def _readiness_view(record: dict[str, Any], status: str) -> ReadinessView:
    """The readiness recorded with a version, so history keeps what was true when it was checked."""
    stored = record or {}
    checks = dict(stored.get("checks") or {})
    requirements = list(stored.get("requirements") or [])
    return ReadinessView(
        ready=(
            status == "validated"
            and bool(checks)
            and all(str(value) == "ok" for value in checks.values())
            and all(item.get("status") == "ok" for item in requirements)
        ),
        checks=checks,
        requirements=[RequirementView(**item) for item in requirements],
        recovery=[RecoveryView(**item) for item in stored.get("recovery") or []],
        assets=[PinnedAssetView(**item) for item in stored.get("assets") or []],
    )


def _version_views(conn: Connection, name: str) -> list[SkillVersionView]:
    rows = conn.execute(
        text(
            "SELECT version, digest, skill_md_sha256, validation, source, created_at "
            "FROM studio_skill_version WHERE skill_name = :n ORDER BY version DESC"
        ),
        {"n": name},
    ).all()
    views: list[SkillVersionView] = []
    for row in rows:
        validation = row.validation or {}
        views.append(
            SkillVersionView(
                version=row.version,
                digest=row.digest,
                skill_md_sha256=row.skill_md_sha256,
                status=str(validation.get("status") or "pending"),
                findings=list(validation.get("findings") or []),
                created_at=row.created_at,
                source=lifecycle.source_view(row.source),
                repair=validation.get("repair"),
                readiness=_readiness_view(
                    validation.get("readiness") or {}, str(validation.get("status") or "pending")
                ),
            )
        )
    return views


def _files(
    request: Request, conn: Connection, manifest: list[dict[str, Any]]
) -> list[SkillFileView]:
    found: list[SkillFileView] = []
    for item in manifest:
        key = conn.execute(
            text("SELECT object_key FROM artifact WHERE id = :i"),
            {"i": UUID(str(item["artifact_id"]))},
        ).scalar_one_or_none()
        if key is None:
            continue
        data = Path(request.app.state.store.readable_path(key)).read_bytes()
        if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ConflictError("Restore the pinned skill artifact", code="skill.digest_mismatch")
        found.append(
            SkillFileView(
                path=str(item["path"]),
                bytes=len(data),
                sha256=str(item["sha256"]),
                content=data.decode("utf-8", "replace"),
            )
        )
    return found


def _system_detail(request: Request, name: str) -> SkillDetail:
    settings = request.app.state.settings
    root = Path(str(settings.studio_skills_dir))
    metas = bundle_skills.skill_index(root, Path(str(settings.studio_skills_provenance)))
    meta = next((item for item in metas if item.name == name), None)
    if meta is None:
        raise NotFoundError("No such skill", code="skill.not_found")
    folder = root / name
    files = []
    for path in sorted(folder.rglob("*")):
        if path.is_file() and not path.is_symlink():
            data = path.read_bytes()
            files.append(
                SkillFileView(
                    path=str(path.relative_to(folder)),
                    bytes=len(data),
                    sha256=hashlib.sha256(data).hexdigest(),
                    content=data.decode("utf-8", "replace"),
                )
            )
    return SkillDetail(
        **_system_summaries(request)[[m.name for m in metas].index(name)].model_dump(),
        files=files,
        versions=[],
    )


@router.get("")
def list_skills(request: Request, who: CurrentOwner) -> list[SkillSummary]:
    """Every skill the owner may read: the protected system ones and the custom library."""
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT s.name, s.enabled, s.current_version, s.source, s.removed_at, "
                "v.version, v.digest, v.skill_md_sha256, v.metadata, v.validation, "
                "v.source AS version_source, v.created_at FROM studio_skill s "
                "LEFT JOIN studio_skill_version v ON v.skill_name = s.name "
                "AND v.version = s.current_version ORDER BY s.name"
            )
        ).all()
    return _system_summaries(request) + [_summary(row) for row in rows]


@router.get("/sync/status")
def sync_status(request: Request, who: CurrentOwner) -> dict[str, Any]:
    """The skills repository setting and the result of its last check."""
    from ve_api import skill_sync

    setting = skill_sync.configured(request.app)
    state = getattr(request.app.state, "skill_sync", None) or {}
    return {
        "enabled": setting is not None,
        "url": setting[0] if setting else None,
        "ref": setting[1] if setting else None,
        "last": state.get("report"),
    }


@router.post("/sync")
def sync_now(request: Request, who: CurrentOwner) -> dict[str, Any]:
    """Check the skills repository now instead of waiting for the next interval."""
    from ve_api import skill_sync

    if skill_sync.configured(request.app) is None:
        raise UnprocessableError(
            "The skills repository is turned off in Settings", code="skill.sync_not_configured"
        )
    request.app.state.__dict__.setdefault("skill_sync", {"at": 0.0, "report": None})["at"] = 0.0
    skill_sync.run_if_due(request.app)
    return {"last": request.app.state.skill_sync["report"]}


@router.get("/{name}")
def read_skill(request: Request, name: str, who: CurrentOwner) -> SkillDetail:
    return _detail(request, name)


def _detail(request: Request, name: str) -> SkillDetail:
    if name in _system_names(request):
        return _system_detail(request, name)
    with request.app.state.engine.connect() as conn:
        row = _row(conn, name)
        if row is None:
            raise NotFoundError("No such skill", code="skill.not_found")
        summary = _summary(row)
        validation = row.validation or {}
        manifest = []
        if row.current_version is not None:
            manifest = lifecycle.manifest_for(conn, name, row.current_version)
        fields = summary.model_dump()
        fields["readiness"] = (
            ReadinessView(
                **skill_readiness.live(
                    conn,
                    row.metadata or {},
                    validation,
                    lease_seconds=request.app.state.execution.lease_seconds,
                )
            )
            if row.current_version is not None
            else None
        )
        return SkillDetail(
            **fields,
            files=_files(request, conn, manifest),
            versions=_version_views(conn, name),
        )


def _store_package(
    request: Request, files: dict[str, bytes], actor: audit.Actor
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    stored: dict[str, tuple[UUID, str, int]] = {}
    for path in sorted(files):
        asset = store_bytes(
            request.app.state.store,
            request.app.state.engine,
            request.app.state.storage,
            files[path],
            artifact_type=lifecycle.ARTIFACT_TYPE,
            media_type="text/plain; charset=utf-8",
            actor=actor,
        )
        stored[path] = (asset.artifact_id, asset.sha256, asset.size_bytes)
    manifest = lifecycle.manifest_of(files, stored)
    return manifest, {
        "files": [
            {"path": item["path"], "sha256": item["sha256"], "bytes": item["bytes"]}
            for item in manifest
        ]
    }


def _write(
    request: Request,
    *,
    name: str,
    files: dict[str, bytes],
    source: dict[str, Any],
    actor: audit.Actor,
    create: bool,
    replace_system: bool = False,
) -> SkillDetail:
    if not lifecycle.SKILL_NAME.fullmatch(name):
        raise UnprocessableError(
            "The skill name is not a safe identifier", code="skill.name_invalid"
        )
    reserved = frozenset() if replace_system else frozenset(_system_names(request))
    if create and name in reserved:
        raise ConflictError("A system skill has this name", code="skill.name_reserved")
    original = dict(files)
    if "SKILL.md" in files:
        files["SKILL.md"] = lifecycle.quote_description(files["SKILL.md"])
        lifecycle._bounded(files)
    quoted = files != original
    metadata, validation = lifecycle.validate(name, files, reserved=reserved, now=datetime.now(UTC))
    repair = skill_repair.repair(request, files, validation)
    if quoted:
        repair["quoted_description"] = True
    if repair:
        metadata, validation = lifecycle.validate(
            name, files, reserved=reserved, now=datetime.now(UTC)
        )
        validation["repair"] = repair
    manifest, package = _store_package(request, files, actor)
    if repair:
        original_manifest = [item for item in manifest if item["path"] in original]
        if quoted:
            original_manifest, _ = _store_package(request, original, actor)
        package["original_manifest"] = original_manifest
        package["original_digest"] = lifecycle.digest_of(original_manifest)
        validation["findings"].append(
            {
                "severity": "info",
                "code": "skill.reference_repaired",
                "message": "Resolved supporting documents from this package",
            }
        )
    digest = lifecycle.digest_of(manifest)
    with request.app.state.engine.begin() as conn:
        skill_readiness.check(request, conn, name, manifest, metadata, validation)
        # Serialize version allocation and promotion with edits, rollback and removal.
        conn.execute(text("SELECT name FROM studio_skill WHERE name = :n FOR UPDATE"), {"n": name})
        row = _row(conn, name)
        if create and row is not None and row.removed_at is None:
            raise ConflictError("A skill with this name already exists", code="skill.name_exists")
        if row is not None and row.removed_at is not None:
            if not create:
                raise ConflictError("A removed skill cannot be edited", code="skill.removed")
            # Creating the same name again revives it: the versions stay (a historical task still
            # materializes what it pinned) and the numbering continues from the last one.
            conn.execute(
                text("UPDATE studio_skill SET removed_at = NULL WHERE name = :n"), {"n": name}
            )
            row = _row(conn, name)
        if row is None:
            conn.execute(
                text(
                    "INSERT INTO studio_skill (name, enabled, current_version, source) "
                    "VALUES (:n, false, NULL, CAST(:s AS jsonb))"
                ),
                {"n": name, "s": lifecycle.jsonb(source)},
            )
            row = _row(conn, name)
        version = int(
            conn.execute(
                text(
                    "SELECT coalesce(max(version), 0) + 1 FROM studio_skill_version "
                    "WHERE skill_name = :n"
                ),
                {"n": name},
            ).scalar_one()
        )
        conn.execute(
            text(
                "INSERT INTO studio_skill_version (skill_name, version, digest, skill_md_sha256, "
                "manifest, metadata, validation, source, created_by) VALUES "
                "(:n, :v, :d, :m, CAST(:mf AS jsonb), CAST(:md AS jsonb), "
                "CAST(:va AS jsonb), CAST(:s AS jsonb), :by)"
            ),
            {
                "n": name,
                "v": version,
                "d": digest,
                "m": next(item["sha256"] for item in manifest if item["path"] == "SKILL.md")
                if manifest
                else "0" * 64,
                "mf": lifecycle.jsonb(manifest),
                "md": lifecycle.jsonb(metadata),
                "va": lifecycle.jsonb(validation),
                "s": lifecycle.jsonb({**source, "package": package}),
                "by": actor.id,
            },
        )
        # A version that failed validation never becomes the enabled one: the selector only lists
        # skills whose current version was validated. Installing a skill that passes validation
        # makes it ready to use, so a create or import enables it; an edit keeps the owner's choice.
        validated = validation["status"] == "validated"
        # A rejected update is visible in history, not a revocation of the previous version.
        promote = create or validated or (row.validation or {}).get("status") != "validated"
        if promote:
            owner_disabled = not create and (row.source or {}).get(
                "owner_disabled",
                not row.enabled and (row.validation or {}).get("status") == "validated",
            )
            conn.execute(
                text(
                    "UPDATE studio_skill SET current_version = :v, source = CAST(:s AS jsonb), "
                    "enabled = (enabled OR :auto) AND :ok, updated_at = now() WHERE name = :n"
                ),
                {
                    "v": version,
                    "n": name,
                    "s": lifecycle.jsonb({**source, "owner_disabled": owner_disabled}),
                    "ok": validated,
                    "auto": not owner_disabled,
                },
            )
        audit.record(
            conn,
            actor=actor,
            action="skill.version.created",
            entity_type="studio_skill",
            entity_id=name,
            after={
                "version": version,
                "digest": digest,
                "status": validation["status"],
                "current_version": version if promote else row.current_version,
                "repair_attempts": repair.get("attempts", validation.get("repair_attempts", 0)),
                "original_digest": package.get("original_digest"),
                "findings": len(validation["findings"]),
            },
        )
    return _detail(request, name)


@router.post("", status_code=201)
def create_skill(request: Request, body: SkillWrite, who: CurrentOwner) -> SkillDetail:
    package = lifecycle.parse_import(body.model_dump())
    name = (body.name or lifecycle.declared_name(package.files) or "").strip()
    if not name:
        raise UnprocessableError("The skill needs a name", code="skill.name_invalid")
    return _write(
        request,
        name=name,
        files=package.files,
        source=body.source or {"kind": "manual"},
        actor=who.actor,
        create=True,
    )


@router.put("/{name}")
def edit_skill(request: Request, name: str, body: SkillWrite, who: CurrentOwner) -> SkillDetail:
    package = lifecycle.parse_import(body.model_dump())
    with request.app.state.engine.connect() as conn:
        row = _row(conn, name)
    if row is None:
        raise NotFoundError("No such skill", code="skill.not_found")
    source = body.source or lifecycle.source_view(row.source) or {"kind": "manual"}
    return _write(
        request, name=name, files=package.files, source=source, actor=who.actor, create=False
    )


def _public(url: str) -> None:
    """Refuse a URL that is not http(s) or that resolves inside the network."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise UnprocessableError("Only an http(s) URL can be imported", code="skill.source_invalid")
    for info in socket.getaddrinfo(parts.hostname or "", None):
        address = ipaddress.ip_address(info[4][0])
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_reserved
        ):
            raise UnprocessableError(
                "The URL points inside the network", code="skill.source_invalid"
            )


def _fetch(url: str) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Fetch a package from an http(s) URL, refusing private targets."""
    source_url = url
    blob = GITHUB_BLOB.match(url)
    if blob:
        owner, repo, ref, path = blob.groups()
        url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
    else:
        repo = GITHUB.match(url)
        if repo:
            owner, name, ref, path = repo.groups()
            branch = ref or "main"
            archive = f"https://codeload.github.com/{owner}/{name}/zip/refs/heads/{branch}"
            url = archive
    data = _download(url)
    if data[:4] == b"PK\x03\x04":
        return lifecycle.files_from_zip(data), {"kind": "url", "url": source_url}
    return {"SKILL.md": data}, {"kind": "url", "url": source_url}


def fetch_repo(owner_repo_url: str, ref: str) -> bytes:
    """The ZIP of one branch of a public GitHub repository."""
    match = GITHUB.match(owner_repo_url)
    if not match:
        raise UnprocessableError("Not a GitHub repository address", code="skill.source_invalid")
    owner, name = match.group(1), match.group(2)
    return _download(f"https://codeload.github.com/{owner}/{name}/zip/refs/heads/{ref}")


def _download(url: str) -> bytes:
    _public(url)
    request = urllib.request.Request(  # noqa: S310 - scheme checked above
        url, headers={"User-Agent": "video-engines-skill-import/1.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            _public(response.url)  # a redirect may point somewhere private
            data = bytes(response.read(MAX_FETCH_BYTES + 1))
            if len(data) > MAX_FETCH_BYTES:
                raise UnprocessableError("The source is too large", code="skill.package_too_large")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UnprocessableError(
            f"The source could not be fetched: {type(exc).__name__}",
            code="skill.source_unreachable",
        ) from exc
    return data


@router.post("/import", status_code=201)
def import_skill(request: Request, body: SkillImport, who: CurrentOwner) -> SkillDetail:
    if body.url:
        files, source = _fetch(body.url)
    else:
        package = lifecycle.parse_import(body.model_dump())
        files, source = package.files, package.source
    name = (body.name or lifecycle.declared_name(files) or "").strip()
    if not name:
        raise UnprocessableError("The package does not name a skill", code="skill.name_invalid")
    return _write(request, name=name, files=files, source=source, actor=who.actor, create=True)


@router.post("/{name}/update")
def update_skill(request: Request, name: str, who: CurrentOwner) -> SkillDetail:
    """Fetch the stored source again; a changed package becomes a new version."""
    with request.app.state.engine.connect() as conn:
        row = _row(conn, name)
        main = conn.execute(
            text("SELECT source FROM studio_skill WHERE name = :n"), {"n": name}
        ).scalar_one_or_none()
    if row is None or main is None:
        raise NotFoundError("No such skill", code="skill.not_found")
    source = lifecycle.source_view(main or {})
    if source.get("kind") != "url" or not source.get("url"):
        raise UnprocessableError(
            "This skill has no source to update from", code="skill.source_missing"
        )
    files, fetched = _fetch(str(source["url"]))
    return _write(request, name=name, files=files, source=fetched, actor=who.actor, create=False)


def _recheck(
    request: Request, conn: Connection, name: str, version: int, *, require_ready: bool = False
) -> tuple[dict[str, Any], dict[str, Any]]:
    record = conn.execute(
        text(
            "SELECT manifest, digest, metadata, validation FROM studio_skill_version "
            "WHERE skill_name=:n AND version=:v"
        ),
        {"n": name, "v": version},
    ).one()
    manifest = record.manifest
    if lifecycle.digest_of(manifest) != record.digest:
        raise ConflictError("Restore the pinned package manifest", code="skill.digest_mismatch")
    files = {item.path: item.content.encode() for item in _files(request, conn, manifest)}
    metadata, validation = lifecycle.validate(
        name, files, reserved=frozenset(_system_names(request)), now=datetime.now(UTC)
    )
    metadata["asset_versions"] = record.metadata.get("asset_versions", {})
    for key in ("repair", "repair_attempts", "repair_error"):
        if key in record.validation:
            validation[key] = record.validation[key]
    skill_readiness.check(request, conn, name, manifest, metadata, validation)
    if require_ready and validation["status"] != "validated":
        raise UnprocessableError(
            "Restore the required skill dependencies",
            code="skill.not_validated",
            details={"findings": validation["findings"]},
        )
    return metadata, validation


def recover_dependencies(app: Any) -> None:
    """Retry only transient dependency failures on the existing Studio recovery pass."""
    request = Request({"type": "http", "app": app})
    with app.state.engine.connect() as conn:
        names = conn.scalars(
            text(
                "SELECT s.name FROM studio_skill s JOIN studio_skill_version v "
                "ON v.skill_name=s.name AND v.version=s.current_version "
                "WHERE NOT s.enabled AND s.removed_at IS NULL "
                "AND v.validation->>'status'='failed' AND v.validation ? 'smoke' ORDER BY s.name"
            )
        ).all()
    for name in names:
        with app.state.engine.begin() as conn:
            locked = conn.scalar(
                text(
                    "SELECT name FROM studio_skill WHERE name=:n AND NOT enabled "
                    "AND removed_at IS NULL FOR UPDATE SKIP LOCKED"
                ),
                {"n": name},
            )
            if not locked:
                continue
            row = _row(conn, name)
            if (row.source or {}).get("owner_disabled") or not row.validation.get("smoke"):
                continue
            errors = {f["code"] for f in row.validation["findings"] if f["severity"] == "error"}
            if not errors or errors - {"skill.capability_missing", "skill.asset_unavailable"}:
                continue
            requirements = skill_readiness.prepare(
                conn, row.metadata, lease_seconds=app.state.execution.lease_seconds
            )
            if any(item["status"] != "ok" for item in requirements):
                continue
            try:
                metadata, validation = _recheck(request, conn, name, row.current_version)
            except (ConflictError, UnprocessableError, OSError):
                continue
            if validation["status"] == "validated":
                _save_validation(conn, row, metadata, validation, audit.Actor("system", "studio"))


@router.post("/{name}/validate")
def validate_skill(request: Request, name: str, who: CurrentOwner) -> SkillDetail:
    with request.app.state.engine.begin() as conn:
        conn.execute(text("SELECT name FROM studio_skill WHERE name = :n FOR UPDATE"), {"n": name})
        row = _row(conn, name)
        if row is None:
            raise NotFoundError("No such skill", code="skill.not_found")
        if row.current_version is None:
            raise UnprocessableError("The skill has no version", code="skill.version_missing")
        metadata, validation = _recheck(request, conn, name, row.current_version)
        _save_validation(conn, row, metadata, validation, who.actor)
    return _detail(request, name)


def _save_validation(
    conn: Connection,
    row: Any,
    metadata: dict[str, Any],
    validation: dict[str, Any],
    actor: audit.Actor,
) -> None:
    name = row.name
    if validation["status"] != "validated":
        conn.execute(text("UPDATE studio_skill SET enabled=false WHERE name=:n"), {"n": name})
    else:
        # A skill whose requirements now answer yes is ready to use: validating an imported
        # package activates it, so the owner never needs a separate Enable step.
        owner_disabled = bool((row.source or {}).get("owner_disabled", False))
        conn.execute(
            text("UPDATE studio_skill SET enabled = :e, updated_at = now() WHERE name = :n"),
            {"e": not owner_disabled, "n": name},
        )
    conn.execute(
        text(
            "UPDATE studio_skill_version SET metadata = CAST(:m AS jsonb), "
            "validation = CAST(:v AS jsonb) WHERE skill_name = :n AND version = :ver"
        ),
        {
            "m": lifecycle.jsonb(metadata),
            "v": lifecycle.jsonb(validation),
            "n": name,
            "ver": row.current_version,
        },
    )
    audit.record(
        conn,
        actor=actor,
        action="skill.validated",
        entity_type="studio_skill",
        entity_id=name,
        after={"version": row.current_version, "status": validation["status"]},
    )


def _set_enabled(request: Request, name: str, enabled: bool, actor: audit.Actor) -> SkillDetail:
    if name in _system_names(request):
        raise ConflictError("A system skill is protected", code="skill.system_protected")
    with request.app.state.engine.begin() as conn:
        conn.execute(text("SELECT name FROM studio_skill WHERE name = :n FOR UPDATE"), {"n": name})
        row = _row(conn, name)
        if row is None or row.removed_at is not None:
            raise NotFoundError("No such skill", code="skill.not_found")
        if enabled and (row.validation or {}).get("status") != "validated":
            raise UnprocessableError(
                "Validate the skill before enabling it", code="skill.not_validated"
            )
        if enabled:
            _recheck(request, conn, name, row.current_version, require_ready=True)
        conn.execute(
            text(
                "UPDATE studio_skill SET source=jsonb_set(source,'{owner_disabled}',"
                "to_jsonb(CAST(:disabled AS boolean))) WHERE name=:n"
            ),
            {"disabled": not enabled, "n": name},
        )
        conn.execute(
            text("UPDATE studio_skill SET enabled = :e, updated_at = now() WHERE name = :n"),
            {"e": enabled, "n": name},
        )
        audit.record(
            conn,
            actor=actor,
            action="skill.enabled" if enabled else "skill.disabled",
            entity_type="studio_skill",
            entity_id=name,
            after={"version": row.current_version},
        )
    return _detail(request, name)


@router.post("/{name}/enable")
def enable_skill(request: Request, name: str, who: CurrentOwner) -> SkillDetail:
    return _set_enabled(request, name, True, who.actor)


@router.post("/{name}/disable")
def disable_skill(request: Request, name: str, who: CurrentOwner) -> SkillDetail:
    return _set_enabled(request, name, False, who.actor)


@router.post("/{name}/rollback")
def rollback_skill(
    request: Request, name: str, body: RollbackBody, who: CurrentOwner
) -> SkillDetail:
    if name in _system_names(request):
        raise ConflictError("A system skill is protected", code="skill.system_protected")
    with request.app.state.engine.begin() as conn:
        conn.execute(text("SELECT name FROM studio_skill WHERE name = :n FOR UPDATE"), {"n": name})
        row = _row(conn, name)
        if row is None or row.removed_at is not None:
            raise NotFoundError("No such skill", code="skill.not_found")
        target = conn.execute(
            text(
                "SELECT validation FROM studio_skill_version WHERE skill_name = :n AND version = :v"
            ),
            {"n": name, "v": body.version},
        ).one_or_none()
        if target is None:
            raise NotFoundError("No such version", code="skill.version_not_found")
        if (target.validation or {}).get("status") != "validated":
            raise UnprocessableError(
                "Only a validated version can be restored", code="skill.not_validated"
            )
        _recheck(request, conn, name, body.version, require_ready=True)
        conn.execute(
            text(
                "UPDATE studio_skill SET current_version = :v, updated_at = now() WHERE name = :n"
            ),
            {"v": body.version, "n": name},
        )
        audit.record(
            conn,
            actor=who.actor,
            action="skill.rolled_back",
            entity_type="studio_skill",
            entity_id=name,
            before={"version": row.current_version},
            after={"version": body.version},
        )
    return _detail(request, name)


@router.delete("/{name}")
def remove_skill(request: Request, name: str, who: CurrentOwner) -> SkillSummary:
    if name in _system_names(request):
        raise ConflictError("A system skill is protected", code="skill.system_protected")
    with request.app.state.engine.begin() as conn:
        conn.execute(text("SELECT name FROM studio_skill WHERE name = :n FOR UPDATE"), {"n": name})
        row = _row(conn, name)
        if row is None or row.removed_at is not None:
            raise NotFoundError("No such skill", code="skill.not_found")
        conn.execute(
            text(
                "UPDATE studio_skill SET enabled = false, removed_at = now(), "
                "updated_at = now() WHERE name = :n"
            ),
            {"n": name},
        )
        audit.record(
            conn,
            actor=who.actor,
            action="skill.removed",
            entity_type="studio_skill",
            entity_id=name,
            before={"version": row.current_version, "enabled": row.enabled},
        )
        removed = _row(conn, name)
    if removed is None:  # the row was just updated in this transaction
        raise NotFoundError("No such skill", code="skill.not_found")
    return _summary(removed)
