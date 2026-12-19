"""The editorial documents a Video must have before its package can pass the pre-handoff gate.

A session writes its work as document versions, so this check reads Studio's own records and never
a worktree. Each requirement names where it comes from: ``auto`` when the text follows from another
document Studio already has (a storyboard follows from the scenes), ``owner`` when it carries a
decision only the owner takes (an approved deliverable, a handoff, a QA note). Nothing here writes
a decision on the owner's behalf: an automatically derived document is a copy of facts, and the
gates still judge it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

from ve_api.studio import ingest
from ve_persistence import audit

HANDOFF_FIELDS = ("handoff_id", "deliverable_id", "brand_id", "target_platforms", "revision")
REVISION = re.compile(r"\d+\.\d+(\.\d+)?")
REVIEW_ROW = re.compile(r"^\| ([^|]+?) \|", re.M)


def front_matter(body: str) -> dict[str, str]:
    """The ``key: value`` lines between the first two ``---`` lines (flat values only)."""
    lines = body.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    data: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return data
        key, sep, value = line.partition(":")
        if sep and not key.startswith((" ", "-")):
            data[key.strip()] = value.strip().strip("\"'")
    return {}


@dataclass(frozen=True)
class Requirement:
    """One document of the lifecycle, and what is wrong with it when it is not usable."""

    path: str  # below ``videos/<video_id>/``
    kind: str
    label: str
    recovery: str  # ``auto`` (derived) or ``owner`` (a decision)
    hint: str
    present: bool
    version: int | None
    problem: str | None

    def as_dict(self, video_id: str) -> dict[str, Any]:
        return {
            "path": f"videos/{video_id}/{self.path}",
            "kind": self.kind,
            "label": self.label,
            "recovery": self.recovery,
            "hint": self.hint,
            "present": self.present,
            "version": self.version,
            "problem": self.problem,
        }


@dataclass(frozen=True)
class Source:
    """The documents a requirement reads, fetched once per check."""

    video_id: str
    latest: dict[str, tuple[int, str]]

    def body(self, path: str) -> str | None:
        found = self.latest.get(path)
        return found[1] if found else None


def sources(conn: Connection, video_id: str) -> Source:
    rows = conn.execute(
        text(
            "SELECT DISTINCT ON (path) path, version, body FROM studio_document "
            "WHERE scope_type = 'video' AND scope_id = :v ORDER BY path, version DESC"
        ),
        {"v": video_id},
    ).all()
    base = f"videos/{video_id}/"
    latest = {r.path[len(base) :]: (r.version, r.body) for r in rows}
    return Source(video_id, latest)


def _rows(scenes: dict[str, Any]) -> list[dict[str, Any]]:
    found = scenes.get("scenes")
    return [s for s in found if isinstance(s, dict)] if isinstance(found, list) else []


def with_deliverable_id(body: str, deliverable_id: str) -> str:
    """Add ``deliverable_id`` to the front matter, creating the block when there is none."""
    lines = body.splitlines()
    if lines and lines[0].strip() == "---":
        for index, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                lines.insert(index, f"deliverable_id: {deliverable_id}")
                return "\n".join(lines) + "\n"
    return f"---\ndeliverable_id: {deliverable_id}\n---\n\n{body}"


def _deliverable_id_from(source: Source, video_id: str) -> str:
    """The id the deliverable already names elsewhere, else the Video id it belongs to."""
    handoff = front_matter(source.body("handoff.md") or "").get("deliverable_id")
    if handoff:
        return handoff
    try:
        scenes = json.loads(source.body("scenes.json") or "")
    except ValueError:
        scenes = None
    named = scenes.get("deliverable_id") if isinstance(scenes, dict) else None
    return named if isinstance(named, str) and named.strip() else video_id


def ensure_deliverable_id(conn: Connection, video_id: str, actor: audit.Actor) -> str | None:
    """Give a deliverable written without ``deliverable_id`` the id its own work already names.

    The identity is a fact of the Video, not an owner decision: a session that forgets the line
    should not lose its whole attempt to the gate. Returns the path when a version was written.
    """
    source = sources(conn, video_id)
    body = source.body("deliverable.md")
    if body is None or not body.strip() or front_matter(body).get("deliverable_id"):
        return None
    version = ingest.write_document(
        conn,
        video_id,
        "deliverable.md",
        with_deliverable_id(body, _deliverable_id_from(source, video_id)),
        actor,
    )
    return "deliverable.md" if version is not None else None


def storyboard(scenes: dict[str, Any], video_id: str) -> str:
    """A storyboard table derived from the scenes: who is seen, what is on screen."""
    lines = [
        f"# Storyboard — {video_id}",
        "",
        "| Scene | Yang dilihat penonton | Teks layar |",
        "|---|---|---|",
    ]
    for scene in _rows(scenes):
        assets = scene.get("assets")
        seen = (
            ", ".join(str(a) for a in assets).replace("|", "\\|")
            if isinstance(assets, list)
            else ""
        )
        screen = str(scene.get("screen_text") or "").replace("|", "\\|") or "-"
        lines.append(f"| {scene['id']} | {seen or '-'} | {screen} |")
    return "\n".join(lines) + "\n"


def _scene_problem(body: str | None) -> tuple[dict[str, Any] | None, str | None]:
    if body is None:
        return None, "berkas adegan tidak ada"
    try:
        scenes = json.loads(body)
    except ValueError:
        return None, "scenes.json bukan JSON yang sah"
    if not isinstance(scenes, dict) or not (rows := _rows(scenes)):
        return None, "scenes.json tidak memuat daftar adegan"
    if len(rows) != len(scenes["scenes"]) or any(
        not isinstance(s.get("id"), str)
        or not s["id"].strip()
        or any(char in s["id"] for char in "\r\n|")
        or not isinstance(s.get("narration"), str)
        or not s["narration"].strip()
        for s in rows
    ):
        return None, "scenes.json memuat adegan tanpa ID atau narasi yang sah"
    if len({s["id"] for s in rows}) != len(rows):
        return None, "scenes.json memuat ID adegan ganda"
    return scenes, None


def revision_of(source: Source) -> str:
    """The revision the review note is named after, from the handoff's own front matter."""
    value = front_matter(source.body("handoff.md") or "").get("revision", "")
    return value if REVISION.fullmatch(value) else "1.0"


def requirements(conn: Connection, video_id: str) -> list[Requirement]:
    """Every lifecycle document of this Video, with what is wrong with each one."""
    source = sources(conn, video_id)
    scenes, scenes_problem = _scene_problem(source.body("scenes.json"))
    deliverable_id = front_matter(source.body("deliverable.md") or "").get("deliverable_id")
    if deliverable_id and scenes and scenes.get("deliverable_id") not in (None, deliverable_id):
        scenes_problem = "deliverable_id di scenes.json tidak cocok dengan deliverable.md"
    revision = revision_of(source)
    review = f"handoffs/reviews/{video_id}-r{revision}.md"
    found: list[Requirement] = []

    def add(
        path: str, kind: str, label: str, recovery: str, hint: str, problem: str | None
    ) -> None:
        latest = source.latest.get(path)
        present = latest is not None
        if present and problem is None:
            problem = _check(
                path, source.body(path) or "", video_id, scenes, revision, deliverable_id
            )
        if not present and problem is None:
            problem = "belum ada"
        found.append(
            Requirement(
                path=path,
                kind=kind,
                label=label,
                recovery=recovery,
                hint=hint,
                present=present,
                version=latest[0] if latest else None,
                problem=problem,
            )
        )

    add(
        "VIDEO.md",
        "video_manifest",
        "Identitas Video",
        "owner",
        "Berkas VIDEO.md berisi front matter video_id, family_id, judul, dan bahasa.",
        None,
    )
    add(
        "deliverable.md",
        "deliverable",
        "Deliverable",
        "owner",
        "Deliverable menyatakan hasil yang disetujui: topik, revisi, dan audiensnya.",
        None,
    )
    add(
        "scenes.json",
        "scenes",
        "Berkas adegan",
        "owner",
        "scenes.json memuat adegan beserta naskah, aset, dan teks layarnya.",
        scenes_problem,
    )
    add(
        "storyboard.md",
        "storyboard",
        "Storyboard",
        "auto",
        "Storyboard mengikuti adegan; Studio dapat menyusunnya ulang dari scenes.json.",
        None,
    )
    add(
        "handoff.md",
        "handoff",
        "Handoff",
        "owner",
        "Front matter handoff.md menyebut handoff_id, deliverable_id, brand_id, "
        "target_platforms, dan revision.",
        None,
    )
    add(
        review,
        "qa_note",
        "Catatan QA",
        "owner",
        "Catatan QA revisi ini memuat Decision ID, Tanggal, dan QA: PASS.",
        None,
    )
    return found


def _check(
    path: str,
    body: str,
    video_id: str,
    scenes: dict[str, Any] | None,
    revision: str,
    deliverable_id: str | None,
) -> str | None:
    """Why this stored document is not usable, or ``None``."""
    if not body.strip():
        return "kosong"
    if path == "VIDEO.md":
        data = front_matter(body)
        if data.get("video_id") != video_id:
            return "front matter video_id tidak cocok dengan folder Video ini"
        if not data.get("family_id"):
            return "front matter family_id belum ada"
        if deliverable_id and data.get("deliverable_id") not in (None, deliverable_id):
            return "deliverable_id di VIDEO.md tidak cocok dengan deliverable.md"
    elif path == "deliverable.md":
        # The gate reads this document for the narration and the deliverable identity; its status
        # line is the editorial repository's convention, so an older deliverable without it is
        # usable and is not blocked here.
        data = front_matter(body)
        if not data.get("deliverable_id"):
            return "front matter deliverable_id belum ada"
    elif path == "storyboard.md":
        have = {row.strip() for row in REVIEW_ROW.findall(body)}
        missing = [s["id"] for s in _rows(scenes or {}) if s["id"] not in have]
        if missing:
            return f"storyboard belum memuat adegan: {', '.join(missing[:5])}"
    elif path == "handoff.md":
        data = front_matter(body)
        missing = [field for field in HANDOFF_FIELDS if not data.get(field)]
        if missing:
            return f"front matter handoff.md belum lengkap: {', '.join(missing)}"
        if data.get("handoff_id") != video_id:
            return "front matter handoff_id tidak cocok dengan folder Video ini"
        if deliverable_id and data["deliverable_id"] != deliverable_id:
            return "deliverable_id di handoff.md tidak cocok dengan deliverable.md"
        if not REVISION.fullmatch(data.get("revision", "")):
            return f"revisi {data.get('revision')!r} tidak valid"
    elif path.startswith("handoffs/reviews/"):
        # Two forms pass the gate: the current `- **QA:** PASS` line, and the round table an older
        # note used (`| 1 | 1.0 | 3 | PASS |`). Judging only the current form would block a Video
        # the gate accepts.
        current = re.search(r"^- \*\*QA:\*\* (PASS|FAIL)\b", body, re.M)
        rounds = re.findall(
            r"^\| \d+ \| " + re.escape(revision) + r" \| \d+ \| (PASS|FAIL)", body, re.M
        )
        # When both forms speak for this revision, a FAIL in either one stands: a stale
        # `QA: PASS` header must not override a later failing round, and the reverse.
        verdicts = [
            v for v in (current[1] if current else None, rounds[-1] if rounds else None) if v
        ]
        verdict = "FAIL" if "FAIL" in verdicts else "PASS" if verdicts else None
        if verdict != "PASS":
            return "catatan QA belum menyatakan QA: PASS"
        if not re.search(r"\*\*Decision ID:\*\* \S", body):
            return "catatan QA belum punya Decision ID"
        if not re.search(r"\*\*Tanggal:\*\* \d{4}-\d\d-\d\d", body):
            return "catatan QA belum punya Tanggal"
    return None


def missing(conn: Connection, video_id: str) -> list[Requirement]:
    """The lifecycle documents that are not usable yet, in lifecycle order."""
    return [item for item in requirements(conn, video_id) if item.problem]


def snapshot(conn: Connection, video_id: str) -> list[dict[str, Any]]:
    """The missing documents as a gate report keeps them, so a recovery can name its own cause."""
    return [item.as_dict(video_id) for item in missing(conn, video_id)]


def derive(conn: Connection, video_id: str, actor: audit.Actor) -> list[str]:
    """Write the documents that follow from what Studio already has. Returns their paths."""
    written: list[str] = []
    source = sources(conn, video_id)
    scenes, problem = _scene_problem(source.body("scenes.json"))
    if scenes is not None and problem is None:
        existing = source.body("storyboard.md")
        body = storyboard(scenes, video_id)
        if existing is not None and existing.strip():
            # Append only missing rows to the existing scene table, preserving its curated cells.
            lines = existing.splitlines()
            indexes = [i for i, line in enumerate(lines) if REVIEW_ROW.match(line)]
            have = {match.strip() for match in REVIEW_ROW.findall(existing)}
            missing = {s["id"] for s in _rows(scenes)} - have
            if not missing:
                return written
            if indexes:
                added = [
                    line
                    for line in body.splitlines()[4:]
                    if (match := REVIEW_ROW.match(line)) and match[1] in missing
                ]
                end = indexes[-1] + 1
                lines[end:end] = added
                body = "\n".join(lines) + "\n"
            else:
                body = existing.rstrip() + "\n\n" + body
        if ingest.write_document(conn, video_id, "storyboard.md", body, actor):
            written.append(f"videos/{video_id}/storyboard.md")
    return written
