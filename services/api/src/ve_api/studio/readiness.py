"""How often a Video gets ready to publish without the owner's help.

Derived from recorded rows only: the first finished production (which includes QC) of each
Studio Video, and the audit events in which a person had to step in before it. Approving the
script and publishing are the owner's normal steps, not help. Nothing here writes.
"""

from pydantic import BaseModel
from sqlalchemy import Connection, text

DAYS = 30
TARGET_PERCENT = 90

# What a person does to get a stuck or wrong Video going again.
HELP_ACTIONS = (
    "studio.autofix.applied",
    "studio.document.written",
    "studio.documents.recovered",
    "studio.preset.changed",
    "studio.scene.chosen",
    "studio.scene.regenerate",
    "studio.scene.uploaded",
    "studio.scene.visual",
    "studio.script_review.request_changes",
    "studio.task.retried",
    "studio.task.triggered",
    "studio.visual.resumed",
    "task.transition",
)


class Readiness(BaseModel):
    days: int
    target_percent: int
    # Every Video requested in the period, those still in progress and those given up included.
    videos: int
    ready: int
    ready_without_help: int
    published: int


_COUNTS = text(
    """
    WITH recent AS (
        SELECT video_id FROM studio_video
        WHERE owner = 'studio' AND created_at > now() - make_interval(days => :days)
    ), made AS (
        SELECT vp.video_id, r.workflow_instance_id AS instance_id, i.state, i.completed_at
        FROM recent
        JOIN video_package vp USING (video_id)
        JOIN intake_record r USING (package_id, package_revision)
        JOIN workflow_instance i ON i.id = r.workflow_instance_id
    ), ready AS (
        SELECT video_id, min(completed_at) AS at FROM made
        WHERE state = 'SUCCEEDED' AND completed_at IS NOT NULL GROUP BY video_id
    ), subject AS (
        SELECT video_id, 'studio_video' AS entity_type, video_id AS entity_id FROM ready
        UNION ALL
        SELECT video_id, 'studio_task', task_id::text FROM ready JOIN studio_task USING (video_id)
        UNION ALL
        SELECT m.video_id, 'task_instance', t.id::text
        FROM made m JOIN task_instance t ON t.workflow_instance_id = m.instance_id
    ), helped AS (
        SELECT DISTINCT video_id FROM ready JOIN subject USING (video_id)
        JOIN audit_event e USING (entity_type, entity_id)
        WHERE e.actor_type = 'user' AND e.action = ANY(CAST(:actions AS text[]))
          AND e.occurred_at < ready.at
    )
    SELECT (SELECT count(*) FROM recent) AS videos,
           (SELECT count(*) FROM ready) AS ready,
           (SELECT count(*) FROM ready WHERE video_id NOT IN (SELECT video_id FROM helped))
               AS ready_without_help,
           (SELECT count(DISTINCT m.video_id) FROM made m
            JOIN approval a ON a.workflow_instance_id = m.instance_id
            JOIN publication p ON p.approval_id = a.id
            JOIN publication_attempt t ON t.publication_id = p.id AND t.state = 'PUBLISHED')
               AS published
    """
)


def readiness(conn: Connection) -> Readiness:
    row = conn.execute(_COUNTS, {"days": DAYS, "actions": list(HELP_ACTIONS)}).one()
    return Readiness(days=DAYS, target_percent=TARGET_PERCENT, **row._mapping)
