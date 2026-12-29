"""Protect every deliverable before it can be reviewed or published.

Design: docs/architecture/media-protection.md. The production workflow ends with a clean master.
This module starts a second, small workflow on it: ``protect`` draws the shared logo and takes a
fingerprint, ``check`` runs the production's own quality check on the protected bytes. Only that
output may be approved or uploaded (:func:`require_protected`); the master is kept so a retry or
a new logo never renders anything again.

A video published before this step existed has no protected copy. The owner may ask for one, to
send it to another platform (:func:`reprotect`); nothing makes such copies by itself, and the master
stays as it was.

Nothing here blocks production. Without a logo the master waits, and the pass picks it up as soon
as the owner saves one.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, Engine, insert, select, text, update

from ve_artifacts import ArtifactStore
from ve_contracts import protection as contract
from ve_contracts.canonical import sha256_hex
from ve_orchestrator import app_settings, artifacts, supersession
from ve_orchestrator.definitions import authoring
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.instance_inputs import InstanceAsset
from ve_orchestrator.instances import create_instance
from ve_orchestrator.protection_rules import copies
from ve_orchestrator.protection_rules import enabled as enabled
from ve_persistence import audit
from ve_persistence.schema import (
    media_protection,
    protection_logo,
    workflow_definition,
    workflow_definition_version,
)

log = logging.getLogger(__name__)

SYSTEM = audit.Actor("system", "protection")
WORKFLOW_PREFIX = "media-protection-"
BATCH = 10
MAX_REPORT_BYTES = 5 * 1024 * 1024
WIDTH_KEY = "protection.logo.width_percent"
OPACITY_KEY = "protection.logo.opacity"


# --- the shared logo --------------------------------------------------------------------------


def current_logo(conn: Connection) -> Any | None:
    return conn.execute(
        select(protection_logo).order_by(protection_logo.c.version.desc()).limit(1)
    ).one_or_none()


def save_logo(conn: Connection, *, artifact_id: UUID, sha256: str, actor: audit.Actor) -> int:
    """Make this logo the one new protection runs use. Saving the current one changes nothing."""
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('protection:logo', 0))"))
    before = current_logo(conn)
    if before is not None and before.sha256 == sha256:
        return int(before.version)
    version: int = conn.execute(
        insert(protection_logo)
        .values(artifact_id=artifact_id, sha256=sha256, created_by=actor.id)
        .returning(protection_logo.c.version)
    ).scalar_one()
    audit.record(
        conn,
        actor=actor,
        action="protection.logo_saved",
        entity_type="protection_logo",
        entity_id=str(version),
        before=None if before is None else {"version": before.version, "sha256": before.sha256},
        after={"version": version, "sha256": sha256},
    )
    return version


def look(stored: dict[str, Any]) -> tuple[float, float]:
    """The logo's width and opacity as the owner set them, or the defaults."""
    return (
        float(stored.get(WIDTH_KEY, contract.WIDTH_PERCENT_DEFAULT)),
        float(stored.get(OPACITY_KEY, contract.OPACITY_DEFAULT)),
    )


# --- which master needs protecting ------------------------------------------------------------

_SOURCE = """
    SELECT x.id, x.sha256, x.state, x.provenance -> 'timeline' AS timeline,
           i.id AS instance_id, w.owner_subject, r.package ->> 'brand_id' AS brand_id,
           v.payload
    FROM artifact x
    JOIN task_attempt a ON a.id = x.produced_by_attempt_id
    JOIN task_instance t ON t.id = a.task_id
    JOIN workflow_instance i ON i.id = t.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    JOIN workflow_definition_version v ON v.id = i.definition_version_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
"""
# A clean master a person could publish: the newest checked video of a finished production that is
# not superseded, final, already on its way to a platform, or rejected.
_MASTERS = f"""
    {_SOURCE}
    WHERE x.artifact_type = 'media.video' AND x.state IN ('PROMOTED', 'QUARANTINED')
      AND i.state IN ('SUCCEEDED', 'FAILED')
      AND w.key NOT LIKE 'visual-asset%' AND w.key NOT LIKE '{WORKFLOW_PREFIX}%'
      AND EXISTS (SELECT 1 FROM qc_result q JOIN task_instance qt ON qt.id = q.task_id
                  WHERE q.subject_artifact_id = x.id AND qt.workflow_instance_id = i.id)
      AND NOT EXISTS (
          SELECT 1 FROM artifact x2
          JOIN task_attempt a2 ON a2.id = x2.produced_by_attempt_id
          JOIN task_instance t2 ON t2.id = a2.task_id
          WHERE t2.workflow_instance_id = i.id AND x2.artifact_type = 'media.video'
            AND x2.state IN ('PROMOTED', 'QUARANTINED')
            AND (x2.created_at, x2.id) > (x.created_at, x.id))
      AND NOT EXISTS (SELECT 1 FROM publication p
                      LEFT JOIN publication_attempt pa ON pa.publication_id = p.id
                      WHERE p.artifact_id IN {copies("x.id")}
                        AND (pa.state IS NULL OR pa.state <> 'FAILED'))
      AND NOT EXISTS (
          SELECT 1 FROM approval d WHERE d.artifact_id = x.id AND d.decision = 'REJECTED'
            AND NOT EXISTS (SELECT 1 FROM approval d2
                            WHERE d2.artifact_id = x.id AND d2.id > d.id))
      AND NOT EXISTS (
          SELECT 1 FROM video_package vp JOIN video fv ON fv.video_id = vp.video_id
          WHERE vp.package_id = r.package_id AND vp.package_revision = r.package_revision
            AND fv.finalized_at IS NOT NULL)
      AND NOT {supersession.stale_sql()}
"""  # noqa: S608 - fixed fragments only

_UNPROTECTED = text(
    _MASTERS  # noqa: S608 - fixed fragments only
    + """
      AND NOT EXISTS (SELECT 1 FROM media_protection m WHERE m.source_artifact_id = x.id)
    ORDER BY x.created_at DESC, x.id
    LIMIT :limit
    """
)
_ONE_MASTER = text(_MASTERS + " AND x.id = :source")
# What a platform already shows, published without the logo or through a protected copy. When its
# video is final, only the file that made it final counts: no other content may follow it.
_PUBLISHED_MASTER = text(
    f"""
    {_SOURCE}
    WHERE x.id = :source AND x.artifact_type = 'media.video' AND x.state = 'PROMOTED'
      AND EXISTS (SELECT 1 FROM publication p
                  JOIN publication_attempt pa ON pa.publication_id = p.id
                  WHERE p.artifact_id IN {copies("x.id")} AND pa.state = 'PUBLISHED')
      AND NOT EXISTS (SELECT 1 FROM media_protection m WHERE m.protected_artifact_id = x.id)
      AND NOT EXISTS (
          SELECT 1 FROM video_package vp
          JOIN video fv ON fv.video_id = vp.video_id
          JOIN publication f ON f.id = fv.final_publication_id
          WHERE vp.package_id = r.package_id AND vp.package_revision = r.package_revision
            AND f.artifact_id NOT IN {copies("x.id")})
    """  # noqa: S608 - fixed fragments only
)


_RUNNING = text(
    "SELECT 1 FROM media_protection m JOIN workflow_instance i ON i.id = m.protection_instance_id "
    "WHERE m.source_artifact_id = :s AND i.state IN ('PENDING', 'RUNNING')"
)

# --- starting a run ----------------------------------------------------------------------------

_VIDEO = {"name": contract.VIDEO_SLOT, "artifact_type": "media.video", "contract_version": 1}


def _qc_parameters(payload: Any, *, delivery: Literal["instagram"] | None = None) -> dict[str, Any]:
    """The production's own quality limits, so the protected bytes are judged like the master."""
    params: dict[str, Any] = {"allow_landscape": True, "video_codec": "h264"}
    for task in (payload or {}).get("tasks", []):
        if isinstance(task, dict) and task.get("task_type") == "media.qc":
            params = dict(task.get("parameters") or {})
            break
    if delivery is not None:
        params["delivery"] = delivery
    return params


def definition(qc_parameters: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The protection workflow for these quality limits, and its key."""
    digest = hashlib.sha256(json.dumps(qc_parameters, sort_keys=True).encode()).hexdigest()
    key = WORKFLOW_PREFIX + digest[:12]
    inputs = [
        (contract.MASTER_SLOT, "media.video"),
        (contract.LOGO_SLOT, contract.LOGO_TYPE),
        (contract.PLAN_SLOT, contract.PLAN_TYPE),
    ]

    def output(name: str, artifact_type: str) -> dict[str, Any]:
        return {"name": name, "artifact_type": artifact_type, "contract_version": 1}

    return key, {
        "schema_version": 2,
        "name": key,
        "instance_inputs": [
            {"id": name, "asset": {"role": name}, "artifact_type": kind, "contract_version": 1}
            for name, kind in inputs
        ],
        "tasks": [
            {
                "id": "protect",
                "task_type": "media.protect",
                "task_class": "ffmpeg",
                "requires": {"capabilities": [contract.CAPABILITY]},
                "inputs": [
                    {"name": name, "instance_input": name, "artifact_type": kind,
                     "contract_version": 1}
                    for name, kind in inputs
                ],
                "outputs": [_VIDEO, output(contract.REPORT_SLOT, contract.REPORT_TYPE)],
            },
            {
                "id": "check",
                "task_type": "media.qc",
                "task_class": "qc",
                "requires": {"capabilities": ["media.qc"]},
                "parameters": qc_parameters,
                "inputs": [_VIDEO],
                "outputs": [output("report", "qc.report")],
            },
        ],
        "edges": [{"id": "protected", "from": "protect", "to": "check", "artifacts": [_VIDEO]}],
    }  # fmt: skip


def _publish_workflow(engine: Engine, qc_parameters: dict[str, Any], owner: str) -> str:
    key, payload = definition(qc_parameters)
    # One definition per owner: the owner is part of the key when another subject holds it.
    actor = audit.Actor("user", owner)
    with engine.begin() as conn:
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"workflow:{key}"}
        )
        found = conn.execute(
            select(workflow_definition).where(workflow_definition.c.key == key)
        ).one_or_none()
        if found is not None and found.owner_subject != owner:
            key = f"{key}-{hashlib.sha256(owner.encode()).hexdigest()[:8]}"
            payload = {**payload, "name": key}
            found = conn.execute(
                select(workflow_definition).where(workflow_definition.c.key == key)
            ).one_or_none()
        if found is not None and found.active_version_id is not None:
            active = conn.execute(
                select(workflow_definition_version.c.payload_sha256).where(
                    workflow_definition_version.c.id == found.active_version_id
                )
            ).scalar_one()
            if active == sha256_hex(payload):
                return key
        workflow_id = (
            found.id
            if found is not None
            else authoring.create_workflow(conn, key=key, display_name=key, actor=actor)
        )
        revision = authoring.save_draft(
            conn, workflow_id=workflow_id, payload=payload, expected_revision=None, actor=actor
        )
        authoring.publish_draft(
            conn, workflow_id=workflow_id, expected_revision=revision, actor=actor
        )
    return key


def _scenes(timeline: Any) -> list[contract.Scene]:
    found = []
    for item in timeline if isinstance(timeline, list) else []:
        try:
            found.append(contract.Scene(start=item["start_seconds"], end=item["end_seconds"]))
        except (KeyError, TypeError, ValueError):
            continue
    return found[: contract.MAX_SCENES]


def _register(
    engine: Engine, store: ArtifactStore, storage: artifacts.StorageSettings, data: bytes
) -> artifacts.Asset:
    upload = store.upload(storage.max_artifact_bytes)
    try:
        upload.write(data)
        return artifacts.register_asset(
            engine,
            storage,
            upload,
            upload.seal(),
            artifact_type=contract.PLAN_TYPE,
            media_type="application/json",
            actor=SYSTEM,
        )
    finally:
        upload.abort()


def _goes_to_instagram(engine: Engine, brand_id: str | None) -> bool:
    """One approved file serves every platform, so it follows the strictest one the brand has."""
    with engine.connect() as conn:
        return bool(
            conn.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM publishing_destination "
                    "WHERE platform = 'instagram' AND brand_id = :b)"
                ),
                {"b": brand_id},
            ).scalar_one()
        )


def _start(
    engine: Engine,
    store: ArtifactStore,
    storage: artifacts.StorageSettings,
    master: Any,
    logo: Any,
    look_: tuple[float, float],
    actor: audit.Actor,
    *,
    again: bool = False,
) -> UUID | None:
    width, opacity = look_
    delivery: Literal["instagram"] | None = (
        "instagram" if _goes_to_instagram(engine, master.brand_id) else None
    )
    plan = contract.ProtectionPlan(
        logo_version=logo.version,
        width_percent=width,
        opacity=opacity,
        scenes=_scenes(master.timeline),
        delivery=delivery,
    )
    planned = _register(engine, store, storage, plan.model_dump_json(exclude_none=True).encode())
    key = _publish_workflow(
        engine, _qc_parameters(master.payload, delivery=delivery), master.owner_subject
    )
    with engine.begin() as conn:
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"protection:{master.id}"},
        )
        previous = conn.execute(
            select(media_protection.c.id)
            .where(media_protection.c.source_artifact_id == master.id)
            .limit(1)
        ).one_or_none()
        if previous is not None and not again:
            return None
        if again and conn.execute(_RUNNING, {"s": master.id}).first() is not None:
            raise ConflictError("Protection is already running", code="protection.running")
        logo_row = conn.execute(
            text("SELECT sha256 FROM artifact WHERE id = :id"), {"id": logo.artifact_id}
        ).scalar_one()
        instance_id = create_instance(
            conn,
            key,
            actor=actor,
            request={"protects": str(master.id), "logo_version": logo.version},
            storage_provider=storage.provider,
            assets=[
                InstanceAsset(
                    contract.MASTER_SLOT, master.id, master.sha256, contract.MASTER_SLOT,
                    # A master whose check failed is still protected: the owner decides.
                    allow_quarantined=True,
                ),
                InstanceAsset(contract.LOGO_SLOT, logo.artifact_id, logo_row, contract.LOGO_SLOT),
                InstanceAsset(
                    contract.PLAN_SLOT, planned.artifact_id, planned.sha256, contract.PLAN_SLOT
                ),
            ],
        )  # fmt: skip
        conn.execute(
            insert(media_protection).values(
                source_artifact_id=master.id,
                production_instance_id=master.instance_id,
                protection_instance_id=instance_id,
                logo_version=logo.version,
                brand_id=master.brand_id,
                created_by=actor.id,
            )
        )
        audit.record(
            conn,
            actor=actor,
            action="protection.started",
            entity_type="artifact",
            entity_id=master.id,
            after={"protection_instance_id": str(instance_id), "logo_version": logo.version},
        )
    return instance_id


def reprotect(
    engine: Engine,
    store: ArtifactStore,
    storage: artifacts.StorageSettings,
    source_artifact_id: UUID,
    actor: audit.Actor,
) -> UUID:
    """The owner protects a master again, for a new logo or after a failed run, or protects one
    that was published before protection existed or whose protected copy was published, to send a
    new file to a platform.

    The earlier deliverable stays as it was; the new one needs its own approval.
    """
    with engine.connect() as conn:
        logo = current_logo(conn)
        stored = app_settings.stored(conn)
        source = {"source": source_artifact_id}
        source_param = {"s": source_artifact_id}
        master = (
            conn.execute(_ONE_MASTER, source).one_or_none()
            or conn.execute(_PUBLISHED_MASTER, source).one_or_none()
        )
        running = conn.execute(_RUNNING, source_param).first()
    if logo is None:
        raise ConflictError(
            "Save the shared logo in Settings first", code="protection.logo_missing"
        )
    if master is None:
        raise NotFoundError(
            "No master here can be protected: it may be published, final or superseded",
            code="protection.source_unavailable",
        )
    if running is not None:
        raise ConflictError("Protection is already running", code="protection.running")
    started = _start(engine, store, storage, master, logo, look(stored), actor, again=True)
    assert started is not None  # noqa: S101 - again=True always starts
    return started


# --- recording a finished run -------------------------------------------------------------------

_FINISHED = text(
    """
    SELECT * FROM (
        SELECT DISTINCT ON (m.id) m.id, m.protected_artifact_id AS recorded,
               x.id AS artifact_id, x.sha256, rep.object_key, rep.size_bytes
        FROM media_protection m
        JOIN workflow_instance i ON i.id = m.protection_instance_id
        JOIN task_instance t ON t.workflow_instance_id = i.id AND t.node_id = 'protect'
        JOIN task_attempt a ON a.task_id = t.id
        JOIN artifact x ON x.produced_by_attempt_id = a.id AND x.output_slot = 'video'
          AND x.state IN ('PROMOTED', 'QUARANTINED')
        JOIN artifact rep ON rep.produced_by_attempt_id = a.id AND rep.output_slot = 'report'
          AND rep.state = 'PROMOTED'
        WHERE i.state IN ('SUCCEEDED', 'FAILED')
          AND EXISTS (SELECT 1 FROM qc_result q JOIN task_instance qt ON qt.id = q.task_id
                      WHERE q.subject_artifact_id = x.id AND qt.workflow_instance_id = i.id)
        ORDER BY m.id, x.created_at DESC, x.id DESC
    ) latest
    WHERE latest.recorded IS DISTINCT FROM latest.artifact_id
    LIMIT :limit
    """
)


def _fingerprint(store: ArtifactStore, object_key: str, size: int) -> dict[str, Any] | None:
    if size > MAX_REPORT_BYTES:
        return None
    document = json.loads(store.readable_path(object_key).read_bytes())
    return {name: document.get(name) for name in ("algorithm", "version", "frames")}


def _record(engine: Engine, store: ArtifactStore) -> int:
    with engine.connect() as conn:
        rows = conn.execute(_FINISHED, {"limit": BATCH}).all()
    done = 0
    for row in rows:
        try:
            fingerprint = _fingerprint(store, row.object_key, row.size_bytes)
        except (OSError, ValueError, AttributeError):
            log.exception("protection report unreadable")
            continue
        with engine.begin() as conn:
            conn.execute(
                update(media_protection)
                .where(media_protection.c.id == row.id)
                .values(
                    protected_artifact_id=row.artifact_id,
                    protected_sha256=row.sha256,
                    fingerprint=fingerprint,
                )
            )
            audit.record(
                conn,
                actor=SYSTEM,
                action="protection.completed",
                entity_type="artifact",
                entity_id=row.artifact_id,
                after={"sha256": row.sha256},
            )
        done += 1
    return done


def protect_pass(engine: Engine, store: ArtifactStore, storage: artifacts.StorageSettings) -> int:
    """Record finished runs and start one for every master that has none. Returns both."""
    if not enabled():
        return 0
    done = _record(engine, store)
    with engine.connect() as conn:
        logo = current_logo(conn)
        if logo is None:
            return done
        stored = app_settings.stored(conn)
        masters = conn.execute(_UNPROTECTED, {"limit": BATCH}).all()
    for master in masters:
        try:
            if _start(engine, store, storage, master, logo, look(stored), SYSTEM) is not None:
                done += 1
        except (ConflictError, NotFoundError, UnprocessableError) as exc:
            log.warning(
                "protection could not start",
                extra={"fields": {"artifact_id": str(master.id), "code": exc.code}},
            )
    return done


# --- what the owner sees ----------------------------------------------------------------------


@dataclass(frozen=True)
class Status:
    """Where protection stands for one output: protected, running, failed, pending, waiting_logo."""

    state: str
    source_artifact_id: UUID
    logo_version: int | None = None


_RUNS = text(
    """
    SELECT DISTINCT ON (m.source_artifact_id) m.source_artifact_id, m.protected_artifact_id,
           m.logo_version, i.state
    FROM media_protection m JOIN workflow_instance i ON i.id = m.protection_instance_id
    WHERE m.source_artifact_id = ANY(:ids)
    ORDER BY m.source_artifact_id, m.id DESC
    """
)
_ELIGIBLE = text(_MASTERS + " AND x.id = ANY(:ids)")


def statuses(conn: Connection, artifact_ids: list[UUID]) -> dict[UUID, Status]:
    """Protection of each listed output; an output it can never apply to is left out."""
    if not enabled():
        return {}
    found = {
        row.protected_artifact_id: Status("protected", row.source_artifact_id, row.logo_version)
        for row in conn.execute(
            select(media_protection).where(
                media_protection.c.protected_artifact_id.in_(artifact_ids)
            )
        )
    }
    runs = {row.source_artifact_id: row for row in conn.execute(_RUNS, {"ids": artifact_ids})}
    for source, run in runs.items():
        if run.protected_artifact_id is None:
            failed = run.state in ("FAILED", "CANCELLED")
            state = "failed" if failed else "running"
            found[source] = Status(state, source, run.logo_version)
    waiting = "waiting_logo" if current_logo(conn) is None else "pending"
    for row in conn.execute(_ELIGIBLE, {"ids": artifact_ids}):
        if row.id not in runs:
            found[row.id] = Status(waiting, row.id)
    return found


# --- what publication asks ---------------------------------------------------------------------


@dataclass(frozen=True)
class Protected:
    source_artifact_id: UUID
    production_instance_id: UUID
    protection_instance_id: UUID


def of_deliverable(conn: Connection, artifact_id: UUID) -> Protected | None:
    """The run that made this file, when it is a protected deliverable."""
    row = conn.execute(
        select(
            media_protection.c.source_artifact_id,
            media_protection.c.production_instance_id,
            media_protection.c.protection_instance_id,
        ).where(media_protection.c.protected_artifact_id == artifact_id)
    ).one_or_none()
    return None if row is None else Protected(*row)


def require_protected(conn: Connection, artifact_id: UUID) -> None:
    """Refuse bytes that did not come out of protection, whatever a quality override says."""
    if not enabled():
        return
    found = conn.execute(
        text(
            "SELECT 1 FROM media_protection m JOIN artifact x ON x.id = m.protected_artifact_id "
            "WHERE x.id = :a AND x.sha256 = m.protected_sha256"
        ),
        {"a": artifact_id},
    ).first()
    if found is None:
        raise ConflictError(
            "This file does not carry the logo yet; approve its protected version",
            code="publication.unprotected",
            details={"artifact_id": str(artifact_id)},
        )
