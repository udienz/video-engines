"""Report Python test changes for PR review; counts and matches are advisory only."""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
from collections import defaultdict
from collections.abc import Sequence
from pathlib import PurePosixPath

SHA = re.compile(r"[0-9a-f]{7,64}")


def git(*args: str) -> str:
    # Refs are validated hex, paths come from Git, and no shell is used.
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def is_test(path: str) -> bool:
    name = PurePosixPath(path).name
    return (
        path.startswith("tests/")
        and name.endswith(".py")
        and (name.startswith("test_") or name.endswith("_test.py"))
    )


def definitions(source: str) -> tuple[dict[str, str], set[str]]:
    """Names and normalized ASTs of pytest functions and methods; module marks."""
    tree = ast.parse(source)
    tests: dict[str, str] = {}
    marks: set[str] = set()

    def collect(nodes: list[ast.stmt], prefix: str = "") -> None:
        for node in nodes:
            if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                collect(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("test_"):
                    continue
                name = prefix + node.name
                node.name = "test"  # Ignore only the name, not assertions, parameters or marks.
                tests[name] = ast.dump(node, include_attributes=False)

    collect(tree.body)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "pytestmark" for target in node.targets
        ):
            for child in ast.walk(node.value):
                if isinstance(child, ast.Attribute) and ast.unparse(child) in {
                    "pytest.mark.ffmpeg",
                    "pytest.mark.maintenance",
                }:
                    marks.add(child.attr)
    return tests, marks


def test_paths(ref: str) -> set[str]:
    paths = git("ls-tree", "-r", "--name-only", "-z", ref, "--", "tests").split("\0")
    return {path for path in paths if is_test(path)}


def read_tests(ref: str, paths: set[str]) -> tuple[dict[str, str], dict[str, set[str]]]:
    found: dict[str, str] = {}
    marked: dict[str, set[str]] = {}
    for path in sorted(paths):
        tests, marks = definitions(git("show", f"{ref}:{path}"))
        found.update({f"{path}::{name}": body for name, body in tests.items()})
        if marks:
            marked[path] = marks
    return found, marked


def report(base: str, head: str) -> list[str]:
    if not SHA.fullmatch(base) or not SHA.fullmatch(head):
        raise ValueError("test impact requires two Git commit SHAs")
    base = git("merge-base", base, head).strip()
    old_paths, new_paths = test_paths(base), test_paths(head)
    changed_paths = git("diff", "--name-only", "--no-renames", "-z", base, head, "--", "tests")
    changed = {path for path in changed_paths.split("\0") if is_test(path)}
    if not changed:
        return ["No Python test module changed."]
    old, _ = read_tests(base, changed & old_paths)
    current, marks = read_tests(head, new_paths)
    new = {name: body for name, body in current.items() if name.split("::", 1)[0] in changed}
    added, removed = new.keys() - old.keys(), old.keys() - new.keys()
    modified = {name for name in new.keys() & old.keys() if new[name] != old[name]}
    lines = [
        f"Python test modules: +{len(new_paths - old_paths)} / -{len(old_paths - new_paths)}; "
        f"definitions: +{len(added)} / -{len(removed)} / {len(modified)} modified.",
        "Counts are definitions, not collected/parameterized cases or a coverage measurement.",
    ]
    for path in sorted(new_paths - old_paths):
        lines.append(f"Added module: {path}")
    for path in sorted(old_paths - new_paths):
        lines.append(f"Removed module: {path}")
    for label, names in (("Added", added), ("Removed", removed)):
        lines.extend(f"{label}: {name}" for name in sorted(names)[:50])
        if len(names) > 50:
            lines.append(f"{label}: {len(names) - 50} more (see the PR diff).")

    by_body: dict[str, list[str]] = defaultdict(list)
    for name, body in current.items():
        by_body[body].append(name)
    candidates = {
        tuple(sorted(by_body[new[name]]))
        for name in added | modified
        if len(by_body[new[name]]) > 1
    }
    for group in sorted(candidates)[:20]:
        lines.append("Possible identical test AST (review context): " + ", ".join(group[:5]))
    for path in sorted(changed & marks.keys()):
        lines.append(
            f"Module-level {', '.join(sorted(marks[path]))} marker: {path} (review scope)."
        )
    if added or removed or candidates or changed & marks.keys() or old_paths != new_paths:
        lines.append(
            "Review required: explain additions/removals, duplicates and marker scope "
            "in Test impact."
        )
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    try:
        lines = report(args.base, args.head)
    except (ValueError, SyntaxError, subprocess.CalledProcessError) as exc:
        print(
            f"::warning::Test impact unavailable ({type(exc).__name__}); review the diff manually."
        )
        return 0
    for line in lines:
        # Escape newlines in path/name details to prevent injected workflow commands.
        print(line.replace("\n", "\\n").replace("\r", "\\r"))
    if lines[-1].startswith("Review required:"):
        print("::warning::Test impact needs reviewer attention; see the step log and PR evidence.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
