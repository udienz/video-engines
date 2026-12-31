"""Send a packaged Video to intake, in process, as the actor ``system:studio``.

The package and the decision record come from the runner's report (built by the editorial
tooling), and Studio fixes what it must own: the package revision, the artifact references of the
bundle and the narration script, and the decision (made by ``studio-policy``, not the session).
Intake then applies every check it applies to any package. Sending again with the same revision
is a replay, so a crash between intake and the status update is safe.
"""

from __future__ import annotations

import json
import zipfile
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, get_args

from sqlalchemy import Engine, text

from ve_api import auth_state, intake
from ve_api.studio import animation, inventory, preflight, production, workflow
from ve_artifacts import ArtifactStore, Measured, StorageError
from ve_contracts import render_bundle
from ve_contracts.models import TargetPlatform
from ve_orchestrator import app_settings, destinations, notifications, publication
from ve_orchestrator.errors import UnavailableError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

ACTOR = audit.Actor("system", "studio")
ASSET_PATHS = {
    "AST-RENDER-BUNDLE": workflow.BUNDLE_PATH,
    "AST-NARRATION-SCRIPT": workflow.SCRIPT_PATH,
}
# A package may also carry a thumbnail; one without it is just as complete.
OPTIONAL_ASSET_PATHS = {"AST-THUMBNAIL": workflow.THUMBNAIL_PATH}
POLICY_DECIDER = "studio-policy"
DESCRIPTIVE_FIELDS = (
    "title",
    "description",
    "tags",
    "audio_language",
    "concept_id",
    "treatment_id",
    "brand_id",
    "target_platforms",
    "license",
    "embeddable",
    "public_stats_viewable",
    "contains_synthetic_media",
    "category_id",
    "localizations",
)


def _artifact_refs(conn: Any, video_id: str) -> dict[str, str]:
    rows = conn.execute(
        text(
            "SELECT a.path, x.id, x.sha256 FROM studio_asset a "
            "JOIN artifact x ON x.id = a.artifact_id "
            "WHERE a.scope_type = 'video' AND a.scope_id = :v AND a.superseded_by IS NULL"
        ),
        {"v": video_id},
    )
    return {r.path: f"artifact:{r.id}@sha256:{r.sha256}" for r in rows}


class UnexpectedAssetsError(Exception):
    """The reported package does not list exactly the render bundle and the narration script."""

    code = "studio.package_assets_invalid"


class BrandMismatchError(UnexpectedAssetsError):
    """The reported package names another brand than the Video's preset."""

    code = "studio.brand_mismatch"


def build_body(engine: Engine, plan: workflow.SendPlan, now: datetime) -> tuple[bytes, str] | None:
    """The intake request, or None when the Video's identity is gone. Also the package revision."""
    with engine.connect() as conn:
        video = conn.execute(
            text(
                "SELECT v.video_revision, v.next_package_seq, v.language, v.format, v.edition, "
                "v.mode, v.gate_policy, v.target_platforms, "
                "f.family_id, f.family_slug, f.topic_id, p.brand_id FROM studio_video v "
                "JOIN studio_family f USING (family_id) "
                "JOIN studio_preset p USING (preset_key) WHERE v.video_id = :v"
            ),
            {"v": plan.video_id},
        ).one_or_none()
        refs = _artifact_refs(conn, plan.video_id)
        reported = plan.package
        # The owner's correction wins: it is how a Video rejected for an invalid target continues
        # with the package it already has. A report that names a platform the owner did not keep
        # is replaced, never merged.
        if video is not None and video.target_platforms is not None:
            reported = {**reported, "target_platforms": list(video.target_platforms)}
        # Older runners serialized [] as [""]. This sentinel means no target, not a platform.
        # Never replace an explicitly requested platform, including unknown or mixed values.
        if reported.get("target_platforms") == [""]:
            reported = {**reported, "target_platforms": []}
        if video is not None:
            # Replays must use the original target even if channel settings changed.
            prior = conn.scalar(
                text(
                    "SELECT package FROM intake_record WHERE package_id=:v AND package_revision=:r"
                ),
                {"v": plan.video_id, "r": f"{video.video_revision}.{video.next_package_seq}"},
            )
            if prior is not None:
                reported = {**reported, "target_platforms": prior.get("target_platforms")}
            elif reported.get("target_platforms") is None and workflow.script_auto(
                video.mode, video.gate_policy or {}
            ):
                eligible = [
                    d.platform
                    for d in destinations.for_brand(
                        destinations.list_all(conn), video.brand_id
                    ).values()
                    if d.readiness == "ready"
                    and d.auto_private
                    and d.platform in publication.PRIVATE_PLATFORMS
                ]
                if len(eligible) == 1:
                    reported = {**reported, "target_platforms": eligible}
    if video is None:
        return None
    revision = f"{video.video_revision}.{video.next_package_seq}"
    reported_assets = {a.get("asset_id"): a for a in reported.get("assets", [])}
    extras = set(reported_assets) - set(ASSET_PATHS)
    if (
        not set(ASSET_PATHS) <= set(reported_assets)
        or extras - set(OPTIONAL_ASSET_PATHS)
        or len(reported.get("assets", [])) != len(reported_assets)
    ):
        raise UnexpectedAssetsError
    # An allowlist: who the package is about comes from Studio's records; only descriptive
    # fields are taken from the runner's report. Studio has no series, so none is sent.
    package: dict[str, Any] = {
        key: reported[key] for key in DESCRIPTIVE_FIELDS if reported.get(key) is not None
    }
    # The brand picks the destination (the channel), so it is Studio's: the preset's brand.
    # A report that names another brand is held rather than sent to the wrong channel.
    if package.get("brand_id", video.brand_id) != video.brand_id:
        raise BrandMismatchError
    package["brand_id"] = video.brand_id
    package.update(
        id=plan.video_id,
        revision=revision,
        package_revision=revision,
        video_revision=video.video_revision,
        family_id=video.family_id,
        family_slug=video.family_slug,
        topic_id=video.topic_id,
        language=video.language,
        format=video.format,
        edition=video.edition,
        status="APPROVED_FOR_HANDOFF",
        assets=[],
    )
    wanted = ASSET_PATHS | {a: OPTIONAL_ASSET_PATHS[a] for a in sorted(extras)}
    for asset_id, path in wanted.items():
        ref = refs.get(f"videos/{plan.video_id}/{path}")
        if ref is None:
            if asset_id in OPTIONAL_ASSET_PATHS:
                continue
            raise UnexpectedAssetsError
        source = reported_assets[asset_id]
        package["assets"].append(
            {"asset_id": asset_id, "required": asset_id in ASSET_PATHS, "artifact_ref": ref}
            | {
                k: source[k]
                for k in ("role", "provenance", "rights")
                if isinstance(source.get(k), str)
            }
        )
    decision_id = f"DEC-{plan.video_id}-{revision}"
    package["decision"] = {
        "outcome": "AUTO_ACCEPT",
        "decision_id": decision_id,
        "policy_version": plan.decision.get("policy_version", "studio"),
    }
    record = {
        **plan.decision,
        "decision_id": decision_id,
        "package_id": plan.video_id,
        "package_revision": revision,
        "policy_version": package["decision"]["policy_version"],
        "outcome": "AUTO_ACCEPT",
        "decided_by": POLICY_DECIDER,
        "decided_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    body = {"schema_version": 2, "package": package, "decision_record": record}
    return json.dumps(body).encode(), revision


def _read_bundle(
    engine: Engine, store: ArtifactStore, provider: str, ref: str | None, reader: Any
) -> Any:
    """Fetch the promoted render bundle named by ``ref`` and return ``reader(path)``, or None."""
    identity = intake.ASSET_REF.fullmatch(ref or "")
    if identity is None:
        return None
    with engine.connect() as conn:
        artifact = conn.execute(
            text(
                "SELECT object_key,size_bytes FROM artifact WHERE id=:id AND sha256=:sha "
                "AND state='PROMOTED' AND storage_provider=:provider "
                "AND artifact_type='render.bundle'"
            ),
            {"id": identity["id"], "sha": identity["sha256"], "provider": provider},
        ).one_or_none()
    if artifact is None:
        return None
    try:
        with TemporaryDirectory() as directory:
            bundle = Path(directory) / "bundle.zip"
            store.fetch(
                artifact.object_key, bundle, Measured(artifact.size_bytes, identity["sha256"])
            )
            return reader(bundle)
    except StorageError:
        return None


def _target_recovery(paths: list[str]) -> str | None:
    if not any(
        path == "package.target_platforms" or path.startswith("package.target_platforms.")
        for path in paths
    ):
        return None
    allowed = ", ".join(get_args(TargetPlatform))
    return (
        f"Target platform tidak valid. ID adapter yang valid: {allowed}. "
        "Periksa tujuan di Pengaturan > Publikasi; koreksi metadata paket, lalu susun ulang. "
        "Jangan memilih kanal lain tanpa persetujuan."
    )


def _verified_animation_bundle(
    engine: Engine, store: ArtifactStore, provider: str, ref: str | None
) -> tuple[str, ...] | None:
    result: tuple[str, ...] | None = _read_bundle(
        engine, store, provider, ref, animation.bundle_templates
    )
    return result


def _bundle_issues(path: Path) -> list[dict[str, str]] | None:
    """What the renderer would refuse in the scenes of this bundle, or None if it cannot be read."""
    try:
        with zipfile.ZipFile(path) as bundle:
            info = bundle.getinfo("bundle.json")
            if not 0 < info.file_size <= animation.MAX_DOCUMENT:
                return None
            document = json.loads(bundle.read(info))
    except (KeyError, ValueError, OSError, NotImplementedError, RuntimeError, zipfile.BadZipFile):
        return None
    return render_bundle.scene_issues(document)


def send(
    engine: Engine,
    store: ArtifactStore,
    provider: str,
    plan: workflow.SendPlan,
    defaults: Any,
    *,
    lease_seconds: int = 120,
) -> str:
    """Submit the package and record the outcome. Returns the Video's new status."""
    now = utcnow()
    try:
        built = build_body(engine, plan, now)
    except UnexpectedAssetsError as exc:
        with engine.connect() as conn:
            revision_number = conn.execute(
                text("SELECT video_revision FROM studio_video WHERE video_id = :v"),
                {"v": plan.video_id},
            ).scalar_one()
        return _hold(engine, plan, revision_number, exc.code, {})
    if built is None:
        return "missing"
    body, revision = built
    with engine.connect() as conn:
        credential = conn.execute(
            text(
                "SELECT id FROM submitter_credential WHERE name = 'studio' AND revoked_at IS NULL "
                "ORDER BY created_at DESC LIMIT 1"
            )
        ).scalar_one_or_none()
        workflow_key = app_settings.effective(
            conn, "intake.workflow_key", defaults.intake_workflow_key
        )
        render_key = app_settings.effective(
            conn, "intake.render_workflow_key", defaults.intake_render_workflow_key
        )
        revision_number = conn.execute(
            text("SELECT video_revision FROM studio_video WHERE video_id = :v"),
            {"v": plan.video_id},
        ).scalar_one()
    with engine.connect() as conn:
        standing = conn.execute(
            text("SELECT editorial_status FROM studio_video WHERE video_id = :v"),
            {"v": plan.video_id},
        ).scalar_one()
    if standing != "approved":  # closed by the owner (or already sent) since the gate passed
        return str(standing)
    if credential is None:
        return _hold(engine, plan, revision_number, "studio.credential_missing", {})
    parsed = intake.parse(body)
    if not isinstance(parsed, tuple):
        # The contract refused the package itself. Hold with the issues intake reported, so the
        # owner reads the real cause (for example a family_id that is not a family id) instead of
        # a later symptom of the assets the invalid package never reached.
        issues = [issue.model_dump() for issue in parsed]
        target_recovery = _target_recovery([issue["path"] for issue in issues])
        errors = [f"{issue['code']} {issue['path']}: {issue['message']}" for issue in issues]
        if target_recovery:
            errors.append(target_recovery)
        return _hold(
            engine,
            plan,
            revision_number,
            "intake.rejected" if target_recovery else "studio.package_contract_invalid",
            {
                "issues": issues,
                "errors": errors,
                "owner_recovery": target_recovery
                or (
                    "Perbaiki dokumen yang disebut di issues (mis. family_id di FAMILY.md dan "
                    "VIDEO.md), lalu Susun ulang paket."
                ),
            },
        )
    accepted = None
    if isinstance(parsed, tuple):
        # A previously accepted revision must still reach intake for replay after a crash.
        with engine.connect() as conn:
            accepted = conn.scalar(
                text("SELECT 1 FROM intake_record WHERE package_id = :v AND package_revision = :r"),
                {"v": plan.video_id, "r": revision},
            )
            blocked = (
                None
                if accepted
                else destinations.package_blocker(conn, parsed[0].package.model_dump())
            )
        if blocked:
            # A destination that is not ready is about publishing, not about drawing the video.
            # The package goes to intake so the render can run, the owner is told which platform
            # waits, and the approval still needs a ready destination (publication.require_ready).
            _destination_pending(engine, plan.video_id, revision, blocked, now)
    # The owner's voice profile (managed settings studio.tts.*) as a copy of the render workflow.
    base_key = render_key or workflow_key
    with engine.connect() as conn:
        workflow_owner = auth_state.workflow_owner(conn, defaults)
        override, video_format = conn.execute(
            text("SELECT tts_override, format FROM studio_video WHERE video_id=:v"),
            {"v": plan.video_id},
        ).one()
        visual_style = animation.visual_style(conn, plan.video_id)
        animation_2d_enabled = app_settings.animation_2d_enabled(
            conn, getattr(defaults, "studio_animation_2d_enabled", True)
        )
    wants_animation = visual_style in (animation.STYLE, animation.STYLE_25D)
    required_render_capability: str | None = None
    assets = parsed[0].package.assets if isinstance(parsed, tuple) else []
    ref = next(
        (
            a.artifact_ref
            for a in assets
            if a.asset_id == "AST-RENDER-BUNDLE" and a.role == intake.RENDER_BUNDLE_ROLE
        ),
        None,
    )
    # The bundle decides who may draw it, whatever the video's style is called: a bundle in the
    # animation profile names a template, and only a worker advertising that template has it.
    # Reading it for every style is what stops a full 3D bundle from being claimed by a render
    # worker whose image cannot draw it (render.bundle_invalid after the claim).
    templates = None if accepted else _verified_animation_bundle(engine, store, provider, ref)
    # The renderer's own scene rules, before dispatch: a bundle it would refuse is held here with
    # the scene named, instead of failing after the claim as a bare render.bundle_invalid.
    bundle_problems = (
        None if accepted else _read_bundle(engine, store, provider, ref, _bundle_issues)
    )
    if bundle_problems:
        recovery = (
            "Render bundle ditolak sebelum dikirim: "
            + "; ".join(issue["message"] for issue in bundle_problems[:3])
            + ". Susun ulang paket setelah penyebabnya diperbaiki."
        )
        return _hold(
            engine,
            plan,
            revision_number,
            "studio.render_bundle_invalid",
            {"issues": bundle_problems[:20], "errors": [recovery], "owner_recovery": recovery},
        )
    # Studio packages pictures only, in every style: such a bundle needs no drawing renderer.
    pictures = not accepted and bool(
        _read_bundle(engine, store, provider, ref, animation.pictures_only)
    )
    if wants_animation and not accepted and not pictures:
        if visual_style == animation.STYLE and not animation_2d_enabled:
            with engine.connect() as conn:
                available_25d = preflight.worker_available(
                    conn,
                    lease_seconds,
                    animation.template_capability(animation.STORY_25D_TEMPLATE),
                    online_only=True,
                )
            recovery = (
                "Buka Pengaturan > Produksi; aktifkan Animasi 2D setelah acceptance, "
                "lalu Susun ulang paket."
            )
            if available_25d:
                recovery += " Atau pertimbangkan permintaan baru kartun 2.5D jika disetujui."
            return _hold(
                engine,
                plan,
                revision_number,
                "studio.animation_2d_disabled",
                {"errors": [recovery], "owner_recovery": recovery},
            )
        if templates is None:
            return _hold(
                engine,
                plan,
                revision_number,
                "studio.animation_bundle_incompatible",
                {
                    "expected": animation.profile_for_style(visual_style),
                    "recovery": "Package the approved story again.",
                },
            )
        allowed_templates = animation.templates_for_style(visual_style)
        if not allowed_templates or any(
            template not in allowed_templates for template in templates
        ):
            return _hold(
                engine,
                plan,
                revision_number,
                "studio.animation_bundle_incompatible",
                {"expected_templates": allowed_templates, "actual_templates": templates},
            )
    if templates and not accepted:
        required_render_capability = animation.template_capability(templates[0])
        for template in templates:
            with engine.connect() as conn:
                supported = preflight.worker_available(
                    conn,
                    lease_seconds,
                    animation.template_capability(template),
                    online_only=True,
                )
            if not supported:
                return _hold(
                    engine,
                    plan,
                    revision_number,
                    "studio.animation_template_unavailable",
                    {
                        "template": template,
                        "reason_code": "render.animation_unavailable",
                        "recovery": (
                            f"An online worker advertising {template} must be available; "
                            "start it, then retry packaging."
                        ),
                    },
                )
    special_key = None if pictures else animation.workflow_for_style(visual_style)
    base_key = special_key or render_key or workflow_key
    bundle_size = _read_bundle(engine, store, provider, ref, animation.bundle_size)
    # A bundle that needs another renderer starts that sibling definition. It is chosen here, not
    # by intake, so the copy below can set its QC to the bundle's size: the 3D definition judges
    # a landscape frame and would fail every portrait video.
    if special_key is None and required_render_capability is None and base_key:
        capability = _read_bundle(engine, store, provider, ref, intake.bundle_capability_at)
        if capability:
            with engine.connect() as conn:
                special_key = intake.sibling_workflow(conn, base_key, capability)
            base_key = special_key or base_key
    if bundle_size and not production.size_fits_format(bundle_size, video_format):
        return _hold(
            engine,
            plan,
            revision_number,
            "studio.bundle_format_mismatch",
            {
                "format": video_format,
                "bundle_size": f"{bundle_size[0]}x{bundle_size[1]}",
                "expected": "landscape (16:9)" if video_format == "long" else "portrait (9:16)",
                "recovery": "Package the approved story again at the size of its format.",
            },
        )
    voiced = production.render_workflow(
        engine,
        base_key,
        workflow_owner,
        override,
        long_form=video_format == "long",
        render_capability=required_render_capability,
        size=bundle_size,
    )
    if voiced != base_key or special_key:
        render_key = voiced
    try:
        outcome = intake.submit(
            intake.Intake(
                engine,
                store,
                provider,
                workflow_key,
                render_key,
                required_render_capability=required_render_capability,
            ),
            body,
            actor=ACTOR,
            credential_id=credential,
        )
    except UnavailableError as exc:
        if not wants_animation or exc.code != "intake.not_configured":
            raise
        return _hold(
            engine,
            plan,
            revision_number,
            "studio.animation_workflow_unavailable",
            {"reason_code": exc.code, "workflow": render_key},
        )
    result = outcome.result
    if outcome.http_status in (200, 201):
        with engine.begin() as conn:
            moved = conn.execute(
                text(
                    "UPDATE studio_video SET editorial_status = 'approved_for_handoff', "
                    "next_package_seq = next_package_seq + 1, updated_at = :n WHERE video_id = :v "
                    "AND next_package_seq = :s RETURNING 1"
                ),
                {"v": plan.video_id, "n": now, "s": int(revision.split(".")[1])},
            ).first()
            audit.record(
                conn,
                actor=ACTOR,
                action="studio.handed_off",
                entity_type="studio_video",
                entity_id=plan.video_id,
                after={"package_revision": revision, "replay": moved is None},
            )
            if moved is not None:
                inventory.report_status(conn, plan.video_id, "approved_for_handoff", now)
                notifications.enqueue_studio_accepted(conn, plan.video_id, revision, now=now)
        return "approved_for_handoff"
    errors = [
        f"{e.code} ({e.path})" if e.path else e.code
        for e in (getattr(result, "errors", None) or [])[:5]
    ]
    target_recovery = _target_recovery([e.path for e in (getattr(result, "errors", None) or [])])
    if target_recovery:
        errors.append(target_recovery)
    return _hold(
        engine,
        plan,
        revision_number,
        "intake.rejected",
        {"http_status": outcome.http_status, "errors": errors, "owner_recovery": target_recovery},
    )


def _destination_pending(
    engine: Engine, video_id: str, package_revision: str, blocked: Any, now: datetime
) -> None:
    """Record that a platform still has no ready destination, without stopping the render.

    Publishing requires a ready destination (``publication.require_ready``) and the owner's
    approval, so the check is not lost: it moves to where it belongs, and the video keeps going.
    """
    detail = dict(blocked.detail)
    with engine.begin() as conn:
        audit.record(
            conn,
            actor=ACTOR,
            action="studio.destination.pending",
            entity_type="studio_video",
            entity_id=video_id,
            after={"code": blocked.code, **detail},
        )
        notifications.enqueue_studio_destination_pending(
            conn,
            video_id,
            package_revision,
            code=blocked.code,
            platform=detail.get("platform"),
            brand_id=detail.get("brand_id"),
            now=now,
        )


def _hold(
    engine: Engine, plan: workflow.SendPlan, revision: int, reason: str, detail: dict[str, Any]
) -> str:
    with engine.begin() as conn:
        workflow.hold(
            conn, plan.video_id, revision, reason, utcnow(), {**plan.gate_report, "send": detail}
        )
    return "on_hold"
