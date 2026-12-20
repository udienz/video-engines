"""Current Studio task predicate for the queue and notification consumers."""

# Shared by the task list and the locked owner mutations. Inputs include the revision
# and the intent (for example scene, language, bindings or selected visual style).
SUPERSEDED_SQL = """(
    EXISTS (SELECT 1 FROM studio_video v WHERE v.video_id = t.video_id
            AND t.input ->> 'video_revision' <> v.video_revision::text)
    OR EXISTS (SELECT 1 FROM studio_task n WHERE n.video_id = t.video_id
               AND n.request_id IS NOT DISTINCT FROM t.request_id
               AND n.kind = t.kind AND n.input = t.input
               AND n.created_at > t.created_at AND n.status = 'succeeded')
)"""
