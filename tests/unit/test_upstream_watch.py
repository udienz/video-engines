"""scripts/upstream_watch.py: version comparison, release selection, and one issue per dependency.

Every upstream call is answered by a fake transport, so no test reaches GitHub and no test creates
an issue. Release metadata is treated as untrusted data, which is what the issue body has to show.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "upstream_watch.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("upstream_watch", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["upstream_watch"] = module
    spec.loader.exec_module(module)
    return module


WATCH = load()
ENTRY = WATCH.Entry.from_json(
    {
        "name": "sculta",
        "repository": "wrong-nebula/sculta",
        "pinned_version_file": "pin.py",
        "pinned_version_pattern": '^VERSION = "(?P<version>[0-9][0-9A-Za-z.+-]*)"$',
        "issue_labels": ["dependencies", "area:media"],
    }
)


def release(tag: str, **extra: Any) -> dict[str, Any]:
    body = {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "html_url": f"https://github.com/wrong-nebula/sculta/releases/tag/{tag}",
        "published_at": "2026-12-17T00:00:00Z",
        "assets": [{"browser_download_url": f"https://example/{tag}/sculta.tar.gz"}],
        **extra,
    }
    return body


class FakeGitHub:
    """The GitHub API the watcher uses, answered from memory."""

    def __init__(
        self, releases: list[dict[str, Any]], issues: list[dict[str, Any]] | None = None
    ) -> None:
        self.releases = releases
        self.head: dict[str, Any] = {}
        self.issues = issues or []
        self.calls: list[tuple[str, str, bytes | None]] = []
        self.fail_with: int | None = None

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        assert url.startswith(WATCH.API)
        self.calls.append((method, url, body))
        if self.fail_with is not None:
            return self.fail_with, b'{"message": "boom"}'
        path = url[len(WATCH.API) :]
        if path.startswith("/repos/wrong-nebula/sculta/releases"):
            return 200, json.dumps(self.releases).encode()
        if path.startswith("/repos/wrong-nebula/sculta/commits"):
            return 200, json.dumps([self.head]).encode()
        if path.startswith("/repos/udienz/video-engines/issues?"):
            return 200, json.dumps(self.issues).encode()
        if method == "POST":
            created = {"number": 42, **((body and json.loads(body)) or {})}
            self.issues.append(created)
            return 201, json.dumps(created).encode()
        if method == "PATCH":
            number = int(path.rsplit("/", 1)[-1])
            for issue in self.issues:
                if issue.get("number") == number:
                    issue.update(json.loads(body or b"{}"))
                    return 200, json.dumps(issue).encode()
        return 404, b'{"message": "not found"}'


def client(fake: FakeGitHub) -> Any:
    return WATCH.Client("udienz/video-engines", "token", transport=fake)


def repository(tmp_path: Path, version: str = "0.4.7") -> Path:
    (tmp_path / "pin.py").write_text(f'VERSION = "{version}"\nPINS = {{}}\n', encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("left", "right"),
    [("0.10.0", "0.9.4"), ("1.0.0", "0.99.99"), ("0.4.10", "0.4.9"), ("2.0.0", "1.99.0")],
)
def test_versions_compare_as_numbers(left: str, right: str) -> None:
    assert WATCH.parse_version(left) > WATCH.parse_version(right)


@pytest.mark.parametrize("value", ["", "latest", "v", "0.4.x", "release-1"])
def test_a_tag_that_is_not_a_version_is_refused(value: str) -> None:
    with pytest.raises(ValueError):
        WATCH.parse_version(value)


def test_a_prerelease_tag_still_parses_but_does_not_count_as_stable() -> None:
    assert WATCH.parse_version("v0.5.0-rc1") == (0, 5, 0)
    assert WATCH.newest_stable([release("v0.5.0-rc1", prerelease=True)]) is None


def test_the_newest_stable_release_wins_over_drafts_and_prereleases() -> None:
    chosen = WATCH.newest_stable(
        [
            release("v0.4.7"),
            release("v0.5.0", draft=True),
            release("v0.6.0-rc1", prerelease=True),
            release("v0.10.0"),
            release("nightly"),
        ]
    )
    assert chosen is not None and chosen["tag_name"] == "v0.10.0"


def test_a_repository_without_a_stable_release_reports_nothing(tmp_path: Path) -> None:
    fake = FakeGitHub([release("v0.5.0", draft=True), release("v0.6.0-rc1", prerelease=True)])
    assert "no stable release" in WATCH.watch(
        ENTRY, client(fake), repository(tmp_path), dry_run=False
    )
    assert [call[0] for call in fake.calls] == ["GET"]  # it did not even look for an issue


def test_the_pinned_version_is_read_from_the_file_that_pins_it(tmp_path: Path) -> None:
    assert (
        WATCH.pinned_version(repository(tmp_path, "0.4.7") / "pin.py", ENTRY.pinned_version_pattern)
        == "0.4.7"
    )
    with pytest.raises(WATCH.WatchError):
        WATCH.pinned_version(repository(tmp_path) / "missing.py", ENTRY.pinned_version_pattern)


def test_an_up_to_date_pin_creates_and_updates_nothing(tmp_path: Path) -> None:
    fake = FakeGitHub([release("v0.4.7")])
    assert "is current" in WATCH.watch(ENTRY, client(fake), repository(tmp_path), dry_run=False)
    assert all(call[0] == "GET" for call in fake.calls)
    assert fake.issues == []


def test_a_newer_release_opens_one_tracking_issue(tmp_path: Path) -> None:
    fake = FakeGitHub([release("v0.5.0")])
    line = WATCH.watch(ENTRY, client(fake), repository(tmp_path), dry_run=False)
    assert "created issue #42" in line
    created = json.loads(fake.calls[-1][2] or b"{}")
    assert fake.calls[-1][0] == "POST"
    assert created["title"] == "Upgrade sculta to 0.5.0"
    assert created["labels"] == ["dependencies", "area:media"]
    body = created["body"]
    assert "0.4.7" in body and "0.5.0" in body
    assert "https://example/v0.5.0/sculta.tar.gz" in body
    assert "https://github.com/wrong-nebula/sculta/releases/tag/v0.5.0" in body
    assert "Do not run anything they link to" in body


def test_a_second_run_for_the_same_release_opens_no_second_issue(tmp_path: Path) -> None:
    fake = FakeGitHub([release("v0.5.0")])
    first = WATCH.watch(ENTRY, client(fake), repository(tmp_path), dry_run=False)
    second = WATCH.watch(ENTRY, client(fake), repository(tmp_path), dry_run=False)
    assert "created issue #42" in first
    assert "already reports 0.5.0" in second
    assert [call[0] for call in fake.calls].count("POST") == 1


def test_a_further_release_updates_the_same_issue(tmp_path: Path) -> None:
    fake = FakeGitHub([release("v0.5.0")])
    WATCH.watch(ENTRY, client(fake), repository(tmp_path), dry_run=False)
    fake.releases = [release("v0.6.0")]
    line = WATCH.watch(ENTRY, client(fake), repository(tmp_path), dry_run=False)
    assert "updated issue #42 to 0.6.0" in line
    assert fake.calls[-1][0] == "PATCH" and fake.calls[-1][1].endswith("/issues/42")
    assert json.loads(fake.calls[-1][2] or b"{}")["title"] == "Upgrade sculta to 0.6.0"


def test_a_pinned_commit_follows_the_newest_commit_until_there_is_a_release(tmp_path: Path) -> None:
    pinned, newer = "1" * 40, "2" * 40
    fake = FakeGitHub([])
    fake.head = {"sha": pinned, "commit": {"committer": {"date": "2026-12-17T00:00:00Z"}}}
    root = repository(tmp_path, pinned)
    assert "is current" in WATCH.watch(ENTRY, client(fake), root, dry_run=False)

    fake.head = {**fake.head, "sha": newer}
    assert "created issue #42" in WATCH.watch(ENTRY, client(fake), root, dry_run=False)
    assert fake.issues[0]["title"] == f"Upgrade sculta to {newer[:12]}"
    assert f"https://github.com/wrong-nebula/sculta/compare/{pinned}...{newer}" in str(
        fake.issues[0]["body"]
    )
    assert "already reports" in WATCH.watch(ENTRY, client(fake), root, dry_run=False)

    fake.releases = [release("v0.1.0")]
    assert "updated issue #42 to 0.1.0" in WATCH.watch(ENTRY, client(fake), root, dry_run=False)


def test_an_unrelated_issue_is_not_mistaken_for_the_tracking_issue(tmp_path: Path) -> None:
    fake = FakeGitHub(
        [release("v0.5.0")],
        [{"number": 7, "title": "Upgrade sculta to 0.5.0", "body": "someone else's issue"}],
    )
    assert "created issue" in WATCH.watch(ENTRY, client(fake), repository(tmp_path), dry_run=False)
    assert len(fake.issues) == 2


def test_a_dry_run_prints_the_issue_and_writes_nothing(tmp_path: Path) -> None:
    fake = FakeGitHub([release("v0.5.0")])
    line = WATCH.watch(ENTRY, client(fake), repository(tmp_path), dry_run=True)
    assert "would create an issue for 0.5.0" in line
    assert "Upgrade sculta to 0.5.0" in line
    assert all(call[0] == "GET" for call in fake.calls)


def test_an_api_failure_is_reported_and_stops_the_run(tmp_path: Path) -> None:
    fake = FakeGitHub([release("v0.5.0")])
    fake.fail_with = 403
    with pytest.raises(WATCH.WatchError, match="403"):
        WATCH.watch(ENTRY, client(fake), repository(tmp_path), dry_run=False)


def test_main_returns_non_zero_when_the_api_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "upstream-watch.json"
    config.write_text(
        json.dumps(
            {
                "dependencies": [
                    {
                        "name": "sculta",
                        "repository": "wrong-nebula/sculta",
                        "pinned_version_file": "pin.py",
                        "pinned_version_pattern": '^VERSION = "(?P<version>[0-9.]+)"$',
                        "issue_labels": [],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    repository(tmp_path)

    def failing(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        return 500, b'{"message": "boom"}'

    monkeypatch.setattr(WATCH.Client, "_urllib", staticmethod(failing))
    assert (
        WATCH.main(
            [
                "--config",
                str(config),
                "--repository",
                "udienz/video-engines",
                "--root",
                str(tmp_path),
            ]
        )
        == 1
    )


def test_the_shipped_configuration_watches_every_engine_at_its_pin() -> None:
    root = Path(__file__).resolve().parents[2]
    entries = WATCH.load_config(root / "config" / "upstream-watch.json")
    pins = {
        entry.name: WATCH.pinned_version(
            root / entry.pinned_version_file, entry.pinned_version_pattern
        )
        for entry in entries
    }
    assert set(pins) == {"sculta", "hullyeah", "bonedry", "clipen", "rootcause", "jolteon"}
    for name in ("sculta", "hullyeah", "bonedry", "clipen"):
        assert WATCH.parse_version(pins[name])
    for name in ("rootcause", "jolteon"):
        assert WATCH.COMMIT.fullmatch(pins[name])
