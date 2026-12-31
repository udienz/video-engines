"""Dashboard-managed skills: versioned agent packages, their validation, and their lifecycle.

A skill is the same package the runner bundle carries: a ``SKILL.md`` with its frontmatter and
optional supporting files. The system skills stay in the bundle and are pinned by
``runner/provenance.json``. A custom skill lives here as immutable versions; every file of a
version is an artifact, so a queued or historical production can materialize exactly the version
it pinned even after the skill was edited, disabled, or removed.

Nothing in a package is executed by this module. Validation reads the package as data before
an eligible version can be selected automatically.
"""

from __future__ import annotations

import hashlib
import io
import json
import posixpath
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import Connection, text

from ve_api.visual_assets import skills as bundle_skills
from ve_api.visual_assets.skills import SkillError, SkillMeta
from ve_orchestrator.errors import UnprocessableError

SKILL_NAME = re.compile(r"^[a-z][a-z0-9-]{1,63}$")
PATH_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
MAX_FILES = 64
MAX_FILE_BYTES = 512 * 1024
MAX_PACKAGE_BYTES = 2 * 1024 * 1024
MAX_IMPORT_BYTES = 8 * 1024 * 1024
SCRIPT_SUFFIXES = (
    ".sh",
    ".bash",
    ".py",
    ".js",
    ".mjs",
    ".ts",
    ".rb",
    ".pl",
    ".ps1",
    ".bat",
    ".cmd",
)
INSTALL_HINTS = re.compile(
    r"\b(?:pip|pip3|npm|pnpm|yarn|apt|apt-get|brew|curl|wget|git clone)\b[^\n]{0,120}",
    re.IGNORECASE,
)
ARTIFACT_TYPE = "studio.skill.file"
SOURCE_FIELDS = ("kind", "url", "ref", "path")


@dataclass(frozen=True)
class Package:
    files: dict[str, bytes]
    source: dict[str, Any]


def files_from_zip(data: bytes, *, whole: bool = False) -> dict[str, bytes]:
    """The regular text files of a ZIP, with one wrapping directory removed.

    ``whole`` returns every file of a repository ZIP, without the one-skill limits: the caller
    splits it into packages and bounds each of them.
    """
    if len(data) > MAX_IMPORT_BYTES:
        raise UnprocessableError("The package is too large", code="skill.package_too_large")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise UnprocessableError("The package is not a ZIP", code="skill.package_invalid") from exc
    found: dict[str, bytes] = {}
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILES * 4:
            raise UnprocessableError(
                "The package has too many entries", code="skill.package_too_large"
            )
        for info in infos:
            if info.is_dir():
                continue
            raw_name = info.filename.replace("\\", "/")
            if raw_name.startswith("__MACOSX/") or raw_name.endswith("/.DS_Store"):
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise UnprocessableError(
                    f"The package contains a symbolic link: {raw_name}",
                    code="skill.package_invalid",
                )
            _check_path(raw_name)
            if info.file_size > MAX_FILE_BYTES:
                raise UnprocessableError(f"{raw_name} is too large", code="skill.package_too_large")
            found[raw_name] = archive.read(info)
    if whole:
        top = {path.split("/", 1)[0] for path in found}
        if len(top) == 1:
            found = {path.split("/", 1)[1]: data for path, data in found.items() if "/" in path}
        return found
    return _normalise(found)


def files_from_items(items: list[dict[str, Any]], skill_md: str | None = None) -> dict[str, bytes]:
    """The files of an edit form: ``SKILL.md`` plus text supporting files."""
    found: dict[str, bytes] = {}
    for item in items:
        path = str(item.get("path") or "")
        _check_path(path)
        content = item.get("content")
        if not isinstance(content, str):
            raise UnprocessableError("A file has no text content", code="skill.file_invalid")
        found[path] = content.encode()
    if skill_md is not None:
        found["SKILL.md"] = skill_md.encode()
    return _normalise(found)


def _check_path(path: str) -> None:
    if not path or path.startswith("/") or "\\" in path or "\x00" in path:
        raise UnprocessableError(f"Unsafe path {path!r}", code="skill.path_invalid")
    if len(path) > 400:
        raise UnprocessableError(f"Path {path!r} is too long", code="skill.path_invalid")
    parts = path.split("/")
    if any(part in ("", ".", "..") or not PATH_PART.fullmatch(part) for part in parts):
        raise UnprocessableError(f"Unsafe path {path!r}", code="skill.path_invalid")


def _normalise(found: dict[str, bytes]) -> dict[str, bytes]:
    """Drop one wrapping directory, and keep only the folder that holds SKILL.md."""
    if "SKILL.md" in found:
        return _bounded(found)
    candidates = [path for path in found if PurePosixPath(path).name == "SKILL.md"]
    if not candidates:
        return _bounded(found)
    root = min(candidates, key=lambda path: path.count("/")).rsplit("/", 1)[0] + "/"
    stripped = {path[len(root) :]: data for path, data in found.items() if path.startswith(root)}
    return _bounded(stripped)


def _bounded(found: dict[str, bytes]) -> dict[str, bytes]:
    if len(found) > MAX_FILES:
        raise UnprocessableError("The package has too many files", code="skill.package_too_large")
    total = 0
    for path, data in found.items():
        if len(data) > MAX_FILE_BYTES:
            raise UnprocessableError(f"{path} is too large", code="skill.package_too_large")
        total += len(data)
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UnprocessableError(
                f"{path} is not UTF-8 text", code="skill.file_not_text"
            ) from exc
    if total > MAX_PACKAGE_BYTES:
        raise UnprocessableError("The package is too large", code="skill.package_too_large")
    return found


def digest_of(manifest: list[dict[str, Any]]) -> str:
    """SHA-256 of the package manifest, in a canonical order."""
    body = "".join(
        f"{item['path']}\0{item['sha256']}\n" for item in sorted(manifest, key=lambda i: i["path"])
    )
    return hashlib.sha256(body.encode()).hexdigest()


def validate(
    name: str, files: dict[str, bytes], *, reserved: frozenset[str], now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate one package. Returns ``(metadata, validation)``; validation status is final."""
    findings: list[dict[str, str]] = []

    def finding(severity: str, code: str, message: str, path: str | None = None) -> None:
        item = {"severity": severity, "code": code, "message": message}
        if path is not None:
            item["path"] = path
        findings.append(item)

    if not SKILL_NAME.fullmatch(name):
        finding("error", "skill.name_invalid", "The skill name is not a safe identifier")
    if name in reserved:
        finding("error", "skill.name_reserved", f"{name} is a system skill name")
    raw = files.get("SKILL.md")
    if not raw:
        finding("error", "skill.skill_md_missing", "Provide a nonempty SKILL.md")
        raw = b""
    front: dict[str, Any] = {}
    if raw:
        try:
            front = bundle_skills._frontmatter(raw)
        except SkillError:
            finding("error", "skill.frontmatter_invalid", "SKILL.md frontmatter is not valid YAML")
            front = {}
        declared = front.get("name")
        if declared is not None and str(declared) != name:
            finding("error", "skill.name_mismatch", "SKILL.md names another skill")
        if not str(front.get("description") or "").strip():
            finding("warning", "skill.description_missing", "SKILL.md has no description")
        for key in bundle_skills.DENIED_KEYS:
            if key in front:
                finding(
                    "error", "skill.denied_field", f"Frontmatter declares forbidden field {key}"
                )
        for key in front:
            if key not in bundle_skills.ALLOWED_KEYS and key not in (
                "allowed-tools",
                "dependencies",
            ):
                finding(
                    "warning", "skill.unknown_field", f"Frontmatter field {key} is not recognized"
                )
        if not bundle_skills._body(raw).strip():
            finding("error", "skill.instructions_missing", "Add instructions below the frontmatter")
        if bundle_skills._injection_markers(raw.decode("utf-8")):
            finding("error", "skill.injection_detected", "SKILL.md carries instruction injection")
        tools = front.get("allowed-tools")
        if tools is not None:
            finding(
                "warning",
                "skill.tools_declared",
                f"The skill asks to use tools: {tools}",
            )
        if "user-invocable" in front and not bool(front["user-invocable"]):
            finding(
                "warning",
                "skill.not_invocable",
                "SKILL.md sets user-invocable: false, so this skill stays out of the selector",
            )
        for key in ("dependencies", "capabilities", "styles", "tags"):
            entries = front.get(key, [])
            if isinstance(entries, str):
                entries = [entries]
            if (
                not isinstance(entries, list)
                or len(entries) > MAX_FILES
                or any(
                    not isinstance(entry, str) or not entry.strip() or len(entry) > 160
                    for entry in entries
                )
            ):
                finding("error", "skill.invalid_metadata", f"Use a list of names for {key}")
                entries = []
            front[key] = entries
        if "user-invocable" in front and not isinstance(front["user-invocable"], bool):
            finding("error", "skill.invalid_metadata", "Use true or false for user-invocable")
        if len(raw) > bundle_skills.MAX_SKILL_BYTES:
            finding("error", "skill.too_large", "Move supporting text into reference files")
    # Resolve supporting documents against package bytes only. Never follow remote links.
    references = set()
    for path, data in sorted(files.items()):
        if path.lower().endswith(".md"):
            for link in re.findall(r"\]\(([^\s)#?]+)", data.decode("utf-8")):
                if not link.lower().endswith(".md") or ":" in link:
                    continue
                # ``../SKILL.md`` from ``references/`` is inside the package; a link that leaves
                # it stays as written, matches no file and is reported.
                joined = str(PurePosixPath(path).parent / link)
                reference = posixpath.normpath(joined)
                if link.startswith("/") or reference.startswith(".."):
                    reference = joined
                if reference in references:
                    continue
                references.add(reference)
                if not files.get(reference, b"").strip():
                    finding(
                        "error",
                        "skill.reference_missing",
                        f"Include the referenced document {reference}",
                        path,
                    )
                    findings[-1]["reference"] = reference
        if path == "SKILL.md":
            continue
        lower = path.lower()
        if lower.endswith(SCRIPT_SUFFIXES) or "/scripts/" in f"/{lower}":
            finding(
                "error", "skill.script", f"Replace {path} with a trusted worker capability", path
            )
        if PurePosixPath(lower).name == "package.json":
            # Read declarations as data. The worker image, never this manifest, supplies code.
            try:
                package = json.loads(data)
                if not isinstance(package, dict) or set(package) - {
                    "name",
                    "private",
                    "version",
                    "description",
                    "type",
                    "dependencies",
                }:
                    raise ValueError
                deps = package.get("dependencies")
                if not isinstance(deps, dict) or not deps or len(deps) > MAX_FILES:
                    raise ValueError
                for module, version in deps.items():
                    if not re.fullmatch(r"(?:@[a-z0-9-]+/)?[a-z0-9.-]{1,80}", module) or not (
                        isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version)
                    ):
                        raise ValueError
                    front.setdefault("dependencies", []).append(f"npm:{module}@{version}")
            except (ValueError, RecursionError):
                finding(
                    "error", "skill.dependency_file", "Use exact versions without scripts", path
                )
        if PurePosixPath(lower).name in (
            "requirements.txt",
            "pyproject.toml",
            "gemfile",
        ):
            finding(
                "error", "skill.dependency_file", f"Use a pinned worker runtime for {path}", path
            )
        text = data.decode("utf-8", "replace")
        if bundle_skills._injection_markers(text):
            finding(
                "error",
                "skill.injection_detected",
                f"Remove instruction injection from {path}",
                path,
            )
        for match in INSTALL_HINTS.finditer(text):
            finding(
                "info",
                "skill.install_command",
                f"{path}: {match.group(0).strip()[:160]}",
                path,
            )
            break
    status = "failed" if any(item["severity"] == "error" for item in findings) else "validated"
    metadata = {
        "name": name,
        "description": str(front.get("description") or "").strip(),
        "tags": [str(tag) for tag in front.get("tags") or () if isinstance(tag, str)],
        "styles": [str(style) for style in front.get("styles") or () if isinstance(style, str)],
        "user_invocable": (bool(front["user-invocable"]) if "user-invocable" in front else True),
        "references": sorted(references),
        "dependencies": front.get("dependencies") or [],
        "capabilities": front.get("capabilities") or [],
        "tools": front.get("allowed-tools") or [],
    }
    return metadata, {
        "status": status,
        "findings": findings,
        "validated_at": now.isoformat(),
    }


def manifest_of(
    files: dict[str, bytes], stored: dict[str, tuple[UUID, str, int]]
) -> list[dict[str, Any]]:
    """Every file of a version, with the artifact that holds its bytes."""
    return [
        {
            "path": path,
            "sha256": stored[path][1],
            "bytes": stored[path][2],
            "artifact_id": str(stored[path][0]),
        }
        for path in sorted(files)
    ]


def skill_meta(row: Any) -> SkillMeta:
    """One enabled, validated custom skill as the Studio selector sees it."""
    metadata = row.metadata or {}
    return SkillMeta(
        name=row.name,
        description=str(metadata.get("description") or ""),
        tags=tuple(str(tag) for tag in metadata.get("tags") or ()),
        digest=row.skill_md_sha256,
        contract_version=bundle_skills.SKILL_CONTRACT_VERSION,
        trusted=True,
        user_invocable=bool(metadata.get("user_invocable", True)),
        styles=bundle_skills.production_styles(metadata),
        version=row.version,
        origin="custom",
    )


def custom_metas(conn: Connection) -> list[SkillMeta]:
    rows = conn.execute(
        text(
            "SELECT s.name, v.version, v.skill_md_sha256, v.metadata, v.validation "
            "FROM studio_skill s JOIN studio_skill_version v ON v.skill_name = s.name "
            "AND v.version = s.current_version "
            "WHERE s.enabled AND s.removed_at IS NULL ORDER BY s.name"
        )
    ).all()
    return [skill_meta(row) for row in rows if (row.validation or {}).get("status") == "validated"]


def manifest_for(conn: Connection, name: str, version: int | None) -> list[dict[str, Any]]:
    """The files of the pinned custom version, or an empty list for a system skill."""
    if version is None:
        return []
    row = conn.execute(
        text("SELECT manifest FROM studio_skill_version WHERE skill_name = :n AND version = :v"),
        {"n": name, "v": version},
    ).scalar_one_or_none()
    return list(row or [])


def source_view(source: dict[str, Any] | None) -> dict[str, Any]:
    return {key: source[key] for key in SOURCE_FIELDS if isinstance(source, dict) and key in source}


def source_from_url(url: str) -> dict[str, Any]:
    """A source record for an import URL, so a later update can fetch it again."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise UnprocessableError("Only an http(s) URL can be imported", code="skill.source_invalid")
    return {"kind": "url", "url": url}


def parse_import(data: dict[str, Any]) -> Package:
    """A create/import payload as package files and a source record."""
    if isinstance(data.get("zip_base64"), str):
        import base64
        import binascii

        try:
            raw = base64.b64decode(data["zip_base64"], validate=True)
        except (binascii.Error, ValueError) as exc:
            raise UnprocessableError(
                "The ZIP payload is not valid base64", code="skill.package_invalid"
            ) from exc
        source: dict[str, Any] = (
            data["source"] if isinstance(data.get("source"), dict) else {"kind": "zip"}
        )
        return Package(files_from_zip(raw), source_view({**source, "kind": "zip"}))
    skill_md = data.get("skill_md")
    files = files_from_items(
        list(data.get("files") or []), skill_md if isinstance(skill_md, str) else None
    )
    manual: dict[str, Any] = (
        data["source"] if isinstance(data.get("source"), dict) else {"kind": "manual"}
    )
    return Package(files, source_view(manual))


def read_source_md(files: dict[str, bytes]) -> str:
    return files.get("SKILL.md", b"").decode("utf-8", "replace")


def jsonb(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


def quote_description(raw: bytes) -> bytes:
    """Repair only a single plain description with an unescaped colon, never other keys."""
    try:
        bundle_skills._frontmatter(raw)
        return raw
    except SkillError:
        pass
    head, delimiter, body = raw.partition(b"\n---")
    if not delimiter:
        return raw
    fixed = re.sub(
        rb"(?m)^description: ([A-Za-z0-9][^\r\n#]*: [^\r\n#]*)$",
        lambda match: b"description: " + json.dumps(match[1].decode("utf-8", "replace")).encode(),
        head,
        count=1,
    )
    return fixed + delimiter + body


def declared_name(files: dict[str, bytes]) -> str | None:
    raw = files.get("SKILL.md")
    if not raw:
        return None
    try:
        front = bundle_skills._frontmatter(quote_description(raw))
    except SkillError:
        return None
    name = front.get("name")
    return str(name).strip() if name else None
