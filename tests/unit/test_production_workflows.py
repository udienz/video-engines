"""The production workflows shipped in config/workflows can be published as they are."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ve_orchestrator.definitions.validation import validate_definition

WORKFLOWS = Path(__file__).resolve().parents[2] / "config" / "workflows"


@pytest.mark.parametrize(
    ("name", "roles"),
    [
        ("production-master", ["master"]),
        ("production-render", ["render-bundle", "narration-script"]),
        ("production-render-animation", ["render-bundle", "narration-script"]),
        ("production-render-3d", ["render-bundle", "narration-script"]),
    ],
)
def test_a_production_workflow_is_valid_and_reads_its_asset_role(
    name: str, roles: list[str]
) -> None:
    definition = json.loads((WORKFLOWS / f"{name}.json").read_text())
    assert validate_definition(definition) == []
    assert [i["asset"] for i in definition["instance_inputs"]] == [{"role": r} for r in roles]
    if name in {"production-render-3d", "production-render-animation"}:
        render = next(task for task in definition["tasks"] if task["id"] == "render")
        qc = next(task for task in definition["tasks"] if task["id"] == "check")
        is_animation = name == "production-render-animation"
        capability = "media.render.animation" if is_animation else "media.render.3d"
        assert render["requires"]["capabilities"] == [capability]
        assert render["parameters"]["max_seconds"] == 600
        assert (qc["parameters"]["width"], qc["parameters"]["height"]) == (
            (1080, 1920) if is_animation else (1920, 1080)
        )


@pytest.mark.parametrize("base", ["production-render-3d", "production-render"])
@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080), (1440, 810), (720, 1280)])
def test_qc_of_a_derived_workflow_judges_the_size_the_bundle_declares(
    base: str, size: tuple[int, int]
) -> None:
    from ve_api.studio import production
    from ve_worker_media.qc import QcParameters, evaluate

    payload = json.loads((WORKFLOWS / f"{base}.json").read_text())
    qc_before = next(t for t in payload["tasks"] if t["id"] == "check")["parameters"]
    needs_copy = production.qc_size_differs(payload, size)
    assert needs_copy == ((qc_before["width"], qc_before["height"]) != size or size[0] > size[1])
    derived = production.derived_definition(payload, None, "derived", size=size)
    assert derived is not None
    assert validate_definition(derived) == []
    params = next(t for t in derived["tasks"] if t["id"] == "check")["parameters"]
    assert (params["width"], params["height"], params["allow_landscape"]) == (*size, False)
    probe = {
        "format": {"duration": "5"},
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": size[0], "height": size[1]},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    }
    assert all(f["passed"] for f in evaluate(probe, QcParameters.model_validate(params)))
    swapped = {**probe, "streams": [{**probe["streams"][0], "width": size[1], "height": size[0]}]}
    assert not all(
        f["passed"] for f in evaluate(swapped, QcParameters.model_validate(params))
    )  # a wrong frame still fails


@pytest.mark.parametrize(
    ("size", "video_format", "fits"),
    [
        ((1080, 1920), "short", True),
        ((720, 1280), "short", True),
        ((1920, 1080), "short", False),
        ((1920, 1080), "long", True),
        ((1440, 810), "long", True),
        ((1080, 1920), "long", False),
    ],
)
def test_a_bundle_size_must_fit_the_orientation_of_the_video_format(
    size: tuple[int, int], video_format: str, fits: bool
) -> None:
    from ve_api.studio import production

    assert production.size_fits_format(size, video_format) is fits


def test_a_protection_workflow_keeps_the_master_dimensions_for_instagram() -> None:
    from ve_orchestrator import protection
    from ve_worker_media.qc import QcParameters, evaluate

    payload = json.loads((WORKFLOWS / "production-master.json").read_text())
    key, definition = protection.definition(protection._qc_parameters(payload))
    assert validate_definition(definition) == []
    assert key.startswith(protection.WORKFLOW_PREFIX)
    params = next(task for task in definition["tasks"] if task["id"] == "check")["parameters"]
    assert "delivery" not in params
    assert (params["width"], params["height"]) == (1080, 1920)

    # A queued workflow may still carry the old delivery hint. Neither may accept a resize.
    probe = {
        "format": {"duration": "90"},
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 720, "height": 1280},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    }
    for limits in (params, {**params, "delivery": "instagram"}):
        findings = evaluate(probe, QcParameters.model_validate(limits))
        assert {f["rule"] for f in findings if not f["passed"]} == {"media.width", "media.height"}
