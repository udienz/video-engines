"""Bounded advisory discovery context, projected from existing editorial records.

A task snapshot is not an inventory or a blacklist. Live title checks remain in
workflow.after_discover; technical task states never become editorial decisions.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, text

# Transport caps, not configurable production rejection rules.
VIDEO_LIMIT = 40
REQUEST_LIMIT = 20
DECISION_LIMIT = 20
TEXT_LIMIT = 512
ID_LIMIT = 200

_VIDEO_SCOPE = """
FROM studio_video v
JOIN studio_family f USING (family_id)
LEFT JOIN studio_topic t USING (topic_id)
JOIN studio_preset p ON p.preset_key = v.preset_key
LEFT JOIN LATERAL (
    SELECT schedule_key, overrides FROM studio_request
    WHERE video_id = v.video_id ORDER BY created_at DESC, request_id DESC LIMIT 1
) r ON true
"""
_RELEVANT = """
p.brand_id = (SELECT brand_id FROM studio_preset WHERE preset_key = :preset)
AND split_part(v.language, '-', 1) = :language AND v.format = :format
"""
_RANK = """
COALESCE(r.schedule_key = :schedule, false) DESC,
COALESCE(r.overrides->>'content_category' = CAST(:category AS text), false) DESC,
"""


def _bounded(rows: Any) -> list[dict[str, Any]]:
    result = []
    for row in rows.mappings():
        item = {}
        for key, value in row.items():
            if value is not None and not isinstance(value, (int, bool)):
                value = str(value)[: ID_LIMIT if key.endswith("_id") else TEXT_LIMIT]
            item[key] = value
        result.append(item)
    return result


def snapshot(
    conn: Connection,
    schedule_key: str,
    preset_key: str,
    language: str,
    video_format: str,
    category: str | None,
) -> dict[str, Any]:
    params = {
        "schedule": schedule_key,
        "preset": preset_key,
        "language": language.split("-")[0],
        "format": video_format,
        "category": category,
        "videos": VIDEO_LIMIT,
        "requests": REQUEST_LIMIT,
        "decisions": DECISION_LIMIT,
        "text": TEXT_LIMIT,
    }
    videos = conn.execute(
        text(
            "SELECT v.video_id, v.video_revision, v.editorial_status, v.language, v.format, "
            "v.edition, f.family_id, left(f.title,:text) AS title, f.topic_id, "
            "left(t.title,:text) AS topic_title, f.series_id, f.episode_number, "
            "left(t.taxonomy::text,:text) AS taxonomy_excerpt, r.schedule_key, "
            "left(r.overrides->>'editorial_direction',:text) AS editorial_direction, "
            "v.updated_at "
            + _VIDEO_SCOPE
            + "WHERE "
            + _RELEVANT
            + " ORDER BY "
            + _RANK
            + "v.updated_at DESC, v.video_id LIMIT :videos"
        ),
        params,
    )
    pending = conn.execute(
        text(
            "SELECT r.request_id, r.schedule_key, r.status, r.language, "  # noqa: S608 (static SQL)
            "left(r.input_text,:text) AS brief_excerpt, "
            "left(r.overrides->>'editorial_direction',:text) AS editorial_direction, "
            "r.created_at FROM studio_request r JOIN studio_preset p USING (preset_key) "
            "WHERE r.video_id IS NULL AND r.status='accepted' AND EXISTS ("
            "SELECT 1 FROM studio_task task WHERE task.request_id=r.request_id "
            "AND task.kind='develop' AND task.status IN ('queued','claimed','hold')) AND "
            "p.brand_id=(SELECT brand_id FROM studio_preset WHERE preset_key=:preset) "
            "AND split_part(r.language,'-',1)=:language AND p.format=:format "
            "ORDER BY " + _RANK + "r.created_at DESC, r.request_id DESC LIMIT :requests"
        ),
        params,
    )
    decisions = conn.execute(
        text(
            "SELECT a.id AS event_id, a.action, a.occurred_at, "
            "left(a.reason,:text) AS reason, v.video_id, v.video_revision AS current_revision, "
            "v.editorial_status AS current_status, f.family_id, f.topic_id, "
            "left(f.title,:text) AS title, r.schedule_key "
            + _VIDEO_SCOPE
            + "JOIN audit_event a ON a.entity_type='studio_video' AND a.entity_id=v.video_id "
            "WHERE " + _RELEVANT + " AND a.actor_type='user' AND a.action IN "
            "('studio.script_review.reject', 'studio.script_review.approve', "
            "'studio.script_review.request_changes', 'studio.pre_handoff.reject', "
            "'studio.pre_handoff.approve') ORDER BY "
            + _RANK
            + "a.occurred_at DESC, a.id DESC LIMIT :decisions"
        ),
        params,
    )
    return {
        "version": 1,
        "advisory": True,
        "videos": _bounded(videos),
        "pending_requests": _bounded(pending),
        "decisions": _bounded(decisions),
    }
