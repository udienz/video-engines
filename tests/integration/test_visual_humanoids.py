"""The people of a story: the approved characters, the owner's replacement, and the way back.

No other file covers a model with a skeleton. The import, the review and the preview go through the
same routes the dashboard uses, and the answer is read where the package step reads it.
"""

from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from test_visual_asset_work import (  # noqa: F401 - the lab fixture
    ROOT,
    Lab,
    _batch,
    _drain,
    _headers,
    _item,
    _upload,
    glb,
    lab,
)

from ve_api.visual_assets import humanoids, previews
from ve_contracts import humanoid

pytestmark = pytest.mark.integration

ASSETS = Path(__file__).resolve().parents[2] / "assets" / "humanoid"
URL = f"{ROOT}/humanoids"


def renamed(data: bytes, change: Any) -> bytes:
    """The same GLB with an edited JSON chunk: another model, as far as the registry can tell."""
    size = struct.unpack_from("<I", data, 12)[0]
    document = json.loads(data[20 : 20 + size])
    change(document)
    raw = json.dumps(document).encode()
    raw += b" " * (-len(raw) % 4)
    rest = data[20 + size :]
    return struct.pack("<4s4I", b"glTF", 2, 20 + len(raw) + len(rest), len(raw), 0x4E4F534A) + (
        raw + rest
    )


def without(*clips: str) -> Any:
    def change(document: dict[str, Any]) -> None:
        document["animations"] = [a for a in document["animations"] if a["name"] not in clips]

    return change


@pytest.fixture
def cast(lab: Lab) -> Iterator[Lab]:  # noqa: F811
    assert len(humanoids.seed(lab.deps)) == 4
    yield lab


def worker(lab: Lab, features: list[str]) -> UUID:  # noqa: F811
    with lab.engine.begin() as conn:
        node = conn.execute(
            text("INSERT INTO node (name) VALUES (:n) RETURNING id"), {"n": f"n-{uuid4().hex[:8]}"}
        ).scalar_one()
        found = conn.execute(
            text(
                "INSERT INTO worker (node_id, name, state, max_concurrency, last_heartbeat_at) "
                "VALUES (:n, 'render', 'ONLINE', 1, now()) RETURNING id"
            ),
            {"n": node},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO worker_capability (worker_id, capability, status, validated_at, "
                "details) VALUES (:w, 'media.render', 'validated', now(), CAST(:d AS jsonb))"
            ),
            {
                "w": found,
                "d": json.dumps({"renderers": ["remotion"], "renderer_features": {"remotion": features}}),
            },
        )  # fmt: skip
    return UUID(str(found))


def offered(lab: Lab) -> dict[str, Any]:  # noqa: F811
    with lab.engine.connect() as conn:
        return humanoids.offer(conn)[0]


def characters(lab: Lab) -> dict[str, dict[str, Any]]:  # noqa: F811
    answer = lab.client.get(URL)
    assert answer.status_code == 200, answer.text
    return {entry["character"]: entry for entry in answer.json()["characters"]}


def choose(lab: Lab, character: str, **body: Any) -> Any:  # noqa: F811
    return lab.client.put(f"{URL}/{character}", json=body, headers=_headers())


def imported(lab: Lab, data: bytes, name: str, **changes: Any) -> str:  # noqa: F811
    artifact = _upload(lab, data, "model/gltf-binary")
    _batch(lab, [_item(name, artifact, name=name, format="glb", category="character", **changes)])
    _drain(lab)
    with lab.engine.connect() as conn:
        return str(
            conn.execute(
                text("SELECT id FROM visual_asset_version WHERE sha256 = :s"),
                {"s": hashlib.sha256(data).hexdigest()},
            ).scalar_one()
        )


def reviewed(lab: Lab, version: str, step: str) -> None:  # noqa: F811
    answer = lab.client.post(
        f"{ROOT}/versions/{version}/{step}", json={"reason": "checked"}, headers=_headers()
    )
    assert answer.status_code == 200, answer.text


def test_a_fresh_install_offers_the_four_approved_characters(cast: Lab) -> None:
    assert humanoids.seed(cast.deps) == [], "a second start registers nothing"
    manifest = json.loads((ASSETS / "manifest.json").read_text())
    for entry in manifest["assets"]:
        data = (ASSETS / entry["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"]
        assert len(data) < 2_000_000 and 2_000 <= entry["triangles"] <= 5_000
    shown = characters(cast)
    assert {c: (e["source"], e["reason"]) for c, e in shown.items()} == dict.fromkeys(
        ("man", "woman", "boy", "girl"), ("approved", None)
    )
    assert all(e["model"]["missing"] == [] for e in shown.values())
    assert all(set(e["model"]["colours"]) == set(humanoid.SLOTS) for e in shown.values())
    # They become usable for packages once every render worker plays them.
    assert offered(cast) == {"characters": {}, "reason": "no_render_worker"}
    worker(cast, ["glb"])
    assert offered(cast)["reason"] == "render_worker_outdated"
    with cast.engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state = 'OFFLINE'"))
    worker(cast, ["glb", "humanoid-rig"])
    man = offered(cast)["characters"]["man"]
    assert man["models"][0]["sha256"] == manifest["assets"][0]["sha256"] and "reason" not in man
    # A person is never offered as a static prop.
    from ve_api.studio import visuals

    with cast.engine.connect() as conn:
        assert visuals._approved_versions(conn, "character") == []


def test_the_owner_replaces_a_character_without_a_release_and_goes_back(cast: Lab) -> None:
    worker(cast, ["humanoid-rig"])
    data = renamed((ASSETS / "humanoid-male-v1.glb").read_bytes(), without("wave"))
    version = imported(cast, data, "Pak Tani")
    refused = choose(cast, "man", choice=version)
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "visual.humanoid_not_approved"
    reviewed(cast, version, "verify-source")
    reviewed(cast, version, "approve")
    saved = choose(cast, "man", choice=version, colours={"top": "#aa3322"})
    assert saved.status_code == 200, saved.text
    man = characters(cast)["man"]
    assert man["source"] == "owner" and man["model"]["version_id"] == version
    assert man["model"]["missing"] == ["wave"] and man["colours"] == {"top": "#aa3322"}
    offer = offered(cast)["characters"]["man"]
    # The approved man stands behind it for the action the new model cannot play.
    assert [m["sha256"] == hashlib.sha256(data).hexdigest() for m in offer["models"]] == [
        True,
        False,
    ]
    assert offer["colours"] == {"top": "#aa3322"}

    reviewed(cast, version, "quarantine")
    man = characters(cast)["man"]
    assert man["reason"] == "visual.humanoid_not_approved"
    assert man["model"]["version_id"] == man["approved_version_id"]

    assert choose(cast, "man", choice="procedural").status_code == 200
    assert offered(cast)["characters"]["man"] == {
        "models": [], "colours": {}, "reason": "procedural",
    }  # fmt: skip
    assert choose(cast, "man").status_code == 200
    man = characters(cast)["man"]
    assert (man["source"], man["reason"], man["colours"]) == ("approved", None, {})


def test_what_cannot_play_a_person_is_kept_shown_and_refused(cast: Lab) -> None:
    data = renamed((ASSETS / "humanoid-girl-v1.glb").read_bytes(), without("idle"))
    version = imported(cast, data, "No idle")
    listed = {m["version_id"]: m for m in cast.client.get(URL).json()["models"]}
    assert listed[version]["refusal"] == "visual.humanoid_incompatible"
    detail = cast.client.get(f"{ROOT}/versions/{version}").json()["validations"][0]
    assert detail["result"] == "warn"
    assert detail["detail"]["humanoid"]["issue"] == "humanoid.no_idle"
    assert choose(cast, "girl", choice=version).status_code == 422
    # A model without a skeleton is an ordinary prop, not a person.
    static = imported(cast, glb(), "Well")
    assert static not in {m["version_id"] for m in cast.client.get(URL).json()["models"]}
    for body, status in (
        ({"choice": static}, 422),
        ({"choice": "someone"}, 422),
        ({"colours": {"top": "red"}}, 422),
        ({"colours": {"shoes": "#ffffff"}}, 422),
    ):
        assert choose(cast, "girl", **body).status_code == status
    managed = cast.client.put(
        "/v1/owner/managed-settings/studio.humanoid.girl",
        json={"value": static},
        headers=_headers(),
    )
    assert managed.json()["error"]["code"] == "setting.managed_elsewhere"


def test_a_stored_file_that_changed_is_refused(cast: Lab) -> None:
    man = characters(cast)["man"]["model"]
    with cast.engine.connect() as conn:
        key = conn.execute(
            text("SELECT object_key FROM artifact WHERE sha256 = :s"), {"s": man["sha256"]}
        ).scalar_one()
    path = cast.store.readable_path(key)
    path.chmod(0o644)
    path.write_bytes(path.read_bytes()[:-4] + b"\1\2\3\4")
    answer = choose(cast, "man", choice=man["version_id"])
    assert answer.json()["error"]["code"] == "visual.asset_invalid"


def test_a_preview_plays_every_clip_of_the_person(cast: Lab, tmp_path: Path) -> None:
    from ve_worker_render import bundle as render

    model = characters(cast)["boy"]["model"]
    with cast.engine.connect() as conn:
        source = previews.source_of(conn, cast.store, UUID(model["version_id"]))
    clips = previews.rig_clips(source)
    assert set(clips) == set(model["clips"])
    path = tmp_path / "bundle.zip"
    path.write_bytes(
        previews.bundle_rig(
            source, digest=model["sha256"], clips=clips, screen_text="Boy", name="Boy"
        )
    )
    public = tmp_path / "public"
    public.mkdir()
    shot = render.unpack(path, public, universal=True)["scenes"][0]["shots"][0]
    assert [m["action"] for m in shot["params"]["motions"]] == clips
