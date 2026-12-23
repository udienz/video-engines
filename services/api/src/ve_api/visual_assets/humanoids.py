"""The four people a story may show, and the rigged model that draws each of them.

The approved characters ship with the release and are registered like any imported asset, so the
owner previews, withdraws or replaces them in Visual Asset Studio. A choice is one managed setting
per character (``app_settings.HUMANOID_*``): a version, the built-in figure, or nothing for the
approved character. The package step receives the answer in ``.studio/task.json``; a new choice
therefore reaches the next video without a release.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, get_args
from typing import cast as typed
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from ve_api.owner_auth import CurrentOwner
from ve_api.studio import renderers
from ve_api.visual_assets import imports, registry, storage
from ve_contracts import humanoid
from ve_orchestrator import app_settings
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/owner/visual-assets/humanoids", tags=["visual-assets"])

_IMAGE = Path("/opt/video-engines/assets/humanoid")
_LOCAL = Path(__file__).resolve().parents[5] / "assets" / "humanoid"
SEED = audit.Actor("system", "humanoid-catalogue")
PROCEDURAL = app_settings.HUMANOID_PROCEDURAL
Character = Literal["man", "woman", "boy", "girl"]
Slot = Literal["skin", "hair", "top", "bottom"]
SLOTS: tuple[Slot, ...] = get_args(Slot)
Colour = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


# --- the approved characters -------------------------------------------------------------------


def catalogue() -> dict[str, dict[str, Any]]:
    """The approved character of each role, from the manifest that ships with its GLB."""
    folder = _IMAGE if _IMAGE.is_dir() else _LOCAL
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {entry["character"]: {**manifest["source"], **entry} for entry in manifest["assets"]}


def seed(deps: imports.Deps) -> list[str]:
    """Register the approved characters this database does not hold yet, and approve them.

    A version the owner withdrew stays withdrawn: the bytes are known, so nothing is written.
    """
    folder = _IMAGE if _IMAGE.is_dir() else _LOCAL
    added = []
    for entry in catalogue().values():
        with deps.engine.connect() as conn:
            if conn.execute(
                text("SELECT 1 FROM visual_asset_version WHERE sha256 = :s"), {"s": entry["sha256"]}
            ).first():
                continue
        outcome = imports.import_bytes(
            deps,
            imports.ImportItem(
                item_key=entry["id"],
                name=entry["name"],
                description=entry["description"],
                category="character",
                tags=["humanoid", "low-poly", entry["character"]],
                format="glb",
                source=imports.ImportSource(kind="original", expected_sha256=entry["sha256"]),
                creator=entry["creator"],
                license_id=entry["license_id"],
                license_url=entry["license_url"],
                attribution=entry["attribution"],
                commercial_use=True,
                redistribution=True,
                derivative_allowed=True,
            ),
            (folder / entry["file"]).read_bytes(),
            actor=SEED,
            now=datetime.now(UTC),
            manifest_extra={"style": "low-poly", "humanoid": entry["id"]},
            verified_catalog=True,
        )
        if not outcome.ok or outcome.version_id is None:
            log.warning("humanoid %s was not registered: %s", entry["id"], outcome.code)
            continue
        if outcome.reused:  # another API process registered it first
            continue
        reason = "Approved character of Humanoid Low Poly v1"
        with deps.engine.begin() as conn:
            registry.change_status(
                conn,
                version_id=outcome.version_id,
                target="approved",
                actor=SEED,
                reason=reason,
                expected_status="draft",
            )
            audit.record(
                conn,
                actor=SEED,
                action="visual_asset.version.approved",
                entity_type="visual_asset_version",
                entity_id=outcome.version_id,
                before={"status": "draft"},
                after={"status": "approved"},
                reason=reason,
            )
        added.append(entry["id"])
    return added


# --- what a character is drawn with ------------------------------------------------------------


def _versions(conn: Connection) -> list[Any]:
    """Every registered model with a skeleton, with what its technical check found."""
    return list(
        conn.execute(
            text(
                "SELECT v.id, v.asset_id, v.version, v.sha256, v.status, a.name, a.slug, "
                "x.id AS artifact_id, x.object_key, x.size_bytes, x.state AS stored, "
                "s.license_id, s.creator, (s.verification_status = 'verified' "
                "AND s.commercial_use AND s.derivative_allowed) AS cleared, "
                "t.detail->'humanoid' AS rig "
                "FROM visual_asset_version v JOIN visual_asset a ON a.id = v.asset_id "
                "JOIN artifact x ON x.id = v.artifact_id "
                "LEFT JOIN visual_asset_source s ON s.id = v.source_id "
                "JOIN LATERAL (SELECT detail FROM visual_asset_validation WHERE version_id = v.id "
                "  AND detail ? 'humanoid' ORDER BY created_at DESC LIMIT 1) t ON true "
                "ORDER BY a.name, v.version DESC"
            )
        )
    )


def refusal(row: Any | None) -> str | None:
    """Why this version cannot draw a person, as a stable code, or None when it can."""
    if row is None:
        return "visual.humanoid_missing"
    if (row.rig or {}).get("issue"):
        return "visual.humanoid_incompatible"
    if row.status != "approved":
        return "visual.humanoid_not_approved"
    if not row.cleared:
        return "visual.humanoid_licence"
    if row.stored != "PROMOTED":
        return "visual.humanoid_missing"
    return None


def _colours(raw: Any) -> dict[str, str]:
    return dict(pair.split("=", 1) for pair in raw.split(",")) if raw else {}


def cast(conn: Connection) -> dict[str, dict[str, Any]]:
    """Per character: the models to try in order, the colours, and why a choice was set aside.

    The owner's choice comes first and the approved character stands behind it, for an action the
    chosen model cannot play or a version that was withdrawn since.
    """
    rows = _versions(conn)
    by_id = {str(row.id): row for row in rows}
    stored = app_settings.stored(conn)
    approved = catalogue()
    found = {}
    for character in humanoid.CHARACTERS:
        choice = stored.get(app_settings.HUMANOID_KEYS[character])
        colours = _colours(stored.get(app_settings.HUMANOID_COLOUR_KEYS[character]))
        if choice == PROCEDURAL:
            found[character] = {
                "choice": choice, "models": [], "reason": "procedural", "colours": colours,
            }  # fmt: skip
            continue
        models, reason = [], None
        if choice:
            picked = by_id.get(str(choice))
            reason = refusal(picked)
            if reason is None:
                models.append(picked)
        shipped = (approved.get(character) or {}).get("sha256")
        usable = [row for row in rows if row.sha256 == shipped and refusal(row) is None]
        if usable and usable[0] not in models:
            models.append(usable[0])
        if not models:
            reason = reason or "visual.humanoid_missing"
        found[character] = {
            "choice": choice, "models": models, "reason": reason, "colours": colours,
        }  # fmt: skip
    return found


def offer(conn: Connection) -> tuple[dict[str, Any], list[Any]]:
    """What the package step reads (``runner/scripts/casting.py``), and the versions to deliver."""
    gap = renderers.gap(conn, humanoid.FEATURE)
    if gap:
        return {"characters": {}, "reason": gap}, []
    characters, rows = {}, {}
    for character, entry in cast(conn).items():
        for row in entry["models"]:
            rows[row.sha256] = row
        characters[character] = {
            "models": [
                {
                    "sha256": row.sha256,
                    "clips": sorted(row.rig["clips"]),
                    "asset": row.slug,
                    "version": row.version,
                }
                for row in entry["models"]
            ],
            "colours": entry["colours"],
            **({"reason": entry["reason"]} if entry["reason"] else {}),
        }
    return {"characters": characters}, list(rows.values())


# --- the owner's side --------------------------------------------------------------------------


class HumanoidModel(BaseModel):
    """One registered model with a skeleton. ``refusal`` says why it cannot be chosen."""

    version_id: UUID
    asset_id: UUID
    name: str
    version: int
    sha256: str
    license_id: str | None
    clips: dict[str, float]
    missing: list[str]
    slots: list[str]
    # The model's own colour of each slot.
    colours: dict[Slot, Colour]
    refusal: str | None


class HumanoidCharacter(BaseModel):
    character: Character
    # ``approved``: the character that ships with the release; ``owner``: the owner's version;
    # ``procedural``: the built-in figure the owner asked for.
    source: Literal["approved", "owner", "procedural"]
    # What the owner chose, even when ``reason`` says it cannot be used now.
    choice: UUID | Literal["procedural"] | None
    # What draws the character first.
    model: HumanoidModel | None
    # Why the choice is not what draws this character, or why no model does.
    reason: str | None
    colours: dict[Slot, Colour]
    approved_version_id: UUID | None


class Humanoids(BaseModel):
    characters: list[HumanoidCharacter]
    models: list[HumanoidModel]
    actions: list[str]
    slots: list[Slot]
    # Why the running render workers would draw the built-in figures instead; null when they can.
    render_gap: str | None


class HumanoidChoice(BaseModel):
    """``choice`` null returns to the approved character; empty ``colours`` to its own colours."""

    model_config = {"extra": "forbid"}

    choice: UUID | Literal["procedural"] | None = None
    colours: dict[Slot, Colour] = Field(default_factory=dict)


def _model(row: Any) -> HumanoidModel:
    rig = row.rig or {}
    return HumanoidModel(
        version_id=row.id,
        asset_id=row.asset_id,
        name=row.name,
        version=row.version,
        sha256=row.sha256,
        license_id=row.license_id,
        clips=rig.get("clips") or {},
        missing=rig.get("missing") or [],
        slots=rig.get("slots") or [],
        colours=rig.get("colours") or {},
        refusal=refusal(row),
    )


def view(conn: Connection) -> Humanoids:
    rows = _versions(conn)
    shipped = {name: entry["sha256"] for name, entry in catalogue().items()}
    characters = []
    for character, entry in cast(conn).items():
        first = entry["models"][0] if entry["models"] else None
        source: Literal["approved", "owner", "procedural"] = "approved"
        if entry["choice"]:
            source = "procedural" if entry["choice"] == PROCEDURAL else "owner"
        characters.append(
            HumanoidCharacter(
                character=typed(Character, character),
                source=source,
                choice=entry["choice"],
                model=_model(first) if first is not None else None,
                reason=None if source == "procedural" else entry["reason"],
                colours=entry["colours"],
                approved_version_id=next(
                    (row.id for row in rows if row.sha256 == shipped.get(character)), None
                ),
            )
        )
    return Humanoids(
        characters=characters,
        models=[_model(row) for row in rows],
        actions=list(humanoid.ACTIONS),
        slots=list(SLOTS),
        render_gap=renderers.gap(conn, humanoid.FEATURE),
    )


MESSAGES = {
    "visual.humanoid_missing": "No registered model with a skeleton has this version",
    "visual.humanoid_incompatible": "This model cannot play a person; its check says why",
    "visual.humanoid_not_approved": "Approve this version first, then choose it",
    "visual.humanoid_licence": "Verify the source and licence of this version first",
}


def checked(conn: Connection, store: Any, choice: str) -> Any:
    """The chosen version, after reading its stored bytes again; refuses with the reason."""
    row = next((row for row in _versions(conn) if str(row.id) == choice), None)
    code = refusal(row)
    if code or row is None:
        raise UnprocessableError(MESSAGES[str(code)], code=str(code))
    data = storage.readable_path(store, row.object_key).read_bytes()
    if hashlib.sha256(data).hexdigest() != row.sha256:
        raise UnprocessableError(
            "The stored file no longer matches its checksum; import it again",
            code="visual.asset_invalid",
        )
    try:
        humanoid.inspect(data)
    except ValueError as exc:
        raise UnprocessableError(str(exc), code="visual.humanoid_incompatible") from None
    return row


@router.get("", response_model=Humanoids)
def read_humanoids(request: Request, _: CurrentOwner) -> Humanoids:
    with request.app.state.engine.connect() as conn:
        return view(conn)


@router.put("/{character}", response_model=Humanoids)
def choose_humanoid(
    request: Request, character: Character, body: HumanoidChoice, who: CurrentOwner
) -> Humanoids:
    """Choose who draws a character from the next package on, and in which colours."""
    choice = str(body.choice) if body.choice else None
    with request.app.state.engine.begin() as conn:
        slots: set[str] = set(humanoid.SLOTS)
        if choice and choice != PROCEDURAL:
            slots = set(checked(conn, request.app.state.store, choice).rig["slots"])
        lacking = sorted(set(body.colours) - slots)
        if lacking:
            raise UnprocessableError(
                f"This model has no {', '.join(lacking)} material to colour",
                code="visual.humanoid_colour_unsupported",
                details={"slots": sorted(slots)},
            )
        app_settings.put(conn, app_settings.HUMANOID_KEYS[character], choice, actor=who.actor)
        colours = ",".join(f"{slot}={value}" for slot, value in sorted(body.colours.items()))
        app_settings.put(
            conn, app_settings.HUMANOID_COLOUR_KEYS[character], colours or None, actor=who.actor
        )
        return view(conn)
