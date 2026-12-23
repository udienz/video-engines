from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_docs.py"


def load_checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_docs", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_docs"] = module
    spec.loader.exec_module(module)
    return module


check_docs = load_checker()


def write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    write(tmp_path, "README.md", "# Repo\n\n- [Docs](docs/)\n")
    write(tmp_path, "docs/README.md", "# Docs\n\n- [Guide](guide.md#first-steps)\n")
    write(tmp_path, "docs/guide.md", "# Guide\n\n## First steps\n\nText.\n")
    return tmp_path


def errors(root: Path) -> list[str]:
    return list(check_docs.check(root).errors)


def test_clean_tree_passes(repo: Path) -> None:
    assert errors(repo) == []


def test_broken_link_and_anchor_are_reported(repo: Path) -> None:
    write(repo, "docs/guide.md", "# Guide\n\n[x](missing.md) [y](README.md#nope)\n")
    found = errors(repo)
    assert any("broken link: missing.md" in e for e in found)
    assert any("missing anchor #nope" in e for e in found)
    assert any("missing anchor #first-steps" in e for e in found)
    # Archived and vendored runner pages are checked for dead links too.
    write(repo, "docs/archive/old.md", "[x](gone.md)\n")
    write(repo, "runner/notes.md", "[x](gone.md)\n")
    found = errors(repo)
    assert "docs/archive/old.md:1: broken link: gone.md" in found
    assert "runner/notes.md:1: broken link: gone.md" in found


def test_orphan_and_unreachable_island_are_reported(repo: Path) -> None:
    write(repo, "notes/a.md", "# A\n\n[b](b.md)\n")
    write(repo, "notes/b.md", "# B\n\n[a](a.md)\n")
    found = errors(repo)
    assert any(e.startswith("notes/a.md: orphan") for e in found)
    assert any(e.startswith("notes/b.md: orphan") for e in found)


def test_links_in_code_are_ignored(repo: Path) -> None:
    write(
        repo,
        "docs/guide.md",
        "# Guide\n\n## First steps\n\n`[x](nope.md)`\n\n```\n[y](nope.md)\n```\n",
    )
    assert errors(repo) == []


def test_archive_rules(repo: Path) -> None:
    write(
        repo, "docs/README.md", "# Docs\n\n- [Guide](guide.md#first-steps)\n- [Archive](archive/)\n"
    )
    write(repo, "docs/archive/README.md", "# Archive\n\n- [old](old.md)\n")
    write(repo, "docs/archive/old.md", "# Old\n\n[index](README.md)\n")
    assert errors(repo) == []

    write(repo, "docs/archive/forgotten.md", "# Forgotten\n")
    write(repo, "docs/guide.md", "# Guide\n\n## First steps\n\n[old](archive/old.md)\n")
    found = errors(repo)
    assert any("docs/archive/forgotten.md: archived document missing" in e for e in found)
    assert any("active document links to archived file" in e for e in found)


def test_github_slug() -> None:
    assert (
        check_docs.github_slug("5. Status implementasi saat ini")
        == "5-status-implementasi-saat-ini"
    )
    assert (
        check_docs.github_slug("Core principles: clustered, scalable")
        == "core-principles-clustered-scalable"
    )
    assert check_docs.github_slug("Use `make up` [now](x.md)") == "use-make-up-now"
