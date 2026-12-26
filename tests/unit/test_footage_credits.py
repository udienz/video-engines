"""The credit text and its length rules, and the bundle hashing, without a database."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

import pytest

from ve_orchestrator import footage_credits as fc


def credit(n: int = 1, provider: str = "pexels", author: str = "Ada") -> fc.Credit:
    return fc.Credit(provider, author, "Pexels License", f"https://www.pexels.com/photo/{n}/")


def test_a_package_without_credits_keeps_its_description() -> None:
    assert fc.append_to("Hello", [], 5000) == "Hello"
    assert fc.append_to(None, [], 5000) is None


def test_the_block_follows_the_owners_text_and_names_every_picture() -> None:
    out = fc.append_to("About fractals.", [credit(1), credit(2, "pixabay", "Bo")], 5000)
    assert out is not None and out.startswith("About fractals.\n\nFootage credits\n")
    assert "Pexels (https://www.pexels.com) and Pixabay (https://pixabay.com)" in out
    assert "- Photo by Ada on Pexels (Pexels License): https://www.pexels.com/photo/1/" in out
    assert "- Photo by Bo on Pixabay" in out


def test_lines_are_dropped_from_the_end_and_counted() -> None:
    credits = [credit(n) for n in range(1, 31)]
    full = fc.append_to("x", credits, 100_000)
    assert full is not None
    limit = len(full.encode()) - 300
    out = fc.append_to("x", credits, limit)
    assert out is not None and len(out.encode()) <= limit
    assert out.startswith("x\n\nFootage credits\n")
    assert "photo/1/" in out and "photo/30/" not in out
    assert "more at the providers named above" in out


def test_the_owners_text_is_never_cut_to_make_room() -> None:
    description = "a" * 4990
    with pytest.raises(fc.CreditsError) as excinfo:
        fc.append_to(description, [credit()], 5000)
    assert excinfo.value.code == "publish.credits_too_long"


def test_the_limit_counts_bytes_not_characters() -> None:
    description = "é" * 2480  # 4960 bytes, but only 2480 characters
    with pytest.raises(fc.CreditsError):
        fc.append_to(description, [credit()], 5000)


def test_a_model_credit_states_its_attribution_without_a_stock_provider() -> None:
    model = fc.Credit(
        fc.MODEL, '"Mosque" by Ada (sketchfab.com), CC-BY-4.0', "CC-BY-4.0", "https://s.example/m"
    )
    out = fc.append_to(None, [model], 5000)
    assert out == (
        'Credits\n- 3D model "Mosque" by Ada (sketchfab.com), CC-BY-4.0: https://s.example/m'
    )
    both = fc.text([model, credit()])
    assert both.startswith("Footage credits\nPhotos from Pexels (https://www.pexels.com).")
    assert "- 3D model" in both and "- Photo by Ada" in both


def test_author_and_link_text_from_the_provider_is_cleaned() -> None:
    bad = fc.Credit("pexels", "<b>Eve</b>\nSmith", "CC0\x00", "javascript:alert(1)")
    line = fc._line(bad)
    assert "<" not in line and ">" not in line and "\n" not in line and "\x00" not in line
    assert line == "- Photo by bEve/bSmith on Pexels (CC0): https://www.pexels.com"


def test_text_is_the_full_block_for_the_approval_page() -> None:
    assert fc.text([]) == ""
    assert fc.text([credit()]).splitlines()[0] == "Footage credits"


def make_zip(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)


def test_every_file_but_the_manifest_is_hashed(tmp_path: Path) -> None:
    fc._picture_hashes.cache_clear()
    path = tmp_path / "b.zip"
    make_zip(path, {"bundle.json": b"{}", "a.png": b"AAA", "dir/b.jpg": b"BBB"})
    found = fc._picture_hashes(str(path), "x" * 64)
    assert found == {hashlib.sha256(b"AAA").hexdigest(), hashlib.sha256(b"BBB").hexdigest()}


def test_a_broken_or_oversized_bundle_is_refused(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    fc._picture_hashes.cache_clear()
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    with pytest.raises(fc.CreditsError) as excinfo:
        fc._picture_hashes(str(broken), "1" * 64)
    assert excinfo.value.code == "credits.bundle_unreadable"
    big = tmp_path / "big.zip"
    make_zip(big, {f"{n}.png": b"x" for n in range(4)})
    monkeypatch.setattr(fc, "MAX_ENTRIES", 3)
    with pytest.raises(fc.CreditsError) as excinfo:
        fc._picture_hashes(str(big), "2" * 64)
    assert excinfo.value.code == "credits.bundle_too_large"


def test_a_clip_is_credited_as_a_video_and_the_heading_names_what_is_used() -> None:
    clip = fc.Credit("pexels", "Ana", "Pexels License", "https://www.pexels.com/video/9/", True)
    only_clip = fc.text([clip])
    assert "- Video by Ana on Pexels" in only_clip and "Videos from" in only_clip
    mixed = fc.text([credit(1), clip])
    assert "Photos and videos from" in mixed
    assert "Photos from" in fc.text([credit(1)])
