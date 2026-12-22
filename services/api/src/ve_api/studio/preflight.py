"""Validate explicit visual requirements before creating an editorial task."""

import re
from collections.abc import Sequence
from difflib import get_close_matches
from typing import Any, cast

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.studio import animation
from ve_api.studio import skills as studio_skills
from ve_api.studio.materialize import mentioned_skills
from ve_api.studio.models import StudioRequestV1
from ve_api.visual_assets.skills import SkillMeta
from ve_contracts.narration import LIBRA_LANGUAGES
from ve_orchestrator import destinations
from ve_orchestrator.errors import NotFoundError, UnprocessableError
from ve_orchestrator.publication import UPLOAD_PLATFORMS

# What a format may run for. The renderer still enforces its own limit; this stops the obvious
# mistake before a runner spends an hour on a video that cannot be made.
DURATION_BOUNDS: dict[str, tuple[int, int]] = {"short": (15, 180), "long": (60, 3600)}


class VisualPlan(BaseModel):
    style: str
    fps: int
    width: int
    height: int
    seconds: int
    language: str
    blockers: list[str]
    skill: str | None
    skill_digest: str | None = None
    skill_version: int | None = None


STYLES = studio_skills.STYLES
ALIASES = ("cartoon-3d-short", "claude-animated-shorts")


def worker_available(
    conn: Connection,
    lease_seconds: float,
    capability: str,
    template: str | None = None,
    *,
    online_only: bool = False,
) -> bool:
    return bool(
        conn.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM worker_capability c "
                "JOIN worker w ON w.id=c.worker_id "
                "WHERE c.capability=:capability AND c.status='validated' "
                "AND (CAST(:template AS text) IS NULL OR c.details @> "
                "jsonb_build_object('templates', jsonb_build_array(CAST(:template AS text)))) "
                "AND w.state IN ('ONLINE','DRAINING') "
                "AND (NOT :online_only OR w.state='ONLINE') "
                "AND w.last_heartbeat_at > now() - make_interval(secs => :lease))"
            ),
            {
                "capability": capability,
                "lease": lease_seconds,
                "template": template,
                "online_only": online_only,
            },
        )
    )


def studio_availability(
    conn: Connection, *, animation_2d_enabled: bool, lease_seconds: float
) -> dict[str, bool]:
    """What the render workers can draw right now, as ``create_request`` takes it.

    The owner's form is not the only way a request is born: a schedule turns a brief into one
    without a form, so the answer travels with the request there too.
    """
    return {
        "animation_2d_available": bool(
            animation_2d_enabled
            and worker_available(
                conn,
                lease_seconds,
                animation.template_capability(animation.SCENE_DECK_TEMPLATE),
                online_only=True,
            )
        ),
        "animation_2_5d_available": worker_available(
            conn,
            lease_seconds,
            animation.template_capability(animation.STORY_25D_TEMPLATE),
            online_only=True,
        ),
        "three_d_available": worker_available(conn, lease_seconds, "media.render.3d"),
    }


def visual_styles(available_2d: bool, available_2_5d: bool, available_3d: bool) -> dict[str, str]:
    return {
        "auto": "Otomatis",
        "cartoon-2d": f"Kartun 2D ({'tersedia' if available_2d else 'belum tersedia'})",
        "cartoon-2.5d": f"Kartun 2.5D ({'tersedia' if available_2_5d else 'belum tersedia'})",
        "full-3d": f"Full 3D ({'tersedia' if available_3d else 'belum tersedia'})",
    }


def preset_defaults(conn: Connection, body: StudioRequestV1) -> dict[str, Any]:
    row = conn.execute(
        text(
            "SELECT defaults, format, brand_id FROM studio_preset WHERE preset_key = :p AND active"
        ),
        {"p": body.preset_key},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No active preset with this key", code="studio.preset_not_found")
    destination_id = (body.overrides or {}).get("destination_id")
    if destination_id is not None:
        destination = next(
            (
                item
                for item in destinations.list_all(conn)
                if item.id == destination_id
                and item.brand_id == row.brand_id
                and item.platform in UPLOAD_PLATFORMS
                and item.readiness == "ready"
            ),
            None,
        )
        if not destination:
            raise UnprocessableError(
                "Select a ready destination for this preset's brand",
                code="studio.destination_unavailable",
            )
        return {**row.defaults, "_format": row.format, "_target_platform": destination.platform}
    # The format bounds the duration; the rest is what the preset asks for.
    return {**cast(dict[str, Any], row.defaults), "_format": row.format}


def inspect_request(
    defaults: dict[str, Any],
    body: StudioRequestV1,
    forced_mode: str | None = None,
    *,
    animation_2d_available: bool = False,
    animation_2_5d_available: bool = False,
    three_d_available: bool = False,
    skills: Sequence[SkillMeta] | None = None,
) -> VisualPlan:
    if forced_mode and body.mode not in (None, forced_mode):
        raise UnprocessableError(
            f"This caller can only use mode {forced_mode}", code="studio.mode_not_allowed"
        )
    options = body.overrides or {}
    seconds = options.get("target_duration_seconds", defaults["target_seconds"])
    low, high = DURATION_BOUNDS.get(str(defaults.get("_format")), (5, 3600))
    blockers: list[str] = []
    if type(seconds) is not int or not low <= seconds <= high:
        blockers.append(f"Durasi harus {low} sampai {high} detik untuk format ini.")
        seconds = defaults["target_seconds"]
    width, height = defaults["width"], defaults["height"]
    language = body.language or defaults["language"]
    # The voice decides the languages it can speak; refusing here is a message before the claim,
    # instead of a fatal TTS failure after the script was written.
    language_code = language.split("-")[0].lower()
    if language_code not in LIBRA_LANGUAGES:
        blockers.append(
            f"Bahasa {language} belum didukung mesin suara. Pilih salah satu bahasa yang tersedia."
        )
    brief = body.input_text.casefold() if body.input_type == "brief" else ""
    direction = options.get("editorial_direction")
    if isinstance(direction, str):
        brief += "\n" + direction.casefold()
    # Keep negative instructions and incidental mentions out of the positive intent.
    brief = re.sub(
        r"\b(?:tanpa|jangan(?: gunakan| pakai)?|without|no)\s+"
        r"(?:(?:kartun|cartoon)\s*(?:2[.,]5|2|3)\s*d|animasi karakter|full[ -]?3d)\b",
        "",
        brief,
    )
    style = options.get("visual_style", "auto")
    if not isinstance(style, str) or style not in STYLES:
        blockers.append("Gaya tidak dikenal. Periksa pilihan gaya visual.")
        style = "auto"
    mentioned = mentioned_skills(brief)
    known = [meta.name for meta in skills or ()]
    names = tuple(dict.fromkeys([*known, *ALIASES]))
    for name in mentioned:
        if name not in names:
            close = get_close_matches(name, names, n=1, cutoff=0.84)
            if close:
                blockers.append(f"Periksa /{name}. Apakah maksud Anda /{close[0]}?")
    brief_skill = next((name for name in mentioned if name in known), None)
    if brief_skill is None and re.search(
        r"(?<![\w-])(?:claude[ -]animated[ -]shorts|cartoon[ -]3d[ -]short)(?![\w-])", brief
    ):
        brief_skill = ALIASES[0]
    explicit = studio_skills.selected(options.get("production_skill"))
    if brief_skill in known:
        if explicit and explicit != brief_skill:
            blockers.append(f"Samakan skill di brief /{brief_skill} dengan pilihan {explicit}.")
        elif not explicit:
            options = {**options, "production_skill": brief_skill}
    cartoon_alias = brief_skill in ALIASES and brief_skill not in known
    if style == "auto" and re.search(r"\b(?:kartun|cartoon)[ -]*2[ -]*d\b", brief):
        style = "cartoon-2d"
    if re.search(r"\bfull[ -]?3d\b", brief):
        if style in ("cartoon-2d", "cartoon-2.5d") or cartoon_alias:
            blockers.append("Brief meminta Full 3D. Pilih full-3d atau sesuaikan brief dan skill.")
        style = "full-3d"
    elif style == "auto" and (
        cartoon_alias
        or re.search(
            r"\b(?:kartun|cartoon)[ -]*(?:2[.,]5|3)[ -]*d\b|"
            r"\b(?:animasi karakter|karakter bergerak|character animation|3d cartoon)\b",
            brief,
        )
    ):
        style = "cartoon-2.5d"
    if cartoon_alias and style == "full-3d" and not re.search(r"\bfull[ -]?3d\b", brief):
        blockers.append("Skill cartoon-3d-short memakai karakter datar. Sesuaikan gaya atau brief.")
    chosen, chosen_digest = _production_skill(options, style, skills or (), blockers)
    if style == "auto" and chosen and len(chosen.styles) == 1 and chosen.styles[0] in STYLES:
        style = chosen.styles[0]
    skill = chosen.name if chosen is not None else brief_skill
    skill_digest = chosen_digest
    skill_version = chosen.version if chosen is not None else None
    if style == "cartoon-2d" and not animation_2d_available:
        recovery = (
            "Studio 2D belum dibuka atau worker animasi belum online. Coba lagi setelah tersedia, "
            "atau ubah gaya dan brief jika animasi tidak wajib."
        )
        if animation_2_5d_available:
            recovery += " Kartun 2.5D tersedia jika Anda menyetujui perubahan gaya."
        blockers.append(recovery)
    elif style == "cartoon-2.5d" and not animation_2_5d_available:
        blockers.append(
            "Worker animasi 2.5D belum online. Coba lagi setelah worker 2.5D tersedia, "
            "atau ubah gaya dan brief jika animasi tidak wajib."
        )
    elif style == "full-3d" and not three_d_available:
        blockers.append("Worker Full 3D belum online. Coba lagi setelah worker 3D tersedia.")
    if width >= height and re.search(
        r"\b(?:9\s*:\s*16|1080\s*[x\u00d7]\s*1920|youtube shorts|"
        r"(?:format|video|orientasi)[: ]+(?:vertikal|vertical))\b",
        brief,
    ):
        blockers.append("Brief meminta video vertikal. Pilih preset vertikal atau ubah brief.")
    if height >= width and re.search(
        r"\b(?:16\s*:\s*9|1920\s*[x\u00d7]\s*1080|"
        r"(?:format|video|orientasi)[: ]+horizontal)\b",
        brief,
    ):
        blockers.append("Brief meminta video horizontal. Pilih preset horizontal atau ubah brief.")
    for value, unit in re.findall(
        r"\b(?:durasi|berdurasi|duration)\s*:?\s*(\d{1,5})\s*(detik|menit|seconds?|minutes?)\b",
        brief,
    ):
        if int(value) * (60 if unit.startswith("m") else 1) != seconds:
            blockers.append("Durasi brief berbeda. Sesuaikan Durasi target di Pengaturan lanjutan.")
            break
    for name, code in (("indonesia", "id"), ("inggris", "en")):
        if (
            re.search(
                rf"(?m)(?:^\s*bahasa[: ]+|\bdalam bahasa |\bberbahasa |\bbahasa:\s*){name}\b", brief
            )
            and language.split("-")[0] != code
        ):
            blockers.append("Bahasa berbeda dari brief. Sesuaikan pilihan Bahasa.")
    return VisualPlan(
        style=style,
        fps=defaults["fps"],
        skill=skill,
        skill_digest=skill_digest,
        skill_version=skill_version,
        width=width,
        height=height,
        seconds=seconds,
        language=language,
        blockers=blockers,
    )


def _production_skill(
    options: dict[str, Any],
    style: str,
    skills: Sequence[SkillMeta],
    blockers: list[str],
) -> tuple[SkillMeta | None, str | None]:
    """Resolve the chosen production skill; an explicit choice is never replaced by another."""
    wanted = studio_skills.selected(options.get("production_skill"))
    if wanted is None:
        return None, None
    meta = next((item for item in skills if item.name == wanted), None)
    if meta is None or not meta.user_invocable:
        blockers.append(
            f"Skill produksi {wanted} tidak terdaftar sebagai skill yang bisa dipilih. "
            "Pilih Otomatis atau skill dari daftar."
        )
        return None, None
    if not studio_skills.selectable(meta):
        blockers.append(
            f"Skill {wanted} belum terverifikasi di bundel runner. Pasang ulang bundel yang "
            "terverifikasi atau pilih skill lain; Studio tidak menggantinya diam-diam."
        )
        return None, None
    if conflict := studio_skills.style_conflict(meta, style):
        blockers.append(conflict)
        return None, None
    return meta, meta.digest
