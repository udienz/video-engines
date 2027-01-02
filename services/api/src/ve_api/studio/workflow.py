"""What happens when a task finishes: a developed Video gets its identity and the script gate,
and a packaged Video goes through the pre-handoff gate (``handoff.py`` then sends it).

Statuses of a Video (``studio_video.editorial_status``, the inventory vocabulary):
in_review (developed, waiting for the script gate) → approved (packaging) →
approved_for_handoff (sent) or on_hold.

Where a Video stops (``gate_policy.stop_at``, set once when the Video is created): it always stops
at the publish approval, where the owner decides (``STOP_READY``). ``STOP_PUBLISH`` stays only to
read the Videos made before that rule; no Video of Studio is published without the owner's action.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text

from ve_api.studio import animation, editorial, inventory, requests, scenes, schedule, visuals
from ve_api.studio.editorial import front_matter
from ve_api.studio.queue import Attempt
from ve_api.visual_assets.skills import SkillMeta
from ve_contracts.models import FAMILY_ID, StudioRequestV1
from ve_orchestrator import notifications
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_persistence import audit

VIDEO_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*_[a-z]{2,3}_(short|long)_[a-z0-9]{1,8}$")
PACKAGE_TASK_ATTEMPTS = 3
BUNDLE_PATH = "package/render-bundle.zip"
SCRIPT_PATH = "package/narration-script.json"
THUMBNAIL_PATH = "package/thumbnail.jpg"
SYSTEM = audit.Actor("system", "studio-policy")
StopAt = Literal["ready", "publish"]
STOP_READY: StopAt = "ready"
STOP_PUBLISH: StopAt = "publish"


def stop_at_for(*, mode: str, shadow: bool) -> StopAt:
    """Every Video waits for the owner's publish approval, shadow or not, automatic or not.

    Kept as a function because the value is recorded in ``gate_policy`` of each Video; a Video
    made before this rule keeps its recorded value, and publication reads it only to explain
    itself (nothing of a Studio Video goes out without an explicit owner action).
    """
    return STOP_READY


def script_auto(mode: str, gate_policy: dict[str, Any]) -> bool:
    """The script gate passes by itself: mode automatic, and never for a shadow Video, which
    exists to be compared and is never sent."""
    return mode == "automatic" and not gate_policy.get("shadow")


def _invalid(message: str, code: str) -> UnprocessableError:
    return UnprocessableError(message, code=code)


def _attempt_documents(conn: Connection, attempt: Attempt) -> dict[str, Any]:
    rows = conn.execute(
        text(
            "SELECT kind, scope_type, scope_id, path, body FROM studio_document "
            "WHERE attempt_id = :a ORDER BY path"
        ),
        {"a": attempt.attempt_id},
    ).all()
    found: dict[str, list[Any]] = {}
    for row in rows:
        found.setdefault(row.kind, []).append(row)
    return found


def _one(found: dict[str, list[Any]], kind: str) -> Any:
    rows = found.get(kind, [])
    if len(rows) != 1:
        raise _invalid(
            f"Expected exactly one {kind} document, found {len(rows)}", "studio.identity_missing"
        )
    return rows[0]


def check_narration(scenes_body: str, deliverable_body: str) -> None:
    """Every scene's narration appears in the deliverable exactly as written."""
    try:
        scenes = json.loads(scenes_body)["scenes"]
    except (ValueError, KeyError, TypeError) as exc:
        raise _invalid("scenes.json is not readable", "studio.narration_mismatch") from exc
    missing = [s["id"] for s in scenes if s["narration"].strip() not in deliverable_body]
    if missing:
        raise _invalid(
            f"Narration of {', '.join(missing)} differs from the deliverable",
            "studio.narration_mismatch",
        )


def after_develop(conn: Connection, attempt: Attempt, now: datetime) -> str:
    """Create the identity of the Video a develop task made and open its script gate."""
    found = _attempt_documents(conn, attempt)
    video_doc, family_doc = _one(found, "video_manifest"), _one(found, "family_manifest")
    video, family = front_matter(video_doc.body), front_matter(family_doc.body)
    video_id, slug = video.get("video_id", ""), family.get("family_slug", "")
    language = video.get("language", "")
    expected = f"{slug}_{language.split('-')[0]}_{video.get('format')}_{video.get('edition')}"
    if not VIDEO_ID.fullmatch(video_id) or video_id != expected:
        raise _invalid(
            f"video_id {video_id!r} does not match its parts ({expected!r})",
            "studio.identity_invalid",
        )
    if video_doc.scope_id != video_id or family_doc.scope_id != slug:
        raise _invalid(
            "The files are not in the folders of the Video and Family", "studio.identity_invalid"
        )
    if video.get("family_id") != family.get("family_id"):
        raise _invalid("VIDEO.md and FAMILY.md name different families", "studio.identity_invalid")
    family_id = str(family.get("family_id") or "")
    if not FAMILY_ID.fullmatch(family_id):
        raise _invalid(
            f"FAMILY.md family_id {family_id!r} is not a family id: write fam_ followed by 26 "
            "Crockford base32 characters (no I, L, O or U), the same value in VIDEO.md",
            "studio.identity_invalid",
        )
    check_editorial_documents(conn, video_id)
    check_narration(_one(found, "scenes").body, _one(found, "deliverable").body)
    known = conn.execute(
        text(
            "SELECT (SELECT count(*) FROM video WHERE video_id = :v) "
            "+ (SELECT count(*) FROM video_alias WHERE alias_id = :v) "
            "+ (SELECT count(*) FROM intake_record WHERE package_id = :v) "
            "+ (SELECT count(*) FROM inventory_item WHERE package_id = :v)"
        ),
        {"v": video_id},
    ).scalar_one()
    if known:
        raise ConflictError(
            f"{video_id} is already known to intake or the inventory",
            code="studio.identity_conflict",
        )
    request = conn.execute(
        text(
            "SELECT r.request_id, r.preset_key, r.mode, r.shadow, p.brand_id, "
            "t.input->'visual_plan' AS visual_plan, "
            # A task queued before several targets were possible names one platform.
            "coalesce(t.input->'target_platforms', CASE WHEN t.input ? 'target_platform' "
            "THEN jsonb_build_array(t.input->'target_platform') END) AS target_platforms "
            "FROM studio_task t "
            "JOIN studio_request r USING (request_id) JOIN studio_preset p USING (preset_key) "
            "WHERE t.task_id = :t"
        ),
        {"t": attempt.task_id},
    ).one_or_none()
    if request is None:
        raise _invalid(
            "This task has no request to take the preset and mode from", "studio.identity_invalid"
        )
    topic_id = family.get("topic_id", "")
    try:
        conn.execute(
            text(
                "INSERT INTO studio_topic (topic_id, title, brand_id) VALUES (:t, :title, :b) "
                "ON CONFLICT DO NOTHING"
            ),
            {"t": topic_id, "title": family.get("title", topic_id), "b": request.brand_id},
        )
        conn.execute(
            text(
                "INSERT INTO studio_family (family_id, family_slug, title, topic_id) "
                "VALUES (:i, :s, :title, :t)"
            ),
            {
                "i": family["family_id"],
                "s": slug,
                "title": family.get("title", slug),
                "t": topic_id,
            },
        )
        plan = request.visual_plan if isinstance(request.visual_plan, dict) else {}
        # Only an explicitly chosen skill carries a pinned digest. Automatic requests still name
        # the workflow skill in the plan, but no skill is pinned to the Video.
        production_skill_digest = plan.get("skill_digest") or None
        production_skill = plan.get("skill") if production_skill_digest else None
        production_skill_version = plan.get("skill_version") if production_skill_digest else None
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                "preset_key, mode, editorial_status, video_revision, gate_policy, "
                "production_skill, production_skill_digest, production_skill_version, "
                "target_platforms) VALUES "
                "(:v, :f, :l, :fmt, :e, :p, :m, 'in_review', :rev, CAST(:g AS jsonb), :sk, :sd, "
                ":sv, CAST(:targets AS jsonb))"
            ),
            {
                "v": video_id,
                "f": family["family_id"],
                "l": language,
                "fmt": video["format"],
                "e": video["edition"],
                "p": request.preset_key,
                "m": request.mode,
                "rev": int(video.get("video_revision", "1")),
                "g": json.dumps(
                    {
                        "mode": request.mode,
                        "stop_at": stop_at_for(
                            mode=request.mode,
                            shadow=request.shadow,
                        ),
                        **({"shadow": True} if request.shadow else {}),
                    }
                ),
                "sk": production_skill,
                "sd": production_skill_digest,
                "sv": production_skill_version,
                "targets": json.dumps(request.target_platforms)
                if request.target_platforms
                else None,
            },
        )
    except Exception as exc:  # unique or foreign key violations are the caller's fault
        if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
            raise ConflictError(
                f"{video_id} or its family already exists", code="studio.identity_conflict"
            ) from exc
        raise
    conn.execute(
        text("UPDATE studio_task SET video_id = :v WHERE task_id = :t"),
        {"v": video_id, "t": attempt.task_id},
    )
    conn.execute(
        text("UPDATE studio_request SET video_id = :v WHERE request_id = :r"),
        {"v": video_id, "r": request.request_id},
    )
    audit.record(
        conn,
        actor=SYSTEM,
        action="studio.video.created",
        entity_type="studio_video",
        entity_id=video_id,
        after={
            "family_slug": slug,
            "mode": request.mode,
            "preset_key": request.preset_key,
            "stop_at": stop_at_for(mode=request.mode, shadow=request.shadow),
            "production_skill": production_skill,
            "production_skill_version": production_skill_version,
        },
    )
    inventory.report_status(conn, video_id, "in_review", now)
    visuals.sync_requirements(conn, video_id, now)
    open_script_review(conn, video_id, request.mode, now)
    scenes.sync_scenes(conn, video_id, latest_video_documents(conn, video_id))
    return video_id


def translation_target(conn: Connection, attempt: Attempt) -> str | None:
    """The id of the Video a translate task makes, or None for any other task."""
    if attempt.kind != "translate":
        return None
    row = conn.execute(
        text(
            "SELECT t.input->>'language' AS language, f.family_slug, v.format, v.edition "
            "FROM studio_task t JOIN studio_video v USING (video_id) "
            "JOIN studio_family f USING (family_id) WHERE t.task_id = :t"
        ),
        {"t": attempt.task_id},
    ).one_or_none()
    if row is None or not row.language:
        return None  # the owner's form always names a language; without one nothing is translated
    return f"{row.family_slug}_{row.language.split('-')[0]}_{row.format}_{row.edition}"


def after_translate(conn: Connection, attempt: Attempt, now: datetime) -> str:
    """Create the Video a translate task wrote, in the Family of its source, and open its gate."""
    new_id = translation_target(conn, attempt)
    if new_id is None:
        raise _invalid("This is not a translate task", "studio.identity_invalid")
    source = conn.execute(
        text(
            "SELECT v.video_id, v.family_id, v.format, v.edition, v.preset_key, v.mode, "
            "v.gate_policy, t.input->>'language' AS language FROM studio_task t "
            "JOIN studio_video v USING (video_id) WHERE t.task_id = :t"
        ),
        {"t": attempt.task_id},
    ).one()
    found = _attempt_documents(conn, attempt)
    video_doc = _one(found, "video_manifest")
    video = front_matter(video_doc.body)
    if video.get("video_id") != new_id or video_doc.scope_id != new_id:
        raise _invalid(f"The new Video must be {new_id}", "studio.identity_invalid")
    if video.get("language") != source.language:
        raise _invalid(f"VIDEO.md must say language {source.language}", "studio.identity_invalid")
    if video.get("family_id") != source.family_id:
        raise _invalid(
            "The translation must stay in the source's Family", "studio.identity_invalid"
        )
    _check_documents(found)
    source_scenes = json.loads(latest_video_documents(conn, source.video_id)["scenes"])["scenes"]
    new_scenes = json.loads(_one(found, "scenes").body)["scenes"]
    if [s["id"] for s in source_scenes] != [s["id"] for s in new_scenes]:
        raise _invalid("A translation keeps the scene IDs and their order", "studio.scenes_changed")
    known = conn.execute(
        text(
            "SELECT (SELECT count(*) FROM video WHERE video_id = :v) "
            "+ (SELECT count(*) FROM video_alias WHERE alias_id = :v) "
            "+ (SELECT count(*) FROM intake_record WHERE package_id = :v) "
            "+ (SELECT count(*) FROM inventory_item WHERE package_id = :v) "
            "+ (SELECT count(*) FROM studio_video WHERE video_id = :v)"
        ),
        {"v": new_id},
    ).scalar_one()
    if known:
        raise ConflictError(f"{new_id} already exists", code="studio.identity_conflict")
    conn.execute(
        text(
            "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
            "preset_key, mode, editorial_status, video_revision, gate_policy) VALUES "
            "(:v, :f, :l, :fmt, :e, :p, :m, 'in_review', :rev, CAST(:g AS jsonb))"
        ),
        {
            "v": new_id,
            "f": source.family_id,
            "l": source.language,
            "fmt": source.format,
            "e": source.edition,
            "p": source.preset_key,
            "m": source.mode,
            "rev": int(video.get("video_revision", "1")),
            "g": json.dumps(
                {
                    **source.gate_policy,
                    "stop_at": stop_at_for(
                        mode=source.mode, shadow=bool(source.gate_policy.get("shadow"))
                    ),
                }
            ),
        },
    )
    audit.record(
        conn,
        actor=SYSTEM,
        action="studio.video.translated",
        entity_type="studio_video",
        entity_id=new_id,
        after={"source": source.video_id, "language": source.language},
    )
    inventory.report_status(conn, new_id, "in_review", now)
    visuals.sync_requirements(conn, new_id, now)
    open_script_review(conn, new_id, source.mode, now)
    scenes.sync_scenes(conn, new_id, latest_video_documents(conn, new_id))
    return new_id


def _normal(title: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", title.casefold()).split())


def title_taken(conn: Connection, title: str, language: str, video_format: str) -> bool:
    """Whether a title of this language and format is used. Holds the title until the commit, so
    two sessions, or a session and an external submission, cannot both take a new one."""
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:title,0))"),
        {"title": f"studio.discovery:{_normal(title)}"},
    )
    known = {_normal(t) for t in schedule.existing_titles(conn, language, video_format)}
    return _normal(title) in known


def after_discover(
    conn: Connection,
    attempt: Attempt,
    now: datetime,
    *,
    animation_2d_available: bool = False,
    animation_2_5d_available: bool = False,
    three_d_available: bool = False,
    skills: Sequence[SkillMeta] | None = None,
) -> str | None:
    """Turn the brief a discover task wrote into a request. Returns the title when it repeats one
    that exists, so the caller can run the task once more with that title excluded.

    A scheduled request has no owner form behind it, so the caller hands in what the render workers
    can draw right now; without it a brief that asks for 2D is refused although a 2D worker waits.
    """
    task = conn.execute(
        text("SELECT input FROM studio_task WHERE task_id = :t"), {"t": attempt.task_id}
    ).scalar_one()
    briefs = [
        d
        for d in _attempt_documents(conn, attempt).get("research", [])
        if d.path.startswith("research/briefs/")
    ]
    if len(briefs) != 1:
        raise _invalid(
            f"A discover task writes exactly one brief, found {len(briefs)}", "studio.brief_missing"
        )
    body = briefs[0].body
    title = front_matter(body).get("title") or next(
        (line.lstrip("# ").strip() for line in body.splitlines() if line.startswith("# ")), ""
    )
    if not title:
        raise _invalid("The brief has no title", "studio.brief_missing")
    preset = conn.execute(
        text("SELECT defaults, format FROM studio_preset WHERE preset_key=:p"),
        {"p": task["preset_key"]},
    ).one()
    configuration = task.get("configuration", {})
    language = configuration.get("language") or preset.defaults["language"]
    video_format = task.get("format", preset.format)
    if title_taken(conn, title, language, video_format):
        return title
    fields: dict[str, Any] = {
        "input_type": "brief",
        "input_text": body,
        "preset_key": task["preset_key"],
        "mode": task["mode"],
    }
    if configuration.get("language"):
        fields["language"] = configuration["language"]
    fields["overrides"] = schedule.request_overrides(configuration, task.get("production_skill"))
    requests.create_request(
        conn,
        actor=audit.Actor("system", f"schedule:{task['schedule_key']}"),
        key=f"schedule:{task['schedule_key']}:{task['slot']}",
        body=StudioRequestV1(**fields),
        schedule_key=task["schedule_key"],
        shadow=bool(task.get("shadow")),
        profile_key=task.get("profile_key"),
        animation_2d_available=animation_2d_available,
        animation_2_5d_available=animation_2_5d_available,
        three_d_available=three_d_available,
        skills=skills,
    )
    conn.execute(
        text("UPDATE studio_task SET input=input || CAST(:accepted AS jsonb) WHERE task_id=:id"),
        {
            "id": attempt.task_id,
            "accepted": json.dumps(
                {
                    "accepted_title": title,
                    "accepted_language": language,
                    "accepted_format": video_format,
                }
            ),
        },
    )
    return None


def _check_documents(found: dict[str, list[Any]]) -> None:
    deliverable, scenes = _one(found, "deliverable"), _one(found, "scenes")
    # A reader storyboard and its machine composition belong to the same Video.
    boards = found.get("storyboard", [])
    if len(boards) == 2:
        expected = {f"videos/{scenes.scope_id}/storyboard.{ext}" for ext in ("md", "json")}
        if {row.path for row in boards} != expected:
            raise _invalid("Expected paired storyboards for this Video", "studio.identity_invalid")
    else:
        _one(found, "storyboard")
    check_narration(scenes.body, deliverable.body)


def check_editorial_documents(conn: Connection, video_id: str) -> list[editorial.Requirement]:
    editorial.ensure_deliverable_id(conn, video_id, SYSTEM)
    editorial.derive(conn, video_id, SYSTEM)
    requirements = editorial.requirements(conn, video_id)
    gaps = [item.as_dict(video_id) for item in requirements if item.problem]
    if gaps:
        raise UnprocessableError(
            "Complete the missing editorial documents before retrying this task",
            code="studio.documents_incomplete",
            details={"documents": gaps},
        )
    return requirements


def open_script_review(conn: Connection, video_id: str, mode: str, now: datetime) -> None:
    """automatic: the gate passes and packaging starts. Otherwise it waits for the owner."""
    video = conn.execute(
        text("SELECT video_revision, gate_policy FROM studio_video WHERE video_id = :v"),
        {"v": video_id},
    ).one()
    revision = video.video_revision
    auto = script_auto(mode, video.gate_policy)
    conn.execute(
        text(
            "INSERT INTO studio_gate (video_id, video_revision, gate, status, decided_by, reason) "
            "VALUES (:v, :r, 'script_review', :s, :by, :why) "
            "ON CONFLICT (video_id, video_revision, gate) DO NOTHING"
        ),
        {
            "v": video_id,
            "r": revision,
            "s": "auto" if auto else "pending",
            "by": "studio-policy" if auto else None,
            "why": "mode automatic" if auto else None,
        },
    )
    audit.record(
        conn,
        actor=SYSTEM,
        action="studio.gate.script_review",
        entity_type="studio_video",
        entity_id=video_id,
        after={"status": "auto" if auto else "pending", "revision": revision},
    )
    if auto:
        enqueue_package(conn, video_id, now)


def enqueue_package(conn: Connection, video_id: str, now: datetime) -> UUID | None:
    """Queue the package task, once every required visual of this revision is in place.

    An unmet requirement is not a failure of the session that named it: the Video keeps waiting and
    ``visuals.resume_video`` packages it when a demand is fulfilled.
    """
    revision = conn.execute(
        text("SELECT video_revision FROM studio_video WHERE video_id = :v FOR UPDATE"),
        {"v": video_id},
    ).scalar_one()
    reviewing = conn.execute(
        text("SELECT editorial_status = 'in_review' FROM studio_video WHERE video_id = :v"),
        {"v": video_id},
    ).scalar_one()
    editorial.derive(conn, video_id, SYSTEM)
    if visuals.withdrawn(conn, video_id, revision):  # quarantined since the needs were resolved
        visuals.sync_requirements(conn, video_id, now)
    ready, blocked = visuals.gate(conn, video_id, revision)
    if not ready:
        visuals.hold_for_visuals(conn, video_id, revision, blocked, now)
        return None
    # Only the first package of a revision waits; a repair of a made one uses what it has.
    if reviewing and (waiting := visuals.models_pending(conn, video_id, revision, now)):
        visuals.hold_for_models(conn, video_id, revision, waiting, now)
        return None
    bindings = visuals.freeze(conn, video_id, revision, now)
    conn.execute(
        text(
            "UPDATE studio_video SET editorial_status = 'approved', "
            "updated_at = :n WHERE video_id = :v"
        ),
        {"v": video_id, "n": now},
    )
    inventory.report_status(conn, video_id, "approved", now)
    package_input = _package_input(conn, video_id, revision, bindings)
    task_id: UUID = conn.execute(
        text(
            "INSERT INTO studio_task (video_id, kind, max_attempts, input) "
            "VALUES (:v, 'package', :m, CAST(:i AS jsonb)) RETURNING task_id"
        ),
        {"v": video_id, "m": PACKAGE_TASK_ATTEMPTS, "i": json.dumps(package_input)},
    ).scalar_one()
    return task_id


def _package_input(
    conn: Connection, video_id: str, revision: int, bindings: list[dict[str, Any]]
) -> dict[str, Any]:
    package_input: dict[str, Any] = {"video_id": video_id, "video_revision": revision}
    if bindings:
        package_input["visual_bindings"] = [
            {
                "requirement_key": entry["requirement_key"],
                "asset_id": entry["asset_id"],
                "version_id": entry["version_id"],
                "sha256": entry["sha256"],
                "format": entry["format"],
                "path": f"{visuals.ASSET_MATERIAL_DIR}/{entry['requirement_key']}",
            }
            for entry in bindings
        ]
    visual_style = animation.visual_style(conn, video_id)
    # The style travels with every package task, including a style without a 2D template profile
    # (declarative Full 3D): the builder needs it to choose the story bundle instead of pictures.
    package_input["visual_style"] = visual_style
    render_bundle = animation.profile_for_style(visual_style)
    if render_bundle is not None:
        package_input["render_bundle"] = render_bundle
    return package_input


def refresh_package(conn: Connection, task_id: UUID, now: datetime) -> None:
    """Give a package task that runs again what became available while it was on hold.

    Its input was frozen when it was queued, so a drawing or a model approved since then would
    never reach it and the retry would fail for the same missing visual.
    """
    task = conn.execute(
        text(
            "SELECT t.video_id, v.video_revision FROM studio_task t "
            "JOIN studio_video v ON v.video_id = t.video_id "
            "WHERE t.task_id = :t AND t.kind = 'package' "
            "AND (t.input ->> 'video_revision')::int = v.video_revision FOR UPDATE OF v"
        ),
        {"t": task_id},
    ).one_or_none()
    if task is None:
        return
    visuals.sync_requirements(conn, task.video_id, now)
    bindings = visuals.freeze(conn, task.video_id, task.video_revision, now)
    refreshed = _package_input(conn, task.video_id, task.video_revision, bindings)
    conn.execute(
        text(
            "UPDATE studio_task SET input = (input - 'visual_bindings') || CAST(:i AS jsonb) "
            "WHERE task_id = :t"
        ),
        {"t": task_id, "i": json.dumps(refreshed)},
    )


@dataclass(frozen=True)
class SendPlan:
    video_id: str
    package: dict[str, Any]
    decision: dict[str, Any]
    gate_report: dict[str, Any]


def hold(
    conn: Connection,
    video_id: str,
    revision: int,
    reason: str,
    now: datetime,
    report: dict[str, Any],
) -> None:
    conn.execute(
        text(
            "INSERT INTO studio_gate (video_id, video_revision, "
            "gate, status, decided_by, reason, report) "
            "VALUES (:v, :r, 'pre_handoff', 'rejected', "
            "'studio-policy', :why, CAST(:rep AS jsonb)) "
            "ON CONFLICT (video_id, video_revision, gate) DO UPDATE SET status = 'rejected', "
            "reason = :why, report = CAST(:rep AS jsonb)"
        ),
        {"v": video_id, "r": revision, "why": reason, "rep": json.dumps(report)},
    )
    conn.execute(
        text(
            "UPDATE studio_video SET editorial_status = 'on_hold', "
            "updated_at = :n WHERE video_id = :v"
        ),
        {"v": video_id, "n": now},
    )
    audit.record(
        conn,
        actor=SYSTEM,
        action="studio.gate.pre_handoff_hold",
        entity_type="studio_video",
        entity_id=video_id,
        reason_code=reason,
        after={"revision": revision},
    )
    inventory.report_status(conn, video_id, "on_hold", now)
    # Only server-generated incident diagnostics, not runner-supplied text (may contain secrets).
    # Every hold that names a recovery wrote it in this module or in ``handoff``, so all of them
    # reach the owner's message; a hold without one says so by leaving the line out.
    send = report.get("send")
    send = send if isinstance(send, dict) else {}
    recovery = send.get("owner_recovery") or send.get("recovery")
    notifications.enqueue_studio_gate_held(
        conn, video_id, revision, reason, now=now, recovery=recovery
    )


def after_package(
    conn: Connection, attempt: Attempt, reports: dict[str, Any], now: datetime
) -> SendPlan | None:
    """The pre-handoff gate. A plan to send when the gate passes by itself, otherwise None."""
    video_id = attempt.video_id
    video = conn.execute(
        text(
            "SELECT video_revision, mode, editorial_status FROM studio_video "
            "WHERE video_id = :v FOR UPDATE"
        ),
        {"v": video_id},
    ).one()
    if video.editorial_status != "approved":
        raise ConflictError(
            "The Video is no longer waiting for its package", code="studio.video_closed"
        )
    gates: dict[str, Any] = reports["gates"] if isinstance(reports.get("gates"), dict) else {}
    package = reports.get("package") if isinstance(reports.get("package"), dict) else None
    decision = reports.get("decision") if isinstance(reports.get("decision"), dict) else None
    report: dict[str, Any] = {"editorial": gates, "server": {}}
    if models := visuals.package_models(reports.get("models")):
        report["models"] = models
    if moving := visuals.package_models(reports.get("moving")):
        report["moving"] = moving
    if borrowed := visuals.borrowed_pictures(reports.get("borrowed")):
        report["borrowed"] = borrowed.model_dump()
    if fallbacks := visuals.package_fallbacks(reports.get("fallbacks")):
        report["fallbacks"] = fallbacks
    if notes := visuals.mismatched_requirements(conn, str(video_id), video.video_revision):
        report["visual_notes"] = notes
    if limits := visuals.motion_limitations(
        conn,
        str(video_id),
        video.video_revision,
        models,
        moving,
        fallbacks,
    ):
        # Count every finding, but keep the stored report bounded.
        report["limitations"] = limits[:100]
        if len(limits) > 100:
            report["limitations_omitted"] = len(limits) - 100
    gaps = editorial.snapshot(conn, str(video_id))
    built = package is not None and decision is not None
    # A build that writes no package says why in gates.json; asking for a bundle it never made
    # hides the real cause behind "missing package/render-bundle.zip".
    problems = server_checks(conn, str(video_id)) if built else []
    # A binding of this revision whose version was quarantined, or whose bytes changed, must stop
    # the handoff: what the package rendered is then not what the registry approves. A quarantined
    # one is replaced and the package made again; anything else waits for a person.
    if gone := visuals.withdrawn(conn, str(video_id), video.video_revision):
        visuals.package_again(conn, str(video_id), min(gone), now)
        return None
    stale = visuals.verify(conn, str(video_id), video.video_revision)
    if stale:
        problems += stale
    report["server"] = {"problems": problems, "package_built": built}
    if not built:
        if gates.get("outcome") in ("HOLD", "REJECT"):
            problems.append(f"no package was built: editorial gates {gates['outcome']}")
        else:
            problems.append("the package report is missing")
    if gates.get("outcome") != "AUTO_ACCEPT":
        problems.append(f"editorial gates: {gates.get('outcome')}")
        checks = gates.get("gates")
        for check in checks if isinstance(checks, list) else []:
            if isinstance(check, dict) and check.get("result") in ("HOLD", "REJECT"):
                gate_name, why = str(check.get("gate", "")), str(check.get("reason", ""))
                named = re.fullmatch(r"[a-z_]{1,40}", gate_name)
                quoted = re.fullmatch(r"[^\"\\]{1,300}", why)
                if named and quoted:
                    problems.append(f"{gate_name}: {why}")
    if package is not None and package.get("id") != video_id:
        problems.append("the package names another Video")
    if gaps:
        problems.append("editorial documents are incomplete")
    if problems:
        # Which lifecycle documents are missing, so the owner's recovery names them instead of
        # reading a gate sentence again, and a finished edit can tell it caused this hold.
        report["documents"] = gaps
        hold(conn, str(video_id), video.video_revision, "gate.pre_handoff_failed", now, report)
        return None
    if video.mode == "manual":
        report["package"], report["decision"] = package, decision  # the owner's approval sends them
        conn.execute(
            text(
                "INSERT INTO studio_gate (video_id, video_revision, gate, status, report) "
                "VALUES (:v, :r, 'pre_handoff', 'pending', CAST(:rep AS jsonb)) "
                "ON CONFLICT (video_id, video_revision, gate) DO UPDATE SET status = 'pending', "
                "report = CAST(:rep AS jsonb)"
            ),
            {"v": video_id, "r": video.video_revision, "rep": json.dumps(report)},
        )
        return None
    conn.execute(
        text(
            "INSERT INTO studio_gate (video_id, video_revision, "
            "gate, status, decided_by, reason, report) "
            "VALUES (:v, :r, 'pre_handoff', 'auto', 'studio-policy', "
            "'AUTO_ACCEPT', CAST(:rep AS jsonb)) "
            "ON CONFLICT (video_id, video_revision, gate) DO UPDATE SET status = 'auto', "
            "reason = 'AUTO_ACCEPT', report = CAST(:rep AS jsonb)"
        ),
        {"v": video_id, "r": video.video_revision, "rep": json.dumps(report)},
    )
    assert package is not None and decision is not None  # noqa: S101  (checked with the problems)
    return SendPlan(str(video_id), package, decision, report)


def server_checks(conn: Connection, video_id: str) -> list[str]:
    """What Studio verifies itself instead of trusting the runner's report."""
    problems: list[str] = []
    paths = {
        r.path
        for r in conn.execute(
            text(
                "SELECT path FROM studio_asset WHERE scope_type = 'video' AND scope_id = :v "
                "AND superseded_by IS NULL"
            ),
            {"v": video_id},
        )
    }
    for needed in (BUNDLE_PATH, SCRIPT_PATH):
        if f"videos/{video_id}/{needed}" not in paths:
            problems.append(f"missing {needed}")
    docs = {
        r.kind: r.body
        for r in conn.execute(
            text(
                "SELECT DISTINCT ON (path) kind, body FROM "
                "studio_document WHERE scope_type = 'video' "
                "AND scope_id = :v AND kind IN ('deliverable', "
                "'scenes') ORDER BY path, version DESC"
            ),
            {"v": video_id},
        )
    }
    try:
        check_narration(docs["scenes"], docs["deliverable"])
    except (KeyError, UnprocessableError):
        problems.append("narration differs from the deliverable")
    return problems


def latest_video_documents(conn: Connection, video_id: str) -> dict[str, str]:
    return {
        r.kind: r.body
        for r in conn.execute(
            text(
                "SELECT DISTINCT ON (path) kind, body FROM studio_document WHERE "
                "scope_type = 'video' AND scope_id = :v "
                "AND kind IN ('deliverable', 'scenes', 'asset_manifest') "
                "ORDER BY path, version DESC"
            ),
            {"v": video_id},
        )
    }


def after_revise(conn: Connection, attempt: Attempt, now: datetime) -> None:
    """A revise task changed the files: back to review with the same gate pending, or, when the
    script gate of this revision passed by itself, straight on to a new package."""
    video_id = str(attempt.video_id)
    found = _attempt_documents(conn, attempt)
    requirements = check_editorial_documents(conn, video_id)
    paths = {item.path for item in requirements if item.kind != "video_manifest"}
    paths.update(("storyboard.json", "visual-requirements.json", "assets/ASSET-MANIFEST.md"))
    eligible = {f"videos/{video_id}/{path}" for path in paths}
    if not any(doc.path in eligible for documents in found.values() for doc in documents):
        raise _invalid(
            "Update an editorial document for the active revision before retrying this task",
            "studio.output_missing",
        )
    docs = latest_video_documents(conn, video_id)
    if "scenes" not in docs or "deliverable" not in docs:
        raise _invalid(
            "The revision left no scenes.json or deliverable", "studio.narration_mismatch"
        )
    check_narration(docs["scenes"], docs["deliverable"])
    moved = conn.execute(
        text(
            "UPDATE studio_video SET editorial_status = 'in_review', updated_at = :n "
            "WHERE video_id = :v AND editorial_status = 'revision_required' RETURNING 1"
        ),
        {"v": video_id, "n": now},
    ).first()
    if moved is None:  # closed or changed meanwhile: store nothing
        raise ConflictError(
            "The Video is no longer waiting for a revision", code="studio.video_closed"
        )
    audit.record(
        conn, actor=SYSTEM, action="studio.revised", entity_type="studio_video", entity_id=video_id
    )
    scenes.sync_scenes(conn, video_id, docs)
    visuals.sync_requirements(conn, video_id, now)
    inventory.report_status(conn, video_id, "in_review", now)
    video = conn.execute(
        text(
            "SELECT v.mode, v.gate_policy, g.status AS gate FROM studio_video v "
            "LEFT JOIN studio_gate g ON g.video_id = v.video_id "
            "AND g.video_revision = v.video_revision AND g.gate = 'script_review' "
            "WHERE v.video_id = :v"
        ),
        {"v": video_id},
    ).one()
    if video.gate == "auto" and script_auto(video.mode, video.gate_policy):
        # The owner asked for changes after the script passed by itself: the revised script
        # passes the same way and becomes a new package revision. A gate that waits for the
        # owner (assisted, manual, a promoted shadow Video) keeps waiting.
        audit.record(
            conn,
            actor=SYSTEM,
            action="studio.gate.script_review",
            entity_type="studio_video",
            entity_id=video_id,
            after={"status": "auto", "after": "revise"},
        )
        enqueue_package(conn, video_id, now)
