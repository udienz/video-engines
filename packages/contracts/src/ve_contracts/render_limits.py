"""How long a render may be, shared by the settings, the scheduler, and the render worker."""

import math
from collections.abc import Mapping
from typing import Any

# Longest narration when a workflow names no ``max_seconds``. The time limit of the render task
# class is meant for a video of this length.
DEFAULT_SECONDS = 600
# Highest ``max_seconds`` the render worker accepts, whatever asks for it.
CEILING_SECONDS = 3600


def render_timeout(timeout: int, spec: Mapping[str, Any]) -> int:
    """The time limit of a task, longer in proportion for a render allowed past the default.

    Rendering time follows the length of the video, so one limit for every length would stop a
    long render that is working normally.
    """
    if spec.get("task_type") != "media.render":
        return timeout
    seconds = (spec.get("parameters") or {}).get("max_seconds")
    if not isinstance(seconds, int | float) or seconds <= DEFAULT_SECONDS:
        return timeout
    return math.ceil(timeout * min(seconds, CEILING_SECONDS) / DEFAULT_SECONDS)
