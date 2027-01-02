"""Draw the pictures of a Video again from the recipes they were made from.

A drawing is stored with its recipe. When the renderer gets better (a new typeface, label chips),
the old picture stays as it was drawn. This draws every Clipen picture a Video uses again from
its stored recipe, with no AI and no new wording, registers each as a new approved version, points
the Video at it and packages the Video again. Published Videos keep the version they were made
with: only the Video asked for changes.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text

from ve_api.visual_assets import engines, generation, imports, previews, registry
from ve_contracts import choreography
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit

log = logging.getLogger(__name__)


def deps_of(state: Any) -> imports.Deps:
    """The work's dependencies from a running API (``request.app.state``)."""
    return imports.Deps(
        engine=state.engine,
        store=state.store,
        storage=state.storage,
        settings=state.visual,
        owner=previews.owner_of(state.settings),
    )


def _file(deps: imports.Deps, artifact_id: UUID) -> bytes:
    with deps.engine.connect() as conn:
        key = conn.execute(
            text("SELECT object_key FROM artifact WHERE id = :a"), {"a": artifact_id}
        ).scalar_one()
    return deps.store.readable_path(key).read_bytes()


def _made(deps: imports.Deps, files: dict[str, Any], suffix: str, width: int, height: int) -> Any:
    """The picture (and layers) of a stored recipe, drawn with today's renderer."""
    recipe = _file(deps, files["source"].artifact_id).decode("utf-8")
    if suffix == "clp":
        fixed, _ = engines.keep_labels_safe(recipe, width=width, height=height)
        picture = engines.illustrate(fixed, width=width, height=height)
        return generation.Made(picture, fixed.encode(), "clp", {"width": width, "height": height})
    if suffix != "json":
        raise UnprocessableError("This recipe cannot be drawn again", code="visual.not_redrawable")
    answer = json.loads(recipe)
    scripts = [(str(layer["name"]), str(layer["script"])) for layer in answer["layers"]]
    layers = engines.draw_layers(
        scripts, background=answer["background"], width=width, height=height
    )
    document_bytes = _file(deps, files["document"].artifact_id) if "document" in files else None
    if document_bytes is not None:
        drawing = json.loads(document_bytes)
    else:  # a drawing kept as a still: its layers as they were drawn
        still = [{"name": name, "pivot": [0, 0], **choreography.STILL} for name, _ in scripts]
        nothing = {"beat": 1, "times": 1, "layer": still[0]["name"], **choreography.STILL}
        drawing = {"width": width, "height": height, "layers": still, "motions": [nothing]}
    picture = engines.compose_layers(layers, drawing, len(choreography.states(drawing)) - 1)
    made = generation.Made(
        picture,
        recipe.encode(),
        "json",
        {"width": width, "height": height, "layers": len(layers)},
    )
    if document_bytes is not None:
        made.motion = recipe.encode()
        made.files = [
            *(
                ("image", f"layers/{n:02}-{name}.png", data, "image/png")
                for n, ((name, _), data) in enumerate(zip(scripts, layers, strict=True))
            ),
            ("document", "motion.json", document_bytes, "application/json"),
        ]
    return made


def redraw_version(deps: imports.Deps, version_id: UUID, now: datetime) -> UUID | None:
    """A new approved version drawn from the recipe of this one; None when nothing changed."""
    with deps.engine.connect() as conn:
        old = registry.version(conn, version_id)
        files = {
            row.role: row
            for row in conn.execute(
                text(
                    "SELECT role, relative_path, artifact_id FROM visual_asset_file "
                    "WHERE version_id = :v AND role IN ('source', 'document') "
                    "ORDER BY relative_path"
                ),
                {"v": version_id},
            )
        }
        proc = dict((old.manifest or {}).get("procedural") or {})
        demand = conn.execute(
            text("SELECT * FROM visual_demand WHERE id = :d"), {"d": proc.get("demand_id")}
        ).one_or_none()
    if proc.get("engine") != "clipen" or "source" not in files or demand is None:
        return None
    suffix = files["source"].relative_path.rsplit(".", 1)[-1]
    made = _made(deps, files, suffix, int(proc["width"]), int(proc["height"]))
    author = {"reviewed": proc.get("reviewed_recipe")}
    if proc.get("recipe_model"):
        author["model"] = proc["recipe_model"]
    checkpoint = {"author": author, "history": [{}] * max(int(proc.get("attempts") or 1) - 1, 0)}
    new_id, code = generation._register(deps, demand, checkpoint, "clipen", made, now)
    if new_id is None:
        raise UnprocessableError(f"The new picture was not accepted ({code})", code=str(code))
    if new_id == version_id:
        return None
    with deps.engine.begin() as conn:
        if registry.version(conn, new_id).status == "draft":
            registry.change_status(
                conn,
                version_id=new_id,
                target="approved",
                actor=generation.ACTOR,
                reason="drawn again from the stored recipe",
                expected_status="draft",
            )
    return new_id


def redraw_video(deps: imports.Deps, video_id: str, now: datetime | None = None) -> dict[str, Any]:
    """Draw the Clipen pictures of a Video again, use them, and package the Video again."""
    from ve_api.studio import workflow

    now = now or datetime.now(UTC)
    with deps.engine.connect() as conn:
        video = conn.execute(
            text("SELECT video_revision FROM studio_video WHERE video_id = :v"), {"v": video_id}
        ).one()
        bound = conn.execute(
            text(
                "SELECT b.id, b.requirement_key, b.version_id, b.demand_id FROM visual_binding b "
                "JOIN visual_asset_version v ON v.id = b.version_id WHERE b.video_id = :v "
                "AND b.video_revision = :r AND v.manifest->'procedural'->>'engine' = 'clipen' "
                "ORDER BY b.requirement_key"
            ),
            {"v": video_id, "r": video.video_revision},
        ).all()
    changed: dict[str, str] = {}
    for row in bound:
        new_id = redraw_version(deps, row.version_id, now)
        if new_id is None:
            continue
        with deps.engine.begin() as conn:
            asset_id = registry.version(conn, new_id).asset_id
            conn.execute(
                text(
                    "UPDATE visual_requirement SET resolved_version_id = :n, updated_at = :t "
                    "WHERE video_id = :v AND video_revision = :r AND requirement_key = :k "
                    "AND resolved_version_id = :o"
                ),
                {"n": new_id, "t": now, "v": video_id, "r": video.video_revision,
                 "k": row.requirement_key, "o": row.version_id},
            )  # fmt: skip
            conn.execute(text("DELETE FROM visual_binding WHERE id = :b"), {"b": row.id})
            conn.execute(
                text(
                    "UPDATE visual_demand SET satisfied_version_id = :n, satisfied_asset_id = :a, "
                    "updated_at = :t WHERE id = :d AND satisfied_version_id = :o "
                    "AND state = 'satisfied'"
                ),
                {"n": new_id, "a": asset_id, "t": now, "d": row.demand_id, "o": row.version_id},
            )
            audit.record(
                conn,
                actor=generation.ACTOR,
                action="studio.visual.redrawn",
                entity_type="studio_video",
                entity_id=video_id,
                after={"requirement": row.requirement_key, "from": str(row.version_id),
                       "to": str(new_id)},
            )  # fmt: skip
        changed[row.requirement_key] = str(new_id)
    packaged = False
    if changed:
        with deps.engine.begin() as conn:
            packaged = workflow.enqueue_package(conn, video_id, now) is not None
    return {"video_id": video_id, "redrawn": changed, "packaged": packaged}
