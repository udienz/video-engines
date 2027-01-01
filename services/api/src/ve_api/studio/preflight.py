"""Validate explicit visual requirements before creating an editorial task."""

import re
from collections.abc import Sequence
from difflib import get_close_matches
from typing import Any, cast

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.studio import animation, targets
from ve_api.studio import skills as studio_skills
from ve_api.studio.materialize import mentioned_skills
from ve_api.studio.models import StudioRequestV1
from ve_api.visual_assets.skills import SkillMeta
from ve_contracts.narration import LIBRA_LANGUAGES
from ve_orchestrator import app_settings
from ve_orchestrator.errors import NotFoundError, UnprocessableError

# What a format may run for. The renderer still enforces its own limit; this stops the obvious
# mistake before a runner spends an hour on a video that cannot be made. The upper bound of a long
# video is the owner's setting (``app_settings.LONG_LIMIT_KEY``), the same one the render gets.
SHORT_BOUNDS = (15, 180)
LONG_MIN_SECONDS = 60
# Where the owner changes the upper bound, in Indonesian and English.
LONG_LIMIT_HELP = (
    "Batas video panjang diatur di Pengaturan > Video.",
    "The long video limit is in Settings > Video.",
)


LANGUAGE_NAMES = {"id": ("Indonesia", "Indonesian"), "en": ("Inggris", "English")}


def duration_bounds(conn: Connection, video_format: str) -> tuple[int, int]:
    if video_format == "long":
        return LONG_MIN_SECONDS, app_settings.long_limit_seconds(conn)
    return SHORT_BOUNDS


class VisualPlan(BaseModel):
    style: str
    fps: int
    width: int
    height: int
    seconds: int
    language: str
    blockers: list[str]
    # What the plan took from the brief, or decided against it. Shown, never a reason to stop.
    notes: list[str] = []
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


MIN_SPOKEN_LENGTH = 20  # seconds: a shorter span in a brief is part of a scene, not the length


def preset_defaults(conn: Connection, body: StudioRequestV1) -> dict[str, Any]:
    row = conn.execute(
        text(
            "SELECT defaults, format, brand_id FROM studio_preset WHERE preset_key = :p AND active"
        ),
        {"p": body.preset_key},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No active preset with this key", code="studio.preset_not_found")
    # The format bounds the duration; the rest is what the preset asks for.
    limits = {"_bounds": duration_bounds(conn, row.format), "_format": row.format}
    chosen = targets.chosen(body.overrides or {})
    if chosen:
        platforms = targets.platforms(conn, chosen, row.brand_id)
        return {**row.defaults, **limits, "_target_platforms": platforms}
    return {**cast(dict[str, Any], row.defaults), **limits}


def inspect_request(
    defaults: dict[str, Any],
    body: StudioRequestV1,
    forced_mode: str | None = None,
    *,
    animation_2d_available: bool = False,
    animation_2_5d_available: bool = False,
    three_d_available: bool = False,
    skills: Sequence[SkillMeta] | None = None,
    locale: str = "id",
) -> VisualPlan:
    """``locale`` is the language of the blocker messages; callers without a person keep ``id``."""

    def say(indonesian: str, english: str) -> str:
        return english if locale == "en" else indonesian

    if forced_mode and body.mode not in (None, forced_mode):
        raise UnprocessableError(
            f"This caller can only use mode {forced_mode}", code="studio.mode_not_allowed"
        )
    options = body.overrides or {}
    blockers: list[str] = []
    notes: list[str] = []
    width, height = defaults["width"], defaults["height"]
    brief = body.input_text.casefold() if body.input_type == "brief" else ""
    direction = options.get("editorial_direction")
    if isinstance(direction, str):
        brief += "\n" + direction.casefold()
    # A choice made in the form wins over the brief; the brief wins over the preset's default.
    # Either way the difference is a note: it never stops the Video.
    seconds = options.get("target_duration_seconds", defaults["target_seconds"])
    low, high = defaults.get("_bounds", (5, 3600))
    asked = (
        {
            int(value) * (60 if unit.startswith("m") else 1)
            for value, unit in re.findall(
                r"\b(?:durasi|berdurasi|duration)\s*:?\s*(\d{1,5})\s*(detik|menit|seconds?|minutes?)\b",
                brief,
            )
        }
        | {
            # "in 55 seconds" names a length only when it is one a video can have: "in 5 seconds the
            # ball falls" describes a scene.
            length
            for value, unit in re.findall(
                r"\b(?:dalam|selama|sekitar|kurang dari|maksimal|in|within|under|about|around|max)"
                r"\s+(\d{1,5})\s*(detik|menit|seconds?|minutes?)\b",
                brief,
            )
            if (length := int(value) * (60 if unit.startswith("m") else 1)) >= MIN_SPOKEN_LENGTH
        }
        | {
            # A length standing alone at the end: "..., langkah demi langkah, 55 detik."
            length
            for value, unit in re.findall(
                r",\s*(\d{1,5})\s*(detik|menit|seconds?|minutes?)\s*[.!]?\s*$", brief
            )
            if (length := int(value) * (60 if unit.startswith("m") else 1)) >= MIN_SPOKEN_LENGTH
        }
    )
    if len(asked) == 1 and "target_duration_seconds" not in options:
        wanted = asked.pop()
        seconds = min(max(wanted, low), high)
        if seconds != wanted:
            notes.append(
                say(
                    f"Ide Anda meminta {wanted} detik. Format ini {low} sampai {high} detik, "
                    f"jadi Video dibuat {seconds} detik. Untuk panjang lain, ganti preset.",
                    f"Your brief asks for {wanted} seconds. This format allows {low} to {high}, "
                    f"so the Video is made {seconds} seconds long. "
                    "For another length, change the preset.",
                )
            )
        elif seconds != defaults["target_seconds"]:
            notes.append(
                say(
                    f"Durasi diatur dari ide Anda: {seconds} detik.",
                    f"Length taken from your brief: {seconds} seconds.",
                )
            )
    elif any(value != seconds for value in asked):
        notes.append(
            say(
                f"Ide Anda menyebut durasi lain. Video dibuat {seconds} detik.",
                f"Your brief names another length. The Video is made {seconds} seconds long.",
            )
        )
    if type(seconds) is not int or not low <= seconds <= high:
        long_form = defaults.get("_format") == "long"
        blockers.append(
            say(
                f"Durasi harus {low} sampai {high} detik untuk format ini."
                + (f" {LONG_LIMIT_HELP[0]}" if long_form else ""),
                f"Duration must be {low} to {high} seconds for this format."
                + (f" {LONG_LIMIT_HELP[1]}" if long_form else ""),
            )
        )
        seconds = defaults["target_seconds"]
    language = body.language or defaults["language"]
    spoken = {
        code
        for name, code in (("indonesia", "id"), ("inggris", "en"))
        if re.search(
            rf"(?m)(?:^\s*bahasa[: ]+|\bdalam bahasa |\bberbahasa |\bbahasa:\s*){name}\b", brief
        )
    }
    if spoken - {language.split("-")[0].lower()}:
        if len(spoken) == 1 and body.language is None:
            language = spoken.pop()
            notes.append(
                say(
                    f"Bahasa diatur dari ide Anda: {LANGUAGE_NAMES[language][0]}.",
                    f"Language taken from your brief: {LANGUAGE_NAMES[language][1]}.",
                )
            )
        else:
            code = language.split("-")[0].lower()
            names = LANGUAGE_NAMES.get(code, (language, language))
            notes.append(
                say(
                    f"Bahasa di ide Anda berbeda. Video dibuat dalam bahasa {names[0]}.",
                    f"Your brief names another language. The Video is made in {names[1]}.",
                )
            )
    # The voice decides the languages it can speak; refusing here is a message before the claim,
    # instead of a fatal TTS failure after the script was written.
    language_code = language.split("-")[0].lower()
    if language_code not in LIBRA_LANGUAGES:
        blockers.append(
            say(
                f"Bahasa {language} belum didukung mesin suara. "
                "Pilih salah satu bahasa yang tersedia.",
                f"The voice engine does not speak {language} yet. "
                "Choose one of the listed languages.",
            )
        )
    # Keep negative instructions and incidental mentions out of the positive intent.
    brief = re.sub(
        r"\b(?:tanpa|jangan(?: gunakan| pakai)?|without|no)\s+"
        r"(?:(?:kartun|cartoon)\s*(?:2[.,]5|2|3)\s*d|animasi karakter|full[ -]?3d)\b",
        "",
        brief,
    )
    style = options.get("visual_style", "auto")
    if not isinstance(style, str) or style not in STYLES:
        blockers.append(
            say(
                "Gaya tidak dikenal. Periksa pilihan gaya visual.",
                "Unknown style. Check the visual style choice.",
            )
        )
        style = "auto"
    mentioned = mentioned_skills(brief)
    known = [meta.name for meta in skills or ()]
    names = tuple(dict.fromkeys([*known, *ALIASES]))
    for name in mentioned:
        if name not in names:
            close = get_close_matches(name, names, n=1, cutoff=0.84)
            if close:
                blockers.append(
                    say(
                        f"Periksa /{name}. Apakah maksud Anda /{close[0]}?",
                        f"Check /{name}. Did you mean /{close[0]}?",
                    )
                )
    brief_skill = next((name for name in mentioned if name in known), None)
    if brief_skill is None and re.search(
        r"(?<![\w-])(?:claude[ -]animated[ -]shorts|cartoon[ -]3d[ -]short)(?![\w-])", brief
    ):
        brief_skill = ALIASES[0]
    explicit = studio_skills.selected(options.get("production_skill"))
    if brief_skill in known:
        if explicit and explicit != brief_skill:
            blockers.append(
                say(
                    f"Samakan skill di brief /{brief_skill} dengan pilihan {explicit}.",
                    f"The brief asks for /{brief_skill} but {explicit} is selected. "
                    "Make them match.",
                )
            )
        elif not explicit:
            options = {**options, "production_skill": brief_skill}
    cartoon_alias = brief_skill in ALIASES and brief_skill not in known
    if style == "auto" and re.search(r"\b(?:kartun|cartoon)[ -]*2[ -]*d\b", brief):
        style = "cartoon-2d"
    if re.search(r"\bfull[ -]?3d\b", brief):
        if style in ("cartoon-2d", "cartoon-2.5d") or cartoon_alias:
            blockers.append(
                say(
                    "Brief meminta Full 3D. Pilih full-3d atau sesuaikan brief dan skill.",
                    "The brief asks for Full 3D. Choose full-3d, or change the brief and skill.",
                )
            )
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
        blockers.append(
            say(
                "Skill cartoon-3d-short memakai karakter datar. Sesuaikan gaya atau brief.",
                "The cartoon-3d-short skill uses flat characters. Change the style or the brief.",
            )
        )
    chosen, chosen_digest = _production_skill(
        options, style, skills or (), blockers, locale, body.preset_key, body.input_type
    )
    if style == "auto" and chosen and len(chosen.styles) == 1 and chosen.styles[0] in STYLES:
        style = chosen.styles[0]
    skill = chosen.name if chosen is not None else brief_skill
    skill_digest = chosen_digest
    skill_version = chosen.version if chosen is not None else None
    if style == "cartoon-2d" and not animation_2d_available:
        recovery = say(
            "Studio 2D belum dibuka atau worker animasi belum online. Coba lagi setelah tersedia, "
            "atau ubah gaya dan brief jika animasi tidak wajib.",
            "Studio 2D is not open yet or the animation worker is offline. Try again when it is "
            "available, or change the style and brief if animation is not required.",
        )
        if animation_2_5d_available:
            recovery += say(
                " Kartun 2.5D tersedia jika Anda menyetujui perubahan gaya.",
                " The 2.5D cartoon style is available if you accept that change.",
            )
        blockers.append(recovery)
    elif style == "cartoon-2.5d" and not animation_2_5d_available:
        blockers.append(
            say(
                "Worker animasi 2.5D belum online. Coba lagi setelah worker 2.5D tersedia, "
                "atau ubah gaya dan brief jika animasi tidak wajib.",
                "The 2.5D animation worker is offline. Try again when it is back, "
                "or change the style and brief if animation is not required.",
            )
        )
    elif style == "full-3d" and not three_d_available:
        blockers.append(
            say(
                "Worker Full 3D belum online. Coba lagi setelah worker 3D tersedia.",
                "The Full 3D worker is offline. Try again when a 3D worker is available.",
            )
        )
    if width >= height and re.search(
        r"\b(?:9\s*:\s*16|1080\s*[x\u00d7]\s*1920|youtube shorts|"
        r"(?:format|video|orientasi)[: ]+(?:vertikal|vertical))\b",
        brief,
    ):
        blockers.append(
            say(
                "Brief meminta video vertikal. Pilih preset vertikal atau ubah brief.",
                "The brief asks for a vertical video. "
                "Choose a vertical preset or change the brief.",
            )
        )
    if height >= width and re.search(
        r"\b(?:16\s*:\s*9|1920\s*[x\u00d7]\s*1080|"
        r"(?:format|video|orientasi)[: ]+horizontal)\b",
        brief,
    ):
        blockers.append(
            say(
                "Brief meminta video horizontal. Pilih preset horizontal atau ubah brief.",
                "The brief asks for a horizontal video. "
                "Choose a horizontal preset or change the brief.",
            )
        )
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
        notes=notes,
    )


def _production_skill(
    options: dict[str, Any],
    style: str,
    skills: Sequence[SkillMeta],
    blockers: list[str],
    locale: str = "id",
    preset_key: str = "",
    input_type: str = "brief",
) -> tuple[SkillMeta | None, str | None]:
    """Resolve the chosen production skill; an explicit choice is never replaced by another."""
    wanted = studio_skills.selected(options.get("production_skill"))
    if wanted is None:
        fallback = studio_skills.automatic(skills, preset_key, input_type, style)
        return (fallback, fallback.digest) if fallback is not None else (None, None)
    meta = next((item for item in skills if item.name == wanted), None)
    english = locale == "en"
    if meta is None or not meta.user_invocable:
        blockers.append(
            f"Production skill {wanted} is not listed as selectable. "
            "Choose Automatic or a skill from the list."
            if english
            else f"Skill produksi {wanted} tidak terdaftar sebagai skill yang bisa dipilih. "
            "Pilih Otomatis atau skill dari daftar."
        )
        return None, None
    if not studio_skills.selectable(meta):
        blockers.append(
            f"Skill {wanted} is not verified in the runner bundle. Reinstall a verified bundle or "
            "choose another skill; Studio does not replace it silently."
            if english
            else f"Skill {wanted} belum terverifikasi di bundel runner. Pasang ulang bundel yang "
            "terverifikasi atau pilih skill lain; Studio tidak menggantinya diam-diam."
        )
        return None, None
    if conflict := studio_skills.style_conflict(meta, style, locale):
        blockers.append(conflict)
        return None, None
    return meta, meta.digest
