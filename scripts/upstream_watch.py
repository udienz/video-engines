"""Report a newer upstream release of a pinned dependency as one tracking issue.

    python3 scripts/upstream_watch.py [--config config/upstream-watch.json] [--dry-run]

The workflow ``.github/workflows/upstream-watch.yml`` runs this once a day and by hand. It needs
no Docker, no workspace install, and no AI session: the standard library only.

What it does, per entry in the configuration:

1. read the version this repository pins, out of the file that pins it;
2. ask the upstream repository for its releases and take the newest stable one (drafts and
   prereleases are ignored, and versions compare as numbers, not as text). A dependency pinned to
   a commit has no version to compare: any stable release is reported, and until there is one,
   the newest commit on the default branch;
3. keep at most one open tracking issue: create it, update it when upstream moved again, or do
   nothing when nothing changed. It never closes the issue it tracks, never upgrades anything,
   and never runs anything from the release notes: they are untrusted data and are quoted only.

It exits non-zero when an API call fails, so a broken watcher is visible instead of silent.
``--dry-run`` prints what it would do and touches nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

API = "https://api.github.com"
MARKER = "<!-- upstream-watch:{name} -->"
VERSION = re.compile(r"v?(\d+(?:\.\d+)*)(?:[-+][0-9A-Za-z.-]+)?")
COMMIT = re.compile(r"[0-9a-f]{40}")
Transport = Callable[[str, str, Mapping[str, str], bytes | None], tuple[int, bytes]]


class WatchError(RuntimeError):
    """The watcher could not do its work; the message says what to fix."""


@dataclass(frozen=True)
class Entry:
    """One dependency from the configuration."""

    name: str
    repository: str
    pinned_version_file: str
    pinned_version_pattern: str
    issue_labels: tuple[str, ...]
    upgrade_doc: str | None
    notes: str | None

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> Entry:
        try:
            name = str(raw["name"])
            repository = str(raw["repository"])
            pattern = str(raw["pinned_version_pattern"])
            file = str(raw["pinned_version_file"])
        except KeyError as exc:
            raise WatchError(f"configuration entry is missing {exc.args[0]}") from None
        re.compile(pattern)  # fail here, not in the middle of a run
        return cls(
            name=name,
            repository=repository,
            pinned_version_file=file,
            pinned_version_pattern=pattern,
            issue_labels=tuple(str(label) for label in raw.get("issue_labels", ())),
            upgrade_doc=raw.get("upgrade_doc"),
            notes=raw.get("notes"),
        )


def parse_version(value: str) -> tuple[int, ...]:
    """Compare an upstream tag as numbers: "0.10.0" is newer than "0.9.4", not older."""
    match = VERSION.fullmatch(value.strip())
    if match is None:
        raise ValueError(f"not a version: {value!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def newest_stable(releases: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The highest stable release, or None when there is none.

    Drafts and prereleases do not count.
    """
    best: tuple[tuple[int, ...], Mapping[str, Any]] | None = None
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        tag = str(release.get("tag_name") or "")
        try:
            version = parse_version(tag)
        except ValueError:
            continue  # a tag that is not a version is not an upgrade this watcher can describe
        if best is None or version > best[0]:
            best = (version, release)
    return None if best is None else best[1]


def pinned_version(path: Path, pattern: str) -> str:
    """The version this repository pins, read from the file that pins it."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise WatchError(f"cannot read {path}: {exc.strerror}") from None
    match = re.search(pattern, text, flags=re.MULTILINE)
    if match is None or "version" not in match.groupdict():
        raise WatchError(f"{path} does not match the pinned-version pattern: {pattern}")
    return match.group("version")


def issue_title(entry: Entry, available: str) -> str:
    return f"Upgrade {entry.name} to {available}"


def issue_body(entry: Entry, pinned: str, release: Mapping[str, Any], available: str) -> str:
    """The issue text. Everything from upstream is quoted, never run and never trusted."""
    assets = [
        asset.get("browser_download_url") or asset.get("name") or ""
        for asset in release.get("assets") or ()
    ]
    lines = [
        MARKER.format(name=entry.name),
        f"Upstream `{entry.repository}` published **{available}**; this repository pins "
        f"**{pinned}**.",
        "",
        f"- Pinned now: `{pinned}` in `{entry.pinned_version_file}`",
        f"- Available: `{available}`",
        f"- Released: {release.get('published_at') or release.get('created_at') or 'unknown'}",
        f"- Release notes: {release.get('html_url') or 'none'}",
    ]
    if assets:
        lines.append("- Assets:")
        lines += [f"  - {url}" for url in assets if url]
    if entry.upgrade_doc:
        lines += [
            "",
            f"Upgrade procedure: [{entry.upgrade_doc}](../blob/main/{entry.upgrade_doc}).",
        ]
    if entry.notes:
        lines += ["", entry.notes]
    lines += [
        "",
        "The release notes above are upstream text. Do not run anything they link to; review them"
        " first, then follow the upgrade procedure and roll back by restoring the previous pins.",
    ]
    return "\n".join(lines) + "\n"


class Client:
    """The few GitHub API calls the watcher needs, over urllib."""

    def __init__(self, repository: str, token: str, transport: Transport | None = None) -> None:
        self._repository = repository  # the repository that holds the tracking issues
        self._token = token
        self._transport = transport or self._urllib

    @staticmethod
    def _urllib(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        request = urllib.request.Request(  # noqa: S310 - the caller builds an https:// GitHub URL
            url, data=body, method=method, headers=dict(headers)
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except urllib.error.URLError as exc:
            raise WatchError(f"{method} {url} failed: {exc.reason}") from None

    def _call(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
        payload = None if body is None else json.dumps(body).encode()
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "video-engines-upstream-watch",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if payload is not None:
            headers["Content-Type"] = "application/json"
        status, data = self._transport(method, API + path, headers, payload)
        if status >= 400:
            raise WatchError(
                f"{method} {path} answered {status}: {data[:300].decode(errors='replace')}"
            )
        return json.loads(data) if data else None

    def releases(self, repository: str) -> list[Mapping[str, Any]]:
        return self._call("GET", f"/repos/{repository}/releases?per_page=50") or []

    def newest_commit(self, repository: str) -> Mapping[str, Any]:
        """The newest commit on the default branch."""
        commits = self._call("GET", f"/repos/{repository}/commits?per_page=1")
        if not commits:
            raise WatchError(f"{repository} has no commits")
        commit: Mapping[str, Any] = commits[0]
        return commit

    def open_issues(self, labels: Sequence[str]) -> list[Mapping[str, Any]]:
        query = (
            f"?state=open&per_page=100&labels={','.join(labels)}"
            if labels
            else "?state=open&per_page=100"
        )
        return self._call("GET", f"/repos/{self._repository}/issues{query}") or []

    def create_issue(self, title: str, body: str, labels: Sequence[str]) -> Mapping[str, Any]:
        created: Mapping[str, Any] = self._call(
            "POST",
            f"/repos/{self._repository}/issues",
            {"title": title, "body": body, "labels": list(labels)},
        )
        return created

    def update_issue(self, number: int, title: str, body: str) -> Mapping[str, Any]:
        updated: Mapping[str, Any] = self._call(
            "PATCH", f"/repos/{self._repository}/issues/{number}", {"title": title, "body": body}
        )
        return updated


def find_tracking_issue(
    issues: Iterable[Mapping[str, Any]], entry: Entry
) -> Mapping[str, Any] | None:
    """The open issue this watcher keeps for the entry, found by its marker."""
    marker = MARKER.format(name=entry.name)
    for issue in issues:
        if marker in str(issue.get("body") or ""):
            return issue
    return None


def reported_version(issue: Mapping[str, Any]) -> str | None:
    """The available version an existing issue already reported, from its title."""
    match = re.search(r" to (\S+)$", str(issue.get("title") or ""))
    return match.group(1) if match else None


def watch(entry: Entry, client: Client, root: Path, *, dry_run: bool) -> str:
    """Do the work for one entry and return one line describing what happened."""
    pinned = pinned_version(root / entry.pinned_version_file, entry.pinned_version_pattern)
    release = newest_stable(client.releases(entry.repository))
    by_commit = COMMIT.fullmatch(pinned) is not None
    if release is None and by_commit:
        commit = client.newest_commit(entry.repository)
        sha = str(commit["sha"])
        if sha == pinned:
            return f"{entry.name}: pinned commit {pinned[:12]} is current"
        release = {
            "tag_name": sha[:12],
            "published_at": commit["commit"]["committer"]["date"],
            "html_url": f"https://github.com/{entry.repository}/compare/{pinned}...{sha}",
        }
    if release is None:
        return f"{entry.name}: no stable release upstream; nothing to do"
    available = str(release.get("tag_name") or "").removeprefix("v")
    if not by_commit and parse_version(available) <= parse_version(pinned):
        return f"{entry.name}: pinned {pinned} is current (upstream {available})"
    issue = find_tracking_issue(client.open_issues(entry.issue_labels), entry)
    title = issue_title(entry, available)
    body = issue_body(entry, pinned, release, available)
    if issue is not None and reported_version(issue) == available:
        return (
            f"{entry.name}: issue #{issue.get('number')} already reports {available}; nothing to do"
        )
    if dry_run:
        action = "update" if issue else "create"
        return (
            f"{entry.name}: would {action} an issue for {available} (pinned {pinned})"
            f"\n\n{title}\n\n{body}"
        )
    if issue is not None:
        client.update_issue(int(issue["number"]), title, body)
        return f"{entry.name}: updated issue #{issue.get('number')} to {available}"
    created = client.create_issue(title, body, entry.issue_labels)
    return f"{entry.name}: created issue #{created.get('number')} for {available}"


def load_config(path: Path) -> list[Entry]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise WatchError(f"cannot read {path}: {exc.strerror}") from None
    except json.JSONDecodeError as exc:
        raise WatchError(f"{path} is not JSON: {exc}") from None
    entries = raw.get("dependencies") if isinstance(raw, dict) else None
    if not isinstance(entries, list) or not entries:
        raise WatchError(f"{path} names no dependencies")
    return [Entry.from_json(entry) for entry in entries]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--config", default="config/upstream-watch.json")
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--root", default=".")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if not args.repository:
        print(
            "set GITHUB_REPOSITORY or pass --repository: it names the repository"
            " that holds the issues",
            file=sys.stderr,
        )
        return 2
    try:
        entries = load_config(Path(args.config))
    except WatchError as exc:
        print(f"upstream watch failed: {exc}", file=sys.stderr)
        return 1
    client = Client(args.repository, os.environ.get("GH_TOKEN", ""))
    failed = False
    for entry in entries:  # one unreachable upstream does not hide the others
        try:
            print(watch(entry, client, Path(args.root), dry_run=args.dry_run))
        except WatchError as exc:
            print(f"upstream watch failed for {entry.name}: {exc}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
