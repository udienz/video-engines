"""find_facts looks every fact of a script up in one step and keeps the pages it read."""

from __future__ import annotations

import sys
import urllib.error
import urllib.parse
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "runner/scripts"
sys.path.insert(0, str(SCRIPTS))

import find_facts  # noqa: E402

TEXT = (
    "Dieng adalah dataran tinggi selebar 4-6 km.\nPada 9 Juli 2026 suhu tercatat \u22126 °C, bukan 56.5."
)


def test_one_call_searches_reads_and_keeps_every_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked: list[dict[str, str]] = []
    waits: list[int] = []

    def fetch(url: str) -> dict[str, Any]:
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        asked.append(query)
        if len(asked) == 1:
            raise urllib.error.HTTPError(url, 429, "busy", Message(), None)
        if "Dieng" in query.get("gsrsearch", ""):  # no page has exactly this title
            page = {"title": "Dieng", "fullurl": "https://id.wikipedia.org/wiki/Dieng"}
            return {"query": {"pages": [{**page, "extract": TEXT}]}}
        return {"query": {"pages": [{"title": "x", "missing": True}]}}

    html = "<title>Suhu</title><script>var a = 90</script><nav>menu</nav><p>Rekor 90 persen</p>"
    monkeypatch.setattr(find_facts.fp, "fetch_json", fetch)
    monkeypatch.setattr(find_facts.fp, "download", lambda *a, **k: (html.encode(), "text/html"))
    monkeypatch.setattr(find_facts.time, "sleep", waits.append)

    names = ["suhu Dieng", "Dieng hari ini", "kata ngawur", "https://example.org/suhu"]
    assert find_facts.main([*names, "--find", "-6,6.5,90 persen,menu"], tmp_path) == 0
    out = capsys.readouterr().out
    assert waits == [5]
    assert "== Dieng | https://id.wikipedia.org/wiki/Dieng" in out
    assert out.count("9 Juli 2026 suhu tercatat \u22126 °C") == 2  # the opening and the passage
    assert "not on this page: 6.5, 90 persen, menu" in out  # 56.5 is another number
    assert "== Dieng hari ini: the same page, Dieng" in out
    assert "== kata ngawur: no page found" in out
    assert "== Suhu | https://example.org/suhu" in out and "- …Rekor 90 persen…" in out
    assert "var a" not in out

    # A second look costs no request, and --find alone searches everything found so far.
    before = len(asked)
    find_facts.main(["suhu Dieng"], tmp_path)
    capsys.readouterr()
    find_facts.main(["--find", "9 Juli 2026,harimau"], tmp_path)
    out = capsys.readouterr().out
    assert len(asked) == before
    assert "== Dieng" in out and "== Suhu" not in out
    assert "not on any page found so far: harimau" in out
