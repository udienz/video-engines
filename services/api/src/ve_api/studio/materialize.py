"""The files a runner must place in its workdir before a session: the latest documents and
assets of a Video and its Family, the original input, and ``.studio/task.json``.

The list is rebuilt from the database on every call, so a runner can fetch any file of it by
SHA-256 without Studio keeping a separate copy.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from ve_api.studio import animation, visuals
from ve_api.visual_assets import humanoids, stills
from ve_artifacts import object_key
from ve_orchestrator import app_settings

log = logging.getLogger(__name__)

ORIGINAL_INPUT_PATH = "original-input.md"
TASK_PATH = ".studio/task.json"


@dataclass(frozen=True)
class MaterialFile:
    path: str
    sha256: str
    size: int
    kind: str
    body: bytes | None = None  # a document or generated file
    object_key: str | None = None  # an asset in artifact storage


def _generated(path: str, kind: str, body: bytes) -> MaterialFile:
    return MaterialFile(path, hashlib.sha256(body).hexdigest(), len(body), kind, body=body)


# `/skill-name` in the request text asks the session to use that skill (e.g. /cartoon-3d-short).
_SKILL_MENTION = re.compile(r"(?<![\w/.:-])/([a-z][a-z0-9-]{1,62})(?![\w/.-])")


def mentioned_skills(input_text: str | None) -> list[str]:
    """Skill names mentioned as `/name` in the request text, in order, without repeats."""
    return list(dict.fromkeys(_SKILL_MENTION.findall(input_text or "")))


def without_repair_files(task_input: dict[str, Any] | None) -> dict[str, Any]:
    """The task input without the rejected documents, which arrive as files of the workdir."""
    return {k: v for k, v in (task_input or {}).items() if k != "repair_files"}


def _repair_files(task_input: dict[str, Any] | None) -> list[MaterialFile]:
    """The documents a refused attempt wrote. Last in the manifest, so they win over stored ones."""
    held = (task_input or {}).get("repair_files") or {}
    return [_generated(path, "repair", body.encode()) for path, body in held.items()]


def build_manifest(conn: Connection, task_id: UUID) -> list[MaterialFile]:
    task = conn.execute(
        text(
            "SELECT t.kind, t.video_id, t.input, r.input_text, r.input_type, r.actor_type, "
            "r.preset_key, r.mode, "
            "r.language, r.overrides, v.production_skill, v.production_skill_digest, "
            "v.production_skill_version, p.brand_id, p.format "
            "FROM studio_task t "
            "LEFT JOIN studio_request r ON r.request_id = t.request_id "
            "LEFT JOIN studio_video v ON v.video_id = t.video_id "
            "LEFT JOIN studio_preset p ON p.preset_key = coalesce(v.preset_key, r.preset_key) "
            "WHERE t.task_id = :t"
        ),
        {"t": task_id},
    ).one()
    files: list[MaterialFile] = []
    if task.input_text is not None:
        files.append(_generated(ORIGINAL_INPUT_PATH, "original_input", task.input_text.encode()))
    info = {
        "task_id": str(task_id),
        "kind": task.kind,
        "video_id": task.video_id,
        "input": without_repair_files(task.input),
        "preset_key": task.preset_key,
        "brand_id": task.brand_id,
        "mode": task.mode,
        "language": task.language,
        "overrides": task.overrides,
        # The render refuses a longer narration, so the session shortens it in time.
        "limit_seconds": (
            app_settings.render_limit_seconds(conn, task.format) if task.format else None
        ),
        # The render worker validates 3D models against this face budget, not the default 50,000.
        "model_triangles": app_settings.model3d(app_settings.stored(conn)).max_render_triangles,
        # The default rotation speed of a still model when its beat names no rpm.
        "spin_rpm": app_settings.model3d(app_settings.stored(conn)).spin_rpm,
        "requested_skills": mentioned_skills(task.input_text),
        # The verified production skill this Video follows, with its pinned digest; null means no
        # skill is pinned (Automatic when the bundle has none). On a develop task the Video does
        # not exist yet, so the same pair arrives in ``input.visual_plan``.
        "production_skill": (
            {
                "name": task.production_skill,
                "digest": task.production_skill_digest,
                "version": task.production_skill_version,
            }
            if task.production_skill and task.production_skill_digest
            else None
        ),
    }
    if task.kind == "develop":
        # A person who wrote the text answers for its facts, and so does whoever sends a finished
        # script. A brief that a schedule or an agent wrote is still checked.
        given = task.input_type == "raw_script" or task.actor_type == "user"
        info["facts"] = "given" if given else "check"
    if task.video_id and task.kind in ("revise", "scene_visual"):
        # These tasks can have no request attached. Preserve the owner's effective style.
        info["input"] = {
            **(task.input or {}),
            "visual_style": animation.visual_style(conn, task.video_id),
        }
    if task.kind == "package":
        # The people of the story, resolved now so one package is one cast.
        info["humanoids"], people = humanoids.offer(conn)
        files += [
            MaterialFile(
                f".studio/models/{row.sha256}.glb",
                row.sha256,
                row.size_bytes,
                "asset",
                object_key=row.object_key,
            )
            for row in people
        ]
    skill_name, skill_digest, skill_version = _chosen_skill(task)
    if skill_name and skill_digest:
        moved = _current_instead(conn, skill_name, skill_digest)
        if moved is not None:
            skill_digest, skill_version = moved
            info["production_skill"] = {
                "name": skill_name,
                "digest": skill_digest,
                "version": skill_version,
            }
    files.append(_generated(TASK_PATH, "task", json.dumps(info, sort_keys=True, indent=2).encode()))
    if skill_name and skill_digest:
        files += _pinned_skill_files(conn, skill_name, skill_digest, skill_version)
    if task.kind == "develop":
        offers = task.input or {}
        files += _library_pictures(
            conn,
            [
                *(offers.get("library_pictures") or []),
                *(offers.get("library_illustrations") or []),
            ],
        )
    if task.video_id is None:
        return files + _repair_files(task.input)
    scopes = conn.execute(
        text(
            "SELECT 'video' AS scope_type, v.video_id AS scope_id FROM studio_video v "
            "WHERE v.video_id = :v UNION ALL "
            "SELECT 'family', f.family_slug FROM studio_video v "
            "JOIN studio_family f USING (family_id) WHERE v.video_id = :v"
        ),
        {"v": task.video_id},
    ).all()
    for scope in scopes:
        for doc in conn.execute(
            text(
                "SELECT DISTINCT ON (path) path, kind, body, body_sha256 FROM studio_document "
                "WHERE scope_type = :t AND scope_id = :i AND kind <> 'visual_bindings' "
                "ORDER BY path, version DESC"
            ),
            {"t": scope.scope_type, "i": scope.scope_id},
        ):
            raw = doc.body.encode()
            files.append(MaterialFile(doc.path, doc.body_sha256, len(raw), doc.kind, body=raw))
        for asset in conn.execute(
            text(
                "SELECT a.path, x.sha256, x.size_bytes, x.object_key FROM studio_asset a "
                "JOIN artifact x ON x.id = a.artifact_id WHERE a.scope_type = :t "
                "AND a.scope_id = :i AND a.superseded_by IS NULL AND a.candidate_of IS NULL "
                "AND a.path NOT LIKE '%/assets/candidates/%' ORDER BY a.path"
            ),
            {"t": scope.scope_type, "i": scope.scope_id},
        ):
            files.append(
                MaterialFile(
                    asset.path, asset.sha256, asset.size_bytes, "asset", object_key=asset.object_key
                )
            )
    if task.kind == "package":
        files += _visual_bindings(conn, task_id, task.video_id)
        selected = {}
        models = {f.sha256 for f in files if f.path.startswith(".studio/models/")}
        for row in conn.execute(
            text(
                "SELECT scene_id, provenance->'visual' AS visual FROM studio_asset WHERE "
                "scope_type='video' AND scope_id=:v "
                "AND candidate_of IS NULL AND superseded_by IS NULL "
                "AND scene_id IS NOT NULL AND provenance ? 'visual' ORDER BY path"
            ),
            {"v": task.video_id},
        ):
            visual = row.visual
            selected[row.scene_id] = {**visual, "models": [r["sha256"] for r in visual["models"]]}
            for ref in visual["models"]:
                sha = ref["sha256"]
                if sha not in models:
                    files.append(
                        MaterialFile(
                            f".studio/models/{sha}.glb",
                            sha,
                            ref["bytes"],
                            "asset",
                            object_key=object_key(ref["id"]),
                        )
                    )
                    models.add(sha)
        if selected:
            files.append(
                _generated(
                    ".studio/scene-visuals.json",
                    "task",
                    json.dumps(selected, sort_keys=True).encode(),
                )
            )
    files += _topic_documents(conn, task.video_id)
    files += _repair_files(task.input)
    return [f for f in files if "/package/" not in f.path]  # earlier packages are not needed


def _chosen_skill(task: Any) -> tuple[str | None, str | None, int | None]:
    """The custom skill version a task pinned, from the Video or from the discover plan."""
    if task.production_skill and task.production_skill_digest:
        return task.production_skill, task.production_skill_digest, task.production_skill_version
    plan = (task.input or {}).get("visual_plan")
    if isinstance(plan, dict) and plan.get("skill") and plan.get("skill_digest"):
        return plan["skill"], plan["skill_digest"], plan.get("skill_version")
    return None, None, None


def _current_instead(conn: Connection, name: str, digest: str) -> tuple[str, int] | None:
    """The current version of a skill, for a task pinned to bytes that no version of it holds.

    A pin made when the skill had another source names a SKILL.md that was never stored under this
    name, so the pinned bytes cannot be delivered and the task would stop. A pin that a stored
    version holds is never replaced, even when that version cannot be delivered.
    """
    held = conn.execute(
        text("SELECT 1 FROM studio_skill_version WHERE skill_name = :n AND skill_md_sha256 = :d"),
        {"n": name, "d": digest},
    ).first()
    if held is not None:
        return None
    current = conn.execute(
        text(
            "SELECT v.skill_md_sha256, v.version FROM studio_skill s "
            "JOIN studio_skill_version v ON v.skill_name = s.name "
            "AND v.version = s.current_version "
            "WHERE s.name = :n AND s.enabled AND s.removed_at IS NULL "
            "AND v.validation->>'status' = 'validated'"
        ),
        {"n": name},
    ).first()
    if current is None:
        return None
    log.warning("skill %s: pinned bytes are in no version; using version %s", name, current.version)
    return str(current.skill_md_sha256), int(current.version)


def _pinned_skill_files(
    conn: Connection, name: str, digest: str, version: int | None
) -> list[MaterialFile]:
    """The files of the skill bytes a task pinned, found by digest if the version cannot.

    A Video pinned before versions were recorded has a digest and no version number, and two
    versions can hold the same SKILL.md. Either way the bytes are the pinned ones (same digest), so
    any validated version holding that digest delivers them. Without this the runner keeps its
    bundled copy of the skill, whose digest differs, and stops the task with skill.unavailable.
    """
    if version:
        files = _skill_files(conn, name, digest, int(version))
        if files:
            return files
    others = conn.execute(
        text(
            "SELECT version FROM studio_skill_version WHERE skill_name = :n "
            "AND skill_md_sha256 = :d AND version <> :v ORDER BY version DESC"
        ),
        {"n": name, "d": digest, "v": int(version or 0)},
    ).all()
    for row in others:
        files = _skill_files(conn, name, digest, int(row.version))
        if files:
            return files
    return []


def _skill_files(conn: Connection, name: str, digest: str, version: int) -> list[MaterialFile]:
    """The files of a pinned custom skill version, materialized into the session workdir.

    The version is addressed by number and digest, never by the skill's current version, so an
    edit or removal after the task was queued leaves this task's pinned bytes intact.
    """
    row = conn.execute(
        text(
            "SELECT manifest, metadata FROM studio_skill_version "
            "WHERE skill_name = :n AND version = :v AND skill_md_sha256 = :d "
            "AND validation->>'status'='validated'"
        ),
        {"n": name, "v": version, "d": digest},
    ).one_or_none()
    if not row:
        return []
    found: list[MaterialFile] = []
    from ve_api import skill_readiness

    for slug, pin in row.metadata.get("asset_versions", {}).items():
        asset = skill_readiness.asset(conn, slug, pin["id"])
        if asset is None or asset.sha256 != pin["sha256"]:
            return []  # Never deliver the skill without a mandatory, still licensed pin.
        found.append(
            MaterialFile(
                f".claude/skills/{name}/assets/{slug}.{asset.format}",
                asset.sha256,
                asset.size_bytes,
                "skill",
                object_key=asset.object_key,
            )
        )
    for item in row.manifest:
        path = str(item.get("path") or "")
        if not path or ".." in path.split("/") or path.startswith("/") or "\\" in path:
            continue
        artifact_id = item.get("artifact_id")
        try:
            key = conn.execute(
                text("SELECT object_key FROM artifact WHERE id = :i"),
                {"i": UUID(str(artifact_id))},
            ).scalar_one_or_none()
        except (ValueError, TypeError):
            key = None
        if key is None:
            continue
        found.append(
            MaterialFile(
                f".claude/skills/{name}/{path}",
                str(item["sha256"]),
                int(item["bytes"]),
                "skill",
                object_key=key,
            )
        )
    return found


def _visual_bindings(conn: Connection, task_id: UUID, video_id: str | None) -> list[MaterialFile]:
    """The frozen visual asset versions of this package, each file pinned by its SHA-256.

    The bytes come from artifact storage through the runner's authenticated fetch, like every other
    asset: a render never reaches out to the source an asset was imported from.
    """
    revision = conn.execute(
        text(
            "SELECT coalesce(t.input->>'video_revision', v.video_revision::text) "
            "FROM studio_task t LEFT JOIN studio_video v USING (video_id) WHERE t.task_id = :t"
        ),
        {"t": task_id},
    ).scalar_one_or_none()
    if video_id is None:
        return []
    # A version withdrawn after the binding was made is not served: its scene shows its picture.
    gone = visuals.withdrawn(conn, video_id, int(revision or 1))
    bound = visuals.bindings(conn, video_id, int(revision or 1))
    rows = [row for row in bound if row.version_id not in gone]
    if not rows:
        return []
    files: list[MaterialFile] = []
    for binding in rows:
        for file in binding.files or []:
            files.append(
                MaterialFile(
                    f"{visuals.ASSET_MATERIAL_DIR}/{binding.requirement_key}/{file['path']}",
                    file["sha256"],
                    int(file["bytes"]),
                    "asset",
                    object_key=object_key(UUID(file["artifact_id"])),
                )
            )
    # The Jolteon still of a bound model, which a ``render`` scene shows instead of turning it.
    for still in conn.execute(
        text(
            "SELECT b.requirement_key, f.sha256, f.bytes, a.object_key FROM visual_binding b "
            "JOIN visual_asset_file f ON f.version_id = b.version_id "
            "AND f.relative_path = :path JOIN artifact a ON a.id = f.artifact_id "
            "JOIN visual_asset_version v ON v.id = b.version_id AND v.status = 'approved' "
            "WHERE b.video_id = :v AND b.video_revision = :r ORDER BY b.requirement_key"
        ),
        {
            "path": stills.path_for(visuals.scenes_of(conn, video_id)),
            "v": video_id,
            "r": int(revision or 1),
        },
    ):
        files.append(
            MaterialFile(
                f".studio/renders/{still.requirement_key}.png",
                still.sha256,
                still.bytes,
                "asset",
                object_key=still.object_key,
            )
        )
    files.append(
        _generated(
            visuals.BINDINGS_MATERIAL_PATH,
            "task",
            json.dumps(
                {"video_id": video_id, "bindings": visuals.material(rows)},
                sort_keys=True,
            ).encode(),
        )
    )
    return files


def _library_pictures(conn: Connection, offered: list[dict[str, Any]]) -> list[MaterialFile]:
    """The library pictures this task was offered, as long as their version is still approved."""
    rows = {
        str(row.id): row
        for row in conn.execute(
            text(
                "SELECT v.id, v.sha256, x.size_bytes, x.object_key FROM visual_asset_version v "
                "JOIN artifact x ON x.id = v.artifact_id AND x.state = 'PROMOTED' "
                "WHERE v.id = ANY(:ids) AND v.status = 'approved'"
            ),
            {"ids": [UUID(entry["version_id"]) for entry in offered]},
        )
    }
    return [
        MaterialFile(entry["file"], row.sha256, row.size_bytes, "asset", object_key=row.object_key)
        for entry in offered
        if (row := rows.get(entry["version_id"])) is not None and row.sha256 == entry["sha256"]
    ]


def _topic_documents(conn: Connection, video_id: str) -> list[MaterialFile]:
    """The Topic document of the Video's Family (build_bundle reads its taxonomy)."""
    found = []
    for doc in conn.execute(
        text(
            "SELECT DISTINCT ON (d.path) d.path, d.kind, d.body, d.body_sha256 "
            "FROM studio_document d "
            "JOIN studio_family f ON d.scope_type = 'topic' AND d.scope_id LIKE f.topic_id || '%' "
            "JOIN studio_video v ON v.family_id = f.family_id WHERE v.video_id = :v "
            "ORDER BY d.path, d.version DESC"
        ),
        {"v": video_id},
    ):
        raw = doc.body.encode()
        found.append(MaterialFile(doc.path, doc.body_sha256, len(raw), doc.kind, body=raw))
    return found
