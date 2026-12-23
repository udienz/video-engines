"""Editorial intake: accept one approved package revision and start its production.

Design: docs/architecture/editorial-intake.md. The engine does not trust the submitter's
claims about the decision or the assets: it checks that the decision record is bound to this
exact package revision, and that every required asset is registered in Artifact Storage and
its bytes still match. Acceptance creates engine records only. It never publishes.
"""

from __future__ import annotations

import json
import re
import uuid
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, and_, func, insert, or_, select, text

from ve_api.render_fingerprint import fingerprint
from ve_artifacts import ArtifactStore, Measured, StorageError, StorageUnavailableError
from ve_contracts.canonical import sha256_hex
from ve_contracts.models import (
    EditorialAsset,
    EditorialHandoffV2,
    IntakeIssue,
    IntakeRequestV1,
    IntakeRequestV2,
    IntakeResultV1,
)
from ve_orchestrator import artifacts, instance_inputs, supersession
from ve_orchestrator.errors import NotFoundError, UnavailableError, UnprocessableError
from ve_orchestrator.instance_inputs import InstanceAsset
from ve_orchestrator.instances import create_instance
from ve_persistence import audit
from ve_persistence.schema import (
    INTAKE_METADATA_FIELDS,
    artifact,
    intake_metadata_update,
    intake_record,
    video,
    video_alias,
    video_family,
    video_package,
)
from ve_shared.logging import bind_correlation

APPROVED = "APPROVED_FOR_HANDOFF"
ELIGIBLE_OUTCOMES = ("AUTO_ACCEPT", "AUTHORIZED_OVERRIDE")
ASSET_REF = re.compile(
    r"artifact:(?P<id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    r"@sha256:(?P<sha256>[0-9a-f]{64})"
)


# Why the configured workflow cannot take this package's assets, in the submitter's terms.
INPUT_REFUSALS = {
    instance_inputs.ASSET_MISSING: "intake.workflow_input_missing",
    instance_inputs.ASSET_AMBIGUOUS: "intake.workflow_input_ambiguous",
    instance_inputs.ASSET_INVALID: "intake.workflow_input_invalid",
}


IntakeRequest = IntakeRequestV1 | IntakeRequestV2


@dataclass(frozen=True)
class Outcome:
    http_status: int
    result: IntakeResultV1


@dataclass(frozen=True)
class Intake:
    engine: Engine
    store: ArtifactStore
    provider: str
    workflow_key: str | None
    # Used instead of workflow_key for a package that carries a render bundle.
    render_workflow_key: str | None = None
    required_render_capability: str | None = None


RENDER_BUNDLE_ROLE = "render-bundle"
# The story templates say a bundle needs the animation renderer. compose@1 is in the animation
# definition's template list too, but a 2D definition draws it, so it does not decide routing.
ANIMATION_TEMPLATES = frozenset({"story-run@1", "story-run-2.5d@1", "scene-deck@1"})
THREE_D_CAPABILITY = "media.render.3d"
# Templates a 2D definition draws although the render worker counts them as motion: the studio
# chase preview of the development stack, and the stock-clip composition (compose@1), which the
# production render definition draws through the plain 2D path.
THREE_D_EXCEPTIONS = frozenset({"timun-mas-chase@1", "compose@1"})
BUNDLE_DOCUMENT_LIMIT = 256 * 1024

# The sibling definition whose render task asks for exactly this capability. The configured key
# names the 2D definition (``production-render``); the 3D and animation ones are its siblings.
_SIBLING_RENDER_WORKFLOW = text(
    """
    SELECT d.key
    FROM workflow_definition d
    JOIN workflow_definition_version v ON v.id = d.active_version_id
    WHERE (d.key = :base OR d.key LIKE :sibling)
      AND EXISTS (
        SELECT 1
        FROM jsonb_array_elements(v.payload->'tasks') AS t
        WHERE t->>'task_type' = 'media.render'
          AND t->'requires'->'capabilities' = to_jsonb(ARRAY[:capability]::text[])
      )
    ORDER BY d.key = :base
    LIMIT 1
    """
)


def _carries_bundle(verified: Sequence[Mapping[str, Any]]) -> bool:
    return any(a.get("role") == RENDER_BUNDLE_ROLE for a in verified)


def workflow_for(intake: Intake, verified: Sequence[Mapping[str, Any]]) -> str | None:
    """The workflow a package starts: the render one when it carries a bundle and one is set."""
    if intake.render_workflow_key and _carries_bundle(verified):
        return intake.render_workflow_key
    return intake.workflow_key


def _bundle_templates(path: Path) -> tuple[str, ...] | None:
    """Every template the bundle's shots name, whatever its profile."""
    try:
        with zipfile.ZipFile(path) as archive:
            entries = [info for info in archive.infolist() if info.filename == "bundle.json"]
            if len(entries) != 1 or not 0 < entries[0].file_size <= BUNDLE_DOCUMENT_LIMIT:
                return None
            document = json.loads(archive.read(entries[0]))
    except (ValueError, OSError, NotImplementedError, RuntimeError, zipfile.BadZipFile):
        return None
    scenes = document.get("scenes") if isinstance(document, dict) else None
    if not isinstance(scenes, list):
        return None
    templates: list[str] = []
    for scene in scenes:
        shots = scene.get("shots") if isinstance(scene, dict) else None
        if not isinstance(shots, list):
            continue
        for shot in shots:
            template = shot.get("template") if isinstance(shot, dict) else None
            if isinstance(template, str) and template not in templates:
                templates.append(template)
    return tuple(templates)


def _bundle_capability(intake: Intake, verified: Sequence[Mapping[str, Any]]) -> str | None:
    """The render capability the bundle's own shots need, or None when a 2D worker can draw it.

    A submitted bundle travels with no claim about who may draw it, so the same reading that
    keeps a 3D bundle away from a 2D worker happens here, before the workflow is chosen: a
    workflow that pins the wrong renderer accepts the package and only fails after the claim.
    """
    bundle = next((a for a in verified if a.get("role") == RENDER_BUNDLE_ROLE), None)
    if bundle is None:
        return None
    with intake.engine.connect() as conn:
        found = conn.execute(
            select(artifact.c.object_key, artifact.c.size_bytes, artifact.c.sha256).where(
                artifact.c.id == UUID(bundle["artifact_id"]),
                artifact.c.state == "PROMOTED",
                artifact.c.storage_provider == intake.provider,
            )
        ).one_or_none()
    if found is None:
        return None
    try:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bundle.zip"
            intake.store.fetch(found.object_key, path, Measured(found.size_bytes, found.sha256))
            templates = _bundle_templates(path)
    except StorageError:
        return None
    return templates_capability(templates)


def templates_capability(templates: tuple[str, ...] | None) -> str | None:
    """The render capability these shot templates need, or None when a 2D worker draws them."""
    from ve_api.studio import animation  # local: the studio module imports intake

    if not templates:
        return None
    if any(template in ANIMATION_TEMPLATES for template in templates):
        return animation.CAPABILITY
    if any(template not in THREE_D_EXCEPTIONS for template in templates):
        return THREE_D_CAPABILITY
    return None


def sibling_workflow(conn: Connection, base: str, capability: str) -> str | None:
    """The definition beside ``base`` whose render task asks for exactly ``capability``."""
    found = conn.execute(
        _SIBLING_RENDER_WORKFLOW,
        {"base": base, "sibling": f"{base}-%", "capability": capability},
    ).scalar_one_or_none()
    return None if found is None else str(found)


def bundle_capability_at(path: Path) -> str | None:
    """:func:`templates_capability` of the bundle file at ``path``."""
    return templates_capability(_bundle_templates(path))


def render_workflow_for(
    conn: Connection, intake: Intake, verified: Sequence[Mapping[str, Any]]
) -> tuple[str | None, str | None]:
    """The workflow the package starts on, and the capability its render task is pinned to.

    The configured render key names the 2D definition; a bundle asking for another renderer starts
    the sibling definition whose render task advertises that capability, so the package is accepted
    only when a worker that can draw it exists. Without a configured render key the usual workflow
    is the render definition, and the same reading applies: otherwise a 3D bundle would be accepted
    by a 2D definition and only fail after a worker claimed it.
    """
    key = workflow_for(intake, verified)
    if key is None or not _carries_bundle(verified):
        return key, intake.required_render_capability
    base = intake.render_workflow_key or intake.workflow_key
    if key != base:
        return key, intake.required_render_capability
    if intake.required_render_capability is not None:
        # The caller already named the renderer: the Studio handoff publishes the definition
        # whose render task advertises exactly this capability, so nothing is chosen here.
        return key, intake.required_render_capability
    capability = _bundle_capability(intake, verified)
    if capability is None:
        return key, intake.required_render_capability
    sibling = sibling_workflow(conn, base, capability)
    if sibling is None:
        # No published definition advertises the renderer, so the package keeps the workflow it
        # would have started anyway: a worker that cannot draw it reports
        # render.three_d_worker_required, the scheduler resumes the task once a worker that can is
        # online, and the bundle is drawn rather than refused at intake.
        return key, intake.required_render_capability
    return sibling, intake.required_render_capability


def _issue(code: str, path: str, message: str) -> IntakeIssue:
    return IntakeIssue(code=code, path=path, message=message)


def _rejection(
    conn: Connection,
    actor: audit.Actor,
    errors: Sequence[IntakeIssue],
    *,
    http_status: int = 422,
    warnings: Sequence[IntakeIssue] = (),
    package_id: str | None = None,
    package_revision: str | None = None,
    correlation_id: str | None = None,
) -> Outcome:
    """Record who was refused and why; a rejection creates nothing else."""
    named = f"{package_id}@{package_revision}" if package_id else "unidentified"
    audit.record(
        conn,
        actor=actor,
        action="intake.rejected",
        entity_type="deliverable_package",
        entity_id=named,
        after={"codes": sorted({e.code for e in errors})},
        reason_code=errors[0].code,
    )
    result = IntakeResultV1(
        schema_version=1,
        status="REJECTED",
        replayed=False,
        errors=list(errors),
        warnings=list(warnings),
        **_present(
            package_id=package_id,
            package_revision=package_revision,
            correlation_id=correlation_id,
        ),
    )
    return Outcome(http_status, result)


def _present(**values: Any) -> dict[str, Any]:
    """The contracts never carry null: an unknown value is left out."""
    return {k: v for k, v in values.items() if v is not None}


# --- request ---------------------------------------------------------------------------------


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


def _holds_nul(value: Any) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_holds_nul(k) or _holds_nul(v) for k, v in value.items())
    return isinstance(value, list) and any(_holds_nul(v) for v in value)


def parse(body: bytes) -> tuple[IntakeRequest, str] | list[IntakeIssue]:
    """The validated request and the hash of its content, or every contract problem."""
    try:
        document = json.loads(body, parse_constant=_refuse_constant)
        if _holds_nul(document):
            raise ValueError("NUL characters are not accepted")
        v2 = isinstance(document, dict) and document.get("schema_version") == 2
        request: IntakeRequest = (IntakeRequestV2 if v2 else IntakeRequestV1).model_validate(
            document
        )
        content = {k: document[k] for k in ("package", "decision_record")}
        return request, sha256_hex(content)
    except ValidationError as exc:
        return [
            _issue(
                "intake.contract_invalid", ".".join(str(p) for p in err["loc"]) or "$", err["msg"]
            )
            for err in exc.errors(include_input=False, include_url=False)[:50]
        ]
    except (ValueError, RecursionError):
        return [_issue("intake.contract_invalid", "$", "The body is not acceptable JSON")]


# --- checks ----------------------------------------------------------------------------------


def check_binding(request: IntakeRequest) -> list[IntakeIssue]:
    """The decision must approve exactly this revision of this package."""
    package, record = request.package, request.decision_record
    issues: list[IntakeIssue] = []
    if package.status != APPROVED:
        issues.append(
            _issue(
                "intake.status_not_approved",
                "package.status",
                f"Only a package with status {APPROVED} is accepted",
            )
        )
    if record.outcome not in ELIGIBLE_OUTCOMES:
        issues.append(
            _issue(
                "intake.decision_not_eligible",
                "decision_record.outcome",
                f"A {record.outcome} decision never enters production",
            )
        )
    if record.outcome == "AUTHORIZED_OVERRIDE" and record.rationale is None:
        issues.append(
            _issue(
                "intake.override_incomplete",
                "decision_record.rationale",
                "An override states its rationale",
            )
        )
    for path, bound, stated in (
        ("decision_record.package_id", record.package_id, package.id),
        ("decision_record.package_revision", record.package_revision, package.package_revision),
        ("decision_record.outcome", record.outcome, package.decision.outcome),
        ("decision_record.decision_id", record.decision_id, package.decision.decision_id),
        ("decision_record.policy_version", record.policy_version, package.decision.policy_version),
    ):
        if bound != stated:
            issues.append(
                _issue(
                    "intake.decision_binding_mismatch",
                    path,
                    "The decision record and the package do not state the same value",
                )
            )
    return issues


def _asset_problem(intake: Intake, asset: EditorialAsset) -> tuple[str, str] | UUID:
    """The verified artifact ID, or the code and message of why the reference is unusable."""
    if asset.artifact_ref is None:
        return "intake.asset_missing", "No artifact reference"
    ref = ASSET_REF.fullmatch(asset.artifact_ref)
    if ref is None:
        return "intake.asset_ref_invalid", "Expected artifact:<uuid>@sha256:<hex>"
    artifact_id = UUID(ref["id"])
    with intake.engine.connect() as conn:
        row = conn.execute(select(artifact).where(artifact.c.id == artifact_id)).one_or_none()
    if row is None or row.state != "PROMOTED" or row.storage_provider != intake.provider:
        return "intake.asset_unregistered", "No promoted artifact with this ID"
    if row.sha256 != ref["sha256"]:
        return "intake.asset_identity_mismatch", "The artifact has another SHA-256"
    try:
        intake.store.verify(row.object_key, Measured(row.size_bytes, row.sha256))
    except StorageUnavailableError as exc:
        raise artifacts.api_error(exc) from None  # retry later; nothing is decided
    except StorageError:
        return "intake.asset_integrity_failed", "The stored bytes are missing or do not match"
    return artifact_id


def verify_assets(
    intake: Intake, assets: Sequence[EditorialAsset]
) -> tuple[list[dict[str, Any]], list[IntakeIssue], list[IntakeIssue]]:
    verified: list[dict[str, Any]] = []
    errors: list[IntakeIssue] = []
    warnings: list[IntakeIssue] = []
    seen: set[str] = set()
    for index, asset in enumerate(assets):
        path = f"package.assets[{index}]"
        if asset.asset_id in seen:
            errors.append(
                _issue("intake.asset_duplicate", f"{path}.asset_id", "The asset ID is used twice")
            )
        seen.add(asset.asset_id)
        if asset.artifact_ref is None and not asset.required:
            continue
        found = _asset_problem(intake, asset)
        if isinstance(found, UUID):
            sha256 = str(asset.artifact_ref).rpartition(":")[2]
            verified.append(
                {
                    "asset_id": asset.asset_id,
                    "artifact_id": str(found),
                    "sha256": sha256,
                    "required": asset.required,
                    **_present(role=asset.role),
                }
            )
        elif asset.required:
            errors.append(_issue(found[0], f"{path}.artifact_ref", found[1]))
        else:
            warnings.append(
                _issue(
                    "intake.optional_asset_omitted",
                    f"{path}.artifact_ref",
                    f"Left out ({found[0]}): {found[1]}",
                )
            )
    return verified, errors, warnings


# --- submission ------------------------------------------------------------------------------


def _existing(conn: Connection, package_id: str, revision: str) -> Any:
    return conn.execute(
        select(intake_record).where(
            intake_record.c.package_id == package_id,
            intake_record.c.package_revision == revision,
        )
    ).one_or_none()


def _metadata_of(package: dict[str, Any]) -> dict[str, Any]:
    return {k: package[k] for k in INTAKE_METADATA_FIELDS if k in package}


def _core_of(package: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in package.items() if k not in INTAKE_METADATA_FIELDS}


def _repeat(
    conn: Connection,
    actor: audit.Actor,
    found: Any,
    content_sha256: str,
    request: IntakeRequest,
) -> Outcome:
    """The same revision again.

    Nothing changed: the first answer. Only the publication metadata changed (description, tags,
    license, flags): the new values replace the old ones until the revision is handed off to a
    destination, without a new production (#244). Anything else changed: a conflict, because a
    change to what is produced needs a new revision.
    """
    sent = request.model_dump(mode="json", exclude_unset=True)
    if found.content_sha256 != content_sha256 and (
        _core_of(sent["package"]) != _core_of(found.package)
        or sent["decision_record"] != found.decision_record
    ):
        return _rejection(
            conn,
            actor,
            [
                _issue(
                    "intake.revision_conflict",
                    "package.package_revision",
                    "This revision was accepted with other content; a change needs a new revision",
                )
            ],
            http_status=409,
            package_id=found.package_id,
            package_revision=found.package_revision,
        )
    wanted = _metadata_of(sent["package"])
    if not wanted:
        return _replayed(conn, actor, found)
    _lock(conn, f"intake:package:{found.package_id}")
    latest = conn.execute(
        select(intake_metadata_update.c.metadata)
        .where(intake_metadata_update.c.intake_record_id == found.id)
        .order_by(intake_metadata_update.c.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    current = {**_metadata_of(found.package), **(latest or {})}
    changed = sorted(k for k, v in wanted.items() if current.get(k) != v)
    if not changed:
        return _replayed(conn, actor, found)
    if _handed_off(conn, found.workflow_instance_id):
        return _rejection(
            conn,
            actor,
            [
                _issue(
                    "intake.metadata_final",
                    "package",
                    "The revision was already handed off to a destination; "
                    "a change to its metadata needs a new revision or an edit on the platform",
                )
            ],
            http_status=409,
            package_id=found.package_id,
            package_revision=found.package_revision,
        )
    conn.execute(
        insert(intake_metadata_update).values(
            intake_record_id=found.id,
            metadata=wanted,
            content_sha256=content_sha256,
            submitted_by=f"{actor.type}:{actor.id}",
        )
    )
    audit.record(
        conn,
        actor=actor,
        action="intake.metadata_updated",
        entity_type="intake_record",
        entity_id=found.id,
        after={"fields": changed},
    )
    result = _accepted(found, replayed=False)
    result.warnings.append(
        _issue(
            "intake.metadata_updated",
            "package",
            "Publication metadata updated without a new production: " + ", ".join(changed),
        )
    )
    return Outcome(200, result)


def _handed_off(conn: Connection, instance_id: UUID) -> bool:
    """True once the revision has a handoff to any destination: that handoff is final."""
    return (
        conn.execute(
            text(
                "SELECT 1 FROM publication p JOIN approval a ON a.id = p.approval_id "
                "WHERE a.workflow_instance_id = :i LIMIT 1"
            ),
            {"i": instance_id},
        ).first()
        is not None
    )


def _replayed(conn: Connection, actor: audit.Actor, found: Any) -> Outcome:
    audit.record(
        conn,
        actor=actor,
        action="intake.replayed",
        entity_type="intake_record",
        entity_id=found.id,
    )
    return Outcome(200, _accepted(found, replayed=True))


def _accepted(record: Any, *, replayed: bool) -> IntakeResultV1:
    return IntakeResultV1(
        schema_version=1,
        status="ACCEPTED",
        replayed=replayed,
        package_id=record.package_id,
        package_revision=record.package_revision,
        decision_id=record.decision_id,
        intake_id=str(record.id),
        workflow_instance_id=str(record.workflow_instance_id),
        errors=[],
        warnings=[IntakeIssue.model_validate(w) for w in record.warnings],
        **_present(correlation_id=record.correlation_id),
    )


def _lock(conn: Connection, key: str) -> None:
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})


def _mismatch(path: str, message: str) -> list[IntakeIssue]:
    return [_issue("intake.video_identity_mismatch", path, message)]


def _legacy_video(conn: Connection, package_id: str) -> Any | None:
    """The video an old package ID names (``video_alias``), locked, or None for a new ID."""
    return conn.execute(
        select(video.c.video_id, video.c.finalized_at)
        .join(video_alias, video_alias.c.video_id == video.c.video_id)
        .where(video_alias.c.alias_kind == "package_id", video_alias.c.alias_id == package_id)
        .with_for_update(of=video)
    ).one_or_none()


def _register_video(conn: Connection, package: EditorialHandoffV2) -> list[IntakeIssue]:
    """Find or create the family and the video this package names; refuse a different identity.

    Nothing is written unless every check passes, so a refusal leaves no rows behind.
    """
    # One fixed order, so two submissions never wait on each other in a circle.
    _lock(conn, f"video:family:{package.family_id}")
    _lock(conn, f"video:slug:{package.family_slug}")
    if package.series_id is not None:
        _lock(conn, f"video:episode:{package.series_id}:{package.episode_number}")
    stated = {
        "family_slug": package.family_slug,
        "topic_id": package.topic_id,
        "series_id": package.series_id,
        "episode_number": package.episode_number,
    }
    family = conn.execute(
        select(video_family).where(video_family.c.family_id == package.family_id)
    ).one_or_none()
    if family is not None:
        for name, value in stated.items():
            if getattr(family, name) != value:
                return _mismatch(f"package.{name}", f"The family was accepted with another {name}")
    else:
        taken = video_family.c.family_slug == package.family_slug
        if package.series_id is not None:
            taken = or_(
                taken,
                and_(
                    video_family.c.series_id == package.series_id,
                    video_family.c.episode_number == package.episode_number,
                ),
            )
        if conn.execute(select(video_family.c.family_id).where(taken)).first() is not None:
            return _mismatch(
                "package.family_id", "Another family already has this slug or this episode"
            )
    # The lock orders this intake and the upload that would make the video final.
    known = conn.execute(
        select(video).where(video.c.video_id == package.id).with_for_update()
    ).one_or_none()
    if known is not None:
        if known.finalized_at is not None:
            return [
                _issue(
                    "intake.video_final",
                    "package.id",
                    "The video is already published and final; a new video needs a new ID",
                )
            ]
        if known.language != package.language:
            return _mismatch("package.language", "The video was accepted with another language")
        latest = conn.execute(
            select(func.max(video_package.c.video_revision)).where(
                video_package.c.video_id == package.id
            )
        ).scalar()
        if latest is not None and package.video_revision < latest:
            return [
                _issue(
                    "intake.revision_regressed",
                    "package.video_revision",
                    f"Video revision {latest} was already accepted; a revision never goes down",
                )
            ]
        return []
    if family is None:
        conn.execute(insert(video_family).values(family_id=package.family_id, **stated))
    conn.execute(
        insert(video).values(
            video_id=package.id,
            family_id=package.family_id,
            lang=package.lang,
            language=package.language,
            format=package.format,
            edition=package.edition,
        )
    )
    return []


def submit(intake: Intake, body: bytes, *, actor: audit.Actor, credential_id: UUID) -> Outcome:
    """Synchronous and safe to repeat: the caller retries until it has an answer."""
    parsed = parse(body)
    if isinstance(parsed, list):
        with intake.engine.begin() as conn:
            return _rejection(conn, actor, parsed)
    request, content_sha256 = parsed
    with bind_correlation(correlation_id=request.correlation_id):
        return _submit(intake, request, content_sha256, actor, credential_id)


def _submit(
    intake: Intake,
    request: IntakeRequest,
    content_sha256: str,
    actor: audit.Actor,
    credential_id: UUID,
) -> Outcome:
    package = request.package
    named: dict[str, Any] = {
        "package_id": package.id,
        "package_revision": package.package_revision,
        "correlation_id": request.correlation_id,
    }
    with intake.engine.begin() as conn:
        found = _existing(conn, package.id, package.package_revision)
        if found is not None:
            return _repeat(conn, actor, found, content_sha256, request)
        if issues := check_binding(request):
            return _rejection(conn, actor, issues, **named)

    # Outside any transaction: hashing large assets must not hold locks.
    verified, errors, warnings = verify_assets(intake, package.assets)

    try:
        return _accept(
            intake, request, content_sha256, verified, errors, warnings, actor, named, credential_id
        )
    except UnprocessableError as exc:
        if exc.code not in INPUT_REFUSALS:
            raise
        slot = (exc.details or {}).get("instance_input")
        refusal = _issue(
            INPUT_REFUSALS[exc.code], "package.assets", f"Workflow input {slot!r}: {exc.message}"
        )
    # The acceptance was rolled back; the refusal is recorded on its own.
    with intake.engine.begin() as conn:
        return _rejection(conn, actor, [refusal], warnings=warnings, **named)


def _accept(
    intake: Intake,
    request: IntakeRequest,
    content_sha256: str,
    verified: list[dict[str, Any]],
    errors: list[IntakeIssue],
    warnings: list[IntakeIssue],
    actor: audit.Actor,
    named: dict[str, Any],
    credential_id: UUID,
) -> Outcome:
    """Decide and, if accepted, create the instance and the record in one transaction."""
    package, decision = request.package, request.decision_record
    with intake.engine.begin() as conn:
        _lock(conn, f"intake:package:{package.id}")
        found = _existing(conn, package.id, package.package_revision)
        if found is not None:  # a concurrent submission of this revision won
            return _repeat(conn, actor, found, content_sha256, request)
        if errors:
            return _rejection(conn, actor, errors, warnings=warnings, **named)
        _lock(conn, f"intake:decision:{decision.decision_id}")
        used = conn.execute(
            select(intake_record.c.id).where(intake_record.c.decision_id == decision.decision_id)
        ).first()
        if used is not None:
            reused = _issue(
                "intake.decision_reused",
                "decision_record.decision_id",
                "This decision already approved another package revision",
            )
            return _rejection(conn, actor, [reused], **named)
        workflow_key, pinned_capability = render_workflow_for(conn, intake, verified)
        if workflow_key is None:
            raise UnavailableError(
                "No production workflow is configured for intake", code="intake.not_configured"
            )
        if isinstance(package, EditorialHandoffV2) and (refused := _register_video(conn, package)):
            return _rejection(conn, actor, refused, http_status=409, **named)
        legacy = (
            None if isinstance(package, EditorialHandoffV2) else _legacy_video(conn, package.id)
        )
        if legacy is not None and legacy.finalized_at is not None:
            final = _issue(
                "intake.video_final",
                "package.id",
                "The video is already published and final; a new video needs a new ID",
            )
            return _rejection(conn, actor, [final], http_status=409, **named)
        if legacy is not None:
            # A revision that cannot join its video would slip past finality, so it is refused.
            lead = package.package_revision.split(".")[0]
            if not lead.isdigit() or int(lead) < 1:
                bad = _issue(
                    "intake.video_revision_invalid",
                    "package.package_revision",
                    "The package revision must start with a video revision of 1 or more",
                )
                return _rejection(conn, actor, [bad], **named)
            latest = conn.execute(
                select(func.max(video_package.c.video_revision)).where(
                    video_package.c.video_id == legacy.video_id
                )
            ).scalar()
            if latest is not None and int(lead) < latest:
                back = _issue(
                    "intake.revision_regressed",
                    "package.package_revision",
                    f"Video revision {latest} was already accepted; a revision never goes down",
                )
                return _rejection(conn, actor, [back], http_status=409, **named)
        earlier = conn.execute(
            select(intake_record.c.package_revision, intake_record.c.render_fingerprint)
            .where(intake_record.c.package_id == package.id)
            .order_by(intake_record.c.created_at)
        ).all()
        stored = request.model_dump(mode="json", exclude_unset=True)
        render_fingerprint = fingerprint(workflow_key, stored["package"], verified)
        if revisions := [row.package_revision for row in earlier]:
            warnings.append(
                _issue(
                    "intake.earlier_revision_exists",
                    "package.package_revision",
                    f"Revision {', '.join(revisions)} is superseded by this revision",
                )
            )
        if same := [
            r.package_revision for r in earlier if r.render_fingerprint == render_fingerprint
        ]:
            warnings.append(
                _issue(
                    "intake.render_input_unchanged",
                    "package.assets",
                    f"Same render inputs as revision {same[-1]}: only metadata differs, "
                    "but it is produced again",
                )
            )
        intake_id = uuid.uuid4()
        source = {
            "source": "editorial-intake",
            "intake_id": str(intake_id),
            "package_id": package.id,
            "package_revision": package.package_revision,
            "decision_id": decision.decision_id,
            "assets": verified,
        }
        try:
            instance_id = create_instance(
                conn,
                workflow_key,
                actor=actor,
                request=source,
                assets=[
                    InstanceAsset(a["asset_id"], UUID(a["artifact_id"]), a["sha256"], a.get("role"))
                    for a in verified
                ],
                storage_provider=intake.provider,
                required_render_capability=pinned_capability,
            )
        except (NotFoundError, UnavailableError) as exc:
            raise UnavailableError(
                "The configured production workflow cannot start",
                code="intake.not_configured",
                details={"reason_code": exc.code},
            ) from None
        # The document as validated, including fields the engine does not read.
        conn.execute(
            insert(intake_record).values(
                id=intake_id,
                package_id=package.id,
                package_revision=package.package_revision,
                content_sha256=content_sha256,
                package=stored["package"],
                decision_record=stored["decision_record"],
                decision_id=decision.decision_id,
                assets=verified,
                warnings=[w.model_dump() for w in warnings],
                submitter_credential_id=credential_id,
                correlation_id=request.correlation_id,
                render_fingerprint=render_fingerprint,
                workflow_instance_id=instance_id,
            )
        )
        if isinstance(package, EditorialHandoffV2):
            conn.execute(
                insert(video_package).values(
                    package_id=package.id,
                    package_revision=package.package_revision,
                    video_id=package.id,
                    video_revision=package.video_revision,
                )
            )
        number = package.package_revision.split(".")[0]
        if legacy is not None:
            # An old package ID that names a video (video_alias): the revision joins the video.
            conn.execute(
                insert(video_package).values(
                    package_id=package.id,
                    package_revision=package.package_revision,
                    video_id=legacy.video_id,
                    video_revision=int(number),
                )
            )
        video_id = (
            package.id
            if isinstance(package, EditorialHandoffV2)
            else legacy.video_id
            if legacy is not None
            else None
        )
        if video_id is not None:
            # The latest accepted revision wins: earlier productions of the Video keep their
            # history and artifacts, and unfinished ones are cancelled.
            supersession.supersede_earlier(conn, video_id, instance_id, actor=actor)
        audit.record(
            conn,
            actor=actor,
            action="intake.accepted",
            entity_type="intake_record",
            entity_id=intake_id,
            after={
                "package_id": package.id,
                "package_revision": package.package_revision,
                "decision_id": decision.decision_id,
                "policy_version": decision.policy_version,
                "content_sha256": content_sha256,
                "workflow_instance_id": str(instance_id),
            },
        )
        record = _existing(conn, package.id, package.package_revision)
        return Outcome(201, _accepted(record, replayed=False))
