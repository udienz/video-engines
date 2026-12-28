"""The plan of one protection run, and where it puts the logo.

The control plane writes the plan, the media worker follows it, and both read the same numbers,
so a retry draws the logo in the same places. The logo stands still within a scene and moves to
another safe zone at the next one. The zones keep clear of our titles, captions and the buttons
a vertical player draws on the right; nothing here looks at the picture to avoid a subject.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

PLACEMENT: Final = "zones@1"
MASTER_SLOT, LOGO_SLOT, PLAN_SLOT = "master", "logo", "plan"
VIDEO_SLOT, REPORT_SLOT = "video", "report"
LOGO_TYPE = "brand.logo"
PLAN_TYPE = "protection.plan"
REPORT_TYPE = "protection.report"
CAPABILITY = "media.protect"

# The logo's width as a percent of the frame's width, and how solid it is drawn.
WIDTH_PERCENT_DEFAULT, WIDTH_PERCENT_MIN, WIDTH_PERCENT_MAX = 6.0, 4.0, 8.0
OPACITY_DEFAULT, OPACITY_MIN, OPACITY_MAX = 0.85, 0.5, 1.0
# A wide frame carries the same logo at three quarters of the percent, or it looks oversized.
LANDSCAPE_SCALE = 0.75
# Without scene times the logo moves on a fixed beat.
FALLBACK_SECONDS = 8.0
MIN_STAY_SECONDS = 1.0
MAX_SCENES = 600

# (side, top as a part of the frame's height), in the order consecutive scenes use them.
_PORTRAIT = (("left", 0.17), ("right", 0.17), ("left", 0.66), ("right", 0.30))
_LANDSCAPE = (("left", 0.08), ("right", 0.08), ("left", 0.60), ("right", 0.60))
_MARGIN = {"portrait": 0.05, "landscape": 0.03}


class Scene(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    start: float = Field(ge=0)
    end: float = Field(gt=0)


class ProtectionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    placement: Literal["zones@1"] = PLACEMENT
    logo_version: int = Field(ge=1)
    width_percent: float = Field(ge=WIDTH_PERCENT_MIN, le=WIDTH_PERCENT_MAX)
    opacity: float = Field(ge=OPACITY_MIN, le=OPACITY_MAX)
    scenes: list[Scene] = Field(default_factory=list, max_length=MAX_SCENES)
    # Set when the deliverable must also meet Instagram's Reels file rules. Left out of the
    # plan otherwise, so a worker from before this field still follows it.
    delivery: Literal["instagram"] | None = None


class Placement(BaseModel):
    model_config = ConfigDict(frozen=True)

    start: float
    end: float | None  # None: to the end of the video
    x: int
    y: int
    width: int


def first_zone(*, landscape: bool) -> tuple[float, float, float]:
    """Where the logo starts: its margin and top as parts of the frame, and its width scale."""
    if landscape:
        return _MARGIN["landscape"], _LANDSCAPE[0][1], LANDSCAPE_SCALE
    return _MARGIN["portrait"], _PORTRAIT[0][1], 1.0


def logo_width(plan: ProtectionPlan, width: int, height: int) -> int:
    percent = plan.width_percent * (LANDSCAPE_SCALE if width > height else 1.0)
    return max(2, round(width * percent / 100 / 2) * 2)


def placements(plan: ProtectionPlan, width: int, height: int, duration: float) -> list[Placement]:
    """Where the logo is at every moment: no gap, and a new zone at each scene change."""
    landscape = width > height
    zones = _LANDSCAPE if landscape else _PORTRAIT
    margin = round(width * _MARGIN["landscape" if landscape else "portrait"])
    size = logo_width(plan, width, height)
    starts = [0.0]
    cuts = [s.start for s in plan.scenes] if len(plan.scenes) > 1 else []
    if not cuts:
        cuts = [i * FALLBACK_SECONDS for i in range(1, int(duration / FALLBACK_SECONDS) + 1)]
    for at in sorted(cuts):
        if at - starts[-1] >= MIN_STAY_SECONDS and duration - at >= MIN_STAY_SECONDS:
            starts.append(round(at, 3))
    found = []
    for index, start in enumerate(starts):
        side, top = zones[index % len(zones)]
        found.append(
            Placement(
                start=start,
                end=starts[index + 1] if index + 1 < len(starts) else None,
                x=margin if side == "left" else width - margin - size,
                y=round(height * top),
                width=size,
            )
        )
    return found
