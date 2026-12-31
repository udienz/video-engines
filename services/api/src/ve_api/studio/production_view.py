"""Per-Video production evidence: durations, attempts, recovery, models, tokens and cost.

Read-only projection over rows that already exist: ``studio_task`` and its attempts for the
editorial stages, the workflow tasks behind each intake package for the media stages,
``studio_cost`` for money, and ``audit_event`` for recovery. Nothing here writes.

Money comes only from ``studio_cost`` (one row per attempt and source), never again from
``studio_task_attempt.usage``, so a session and its images are counted once. A value nobody
reported stays ``None``; it is never shown as zero.

The rupiah estimate is the exception: it is worked out here, on every read, from the tokens of
attempts whose provider reported no price and the owner's current price per million tokens. It is
not in the ledger and does not count toward the cost limits.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.studio.costs import AI_KINDS
from ve_orchestrator import app_settings

PAGE_SIZE = 25
OPTION_LIMIT = 100
RECOVERY_LIMIT = 200
ROUTER_PREFIX = "ninerouter/"

RECOVERY_ACTIONS = (
    "studio.task.failed",
    "studio.task.retried",
    "studio.attempt.expired",
    "studio.recovery.requeued",
    "studio.autofix.applied",
    "studio.result.recovered",
    "studio.documents.recovered",
    "studio.visual.resumed",
)
ATTEMPT_END_ACTIONS = ("studio.task.succeeded", "studio.task.failed", "studio.attempt.expired")

# A task belongs to a Video directly, through its request, or (a scheduled discovery) through
# the request the occurrence made.
TASK_LINK = """
    SELECT t.task_id, COALESCE(t.video_id, r.video_id, s.video_id) AS video_id
    FROM studio_task t
    LEFT JOIN studio_request r ON r.request_id = t.request_id
    LEFT JOIN studio_request s ON t.kind = 'discover' AND t.input ->> 'schedule_key' IS NOT NULL
      AND s.idempotency_key = concat('schedule:', t.input ->> 'schedule_key', ':',
                                     t.input ->> 'slot')
"""


class ProductionModelUse(BaseModel):
    """A model an attempt or an image reported. ``None`` means it was not recorded."""

    source: Literal["session", "image"]
    engine: str | None
    model: str | None
    router: str | None


class ProductionSpend(BaseModel):
    """Money by how sure we are. ``None`` is "no such amount", not zero.

    ``estimated_idr`` covers only attempts with tokens and no reported price, so it never repeats
    an amount in dollars. ``unknown_attempts`` have neither.
    """

    actual_usd: float | None
    estimated_usd: float | None
    estimated_idr: float | None
    unknown_attempts: int


class ProductionTokens(BaseModel):
    input_tokens: int | None
    output_tokens: int | None
    unknown_attempts: int


class ProductionRow(BaseModel):
    video_id: str
    title: str
    preset_key: str
    video_revision: int
    editorial_status: str
    schedule_key: str | None
    started_at: datetime
    completed_at: datetime | None
    production_seconds: float | None
    workflow_state: str | None
    attempts: int
    retries: int
    recoveries: int
    spend: ProductionSpend
    tokens: ProductionTokens
    models: list[ProductionModelUse]


class ProductionScheduleOption(BaseModel):
    schedule_key: str
    display_name: str | None


class ProductionList(BaseModel):
    items: list[ProductionRow]
    total: int
    page: int
    page_size: int
    schedules: list[ProductionScheduleOption]
    models: list[str]


class ProductionStage(BaseModel):
    """One stage of the current revision. ``seconds`` sums the attempts whose time is known."""

    area: Literal["editorial", "media"]
    stage: str
    tasks: int
    attempts: int
    retries: int
    seconds: float | None
    untimed_attempts: int


class ProductionAttempt(BaseModel):
    area: Literal["editorial", "media"]
    stage: str
    task_id: UUID
    number: int
    outcome: str | None
    failure_class: str | None
    reason_code: str | None
    started_at: datetime | None
    seconds: float | None
    superseded: bool
    video_revision: int | None
    actual_usd: float | None
    estimated_usd: float | None
    input_tokens: int | None
    output_tokens: int | None
    models: list[ProductionModelUse]


class ProductionRecoveryEvent(BaseModel):
    at: datetime
    action: str
    reason_code: str | None


class ProductionOutput(BaseModel):
    artifact_id: UUID
    artifact_type: str
    media_type: str
    state: str
    size_bytes: int | None
    sha256: str | None
    video_revision: int


class ProductionDetail(BaseModel):
    video: ProductionRow
    stages: list[ProductionStage]
    attempts: list[ProductionAttempt]
    recovery: list[ProductionRecoveryEvent]
    outputs: list[ProductionOutput]


def _rows(conn: Connection, sql: str, **params: Any) -> list[Any]:
    return list(conn.execute(text(sql), params).all())


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _model(source: Literal["session", "image"], engine: Any, model: Any) -> ProductionModelUse:
    name = model if isinstance(model, str) and model not in ("", "default") else None
    router = "ninerouter" if name and name.startswith(ROUTER_PREFIX) else None
    return ProductionModelUse(
        source=source,
        engine=engine if isinstance(engine, str) else None,
        model=name,
        router=router,
    )


def _session(
    usage: dict[str, Any],
) -> tuple[list[ProductionModelUse], int | None, int | None, bool]:
    """Models and tokens of one attempt, and whether every session in it reported tokens.

    The runner repeats the last session's tokens beside its ``agents`` history, so the history
    is used when present and the top-level numbers only when there is none.
    """
    tokens = usage.get("usage")
    tokens = tokens if isinstance(tokens, dict) else {}
    agents = tokens.get("agents")
    if isinstance(agents, list) and agents:
        agents = [a for a in agents if isinstance(a, dict)]
        models = [_model("session", a.get("engine"), a.get("model")) for a in agents]
        reports = [a.get("tokens") if isinstance(a.get("tokens"), dict) else {} for a in agents]
    else:
        by_model = usage.get("modelUsage")
        names = list(by_model) if isinstance(by_model, dict) else []
        engine = usage.get("engine")
        models = [_model("session", engine, name) for name in names or ([None] if engine else [])]
        reports = [tokens]
    found = {
        key: [n for report in reports if (n := _int(report.get(key))) is not None]
        for key in ("input_tokens", "output_tokens")
    }
    # The cache is counted apart; OpenCode reports from before 2026-12-31 include it in the input.
    cached = [
        _int(report.get(f"cache_{kind}_input_tokens")) or 0
        for report in reports
        for kind in ("read", "creation")
    ]
    complete = bool(reports) and all(len(values) == len(reports) for values in found.values())
    return (
        models,
        sum(found["input_tokens"] + cached) if found["input_tokens"] else None,
        sum(found["output_tokens"]) if found["output_tokens"] else None,
        complete,
    )


def _total(values: list[float | int]) -> Any:
    return sum(values) if values else None


def _unique(models: list[ProductionModelUse]) -> list[ProductionModelUse]:
    return list({(m.source, m.engine, m.model): m for m in models}.values())


class _Evidence:
    """Everything recorded for a page of Videos, read once."""

    def __init__(self, conn: Connection, video_ids: list[str]) -> None:
        videos = _rows(
            conn,
            "SELECT v.video_id, v.family_id, f.title, v.preset_key, v.video_revision, "
            "v.editorial_status, "
            "COALESCE((SELECT min(r.created_at) FROM studio_request r "
            "WHERE r.video_id = v.video_id), v.created_at) AS started_at, "
            "(SELECT r.schedule_key FROM studio_request r WHERE r.video_id = v.video_id "
            "AND r.schedule_key IS NOT NULL ORDER BY r.created_at LIMIT 1) AS schedule_key "
            "FROM studio_video v JOIN studio_family f USING (family_id) "
            "WHERE v.video_id = ANY(:ids)",
            ids=video_ids,
        )
        self.videos = {v.video_id: v for v in videos}
        self.attempts: dict[str, list[ProductionAttempt]] = defaultdict(list)
        self.complete_tokens: dict[tuple[UUID, int], bool] = {}
        self.spend_known: set[tuple[UUID, int]] = set()
        self.token_price = app_settings.token_price_idr(conn)
        self.tasks: dict[str, list[str]] = defaultdict(list)
        self.images: dict[str, list[ProductionModelUse]] = defaultdict(list)
        self.image_spend: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        self.recovery: dict[str, list[ProductionRecoveryEvent]] = defaultdict(list)
        self.instances: dict[str, list[Any]] = defaultdict(list)
        self._editorial(conn, video_ids)
        self._media(conn, video_ids)
        for row in _rows(
            conn,
            "SELECT v.video_id, a.provenance ->> 'model' AS model FROM studio_video v "
            "JOIN studio_asset a ON (a.scope_type = 'video' AND a.scope_id = v.video_id) "
            "OR (a.scope_type = 'family' AND a.scope_id = v.family_id) "
            "WHERE v.video_id = ANY(:ids) AND a.provenance ->> 'model' IS NOT NULL",
            ids=video_ids,
        ):
            self.images[row.video_id].append(_model("image", None, row.model))

    def _editorial(self, conn: Connection, video_ids: list[str]) -> None:
        rows = _rows(
            conn,
            f"WITH link AS ({TASK_LINK}) "  # noqa: S608 - a constant, values are bound
            "SELECT link.video_id, t.task_id, t.kind, t.input ->> 'video_revision' AS revision, "
            "a.attempt_id, a.generation, a.outcome, a.failure_class, a.reason_code, a.usage, "
            "a.created_at FROM link JOIN studio_task t USING (task_id) "
            "LEFT JOIN studio_task_attempt a USING (task_id) "
            "WHERE link.video_id = ANY(:ids) ORDER BY a.created_at, a.generation",
            ids=video_ids,
        )
        owner = {str(r.task_id): r.video_id for r in rows}
        for task_id, video_id in owner.items():
            self.tasks[video_id].append(task_id)

        ended: dict[str, datetime] = {}
        for event in _rows(
            conn,
            "SELECT entity_id, action, reason_code, occurred_at, "
            "after ->> 'attempt_id' AS attempt_id FROM audit_event "
            "WHERE entity_id = ANY(:ids) AND action = ANY(:actions) ORDER BY occurred_at",
            ids=list(owner) + video_ids,
            actions=sorted(set(RECOVERY_ACTIONS + ATTEMPT_END_ACTIONS)),
        ):
            if event.attempt_id and event.action in ATTEMPT_END_ACTIONS:
                ended[event.attempt_id] = event.occurred_at
            if event.action in RECOVERY_ACTIONS:
                video_id = owner.get(event.entity_id, event.entity_id)
                self.recovery[video_id].append(
                    ProductionRecoveryEvent(
                        at=event.occurred_at, action=event.action, reason_code=event.reason_code
                    )
                )

        money: dict[UUID, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        for cost in _rows(
            conn,
            "SELECT attempt_id, source, basis, usd FROM studio_cost "
            "WHERE task_id::text = ANY(:ids) AND basis <> 'unknown'",
            ids=list(owner),
        ):
            money[cost.attempt_id][cost.basis].append(float(cost.usd))
            if cost.source == "session":
                money[cost.attempt_id]["session"].append(float(cost.usd))

        for row in rows:
            if row.attempt_id is None:
                continue
            current = self.videos[row.video_id].video_revision
            revision = int(row.revision) if row.revision and row.revision.isdigit() else None
            models, tokens_in, tokens_out, complete = _session(row.usage or {})
            reported = _int((row.usage or {}).get("duration_ms"))
            seconds = None
            if reported is not None:
                seconds = reported / 1000
            elif str(row.attempt_id) in ended:
                seconds = (ended[str(row.attempt_id)] - row.created_at).total_seconds()
            spent = money.get(row.attempt_id, {})
            self.attempts[row.video_id].append(
                ProductionAttempt(
                    area="editorial",
                    stage=row.kind,
                    task_id=row.task_id,
                    number=row.generation,
                    outcome=row.outcome,
                    failure_class=row.failure_class,
                    reason_code=row.reason_code,
                    started_at=row.created_at,
                    seconds=seconds,
                    superseded=revision is not None and revision != current,
                    video_revision=revision,
                    actual_usd=_total(spent.get("actual", [])),
                    estimated_usd=_total(spent.get("estimated", [])),
                    input_tokens=tokens_in,
                    output_tokens=tokens_out,
                    models=models,
                )
            )
            key = (row.task_id, row.generation)
            self.complete_tokens[key] = complete
            if spent.get("session"):
                self.spend_known.add(key)

    def _media(self, conn: Connection, video_ids: list[str]) -> None:
        for row in _rows(
            conn,
            "SELECT p.video_id, p.video_revision, w.id, w.state, w.created_at, w.completed_at, "
            "w.superseded_at FROM video_package p "
            "JOIN intake_record i USING (package_id, package_revision) "
            "JOIN workflow_instance w ON w.id = i.workflow_instance_id "
            "WHERE p.video_id = ANY(:ids) ORDER BY w.created_at",
            ids=video_ids,
        ):
            self.instances[row.video_id].append(row)
        instances = {r.id: r for rows in self.instances.values() for r in rows}
        video_of = {r.id: video for video, rows in self.instances.items() for r in rows}
        stale = {
            r.id
            for r in instances.values()
            if r.superseded_at is not None
            or r.video_revision != self.videos[video_of[r.id]].video_revision
        }
        # A replaced workflow's task whose output a live one reuses (the narration after a
        # picture change) still made part of the current Video.
        outputs = _rows(
            conn,
            "SELECT t.workflow_instance_id, t.id AS task_id, ta.artifact_id FROM task_instance t "
            "JOIN task_artifact ta ON ta.task_id = t.id AND ta.role = 'output' "
            "WHERE t.workflow_instance_id = ANY(:ids)",
            ids=list(instances),
        )
        live = {o.artifact_id for o in outputs if o.workflow_instance_id not in stale}
        reused = {o.task_id for o in outputs if o.artifact_id in live}
        for row in _rows(
            conn,
            "SELECT t.workflow_instance_id, t.id AS task_id, t.node_id, a.attempt_number, "
            "a.state, a.failure_class, a.failure_reason_code, a.started_at, a.finished_at "
            "FROM task_instance t JOIN task_attempt a ON a.task_id = t.id "
            "WHERE t.workflow_instance_id = ANY(:ids) ORDER BY a.claimed_at, a.attempt_number",
            ids=list(instances),
        ):
            instance = instances[row.workflow_instance_id]
            video_id = video_of[instance.id]
            seconds = None
            if row.started_at and row.finished_at:
                seconds = (row.finished_at - row.started_at).total_seconds()
            self.attempts[video_id].append(
                ProductionAttempt(
                    area="media",
                    stage=row.node_id,
                    task_id=row.task_id,
                    number=row.attempt_number,
                    outcome=row.state.lower(),
                    failure_class=row.failure_class,
                    reason_code=row.failure_reason_code,
                    started_at=row.started_at,
                    seconds=seconds,
                    superseded=instance.id in stale and row.task_id not in reused,
                    video_revision=instance.video_revision,
                    actual_usd=None,
                    estimated_usd=None,
                    input_tokens=None,
                    output_tokens=None,
                    models=[],
                )
            )

    def active_instance(self, video_id: str) -> Any:
        """The newest workflow of the current revision that nothing replaced."""
        current = self.videos[video_id].video_revision
        live = [
            r
            for r in self.instances[video_id]
            if r.superseded_at is None and r.video_revision == current
        ]
        return live[-1] if live else None

    def row(self, video_id: str) -> ProductionRow:
        video = self.videos[video_id]
        attempts = self.attempts[video_id]
        sessions = [a for a in attempts if a.area == "editorial"]
        ai = [a for a in sessions if a.stage in AI_KINDS and a.outcome is not None]
        per_task: dict[UUID, int] = defaultdict(int)
        for a in attempts:
            per_task[a.task_id] += 1
        active = self.active_instance(video_id)
        completed = active.completed_at if active else None
        models = [m for a in attempts for m in a.models] + self.images[video_id]
        unpriced = [a for a in ai if (a.task_id, a.number) not in self.spend_known]
        tokens = [n for a in unpriced if (n := (a.input_tokens or 0) + (a.output_tokens or 0))]
        priced = bool(self.token_price and tokens)
        return ProductionRow(
            video_id=video_id,
            title=video.title,
            preset_key=video.preset_key,
            video_revision=video.video_revision,
            editorial_status=video.editorial_status,
            schedule_key=video.schedule_key,
            started_at=video.started_at,
            completed_at=completed,
            production_seconds=(completed - video.started_at).total_seconds()
            if completed
            else None,
            workflow_state=active.state if active else None,
            attempts=len(attempts),
            retries=sum(n - 1 for n in per_task.values()),
            recoveries=len(self.recovery[video_id]),
            spend=ProductionSpend(
                actual_usd=_total([a.actual_usd for a in sessions if a.actual_usd is not None]),
                estimated_usd=_total(
                    [a.estimated_usd for a in sessions if a.estimated_usd is not None]
                ),
                estimated_idr=sum(tokens) * self.token_price / 1_000_000 if priced else None,
                unknown_attempts=len(unpriced) - (len(tokens) if priced else 0),
            ),
            tokens=ProductionTokens(
                input_tokens=_total(
                    [a.input_tokens for a in sessions if a.input_tokens is not None]
                ),
                output_tokens=_total(
                    [a.output_tokens for a in sessions if a.output_tokens is not None]
                ),
                unknown_attempts=sum(not self.complete_tokens[(a.task_id, a.number)] for a in ai),
            ),
            models=_unique(models),
        )


def _stages(attempts: list[ProductionAttempt]) -> list[ProductionStage]:
    """Current revision only; replaced work stays in the attempt history."""
    grouped: dict[tuple[str, str], list[ProductionAttempt]] = defaultdict(list)
    for attempt in attempts:
        if not attempt.superseded:
            grouped[(attempt.area, attempt.stage)].append(attempt)
    return [
        ProductionStage(
            area=found[0].area,
            stage=stage,
            tasks=len({a.task_id for a in found}),
            attempts=len(found),
            retries=len(found) - len({a.task_id for a in found}),
            seconds=_total([a.seconds for a in found if a.seconds is not None]),
            untimed_attempts=sum(a.seconds is None for a in found),
        )
        for (_, stage), found in grouped.items()
    ]


def list_production(
    conn: Connection,
    *,
    page: int = 1,
    video: str | None = None,
    schedule_key: str | None = None,
    model: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    page_size: int = PAGE_SIZE,
    sort: Literal["title", "started"] = "started",
    order: Literal["asc", "desc"] = "desc",
) -> ProductionList:
    """Videos, by default the latest production first. Dates are whole UTC days."""
    where = ["TRUE"]
    params: dict[str, Any] = {}
    started = (
        "COALESCE((SELECT min(r.created_at) FROM studio_request r "
        "WHERE r.video_id = v.video_id), v.created_at)"
    )
    if video:
        where.append("(v.video_id ILIKE :video OR f.title ILIKE :video)")
        escaped = video.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params["video"] = f"%{escaped}%"
    if schedule_key:
        where.append(
            "EXISTS (SELECT 1 FROM studio_request r WHERE r.video_id = v.video_id "
            "AND r.schedule_key = :schedule)"
        )
        params["schedule"] = schedule_key
    if model:
        where.append(
            f"(v.video_id IN (WITH link AS ({TASK_LINK}) SELECT link.video_id FROM link "  # noqa: S608
            "JOIN studio_task_attempt a USING (task_id) WHERE link.video_id IS NOT NULL AND "
            "(jsonb_exists(a.usage -> 'modelUsage', :model) OR jsonb_path_exists(a.usage, "
            "'$.usage.agents[*] ? (@.model == $m)', "
            "jsonb_build_object('m', CAST(:model AS text))))) "
            "OR EXISTS (SELECT 1 FROM studio_asset s WHERE s.provenance ->> 'model' = :model "
            "AND ((s.scope_type = 'video' AND s.scope_id = v.video_id) "
            "OR (s.scope_type = 'family' AND s.scope_id = v.family_id))))"
        )
        params["model"] = model
    if from_date:
        where.append(f"{started} >= CAST(:since AS date)::timestamp AT TIME ZONE 'UTC'")
        params["since"] = from_date
    if to_date:
        where.append(f"{started} < CAST(:until AS date)::timestamp AT TIME ZONE 'UTC'")
        params["until"] = to_date + timedelta(days=1)
    source = "FROM studio_video v JOIN studio_family f USING (family_id) WHERE " + " AND ".join(
        where
    )
    by = "lower(f.title)" if sort == "title" else started
    total = conn.execute(text(f"SELECT count(*) {source}"), params).scalar_one()
    ids = [
        r.video_id
        for r in _rows(
            conn,
            f"SELECT v.video_id {source} ORDER BY {by} {order.upper()}, v.video_id "
            "LIMIT :limit OFFSET :offset",
            **params,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
    ]
    evidence = _Evidence(conn, ids)
    schedules = _rows(
        conn,
        "SELECT schedule_key, configuration ->> 'display_name' AS display_name "
        "FROM studio_schedule ORDER BY schedule_key LIMIT :n",
        n=OPTION_LIMIT,
    )
    models = _rows(
        conn,
        "SELECT DISTINCT model FROM ("
        "SELECT jsonb_array_elements(a.usage -> 'usage' -> 'agents') ->> 'model' AS model "
        "FROM studio_task_attempt a WHERE jsonb_typeof(a.usage -> 'usage' -> 'agents') = 'array' "
        "UNION ALL SELECT jsonb_object_keys(a.usage -> 'modelUsage') FROM studio_task_attempt a "
        "WHERE jsonb_typeof(a.usage -> 'modelUsage') = 'object' "
        "UNION ALL SELECT provenance ->> 'model' FROM studio_asset) m "
        "WHERE model IS NOT NULL AND model NOT IN ('', 'default') ORDER BY model LIMIT :n",
        n=OPTION_LIMIT,
    )
    return ProductionList(
        items=[evidence.row(video_id) for video_id in ids],
        total=total,
        page=page,
        page_size=page_size,
        schedules=[ProductionScheduleOption(**r._mapping) for r in schedules],
        models=[r.model for r in models],
    )


def detail(conn: Connection, video_id: str) -> ProductionDetail | None:
    evidence = _Evidence(conn, [video_id])
    if video_id not in evidence.videos:
        return None
    instances = {r.id: r.video_revision for r in evidence.instances[video_id]}
    outputs = _rows(
        conn,
        "SELECT f.id AS artifact_id, f.artifact_type, f.media_type, f.state, f.size_bytes, "
        "f.sha256, t.workflow_instance_id FROM artifact f "
        "JOIN task_attempt a ON a.id = f.produced_by_attempt_id "
        "JOIN task_instance t ON t.id = a.task_id "
        "WHERE t.workflow_instance_id = ANY(:ids) ORDER BY f.created_at DESC LIMIT :n",
        ids=list(instances),
        n=RECOVERY_LIMIT,
    )
    return ProductionDetail(
        video=evidence.row(video_id),
        stages=_stages(evidence.attempts[video_id]),
        attempts=evidence.attempts[video_id],
        recovery=sorted(evidence.recovery[video_id], key=lambda e: e.at)[-RECOVERY_LIMIT:],
        outputs=[
            ProductionOutput(
                artifact_id=r.artifact_id,
                artifact_type=r.artifact_type,
                media_type=r.media_type,
                state=r.state,
                size_bytes=r.size_bytes,
                sha256=r.sha256,
                video_revision=instances[r.workflow_instance_id],
            )
            for r in outputs
        ],
    )
