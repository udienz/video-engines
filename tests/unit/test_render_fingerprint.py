"""What counts as a render input, and what does not."""

from __future__ import annotations

from typing import Any

from ve_api.render_fingerprint import fingerprint

SHA_A, SHA_B, SHA_C = "a" * 64, "b" * 64, "c" * 64
PACKAGE: dict[str, Any] = {"language": "id-ID", "audio_language": "id-ID", "title": "Judul"}
ASSETS: list[dict[str, Any]] = [
    {"asset_id": "AST-M", "role": "master", "sha256": SHA_A},
    {"asset_id": "AST-S", "role": "narration-script", "sha256": SHA_B},
]


def test_metadata_the_order_of_assets_and_the_thumbnail_do_not_change_it() -> None:
    base = fingerprint("production", PACKAGE, ASSETS)
    assert len(base) == 64
    edited = {**PACKAGE, "title": "Lain", "description": "x", "tags": ["a"], "license": "standard"}
    assert fingerprint("production", edited, ASSETS) == base
    assert fingerprint("production", PACKAGE, list(reversed(ASSETS))) == base
    thumbnail = {"asset_id": "AST-T", "role": "thumbnail", "sha256": SHA_C}
    assert fingerprint("production", PACKAGE, [*ASSETS, thumbnail]) == base
    # the asset ID is a name chosen by the editor; only role and content count
    renamed = [{**ASSETS[0], "asset_id": "AST-OTHER"}, ASSETS[1]]
    assert fingerprint("production", PACKAGE, renamed) == base


def test_any_render_input_changes_it() -> None:
    base = fingerprint("production", PACKAGE, ASSETS)
    changed = [
        fingerprint("production-master", PACKAGE, ASSETS),
        fingerprint("production", {**PACKAGE, "language": "en-US"}, ASSETS),
        fingerprint("production", {**PACKAGE, "audio_language": "en-US"}, ASSETS),
        fingerprint("production", PACKAGE, [{**ASSETS[0], "sha256": SHA_C}, ASSETS[1]]),
        fingerprint("production", PACKAGE, [{**ASSETS[0], "role": "render-bundle"}, ASSETS[1]]),
        fingerprint("production", PACKAGE, ASSETS[:1]),
        fingerprint("production", PACKAGE, [*ASSETS, {"asset_id": "X", "sha256": SHA_C}]),
    ]
    assert base not in changed and len(set(changed)) == len(changed)


def test_an_asset_without_a_role_counts() -> None:
    assert fingerprint("production", PACKAGE, [{"asset_id": "A", "sha256": SHA_A}]) != fingerprint(
        "production", PACKAGE, []
    )
