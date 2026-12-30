"""Editorial packages from outside: an agent sends finished documents, Studio produces them.

The documents go through the same checks as a Studio session's own (``runner/scripts/
studio_check.py``, run as a bounded subprocess) and the same code that finishes a develop task
(``ingest.ingest_files`` and ``workflow.after_develop``), in one transaction. The develop task is
created already claimed by ``external:<name>``, so no runner can pick it up and no AI session runs.
Preflight runs that very transaction and rolls it back.

A refused submission stores nothing and leaves its idempotency key free. Everything in a
submission is untrusted: no address in it is opened, and only the documents listed in
``DOCUMENTS`` are accepted. Pictures are uploaded before the package (``external_pictures``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError

from ve_api.studio import external_pictures, ingest, profiles, queue, requests, workflow
from ve_api.studio.credentials import StudioCaller
from ve_api.studio.editorial import front_matter
from ve_api.studio.models import RequestOutcome
from ve_api.studio.preflight import VisualPlan, inspect_request, preset_defaults
from ve_api.visual_assets.skills import SkillMeta
from ve_artifacts import ArtifactStore, StorageError
from ve_contracts.models import EditorialSubmissionV1, StudioCompleteFile, StudioRequestV1
from ve_contracts.visual_requirements import VisualRequirementsV1
from ve_orchestrator import app_settings, artifacts
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import ConflictError, UnavailableError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_shared.errors import VideoEnginesError
from ve_shared.tokens import hash_token

log = logging.getLogger("ve_api.studio.external")

SCOPE = "editorial_submit"
CHECK_SECONDS = 60
CHECK_SLOTS = 2
MAX_PROBLEMS = 100
MAX_MESSAGE = 500
_slots = threading.BoundedSemaphore(CHECK_SLOTS)

_NAME = r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
_VIDEO = r"videos/[a-z0-9][a-z0-9_-]{0,127}/"
_FAMILY = r"families/[a-z0-9][a-z0-9_-]{0,127}/"


@dataclass(frozen=True)
class Document:
    """One kind of document a submission may hold."""

    path: str
    pattern: re.Pattern[str]
    required: bool
    about: str

    @property
    def media_type(self) -> str:
        return "application/json" if self.path.endswith(".json") else "text/markdown"


def _document(path: str, pattern: str, required: bool, about: str) -> Document:
    return Document(path, re.compile(pattern), required, about)


DOCUMENTS = (
    _document(
        "topics/<topic_id>-<slug>.md",
        rf"topics/{_NAME}\.md",
        True,
        "The Topic with its scope and taxonomy",
    ),
    _document(
        "families/<family_slug>/FAMILY.md",
        rf"{_FAMILY}FAMILY\.md",
        True,
        "The Family: a new family_id, the slug, the title, and the topic_id",
    ),
    _document(
        "videos/<video_id>/VIDEO.md",
        rf"{_VIDEO}VIDEO\.md",
        True,
        "The identity of the Video; video_revision is 1",
    ),
    _document(
        "videos/<video_id>/deliverable.md",
        rf"{_VIDEO}deliverable\.md",
        True,
        "The script with every narration, and one source per claim",
    ),
    _document(
        "videos/<video_id>/scenes.json",
        rf"{_VIDEO}scenes\.json",
        True,
        "The scenes and the publication text",
    ),
    _document(
        "videos/<video_id>/storyboard.json",
        rf"{_VIDEO}storyboard\.json",
        True,
        "The narration of each scene, in scene order",
    ),
    _document(
        "videos/<video_id>/handoff.md",
        rf"{_VIDEO}handoff\.md",
        True,
        "The handoff decision and the target platforms",
    ),
    _document(
        "videos/<video_id>/handoffs/reviews/<video_id>-r<revision>.md",
        rf"{_VIDEO}handoffs/reviews/{_NAME}\.md",
        True,
        "The sender's own QA note. It is a statement by the sender, not an independent review",
    ),
    _document(
        "videos/<video_id>/storyboard.md",
        rf"{_VIDEO}storyboard\.md",
        True,
        "The storyboard as a table for people",
    ),
    _document(
        "videos/<video_id>/visual-requirements.json",
        rf"{_VIDEO}visual-requirements\.json",
        False,
        "The objects the scenes need, matched against the visual library",
    ),
    _document(
        "families/<family_slug>/lexicon.json",
        rf"{_FAMILY}lexicon\.json",
        False,
        "Pronunciation of names for the voice",
    ),
    _document(
        "families/<family_slug>/research/<name>.md",
        rf"{_FAMILY}research/{_NAME}\.md",
        False,
        "Research notes of the Family",
    ),
    _document(
        "research/<name>.md",
        rf"research/(?:[a-z0-9-]{{1,64}}/)?{_NAME}\.md",
        False,
        "Research notes of the Topic",
    ),
    _document("concepts/<name>.md", rf"concepts/{_NAME}\.md", False, "An editorial concept"),
    _document(
        "story-treatments/<name>.md",
        rf"story-treatments/{_NAME}\.md",
        False,
        "A story treatment",
    ),
)
# The folders ``video_manifest.validate`` expects; a submission carries files, not empty folders.
_VIDEO_DIRS = ("assets", "metadata", "handoffs/reviews", "handoffs/intake")
_FAMILY_DIRS = ("research", "references", "assets")

Problem = dict[str, str]


def problem(code: str, message: str, path: str | None = None, name: str | None = None) -> Problem:
    found = {"code": code, "message": message[:MAX_MESSAGE]}
    if path is not None:
        found["path"] = path
    if name is not None:
        found["field"] = name
    return found


def of_error(exc: VideoEnginesError) -> Problem:
    return problem(exc.code, exc.message)


def invalid(problems: list[Problem]) -> UnprocessableError:
    first = problems[0]
    where = first.get("path") or first.get("field")
    more = f" (+{len(problems) - 1} more)" if len(problems) > 1 else ""
    return UnprocessableError(
        f"{f'{where}: ' if where else ''}{first['message']}{more}",
        code="studio.submission_invalid",
        details={"problems": problems[:MAX_PROBLEMS]},
    )


# --- reading a submission -----------------------------------------------------------------------


def _storable(value: Any) -> bool:
    """Whether PostgreSQL can keep the value: no NUL, no lone surrogate, no NaN."""
    if isinstance(value, str):
        return "\x00" not in value and not re.search(r"[\ud800-\udfff]", value)
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_storable(k) and _storable(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_storable(v) for v in value)
    return True


def parse(raw: bytes) -> tuple[EditorialSubmissionV1 | None, list[Problem]]:
    """The envelope, or why it is not one. A message never repeats the value that was sent."""
    try:
        submission = EditorialSubmissionV1.model_validate_json(raw)
        storable = _storable(submission.model_dump())
    except ValidationError as exc:
        return None, [
            problem(
                f"schema.{err['type']}",
                str(err["msg"]),
                name=".".join(str(part) for part in err["loc"]) or None,
            )
            for err in exc.errors(include_url=False, include_input=False)[:MAX_PROBLEMS]
        ]
    except RecursionError:
        return None, [problem("schema.too_deep", "The document is nested too deeply")]
    if not storable:
        return None, [
            problem("schema.text_invalid", "Text holds a NUL, an unpaired surrogate, or NaN")
        ]
    return submission, []


def digest(submission: EditorialSubmissionV1) -> str:
    """SHA-256 of the whole submission. The order of files and of JSON keys does not change it."""
    payload = submission.model_dump(exclude_none=True)
    payload["files"] = sorted(payload["files"], key=lambda item: item["path"])
    return hash_token(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    )


@dataclass
class Package:
    """A submission after its files were checked one by one."""

    files: dict[str, str]  # path to body
    pictures: list[external_pictures.Placed] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    video: dict[str, str] = field(default_factory=dict)
    family: dict[str, str] = field(default_factory=dict)

    @property
    def video_id(self) -> str:
        return self.video.get("video_id", "")

    @property
    def slug(self) -> str:
        return self.family.get("family_slug", "")

    @property
    def title(self) -> str:
        return self.family.get("title", "")

    def body(self, name: str) -> str | None:
        return self.files.get(f"videos/{self.video_id}/{name}")

    def entries(self) -> list[StudioCompleteFile]:
        """What Studio stores: every document, then every picture."""
        documents = [
            StudioCompleteFile(
                path=path,
                sha256=hashlib.sha256(body.encode()).hexdigest(),
                media_type="application/json" if path.endswith(".json") else "text/markdown",
                body=body,
            )
            for path, body in self.files.items()
        ]
        return [*documents, *(picture.entry() for picture in self.pictures)]


def unpack(submission: EditorialSubmissionV1) -> Package:
    package = Package({entry.path: entry.body for entry in submission.files})
    found = package.problems
    kinds: dict[str, list[str]] = {}
    seen: set[str] = set()
    for entry in submission.files:
        path = entry.path
        if path in seen:
            found.append(problem("studio.path_invalid", "The path appears twice", path))
            continue
        seen.add(path)
        kind = next((d for d in DOCUMENTS if d.pattern.fullmatch(path)), None)
        if kind is None:
            found.append(
                problem(
                    "studio.path_not_accepted",
                    "A submission cannot hold this path; see documents in the capabilities",
                    path,
                )
            )
            continue
        kinds.setdefault(kind.path, []).append(path)
        if entry.media_type != kind.media_type:
            found.append(
                problem(
                    "studio.media_type_invalid",
                    f"media_type must be {kind.media_type}",
                    path,
                    "media_type",
                )
            )
        if hashlib.sha256(entry.body.encode()).hexdigest() != entry.sha256:
            found.append(
                problem(
                    "studio.document_sha_mismatch",
                    "sha256 is not the SHA-256 of the UTF-8 bytes of body",
                    path,
                    "sha256",
                )
            )
    for document in DOCUMENTS:
        paths = kinds.get(document.path, [])
        if document.required and not paths:
            found.append(
                problem("studio.document_missing", f"{document.about} is missing", document.path)
            )
        elif document.required and len(paths) > 1:
            found.append(
                problem(
                    "studio.document_repeated", "A submission holds exactly one of these", paths[1]
                )
            )
    for path, body in package.files.items():
        if path.endswith("/VIDEO.md"):
            package.video = front_matter(body)
        elif path.endswith("/FAMILY.md"):
            package.family = front_matter(body)
    if not found:
        found += _folders(package)
    return package


def _folders(package: Package) -> list[Problem]:
    """The Video and Family folders carry the names their manifests give."""
    found = []
    if not workflow.VIDEO_ID.fullmatch(package.video_id):
        found.append(
            problem(
                "studio.identity_invalid",
                "video_id must be <family_slug>_<language>_<short|long>_<edition>",
                "VIDEO.md",
                "video_id",
            )
        )
    if not package.title:
        found.append(problem("studio.title_missing", "title is missing", "FAMILY.md", "title"))
    for path in package.files:
        top, _, rest = path.partition("/")
        wanted = {"videos": package.video_id, "families": package.slug}.get(top)
        if wanted is not None and rest.partition("/")[0] != wanted:
            found.append(
                problem(
                    "studio.identity_invalid", f"The folder must be {top}/{wanted or '?'}/", path
                )
            )
    return found


# --- agreement with the request -----------------------------------------------------------------


@dataclass(frozen=True)
class Context:
    """What the server knows when a submission arrives."""

    engine: Engine
    store: ArtifactStore
    storage: StorageSettings
    checker: Path
    availability: Callable[[Connection], dict[str, bool]]
    skills: Callable[[Connection], list[SkillMeta]]


@dataclass(frozen=True)
class Planned:
    plan: VisualPlan
    brand_id: str
    body: StudioRequestV1  # with the profile's settings merged in
    video_format: str  # "short" or "long", from the preset
    limit_seconds: int  # the longest narration the render accepts


def plan(conn: Connection, ctx: Context, submission: EditorialSubmissionV1) -> Planned:
    """The visual plan the request leads to: the same resolution ``create_request`` makes."""
    body = submission.request
    if submission.profile_key:
        body, _profile = profiles.apply_to_request(conn, body, submission.profile_key)
    defaults = preset_defaults(conn, body)
    found = inspect_request(
        defaults,
        body,
        requests.AGENT_MODE,
        **ctx.availability(conn),
        skills=ctx.skills(conn),
        locale="en",
    )
    if found.blockers:
        raise UnprocessableError(" ".join(found.blockers), code="studio.visual_conflict")
    brand = conn.execute(
        text("SELECT brand_id FROM studio_preset WHERE preset_key = :p"), {"p": body.preset_key}
    ).scalar_one()
    video_format = defaults["_format"]
    limit = app_settings.render_limit_seconds(conn, video_format)
    return Planned(found, brand, body, video_format, limit)


def _same_language(wanted: str, written: str) -> bool:
    """``id`` accepts ``id-ID``; a request that names a region gets exactly that region."""
    wanted, written = wanted.casefold(), written.casefold()
    return written == wanted or ("-" not in wanted and written.split("-")[0] == wanted)


def disagreements(package: Package, planned: Planned) -> list[Problem]:
    """Where the documents say something else than the request and its preset."""
    found: list[Problem] = []
    folder = f"videos/{package.video_id}"

    def expect(path: str, name: str, written: object, wanted: object, ok: bool) -> None:
        if not ok:
            found.append(
                problem(
                    "studio.request_mismatch",
                    f"{name} is {str(written)[:80]!r}; this request needs {wanted!r}",
                    path,
                    name,
                )
            )

    video, wanted = package.video, planned.plan
    written = video.get("language", "")
    manifest = f"{folder}/VIDEO.md"
    kind = planned.video_format
    expect(manifest, "format", video.get("format"), kind, video.get("format") == kind)
    named = package.video_id.split("_")[-2]
    expect(manifest, "video_id", package.video_id, f"..._{kind}_<edition>", named == kind)
    expect(manifest, "language", written, wanted.language, _same_language(wanted.language, written))
    revision = video.get("video_revision", "1")
    expect(manifest, "video_revision", revision, "1", revision == "1")
    try:
        scenes = json.loads(package.body("scenes.json") or "")
    except (ValueError, RecursionError):
        scenes = None
    if isinstance(scenes, dict):  # anything else is reported by the shared check
        for name in ("width", "height", "fps"):
            value = scenes.get(name)
            expect(f"{folder}/scenes.json", name, value, getattr(wanted, name),
                   value == getattr(wanted, name))  # fmt: skip
        value = scenes.get("language")
        expect(f"{folder}/scenes.json", "language", value, written, value == written)
    for path, body in package.files.items():
        if path.startswith("topics/") or path in (f"{folder}/handoff.md",
                                                  f"{folder}/deliverable.md"):  # fmt: skip
            brand = front_matter(body).get("brand_id")
            expect(path, "brand_id", brand, planned.brand_id, brand == planned.brand_id)
    needs = package.body("visual-requirements.json")
    if needs is not None:
        try:
            VisualRequirementsV1.model_validate_json(needs)
        except ValidationError as exc:
            found += [
                problem(
                    f"schema.{err['type']}",
                    str(err["msg"]),
                    f"{folder}/visual-requirements.json",
                    ".".join(str(part) for part in err["loc"]) or None,
                )
                for err in exc.errors(include_url=False, include_input=False)[:20]
            ]
    return found


def add_pictures(
    ctx: Context,
    conn: Connection,
    submission: EditorialSubmissionV1,
    package: Package,
    planned: Planned,
) -> list[Problem]:
    """Put the uploaded pictures into the package, so every later step sees them as its own."""
    if submission.pictures is None:
        return []
    if planned.plan.style not in ("auto", "full-3d"):
        return [
            problem(
                "studio.picture_style",
                f"The style {planned.plan.style} takes no uploaded pictures; use auto or full-3d",
                name="request.overrides.visual_style",
            )
        ]
    folder = f"videos/{package.video_id}"
    placement, problems = external_pictures.place(
        conn,
        ctx.store,
        ctx.storage,
        submission.pictures,
        package.video_id,
        package.files[f"{folder}/scenes.json"],
    )
    if placement is not None:
        package.files[f"{folder}/scenes.json"] = placement.scenes
        package.files[f"{folder}/assets/ASSET-MANIFEST.md"] = placement.manifest
        package.pictures = placement.pictures
    return [problem(code, message, name=name) for code, message, name in problems]


# --- the shared check ---------------------------------------------------------------------------


def shared_check(
    ctx: Context, package: Package, planned: Planned
) -> tuple[list[Problem], list[str]]:
    """Run ``studio_check.py`` on the documents in a folder of their own: problems and advice."""
    if not ctx.checker.is_file():
        raise UnavailableError(
            "This server cannot check submissions: the runner's scripts are not installed",
            code="studio.check_unavailable",
        )
    if not _slots.acquire(timeout=CHECK_SECONDS):
        raise UnavailableError(
            "Too many submissions are being checked; try again in a minute",
            code="studio.check_busy",
        )
    try:
        with tempfile.TemporaryDirectory(prefix="ve-editorial-") as directory:
            root = Path(directory).resolve()
            _materialize(ctx, root, package, planned)
            return _run_check(ctx.checker, root, package.video_id)
    finally:
        _slots.release()


def _materialize(ctx: Context, root: Path, package: Package, planned: Planned) -> None:
    for name in _VIDEO_DIRS:
        (root / "videos" / package.video_id / name).mkdir(parents=True)
    for name in _FAMILY_DIRS:
        (root / "families" / package.slug / name).mkdir(parents=True)
    for path, body in package.files.items():  # every path matched ``DOCUMENTS``
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body.encode())
    try:
        for picture in package.pictures:
            ctx.store.fetch(picture.key, root / picture.path, picture.expected)
    except StorageError as exc:
        raise artifacts.api_error(exc) from None
    shutil.copytree(ctx.checker.parents[1] / "config" / "lexicon", root / "config" / "lexicon")
    (root / ".studio").mkdir()
    (root / ".studio" / "task.json").write_text(
        json.dumps(
            {
                "brand_id": planned.brand_id,
                "input": {
                    "visual_plan": planned.plan.model_dump(exclude={"notes"}, exclude_none=True)
                },
                "overrides": planned.body.overrides or {},
                "limit_seconds": planned.limit_seconds,
            }
        )
    )


def _run_check(checker: Path, root: Path, video_id: str) -> tuple[list[Problem], list[str]]:
    try:
        done = subprocess.run(  # noqa: S603 - fixed script; the id matched ``VIDEO_ID``
            [sys.executable, "-B", str(checker), video_id, "--root", str(root), "--json"],
            cwd=root,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(root)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=CHECK_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return [
            problem("check.timeout", f"The check did not finish in {CHECK_SECONDS} seconds")
        ], []
    try:
        result = json.loads(done.stdout)
        return [
            problem(p["code"], p["message"], p.get("path"), p.get("field"))
            for p in result["problems"][:MAX_PROBLEMS]
        ], [str(line)[:MAX_MESSAGE] for line in result["advice"][:MAX_PROBLEMS]]
    except (ValueError, KeyError, TypeError):
        # A document of a shape the scripts did not foresee: the last line names the error.
        lines = done.stderr.decode(errors="replace").strip().splitlines()
        reason = (lines[-1] if lines else f"exit {done.returncode}").replace(f"{root}/", "")
        log.warning("the shared check stopped", extra={"fields": {"returncode": done.returncode}})
        return [problem("check.failed", f"The documents could not be read: {reason}")], []


# --- conflicts with what Studio already has -----------------------------------------------------


def conflicts(
    conn: Connection, submission: EditorialSubmissionV1, package: Package
) -> list[Problem]:
    """What is already taken. Holds the title until the transaction ends."""
    found = []
    language, video_format = package.video.get("language", ""), package.video.get("format", "")
    if workflow.title_taken(conn, package.title, language, video_format):
        found.append(
            problem(
                "studio.duplicate_topic",
                "A Video with this title exists in this language and format; choose another topic",
                f"families/{package.slug}/FAMILY.md",
                "title",
            )
        )
    repeated = ingest.duplicate_identity(conn, list(submission.files))
    if repeated is not None:
        found.append(
            problem("studio.duplicate_slug", f"{repeated} already belongs to a Family or Video")
        )
    for path, body in package.files.items():
        if path.startswith(("videos/", "families/")):
            continue
        known = conn.execute(
            text(
                "SELECT body_sha256 FROM studio_document WHERE path = :p "
                "ORDER BY version DESC LIMIT 1"
            ),
            {"p": path},
        ).scalar_one_or_none()
        if known is not None and known != hashlib.sha256(body.encode()).hexdigest():
            found.append(
                problem(
                    "studio.document_conflict",
                    "Studio already has this document with other content; "
                    "send that content or use another path",
                    path,
                )
            )
    brand = conn.execute(
        text(
            "SELECT t.brand_id FROM studio_topic t JOIN studio_preset p ON p.preset_key = :p "
            "WHERE t.topic_id = :t AND t.brand_id <> p.brand_id"
        ),
        {"p": submission.request.preset_key, "t": package.family.get("topic_id", "")},
    ).scalar_one_or_none()
    if brand is not None:
        found.append(
            problem(
                "studio.identity_conflict",
                "This topic_id belongs to another brand",
                f"families/{package.slug}/FAMILY.md",
                "topic_id",
            )
        )
    return found


# --- storing ------------------------------------------------------------------------------------


def _store(
    conn: Connection,
    ctx: Context,
    submission: EditorialSubmissionV1,
    package: Package,
    caller: StudioCaller,
    key: str,
    sha256: str,
    now: datetime,
) -> RequestOutcome:
    """Everything one submission writes, inside the caller's transaction."""
    # Two sends of one key take turns, so the second is a replay and not a title conflict.
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"studio.submission:{caller.name}:{key}"},
    )
    made = requests.replayed(conn, caller.actor, key, sha256)
    if made is not None:
        return made
    taken = conflicts(conn, submission, package)
    if taken:
        raise ConflictError(taken[0]["message"], code=taken[0]["code"], details={"problems": taken})
    source = submission.source.model_dump(exclude_none=True) if submission.source else {}
    live = ctx.availability(conn)
    outcome = requests.create_request(
        conn,
        actor=caller.actor,
        key=key,
        body=submission.request,
        forced_mode=requests.AGENT_MODE,
        profile_key=submission.profile_key,
        animation_2d_available=live["animation_2d_available"],
        animation_2_5d_available=live["animation_2_5d_available"],
        three_d_available=live["three_d_available"],
        skills=ctx.skills(conn),
        locale="en",
        digest=sha256,
        external=source,
    )
    task_id = conn.execute(
        text("SELECT task_id FROM studio_task WHERE request_id = :r"), {"r": outcome.request_id}
    ).scalar_one()
    attempt_id, generation, _lease = queue.start_attempt(
        conn, task_id, f"external:{caller.name}", now, actor=caller.actor
    )
    attempt = queue.Attempt(attempt_id, task_id, generation, None, "develop", "claimed")
    ingest.ingest_files(
        conn,
        ctx.storage,
        package.entries(),
        attempt_id=attempt_id,
        video_id=None,
        actor=caller.actor,
        join_topic=True,
    )
    video_id = workflow.after_develop(conn, attempt, now)
    external_pictures.remember(conn, video_id, package.pictures, caller.name)
    queue.complete(conn, attempt, usage={}, now=now)
    audit.record(
        conn,
        actor=caller.actor,
        action="studio.submission.accepted",
        entity_type="studio_request",
        entity_id=outcome.request_id,
        after={
            "video_id": video_id,
            "submission_sha256": sha256,
            "files": len(submission.files),
            "pictures": len(package.pictures),
            "source": source,
        },
    )
    return RequestOutcome(outcome.request_id, "accepted", video_id, replayed=False)


def store(
    ctx: Context,
    submission: EditorialSubmissionV1,
    package: Package,
    caller: StudioCaller,
    key: str | None,
    sha256: str,
) -> RequestOutcome | None:
    """Store a submission. Without a key it is a rehearsal: the same work, rolled back."""
    try:
        with ctx.engine.connect() as conn, conn.begin() as work:
            made = _store(
                conn,
                ctx,
                submission,
                package,
                caller,
                key or f"rehearsal:{uuid4()}",
                sha256,
                utcnow(),
            )
            if key is None:
                work.rollback()
                return None
            return made
    except IntegrityError as exc:
        # Another writer took the same id or path between the check and the insert.
        raise ConflictError(
            "Another Video took this identity at the same time; run the preflight again",
            code="studio.identity_conflict",
        ) from exc


def inspect(
    ctx: Context, submission: EditorialSubmissionV1
) -> tuple[Package, Planned | None, list[Problem], list[str]]:
    """Every check that needs no write: problems first, then the advice of the shared check."""
    package = unpack(submission)
    if package.problems:
        return package, None, package.problems, []
    with ctx.engine.connect() as conn:
        try:
            planned = plan(conn, ctx, submission)
        except UnavailableError:
            raise
        except VideoEnginesError as exc:
            return package, None, [of_error(exc)], []
        unplaced = add_pictures(ctx, conn, submission, package, planned)
    if unplaced:  # the shared check would only repeat them as scenes without a picture
        return package, planned, [*disagreements(package, planned), *unplaced], []
    problems, advice = shared_check(ctx, package, planned)
    return package, planned, [*disagreements(package, planned), *problems], advice


@dataclass(frozen=True)
class Report:
    video_id: str | None
    title: str | None
    plan: VisualPlan | None
    problems: list[Problem]
    advice: list[str]


def preflight(ctx: Context, raw: bytes, caller: StudioCaller) -> Report:
    """Whether a submission would be accepted now. Nothing is kept; it reserves nothing."""
    submission, problems = parse(raw)
    if submission is None:
        return Report(None, None, None, problems, [])
    package, planned, problems, advice = inspect(ctx, submission)
    if planned is not None:
        if problems:
            with ctx.engine.connect() as conn:  # the title lock ends with this connection's work
                problems += conflicts(conn, submission, package)
        else:
            try:
                store(ctx, submission, package, caller, None, digest(submission))
            except UnavailableError:
                raise
            except VideoEnginesError as exc:
                problems = exc.details.get("problems") or [of_error(exc)]
    return Report(
        package.video_id or None,
        package.title or None,
        planned.plan if planned else None,
        problems[:MAX_PROBLEMS],
        advice,
    )


def submit(ctx: Context, raw: bytes, caller: StudioCaller, key: str) -> RequestOutcome:
    submission, problems = parse(raw)
    if submission is None:
        raise invalid(problems)
    sha256 = digest(submission)
    with ctx.engine.connect() as conn:
        made = requests.replayed(conn, caller.actor, key, sha256)
    if made is not None:
        return made
    package, _planned, problems, _advice = inspect(ctx, submission)
    if problems:
        log.info(
            "submission refused",
            extra={"fields": {"client": caller.name, "code": problems[0]["code"],
                              "problems": len(problems)}},
        )  # fmt: skip
        raise invalid(problems)
    outcome = store(ctx, submission, package, caller, key, sha256)
    assert outcome is not None  # noqa: S101 - only a rehearsal returns None
    return outcome
