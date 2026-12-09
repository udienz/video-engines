"""The fingerprint of the inputs a package asks the engine to render from.

Two package revisions of one Video with the same fingerprint would produce the same render, so a
revision that only changes metadata (title, description, tags, license, flags, taxonomy, the
thumbnail) is recognizable as such. The engine records the fingerprint and reports a match; it does
not yet reuse the earlier render (that changes how an output finds its package, see the decision
record before building it).

Inputs: the workflow that will run, the language and audio language, and every verified asset by
role and content hash except the thumbnail, which the platform takes after the upload.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ve_contracts.canonical import sha256_hex

VERSION = 1
# A thumbnail is set on the platform after the video is uploaded; it never reaches a render.
NOT_RENDER_INPUT = frozenset({"thumbnail"})


def fingerprint(
    workflow_key: str, package: Mapping[str, Any], verified: Sequence[Mapping[str, Any]]
) -> str:
    """SHA-256 of the render inputs of one accepted package."""
    assets = sorted(
        (str(a.get("role") or ""), str(a["sha256"]))
        for a in verified
        if a.get("role") not in NOT_RENDER_INPUT
    )
    return sha256_hex(
        {
            "version": VERSION,
            "workflow": workflow_key,
            "language": package.get("language"),
            "audio_language": package.get("audio_language"),
            "assets": assets,
        }
    )
