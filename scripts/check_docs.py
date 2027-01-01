"""Check repository Markdown for broken links, orphans, and archive leaks.

Rules (see CLAUDE.md, "Documentation rules"):

1. Every relative link, in active, archived and runner documents, resolves to
   an existing file or directory, and every ``#anchor`` of an active document
   matches a heading in the target.
2. No orphans: every active Markdown file is reachable by following links
   from the entry points (README.md, CLAUDE.md, AGENTS.md). A link to a
   directory counts as a link to its README.md.
3. Archived documents live in docs/archive/. Active documents may link only to
   docs/archive/README.md, never to an archived file, so agents do not follow
   stale guidance. Every archived file is listed in docs/archive/README.md.

Usage: python scripts/check_docs.py [repo_root]
Exit code 1 when any rule is broken.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ENTRY_POINTS = frozenset({"README.md", "CLAUDE.md", "AGENTS.md"})
ARCHIVE_DIR = Path("docs/archive")
ARCHIVE_INDEX = ARCHIVE_DIR / "README.md"
SKIP_DIRS = frozenset(
    {".git", ".venv", "node_modules", ".mypy_cache", ".pytest_cache", ".ruff_cache"}
)
VENDORED_DIR = Path("runner")  # Runner content: links must resolve, no orphan rule.

_FENCE = re.compile(r"^\s*(```|~~~)")
_INLINE_CODE = re.compile(r"`[^`]*`")
_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)

    def add(self, message: str) -> None:
        self.errors.append(message)


def github_slug(text: str) -> str:
    """Approximate GitHub's heading anchor algorithm."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("`", "").replace("*", "").strip().lower()
    text = "".join(ch for ch in text if ch.isalnum() or ch in " -_")
    return text.replace(" ", "-")


def heading_anchors(path: Path) -> set[str]:
    anchors: set[str] = set()
    seen: Counter[str] = Counter()
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING.match(line)
        if not match:
            continue
        slug = github_slug(match.group(2))
        anchors.add(slug if seen[slug] == 0 else f"{slug}-{seen[slug]}")
        seen[slug] += 1
    return anchors


def iter_links(path: Path) -> list[tuple[int, str]]:
    links: list[tuple[int, str]] = []
    in_fence = False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in _LINK.finditer(_INLINE_CODE.sub("", line)):
            links.append((number, match.group(1)))
    return links


def markdown_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root)
        if any(part in SKIP_DIRS for part in relative.parts):
            continue
        found.append(relative)
    return found


def is_archived(relative: Path) -> bool:
    return relative.is_relative_to(ARCHIVE_DIR) and relative != ARCHIVE_INDEX


def reachable_from_entry_points(edges: dict[Path, set[Path]]) -> set[Path]:
    queue = [Path(name) for name in sorted(ENTRY_POINTS) if Path(name) in edges]
    seen = set(queue)
    while queue:
        for target in edges.get(queue.pop(), set()):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen


def check(root: Path) -> Report:
    report = Report()
    files = markdown_files(root)
    vendored = [f for f in files if f.is_relative_to(VENDORED_DIR)]
    active = [f for f in files if not is_archived(f) and f not in vendored]
    archived = [f for f in files if is_archived(f)]
    edges: dict[Path, set[Path]] = {f: set() for f in active}
    anchor_cache: dict[Path, set[str]] = {}

    for source in active:
        for line, target in iter_links(root / source):
            if _SCHEME.match(target):
                continue
            path_part, _, anchor = target.partition("#")
            if path_part:
                resolved = (root / source.parent / path_part).resolve()
            else:
                resolved = (root / source).resolve()
            try:
                relative = resolved.relative_to(root.resolve())
            except ValueError:
                report.add(f"{source}:{line}: link leaves the repository: {target}")
                continue
            if not resolved.exists():
                report.add(f"{source}:{line}: broken link: {target}")
                continue
            if resolved.is_dir():
                relative = relative / "README.md"
                resolved = resolved / "README.md"
            if is_archived(relative) and source != ARCHIVE_INDEX:
                report.add(
                    f"{source}:{line}: active document links to archived file {relative};"
                    f" link {ARCHIVE_INDEX} instead"
                )
            if relative != source and relative.suffix == ".md":
                edges[source].add(relative)
            if anchor and resolved.suffix == ".md" and resolved.exists():
                anchors = anchor_cache.setdefault(relative, heading_anchors(resolved))
                if anchor.lower() not in anchors:
                    report.add(f"{source}:{line}: missing anchor #{anchor} in {relative}")

    for source in archived + vendored:
        for line, target in iter_links(root / source):
            path_part = target.partition("#")[0]
            if _SCHEME.match(target) or not path_part:
                continue
            if not (root / source.parent / path_part).exists():
                report.add(f"{source}:{line}: broken link: {target}")

    reachable = reachable_from_entry_points(edges)
    for doc in active:
        if doc not in reachable:
            report.add(
                f"{doc}: orphan document (not reachable from {', '.join(sorted(ENTRY_POINTS))})"
            )

    archive_listed = edges.get(ARCHIVE_INDEX, set())
    for doc in archived:
        if doc not in archive_listed:
            report.add(f"{doc}: archived document missing from {ARCHIVE_INDEX}")

    check_notices(root, report)
    check_owner_host(root, report)
    return report


# Dockerfile build arguments that pin a bundled program, and the name the notices list it under.
_NOTICE_PINS = {
    "SCULTA_VERSION": "Sculta",
    "HULLYEAH_VERSION": "Hullyeah",
    "BONEDRY_VERSION": "BoneDry",
    "CLIPEN_VERSION": "Clipen",
    "ROOTCAUSE_COMMIT": "RootCause",
    "JOLTEON_COMMIT": "Jolteon",
}


def check_notices(root: Path, report: Report) -> None:
    """Every program the API image bundles must be listed in THIRD_PARTY_NOTICES.md at its pin."""
    dockerfile = root / "infrastructure/docker/python-service.Dockerfile"
    notices = root / "THIRD_PARTY_NOTICES.md"
    if not dockerfile.exists() or not notices.exists():
        return
    rows = {
        line.split("|")[1].strip(): line
        for line in notices.read_text(encoding="utf-8").splitlines()
        if line.startswith("| ") and line.count("|") >= 3
    }
    for match in re.finditer(r"^ARG (\w+)=(\S+)", dockerfile.read_text(encoding="utf-8"), re.M):
        arg, value = match.groups()
        name = _NOTICE_PINS.get(arg)
        if name is None:
            continue
        row = rows.get(name)
        if row is None:
            report.add(f"THIRD_PARTY_NOTICES.md: {name} ({arg}) is bundled but not listed")
        elif value[:12] not in row:
            report.add(f"THIRD_PARTY_NOTICES.md: {name} is listed at another version than {value}")


_OWNER_HOST = re.compile(r"udienz\.web\.id|dell-5070|10\.77\.0\.")
_PRODUCT_DIRS = ("apps", "services", "packages", "workers")


def check_owner_host(root: Path, report: Report) -> None:
    """The product code names no host of its owner; that belongs in examples/deployments/."""
    for folder in _PRODUCT_DIRS:
        for path in sorted((root / folder).rglob("*")):
            if not path.is_file() or path.suffix not in {
                ".py",
                ".ts",
                ".tsx",
                ".yaml",
                ".yml",
                ".sh",
            }:
                continue
            if "node_modules" in path.parts or "dist" in path.parts or "tests" in path.parts:
                continue
            for number, line in enumerate(
                path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1
            ):
                if _OWNER_HOST.search(line):
                    report.add(
                        f"{path.relative_to(root)}:{number}: names the owner's host; use a setting"
                    )


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent.parent
    report = check(root)
    for error in report.errors:
        print(error)
    if report.errors:
        print(f"\n{len(report.errors)} documentation problem(s) found.")
        return 1
    print("Documentation check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
