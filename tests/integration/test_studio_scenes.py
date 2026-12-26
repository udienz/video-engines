# ruff: noqa: F811  (the imported fixtures are used by name)
"""Scenes: sync from scenes.json, options from a task or an upload, choosing, locking, stale."""

from __future__ import annotations

import hashlib
import io
import json
from typing import Any

import pytest
from PIL import Image
from test_studio_handoff import SLUG, VIDEO, Flow, _doc, api, develop_files  # noqa: F401
from test_studio_owner import PREFIX, flow, owner_post  # noqa: F401

pytestmark = pytest.mark.integration

FILE = "api-hook.svg"
ASSET_PATH = f"videos/{VIDEO}/assets/{FILE}"
SVG = b"<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'/>"
SHA = hashlib.sha256(SVG).hexdigest()
MANIFEST = (
    "# Manifest\n\n| Asset ID | File | Ukuran | SHA-256 | Peran | Factuality | Scene |\n|---|---|---|---|---|---|---|\n"
    f"| AST-API-HOOK | `{FILE}` | {len(SVG)} | `{SHA}` | Nyala lilin bulat | ilustrasi | S1 |\n"
)


def png(color: str = "red", size: tuple[int, int] = (128, 96)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def files(brief: str | None = None) -> list[dict[str, str]]:
    found = develop_files()
    plan = json.loads(next(f["body"] for f in found if f["path"].endswith("scenes.json")))
    plan["scenes"][0]["assets"] = ["AST-API-HOOK"]
    if brief:
        plan["scenes"][0]["visual_brief"] = brief
    found = [f for f in found if not f["path"].endswith("scenes.json")]
    return [
        *found,
        _doc(f"videos/{VIDEO}/scenes.json", json.dumps(plan)),
        _doc(f"videos/{VIDEO}/assets/ASSET-MANIFEST.md", MANIFEST),
    ]


def start(flow: Flow, mode: str = "assisted") -> None:
    assert (
        owner_post(
            flow, "/requests", {**__import__("test_studio_handoff").BODY, "mode": mode}, key="s8"
        ).status_code
        == 201
    )
    claim = flow.claim("develop")
    flow.upload(claim, ASSET_PATH, SVG)
    entry = {"path": ASSET_PATH, "sha256": SHA, "media_type": "image/svg+xml"}
    done = flow.complete(claim, [*files(), entry])
    assert done.status_code == 200, done.text


def scenes(flow: Flow) -> list[dict[str, Any]]:
    got = flow.api.get(f"{PREFIX}/videos/{VIDEO}/scenes")
    assert got.status_code == 200, got.text
    return list(got.json()["scenes"])


def upload(flow: Flow, data: bytes) -> Any:
    return flow.api.post(
        f"{PREFIX}/videos/{VIDEO}/scenes/S1/upload",
        content=data,
        headers={"Origin": "https://lan.internal:8443", "X-CSRF-Token": "owner-csrf"},
    )


def test_a_develop_task_stores_the_scene_and_links_its_picture(flow: Flow) -> None:
    start(flow)
    (scene,) = scenes(flow)
    assert scene["scene_id"] == "S1" and scene["visual_brief"] == "Nyala lilin bulat"
    assert [a["path"] for a in scene["current"]] == [ASSET_PATH] and scene["candidates"] == []


def test_regenerate_asks_for_options_and_a_task_only_adds_them(flow: Flow) -> None:
    start(flow)
    queued = owner_post(flow, f"/videos/{VIDEO}/scenes/S1/regenerate", {"notes": "lebih terang"})
    assert queued.status_code == 201, queued.text
    assert (
        owner_post(flow, f"/videos/{VIDEO}/scenes/S1/regenerate").status_code == 409
    )  # one at a time
    claim = flow.claim("scene_visual")
    assert claim["input"]["scene_id"] == "S1" and claim["input"]["notes"] == "lebih terang"
    option = f"videos/{VIDEO}/assets/candidates/S1/a.png"
    data = png()
    flow.upload(claim, option, data)
    other = flow.complete(
        claim, [{"path": ASSET_PATH, "sha256": SHA, "media_type": "image/svg+xml"}]
    )
    assert other.status_code == 422  # a scene task writes only into its own folder
    done = flow.complete(
        claim,
        [{"path": option, "sha256": hashlib.sha256(data).hexdigest(), "media_type": "image/png"}],
    )
    assert done.status_code == 200 and done.json()["candidates"] == 1, done.text
    (scene,) = scenes(flow)
    assert [a["path"] for a in scene["current"]] == [ASSET_PATH]  # nothing was replaced
    assert [a["path"] for a in scene["candidates"]] == [option] and scene["task_open"] is False


def test_an_upload_is_reencoded_and_bad_files_are_refused(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(flow)
    assert upload(flow, SVG).status_code == 422  # an SVG can carry scripts
    assert upload(flow, b"\x89PNG\r\n\x1a\nnot really").status_code == 422
    assert upload(flow, png(size=(8, 8))).status_code == 422  # too small
    made = upload(flow, png())
    assert made.status_code == 201, made.text
    again = upload(flow, png())
    assert again.json()["asset_id"] == made.json()["asset_id"]  # the same upload is one option
    (scene,) = scenes(flow)
    assert len(scene["candidates"]) == 1 and scene["candidates"][0]["media_type"] == "image/png"
    shown = flow.api.get(f"{PREFIX}/assets/{scene['candidates'][0]['id']}/content")
    assert shown.status_code == 200 and shown.content.startswith(b"\x89PNG")
    assert (
        shown.headers["x-content-type-options"] == "nosniff"
        and "sandbox" in shown.headers["content-security-policy"]
    )

    from ve_api.studio import sculta

    def model():
        return flow.api.post(
            f"{PREFIX}/videos/{VIDEO}/scenes/S1/upload",
            content=b"a = box(1,1,1)",
            headers={
                "Origin": "https://lan.internal:8443",
                "X-CSRF-Token": "owner-csrf",
                "Content-Type": "text/x-sculta",
            },
        )

    monkeypatch.delenv("VE_SCULTA_HOME", raising=False)
    assert model().json()["error"]["code"] == "sculta.unavailable"
    monkeypatch.setattr(
        sculta, "generate", lambda *_: {"alpha.png": png("red"), "model.glb": b"mock mesh"}
    )
    option = model()
    assert option.status_code == 201, option.text
    monkeypatch.setattr(sculta, "generate", lambda *_: pytest.fail("duplicate generation"))
    assert model().json()["asset_id"] == option.json()["asset_id"]
    (updated,) = scenes(flow)
    assert len(updated["candidates"]) == 2 and updated["current"] == scene["current"]
    assert updated["candidates"][-1]["provenance"]["factuality_label"] == "konseptual"


def test_choosing_swaps_the_picture_edits_the_manifest_and_repackages_an_approved_video(
    flow: Flow,
) -> None:
    start(flow, "automatic")  # approved at once, package queued
    flow.claim("package")  # take it so no package task is open
    with flow.engine.begin() as conn:
        from sqlalchemy import text

        conn.execute(text("UPDATE studio_task SET status = 'cancelled' WHERE kind = 'package'"))
        conn.execute(text("UPDATE studio_video SET editorial_status = 'approved_for_handoff'"))
    option_id = upload(flow, png("blue")).json()["asset_id"]
    chosen = owner_post(flow, f"/videos/{VIDEO}/scenes/S1/choose", {"asset_id": option_id})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["repackage"] is True and chosen.json()["editorial_status"] == "approved"
    (scene,) = scenes(flow)
    (current,) = scene["current"]
    assert current["path"].startswith(f"videos/{VIDEO}/assets/api-hook-") and current[
        "path"
    ].endswith(".png")
    assert scene["candidates"] == []
    manifest = flow.one(
        "SELECT body FROM studio_document WHERE kind = 'asset_manifest' ORDER BY version DESC LIMIT 1"
    )
    assert (
        current["path"].rsplit("/", 1)[1] in manifest
        and current["sha256"] in manifest
        and SHA not in manifest
    )
    assert (
        flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package' AND status = 'queued'")
        == 1
    )
    assert (
        flow.one(
            f"SELECT count(*) FROM studio_asset WHERE path = '{ASSET_PATH}' AND superseded_by IS NOT NULL"
        )
        == 1
    )


def test_one_scene_of_several_is_regenerated_and_the_others_keep_their_pictures(
    flow: Flow,
) -> None:
    other_svg = SVG.replace(b"10", b"12")
    other_path = f"videos/{VIDEO}/assets/api-end.svg"
    other_sha = hashlib.sha256(other_svg).hexdigest()
    found = files()
    plan = json.loads(next(f["body"] for f in found if f["path"].endswith("scenes.json")))
    plan["scenes"].append({**plan["scenes"][0], "id": "S2", "assets": ["AST-API-END"]})
    row = (
        f"| AST-API-END | `api-end.svg` | {len(other_svg)} | `{other_sha}` | Akhir | ilustrasi "
        "| S2 |\n"
    )
    found = [f for f in found if not f["path"].endswith(("scenes.json", "ASSET-MANIFEST.md"))]
    found += [
        _doc(f"videos/{VIDEO}/scenes.json", json.dumps(plan)),
        _doc(f"videos/{VIDEO}/assets/ASSET-MANIFEST.md", MANIFEST + row),
    ]
    body = {**__import__("test_studio_handoff").BODY, "mode": "assisted"}
    assert owner_post(flow, "/requests", body, key="s9").status_code == 201
    claim = flow.claim("develop")
    for path, data, sha in ((ASSET_PATH, SVG, SHA), (other_path, other_svg, other_sha)):
        flow.upload(claim, path, data)
        found.append({"path": path, "sha256": sha, "media_type": "image/svg+xml"})
    done = flow.complete(claim, found)
    assert done.status_code == 200, done.text
    kept = scenes(flow)[1]

    assert owner_post(flow, f"/videos/{VIDEO}/scenes/S1/regenerate").status_code == 201
    visual = flow.claim("scene_visual")
    assert visual["input"]["scene_id"] == "S1"
    option = f"videos/{VIDEO}/assets/candidates/S1/a.png"
    data = png()
    flow.upload(visual, option, data)
    entry = {"path": option, "sha256": hashlib.sha256(data).hexdigest(), "media_type": "image/png"}
    assert flow.complete(visual, [entry]).status_code == 200
    (first, _) = scenes(flow)
    chosen = owner_post(
        flow, f"/videos/{VIDEO}/scenes/S1/choose", {"asset_id": first["candidates"][0]["id"]}
    )
    assert chosen.status_code == 200, chosen.text

    (first, second) = scenes(flow)
    assert first["current"][0]["path"] != ASSET_PATH
    assert second == kept  # same asset, checksum, provenance and freshness
    assert other_sha in flow.one(
        "SELECT body FROM studio_document WHERE kind = 'asset_manifest' "
        "ORDER BY version DESC LIMIT 1"
    )


def test_a_locked_picture_is_not_replaced_and_a_changed_brief_marks_it_stale(flow: Flow) -> None:
    start(flow)
    (scene,) = scenes(flow)
    current_id = scene["current"][0]["id"]
    option_id = upload(flow, png()).json()["asset_id"]
    assert owner_post(flow, f"/assets/{current_id}/lock", {"locked": True}).status_code == 200
    refused = owner_post(flow, f"/videos/{VIDEO}/scenes/S1/choose", {"asset_id": option_id})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "studio.asset_locked"
    # the brief changes in a revision; the locked picture stays and is flagged
    owner_post(
        flow,
        f"/videos/{VIDEO}/gates/script_review",
        {"decision": "request_changes", "notes": "ubah"},
    )
    claim = flow.claim("revise")
    revised = [
        f
        for f in files("Nyala lilin bulat di ruang hampa, gelap")
        if f["path"].endswith("scenes.json")
    ]
    done = flow.complete(claim, revised)
    assert done.status_code == 200, done.text
    (scene,) = scenes(flow)
    assert scene["visual_brief"].endswith("gelap") and scene["current"][0]["stale_upstream"] is True
    assert scene["current"][0]["path"] == ASSET_PATH and scene["current"][0]["locked"] is True
    owner_post(flow, f"/assets/{current_id}/lock", {"locked": False})
    owner_post(flow, f"/assets/{current_id}/lock", {"locked": True})  # locking again confirms it
    assert scenes(flow)[0]["current"][0]["stale_upstream"] is False


def test_a_git_owned_video_cannot_change(flow: Flow) -> None:
    start(flow)
    with flow.engine.begin() as conn:
        from sqlalchemy import text

        conn.execute(text("UPDATE studio_video SET owner = 'git'"))
    assert upload(flow, png()).status_code == 409
    assert owner_post(flow, f"/videos/{VIDEO}/scenes/S1/regenerate").status_code == 409


def test_a_huge_image_and_bad_task_names_are_refused(flow: Flow) -> None:
    start(flow)
    big = io.BytesIO()
    Image.new("1", (7000, 7000)).save(big, format="PNG")  # 49 million pixels, small on the wire
    assert upload(flow, big.getvalue()).status_code == 422
    owner_post(flow, f"/videos/{VIDEO}/scenes/S1/regenerate")
    claim = flow.claim("scene_visual")
    data = png()
    for name in ("a b.png", "sub/a.png", "..x.png", "notes.json", "a.svg"):
        path = f"videos/{VIDEO}/assets/candidates/S1/{name}"
        flow.upload(claim, path, data)
        entry = {
            "path": path,
            "sha256": hashlib.sha256(data).hexdigest(),
            "media_type": "image/png",
        }
        assert flow.complete(claim, [entry]).status_code == 422, name


def test_an_option_from_a_task_is_judged_by_its_bytes_not_its_label(flow: Flow) -> None:
    start(flow)
    owner_post(flow, f"/videos/{VIDEO}/scenes/S1/regenerate")
    claim = flow.claim("scene_visual")
    good, fake = png("green"), b"this is plain text, not a picture"
    entries = []
    for name, data in (("good.png", good), ("fake.png", fake)):
        path = f"videos/{VIDEO}/assets/candidates/S1/{name}"
        flow.upload(claim, path, data)
        # the runner client sends no media type of its own
        entries.append(
            {
                "path": path,
                "sha256": hashlib.sha256(data).hexdigest(),
                "media_type": "application/octet-stream",
            }
        )
    assert flow.complete(claim, entries).status_code == 200
    (scene,) = scenes(flow)
    by_name = {a["path"].rsplit("/", 1)[1]: a for a in scene["candidates"]}
    shown = flow.api.get(f"{PREFIX}/assets/{by_name['good.png']['id']}/content")
    assert shown.headers["content-type"] == "image/png"
    bad = owner_post(
        flow, f"/videos/{VIDEO}/scenes/S1/choose", {"asset_id": by_name["fake.png"]["id"]}
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "studio.upload_invalid"
    ok = owner_post(
        flow, f"/videos/{VIDEO}/scenes/S1/choose", {"asset_id": by_name["good.png"]["id"]}
    )
    assert ok.status_code == 200, ok.text
    assert scenes(flow)[0]["current"][0]["path"].endswith(".png")


def test_select_registered_visual_and_materialize_for_packaging(flow: Flow, monkeypatch) -> None:
    from sqlalchemy import text

    from ve_api.studio import materialize, scene_owner, workflow
    from ve_orchestrator.execution.transitions import utcnow

    start(flow)
    (scene,) = scenes(flow)
    current = scene["current"][0]["id"]
    headers = {"Origin": "https://lan.internal:8443", "X-CSRF-Token": "owner-csrf"}
    url = f"{PREFIX}/videos/{VIDEO}/scenes/S1"
    data = b"validated model fixture"
    digest = hashlib.sha256(data).hexdigest()
    selected = {"asset_id": current, "template": "model_showcase@1", "models": [digest]}
    monkeypatch.setenv("VE_STUDIO_3D_SELECTION", "0")
    denied = flow.api.post(f"{url}/visual", json=selected, headers=headers)
    assert denied.json()["error"]["code"] == "model.disabled"
    monkeypatch.delenv("VE_STUDIO_3D_SELECTION")
    denied = flow.api.post(f"{url}/visual", json=selected, headers=headers)
    assert denied.json()["error"]["code"] == "model.missing"
    monkeypatch.setattr(scene_owner, "validate_model", lambda _: 1)
    made = flow.api.post(
        f"{url}/upload", content=data, headers={**headers, "Content-Type": "model/gltf-binary"}
    )
    assert made.status_code == 201, made.text
    extra_picture = upload(flow, png("blue")).json()["asset_id"]
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_asset SET candidate_of = NULL WHERE id = :id"),
            {"id": extra_picture},
        )
    refused = flow.api.post(f"{url}/visual", json=selected, headers=headers)
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.visual_multi_image"
    assert "exactly one active picture" in refused.json()["error"]["message"]
    assert {picture["id"] for picture in scenes(flow)[0]["current"]} == {current, extra_picture}
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_asset SET candidate_of = :parent WHERE id = :id"),
            {"id": extra_picture, "parent": current},
        )
    saved = flow.api.post(f"{url}/visual", json=selected, headers=headers)
    assert saved.status_code == 200, saved.text
    with flow.engine.begin() as conn:
        task = workflow.enqueue_package(conn, VIDEO, utcnow())
        files = {f.path: f for f in materialize.build_manifest(conn, task)}
        assert files[f".studio/models/{digest}.glb"].sha256 == digest
        # Without a render worker that plays rigged models, the package is told to keep its figures.
        task_file = files[".studio/task.json"].body
        assert task_file is not None
        assert json.loads(task_file)["humanoids"] == {
            "characters": {},
            "reason": "no_render_worker",
        }
        selection = files[".studio/scene-visuals.json"].body
        assert selection is not None and json.loads(selection)["S1"]["models"] == [digest]
        conn.execute(text("UPDATE studio_task SET status='failed' WHERE task_id=:id"), {"id": task})
    # Import through the operator path without uploading a per-scene candidate.
    import os
    from pathlib import Path

    from ve_api.studio.register_curated_model import register
    from ve_contracts.curated_models import credit_for

    state = flow.api.app.state
    rock = Path(__file__).resolve().parents[2] / "assets/3d-library/rock_09_1k.glb"
    stored = register(state, "polyhaven-rock-09-1k", rock)
    assert stored["triangles"] == 12416
    assert register(state, "polyhaven-rock-09-1k", rock) == stored
    listing = flow.api.get(f"{PREFIX}/videos/{VIDEO}/scenes").json()
    assert listing["models"][stored["sha256"]]["id"] == stored["id"]
    assert listing["templates"]["model_showcase@1"]["model_count"] == 1
    assert listing["templates"]["scale_comparison@1"]["model_count"] == 2
    preview = f"{PREFIX}/videos/{VIDEO}/models/{stored['sha256']}"
    fetched = flow.api.get(preview)
    assert fetched.status_code == 200
    assert fetched.headers["cache-control"] == "private, no-store"
    assert hashlib.sha256(fetched.content).hexdigest() == stored["sha256"]
    assert flow.api.get(preview.replace(stored["sha256"], "a" * 64)).status_code == 404
    cookie = flow.api.cookies.get("ve_owner_session")
    flow.api.cookies.delete("ve_owner_session", domain="lan.internal", path="/")
    assert flow.api.get(preview).status_code == 401
    flow.api.cookies.set("ve_owner_session", cookie, domain="lan.internal", path="/")
    curated = {**selected, "models": [stored["sha256"]]}
    assert flow.api.post(f"{url}/visual", json=curated, headers=headers).status_code == 200
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_task SET status='failed' WHERE kind='package'"))
    if globe := os.environ.get("VE_TEST_BLUE_MARBLE_GLB"):
        earth = register(state, "earth-blue-marble-2004-01-4k", Path(globe))
        assert earth["triangles"] == 2208
        assert credit_for([earth["sha256"]]) == "Blue Marble: NASA Earth Observatory"
        curated["models"] = [earth["sha256"]]
        blocked = flow.api.post(f"{url}/visual", json=curated, headers=headers)
        assert blocked.json()["error"]["code"] == "model.rights_confirmation_required"
        allowed = flow.api.post(
            f"{url}/visual", json={**curated, "factual_use_confirmed": True}, headers=headers
        )
        assert allowed.status_code == 200, allowed.text
        with flow.engine.begin() as conn:
            conn.execute(text("UPDATE studio_task SET status='failed' WHERE kind='package'"))
    reset = flow.api.post(f"{url}/visual", json={"asset_id": current}, headers=headers)
    assert reset.status_code == 200, reset.text
    (scene,) = scenes(flow)
    assert scene["visual"] is None and scene["current"][0]["id"] == current
