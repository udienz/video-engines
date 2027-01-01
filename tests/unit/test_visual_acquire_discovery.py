"""Discovery and adaptation (Wave F, F03/F04), offline: no router, no network, no model.

The fetcher is replaced by a small mapping, so every assertion here is about what the code does
with bytes it already has: which candidates it lists, which entries it refuses, which licence it
reads, and how a preset is bounded before it may become a version.
"""

from __future__ import annotations

import io
import json
import tarfile
import zipfile

import pytest

from ve_api.visual_assets import acquisition, adaptation, discovery, fetch

LIMITS = discovery.Limits(
    max_documents=20, max_download_bytes=4 * 1024 * 1024, timeout=5.0, max_redirects=3
)


def _doc(
    body: bytes,
    *,
    url: str = "https://example.test/source",
    content_type: str = "",
    etag: str | None = '"e1"',
) -> fetch.Document:
    return fetch.Document(body=body, final_url=url, content_type=content_type, etag=etag)


def _fetcher(mapping: dict[str, fetch.Document]):
    def get(url: str, **_: object) -> fetch.Document:
        if url not in mapping:
            raise fetch.DownloadError("visual.url_unreachable", f"not mapped: {url}")
        return mapping[url]

    return get


def _zip(entries: dict[str, bytes], *, symlink: str | None = None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = 0o120777 << 16
            archive.writestr(info, b"target")
    return out.getvalue()


def _targz(entries: dict[str, bytes], *, symlink: str | None = None) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as archive:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        if symlink:
            info = tarfile.TarInfo(symlink)
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            archive.addfile(info)
    return out.getvalue()


def test_a_page_lists_its_assets_and_its_stated_licence() -> None:
    html = (
        b"<html><head><title>Kit</title></head><body>"
        b"<p>Licensed under CC BY-SA 4.0</p>"
        b'<a rel="license" href="https://creativecommons.org/licenses/by-sa/4.0/">licence</a>'
        b'<img src="/images/cover.png">'
        b'<a href="https://example.test/readme.md">readme</a>'
        b'<a href="javascript:alert(1)">no</a>'
        b"</body></html>"
    )
    mapping = {"https://example.test/kit": _doc(html, content_type="text/html; charset=utf-8")}
    record = discovery.discover(
        "https://example.test/kit", limits=LIMITS, fetch_document=_fetcher(mapping)
    )
    assert record.source["kind"] == "page"
    assert record.source["sha256"] == __import__("hashlib").sha256(html).hexdigest()
    assert record.candidates
    urls = {c.url for c in record.candidates}
    assert "https://example.test/images/cover.png" in urls
    assert "https://example.test/readme.md" in urls
    assert all(c.url.startswith("https://") for c in record.candidates)
    assert record.licenses and record.licenses[0]["id"] == "CC-BY-SA-4.0"
    assert all(c.license_id == "CC-BY-SA-4.0" for c in record.candidates)


def test_a_zip_refuses_traversal_and_symlink_but_lists_real_entries() -> None:
    archive = _zip(
        {
            "pack/styles/cut-paper/pack.json": b'{"license": "MIT", "name": "cut-paper"}',
            "../escape.txt": b"bad",
            "/abs.txt": b"bad",
        },
        symlink="link.png",
    )
    mapping = {"https://example.test/pack.zip": _doc(archive, content_type="application/zip")}
    record = discovery.discover(
        "https://example.test/pack.zip", limits=LIMITS, fetch_document=_fetcher(mapping)
    )
    assert record.source["kind"] == "archive"
    names = {c.path for c in record.candidates}
    assert "pack/styles/cut-paper/pack.json" in names
    assert "../escape.txt" not in names
    assert "/abs.txt" not in names
    codes = {r["path"]: r["code"] for r in record.refusals}
    assert codes["../escape.txt"] == "visual.archive_traversal"
    assert codes["/abs.txt"] == "visual.archive_traversal"
    assert codes["link.png"] == "visual.archive_symlink"
    assert record.dependencies and record.dependencies[0]["license_id"] == "MIT"


def test_a_tar_gz_refuses_symlink_and_reads_pack_json() -> None:
    archive = _targz(
        {"repo-main/styles/paper/pack.json": b'{"name": "paper"}', "repo-main/README.md": b"# hi"},
        symlink="repo-main/link.png",
    )
    mapping = {"https://example.test/repo.tar.gz": _doc(archive, content_type="application/gzip")}
    record = discovery.discover(
        "https://example.test/repo.tar.gz", limits=LIMITS, fetch_document=_fetcher(mapping)
    )
    assert any(c.path == "repo-main/styles/paper/pack.json" for c in record.candidates)
    assert any(r["code"] == "visual.archive_symlink" for r in record.refusals)


def test_repository_discovery_lists_blobs_without_the_archive() -> None:
    tree = {
        "sha": "tree1",
        "truncated": False,
        "tree": [
            {"type": "blob", "path": "styles/paper.png", "size": 120},
            {"type": "blob", "path": "package.json", "size": 40},
            {"type": "blob", "path": "README.md", "size": 10},
            {"type": "tree", "path": "styles"},
        ],
    }
    mapping = {
        "https://api.github.com/repos/acme/kit": _doc(
            json.dumps(
                {"default_branch": "main", "license": {"spdx_id": "MIT", "url": "u"}}
            ).encode(),
            url="https://api.github.com/repos/acme/kit",
            content_type="application/json",
        ),
        "https://api.github.com/repos/acme/kit/commits/main": _doc(
            json.dumps({"sha": "abc1234"}).encode(),
            url="https://api.github.com/repos/acme/kit/commits/main",
        ),
        "https://api.github.com/repos/acme/kit/git/trees/abc1234?recursive=1": _doc(
            json.dumps(tree).encode(),
            url="https://api.github.com/repos/acme/kit/git/trees/abc1234?recursive=1",
            content_type="application/json",
        ),
        "https://raw.githubusercontent.com/acme/kit/abc1234/package.json": _doc(
            b'{"dependencies": {"left-pad": "^1.0.0"}}',
            url="https://raw.githubusercontent.com/acme/kit/abc1234/package.json",
        ),
    }
    record = discovery.discover(
        "https://github.com/acme/kit", limits=LIMITS, fetch_document=_fetcher(mapping)
    )
    assert record.source["kind"] == "repository"
    assert record.source["ref"] == "abc1234"
    assert record.source["url"] == "https://github.com/acme/kit"
    kinds = {candidate.kind for candidate in record.candidates}
    assert kinds == {"repo-file"}
    assert any(candidate.path == "styles/paper.png" for candidate in record.candidates)
    urls = {candidate.url for candidate in record.candidates}
    assert "https://raw.githubusercontent.com/acme/kit/abc1234/styles/paper.png" in urls
    assert not any("codeload" in url for url in urls)
    assert record.licenses and record.licenses[0]["id"] == "MIT"
    assert all(c.license_id == "MIT" for c in record.candidates)
    assert any(dep["name"] == "left-pad" for dep in record.dependencies)


def test_repository_tree_refuses_oversized_and_traversing_blobs() -> None:
    tree = {
        "truncated": True,
        "tree": [
            {"type": "blob", "path": "styles/huge.png", "size": 99_999_999},
            {"type": "blob", "path": "styles/ok.png", "size": 10},
        ],
    }
    mapping = {
        "https://api.github.com/repos/acme/kit": _doc(
            json.dumps({"default_branch": "main", "license": None}).encode(),
            url="https://api.github.com/repos/acme/kit",
        ),
        "https://api.github.com/repos/acme/kit/commits/main": _doc(
            json.dumps({"sha": "abc1234"}).encode(),
            url="https://api.github.com/repos/acme/kit/commits/main",
        ),
        "https://api.github.com/repos/acme/kit/git/trees/abc1234?recursive=1": _doc(
            json.dumps(tree).encode(),
            url="https://api.github.com/repos/acme/kit/git/trees/abc1234?recursive=1",
        ),
    }
    record = discovery.discover(
        "https://github.com/acme/kit", limits=LIMITS, fetch_document=_fetcher(mapping)
    )
    codes = {refusal["code"] for refusal in record.refusals}
    assert "visual.repository_blob_too_large" in codes
    assert "visual.repo_tree_truncated" in codes
    assert [candidate.url.rsplit("/", 1)[-1] for candidate in record.candidates] == ["ok.png"]


def test_a_repository_without_a_licence_is_refused_for_reuse() -> None:
    tree = {"tree": [{"type": "blob", "path": "styles/pack.json", "size": 8}]}
    mapping = {
        "https://api.github.com/repos/acme/nolicense": _doc(
            json.dumps({"default_branch": "main", "license": None}).encode(),
            url="https://api.github.com/repos/acme/nolicense",
        ),
        "https://api.github.com/repos/acme/nolicense/commits/main": _doc(
            json.dumps({"sha": "def5678"}).encode(),
            url="https://api.github.com/repos/acme/nolicense/commits/main",
        ),
        "https://api.github.com/repos/acme/nolicense/git/trees/def5678?recursive=1": _doc(
            json.dumps(tree).encode(),
            url="https://api.github.com/repos/acme/nolicense/git/trees/def5678?recursive=1",
        ),
    }
    record = discovery.discover(
        "https://github.com/acme/nolicense", limits=LIMITS, fetch_document=_fetcher(mapping)
    )
    assert record.licenses == []
    reusable, code = discovery.reuse_verdict(record.candidates[0].license_id)
    assert not reusable and code == "visual.license_unknown"


def test_catalogue_rights_require_media_evidence() -> None:
    from ve_api.visual_assets import sources

    assert sources.source_for("https://github.com/acme/kaykit-nasa") is None
    folder = "https://smithsonian-open-access.s3.amazonaws.com/3d/" + "a" * 36
    listing = _doc(f"<Key>3d/{'a' * 36}/model.glb</Key>".encode())
    offerings = sources.browse(folder, "model", LIMITS, lambda _: listing)
    assert [item.url for item in offerings] == [f"{folder}/model.glb"]
    scene = _doc(
        b'{"models":[{"derivatives":[{"assets":[{"uri":"model.glb","license":"CC0-1.0"}]}]}]}'
    )
    accepted = discovery.discover(
        offerings[0].url,
        limits=LIMITS,
        fetch_document=_fetcher({f"{folder}/scene.svx.json": scene}),
    )
    assert accepted.candidates[0].license_id == "CC0-1.0"
    assert accepted.source["digest_scope"] == "resolved_manifest"
    package = "3d_package:" + "a" * 36
    record = "edanmdm:nmnhvz_7251582"
    api = f"https://api.si.edu/openaccess/api/v1.0/content/{record}"
    canonical = f"https://3d-api.si.edu/content/document/{package}/model.glb"
    media = {
        "id": package,
        "type": "3d_voyager",
        "content": f"https://3d-api.si.edu/voyager/{package}",
        "usage": {"access": "CC0"},
    }
    docs = {
        f"{folder}/scene.svx.json": _doc(
            json.dumps({"metas": [{"collection": {"edanRecordId": record}}]}).encode()
        ),
        canonical: _doc(b"glTF", url=canonical),
    }
    for change in ({"id": "other"}, {"usage": {"access": "restricted"}}, {}):
        rights = {"online_media": {"media": [{**media, **change}]}}
        docs[api] = _doc(json.dumps({"response": {"descriptiveNonRepeating": rights}}).encode())
        if change:
            with pytest.raises(discovery.DiscoveryError) as refused:
                discovery.discover(offerings[0].url, limits=LIMITS, fetch_document=_fetcher(docs))
            assert refused.value.code == "source.license_not_cc0"
        else:
            verified = discovery.discover(
                offerings[0].url, limits=LIMITS, fetch_document=_fetcher(docs)
            )
            assert verified.candidates[0].license_url == api
            assert canonical in str(verified.candidates[0].note)
    docs[f"{folder}/scene.svx.json"] = _doc(scene.body.replace(b"CC0-1.0", b"CC-BY-NC"))
    with pytest.raises(discovery.DiscoveryError) as refused:
        discovery.discover(offerings[0].url, limits=LIMITS, fetch_document=_fetcher(docs))
    assert refused.value.code == "source.license_not_cc0"
    metadata = _doc(b'{"objectRights":"CC0", "models":[]}')
    get = _fetcher({f"{folder}/scene.svx.json": metadata})
    for url in (
        f"{folder}/model.glb",
        f"{folder}/other.glb",
        "https://quaternius.com/packs/unverified.html",
    ):
        with pytest.raises(discovery.DiscoveryError) as refused:
            discovery.discover(url, limits=LIMITS, fetch_document=get)
        assert refused.value.code == "source.license_not_cc0"


@pytest.mark.parametrize(
    "path", ["70-meter%20Dish/70%20meter%20dish.glb", "Space%20Shuttle%20Parts/External%20tank.glb"]
)
def test_a_nasa_model_requires_release_evidence_and_pins_revision(path: str) -> None:
    root = "https://github.com/nasa/NASA-3D-Resources/blob/master/3D%20Models"
    url = f"{root}/{path}"
    sha = "a" * 40
    base = f"https://raw.githubusercontent.com/nasa/NASA-3D-Resources/{sha}"
    pages = {
        "https://api.github.com/repos/nasa/NASA-3D-Resources/commits/master": _doc(
            json.dumps({"sha": sha}).encode()
        ),
        f"{base}/README.md": _doc(b"Usage guidelines"),
    }
    with pytest.raises(discovery.DiscoveryError) as refused:
        discovery.discover(url, limits=LIMITS, fetch_document=_fetcher(pages))
    assert refused.value.code == "source.rights_unverified"
    pages[f"{base}/README.md"] = _doc(b"These assets are free and without copyright.")
    result = discovery.discover(url, limits=LIMITS, fetch_document=_fetcher(pages))
    assert result.candidates[0].license_id == "LicenseRef-NASA-3D-Public-Domain"
    assert sha in str(result.candidates[0].note)
    with pytest.raises(discovery.DiscoveryError) as unreviewed:
        discovery.discover(
            f"{root}/Hubble/Hubble.glb", limits=LIMITS, fetch_document=_fetcher(pages)
        )
    assert unreviewed.value.code == "source.rights_unverified"


def test_licence_verdict_refuses_non_commercial_and_unknown() -> None:
    assert discovery.reuse_verdict("CC0-1.0") == (True, None)
    assert discovery.reuse_verdict("MIT") == (True, None)
    assert discovery.reuse_verdict("CC-BY-NC-4.0") == (False, "visual.license_not_commercial")
    assert discovery.reuse_verdict("CC-BY-ND-4.0") == (False, "visual.license_no_derivative")
    assert discovery.reuse_verdict("LicenseRef-Sketchfab-Free-Standard") == (True, None)
    assert discovery.reuse_verdict("PROPRIETARY")[0] is False
    assert discovery.reuse_verdict(None) == (False, "visual.license_unknown")


def test_reference_hashes_pin_the_files_a_style_names() -> None:
    archive = _zip(
        {
            "styles/pack.json": b'{"texture": "paper.png", "script": "run.js"}',
            "styles/paper.png": b"PNGDATA",
            "styles/run.js": b"process.exit(1)",
        }
    )
    hashes = discovery.reference_hashes(archive, "styles/pack.json", LIMITS)
    assert [h["path"] for h in hashes] == ["styles/paper.png"]
    assert hashes[0]["sha256"] == __import__("hashlib").sha256(b"PNGDATA").hexdigest()


def _preset(**overrides):
    base = dict(
        style="cut-paper",
        parameters={"ground": "sand", "accent": "teal", "layers": 5},
        name="Cut Paper",
        description="Layered paper cards",
        license_id="MIT",
        license_url="https://opensource.org/license/mit",
        attribution="acme",
        source_url="https://github.com/acme/kit",
        source_ref="abc1234",
        source_digest="f" * 64,
    )
    base.update(overrides)
    return adaptation.preset_document(**base)


def test_a_style_preset_freezes_declared_parameters_and_bounds() -> None:
    document = _preset()
    assert document["kind"] == "visual.style-preset"
    assert document["values"]["layers"] == 5
    assert document["values"]["ground"] == "sand"
    assert set(document["parameters"]) == set(adaptation.STYLE_PARAMETERS)
    assert document["required_features"] == list(adaptation.REQUIRED_FEATURES)
    assert document["license"]["id"] == "MIT"

    with pytest.raises(adaptation.AdaptationError) as unknown:
        _preset(parameters={"made_up": 1})
    assert unknown.value.code == "visual.style.parameter_unsupported"

    with pytest.raises(adaptation.AdaptationError) as invalid:
        _preset(parameters={"layers": 99})
    assert invalid.value.code == "visual.style.parameter_invalid"


def test_a_style_preset_refuses_unclear_licence_and_reserved_marks() -> None:
    with pytest.raises(adaptation.AdaptationError) as no_licence:
        _preset(license_id=None)
    assert no_licence.value.code == "visual.license_unknown"

    with pytest.raises(adaptation.AdaptationError) as noncommercial:
        _preset(license_id="CC-BY-NC-4.0")
    assert noncommercial.value.code == "visual.license_not_commercial"

    with pytest.raises(adaptation.AdaptationError) as mark:
        _preset(name="Helvetica Neue Editorial")
    assert mark.value.code == "visual.style.reserved_mark"


def test_a_preset_swatch_is_deterministic_png() -> None:
    document = _preset()
    first = adaptation.swatch(document)
    again = adaptation.swatch(document)
    assert first[:8] == b"\x89PNG\r\n\x1a\n"
    assert first == again


def test_executable_resources_become_a_proposal_not_an_asset() -> None:
    assert adaptation.unsupported("tools/build.py") == "visual.acquire.executable_resource"
    assert adaptation.unsupported("styles/pack.json") is None
    proposal = adaptation.proposal(
        "tools/build.py", "visual.acquire.executable_resource", "no code"
    )
    assert proposal["kind"] == "development_proposal"
    assert "next_action" in proposal


def test_a_style_candidate_is_a_declared_document_not_a_picture() -> None:
    assert adaptation.is_style_candidate("styles/paper/pack.json", None)
    assert adaptation.is_style_candidate("styles/paper/README.md", None)
    assert not adaptation.is_style_candidate("styles/cover.png", "png")


def test_sketchfab_offers_a_licensed_glb_and_sends_the_token_only_to_its_download_api() -> None:
    from types import SimpleNamespace

    from ve_api.visual_assets import sources

    uid = "a" * 32
    page = f"https://sketchfab.com/3d-models/mosque-{uid}"
    api = f"{sources.SK_API}/models/{uid}"
    model = {
        "uid": uid,
        "name": "Mosque",
        "isDownloadable": True,
        "license": {"slug": "by"},
        "user": {"displayName": "Ada"},
    }
    answers = {api: _doc(json.dumps(model).encode())}
    answers[f"{api}/download"] = _doc(json.dumps({"glb": {"url": "https://m/x?s=1"}}).encode())

    found = sources.resolve(page, LIMITS, answers.__getitem__)
    assert found is not None
    assert found.files == {f"{uid}.glb": "https://m/x?s=1"}
    assert (found.license_id, found.attribution) == (
        "CC-BY-4.0",
        '"Mosque" by Ada (sketchfab.com), CC-BY-4.0',
    )
    # A newly signed file address is still the same entry.
    answers[f"{api}/download"] = _doc(json.dumps({"glb": {"url": "https://m/x?s=2"}}).encode())
    again = sources.resolve(page, LIMITS, answers.__getitem__)
    assert again is not None and again.manifest_bytes() == found.manifest_bytes()

    model["license"] = {"slug": "free-st"}
    answers[api] = _doc(json.dumps(model).encode())
    free = sources.resolve(page, LIMITS, answers.__getitem__)
    assert free is not None and (free.license_id, free.attribution) == (
        "LicenseRef-Sketchfab-Free-Standard",
        '"Mosque" by Ada (sketchfab.com), Sketchfab Free Standard',
    )
    model["tags"] = [{"name": "NoAI"}]
    answers[api] = _doc(json.dumps(model).encode())
    with pytest.raises(sources.SourceError):
        sources.resolve(page, LIMITS, answers.__getitem__)
    del model["tags"]

    model["license"] = {"slug": "by-nc"}
    answers[api] = _doc(json.dumps(model).encode())
    with pytest.raises(sources.SourceError) as refused:
        sources.resolve(page, LIMITS, answers.__getitem__)
    assert refused.value.code == "source.license_not_allowed"

    sent: list[dict[str, object]] = []
    deps = SimpleNamespace(acquire_fetch=lambda url, **kwargs: sent.append(kwargs))
    acquisition.catalog_fetch(deps)(api)
    acquisition.catalog_fetch(deps)("https://m/x?s=1")
    assert sent == [{}, {}]

    rows = [
        {"uid": "b" * 32, "name": "Points", "faceCount": 0, "archives": {"glb": {"size": 9}}},
        {"uid": uid, "name": "Mesh", "faceCount": 12, "archives": {"glb": {"size": 9}}},
        {
            "uid": "c" * 32,
            "name": "Spins",
            "faceCount": 12,
            "animationCount": 2,
            "archives": {"glb": {"size": 9}},
        },
    ]
    search = _doc(json.dumps({"results": rows}).encode())
    offers = sources.browse(page, "mosque", LIMITS, lambda _: search)
    assert {offer.title for offer in offers} == {"Mesh"}

    # A pasted model the renderer cannot draw stops at discovery, before any model step.
    model["license"] = {"slug": "cc0"}
    answers[api] = _doc(json.dumps(model).encode())
    answers["https://m/x?s=2"] = _doc(b"not a model")
    with pytest.raises(discovery.DiscoveryError) as undrawable:
        discovery.discover(page, limits=LIMITS, fetch_document=lambda u, **_: answers[u])
    assert undrawable.value.code == "pack.unreadable"
    assert "next_action" in undrawable.value.detail


def test_sketchfab_search_asks_for_the_face_limit_of_the_settings() -> None:
    from dataclasses import replace

    from ve_api.visual_assets import sources

    asked: list[str] = []

    def get(url: str) -> object:
        asked.append(url)
        return _doc(b'{"results": []}')

    sources._sk_browse("endurance", replace(LIMITS, max_source_triangles=240_000), get)
    assert asked and all("max_face_count=240000" in url for url in asked)
