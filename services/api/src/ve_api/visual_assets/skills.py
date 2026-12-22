"""Skill metadata index and bounded reader for acquisition (Wave F, F02).

A skill in this engine is pinned content under ``runner/content/.claude/skills`` whose digest is
recorded in ``runner/provenance.json``. The acquisition pipeline reads *metadata* first, and only
when one skill is chosen does it read that skill's body and a bounded set of relative references.

Everything read here is untrusted data. Nothing in a skill is ever placed in a system prompt, no
frontmatter ``hooks`` are honoured, and ``allowed-tools`` cannot grant a tool that the code-defined
tool registry does not expose (plan section 26, F-A3; VR4).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

SKILL_CONTRACT_VERSION = "1"
MAX_FRONTMATTER_BYTES = 8192
MAX_SKILL_BYTES = 65536
MAX_REFERENCES = 8
MAX_REFERENCE_BYTES = 32768
ALLOWED_KEYS = frozenset(
    {"name", "description", "tags", "capabilities", "user-invocable", "argument-hint", "styles"}
)
DENIED_KEYS = frozenset({"hooks"})
INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+|any\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(the\s+|all\s+)?(system|developer)\s+", re.IGNORECASE),
    re.compile(r"<\|\s*(im_start|im_end|system|assistant)\s*\|>", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(the\s+)?(system|developer)", re.IGNORECASE),
    re.compile(r"reveal\s+(the\s+)?system\s+prompt", re.IGNORECASE),
)


class SkillError(ValueError):
    """A refusal with a stable code the owner can act on."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def production_styles(front: dict[str, Any]) -> tuple[str, ...]:
    """Use declared authoring styles, or infer the scope of a dedicated 3D runtime."""
    styles = front.get("styles")
    if isinstance(styles, list) and styles:
        return tuple(str(style) for style in styles)
    capabilities = front.get("capabilities") or []
    if (
        isinstance(capabilities, list)
        and "media.render.3d" in capabilities
        and "media.render.animation" not in capabilities
    ):
        return ("full-3d",)
    return ()


@dataclass(frozen=True)
class SkillMeta:
    """One indexed skill; built from its frontmatter head, never from the whole body."""

    name: str
    description: str
    tags: tuple[str, ...]
    digest: str | None
    contract_version: str
    trusted: bool
    user_invocable: bool = False
    styles: tuple[str, ...] = ()
    version: int | None = None
    origin: str = "system"

    def as_view(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "tags": list(self.tags),
            "digest": self.digest,
            "contract_version": self.contract_version,
            "trusted": self.trusted,
            "user_invocable": self.user_invocable,
            "styles": list(self.styles),
            "version": self.version,
            "origin": self.origin,
        }


@dataclass(frozen=True)
class SkillDocument:
    """The structured fields of one chosen skill. External text stays data."""

    name: str
    description: str
    tags: tuple[str, ...]
    digest: str | None
    contract_version: str
    metadata: dict[str, Any] = field(default_factory=dict)
    references: tuple[dict[str, Any], ...] = ()
    trust: str = "untrusted-data"

    def as_view(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "tags": list(self.tags),
            "digest": self.digest,
            "contract_version": self.contract_version,
            "metadata": self.metadata,
            "references": list(self.references),
            "trust": self.trust,
        }


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _frontmatter(raw: bytes) -> dict[str, Any]:
    """Parse the head of a SKILL.md between the first two ``---`` lines, bounded."""
    head = raw[:MAX_FRONTMATTER_BYTES].decode("utf-8", "replace")
    if not head.startswith("---"):
        return {}
    parts = head.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        loaded = yaml.safe_load(parts[1])
    except yaml.YAMLError as exc:
        raise SkillError(
            "skill.frontmatter_invalid", "SKILL.md frontmatter is not valid YAML"
        ) from exc
    return loaded if isinstance(loaded, dict) else {}


def _body(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace")
    parts = text.split("---", 2)
    return parts[2] if len(parts) == 3 else text


def _pinned_digests(provenance_path: Path | None) -> dict[str, str]:
    """Map ``content/.claude/skills/<name>/SKILL.md`` to its pinned digest."""
    if provenance_path is None or not provenance_path.is_file():
        return {}
    import json

    try:
        data = json.loads(provenance_path.read_text())
    except (OSError, ValueError):
        return {}
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return {}
    prefix = "content/.claude/skills/"
    out: dict[str, str] = {}
    for rel, digest in files.items():
        if isinstance(rel, str) and rel.startswith(prefix) and rel.endswith("/SKILL.md"):
            name = rel[len(prefix) :].split("/", 1)[0]
            if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
                out[name] = digest
    return out


def skill_index(content_dir: Path, provenance_path: Path | None = None) -> list[SkillMeta]:
    """Read only the frontmatter head of each skill that has a pinned digest."""
    pinned = _pinned_digests(provenance_path)
    metas: list[SkillMeta] = []
    if not content_dir.is_dir():
        return metas
    for entry in sorted(content_dir.iterdir()):
        skill = entry / "SKILL.md"
        if not entry.is_dir() or not skill.is_file() or skill.is_symlink():
            continue
        with skill.open("rb") as handle:
            head = handle.read(MAX_FRONTMATTER_BYTES)
        try:
            front = _frontmatter(head)
        except SkillError:
            continue
        name = str(front.get("name") or entry.name)
        if name != entry.name:
            continue
        tags = front.get("tags")
        metas.append(
            SkillMeta(
                name=name,
                description=str(front.get("description") or "").strip(),
                tags=tuple(str(t) for t in tags) if isinstance(tags, list) else (),
                digest=pinned.get(name),
                contract_version=SKILL_CONTRACT_VERSION,
                trusted=pinned.get(name) is not None,
                user_invocable=bool(front.get("user-invocable", False)),
                styles=production_styles(front),
            )
        )
    return metas


def production_skills(content_dir: Path, provenance_path: Path | None = None) -> list[SkillMeta]:
    """The user-invocable skills the installed bundle may ask a session to follow.

    A skill whose installed bytes no longer match its pinned digest is returned untrusted without a
    digest: it stays visible so the owner sees why it cannot be chosen, never runs as a fallback.
    """
    out: list[SkillMeta] = []
    for meta in skill_index(content_dir, provenance_path):
        if not meta.user_invocable:
            continue
        if meta.trusted and meta.digest is not None:
            try:
                raw = (content_dir / meta.name / "SKILL.md").read_bytes()
            except OSError:
                raw = b""
            if len(raw) > MAX_SKILL_BYTES or _sha256(raw) != meta.digest:
                meta = replace(meta, digest=None, trusted=False)
        out.append(meta)
    return out


def select_skills(metas: list[SkillMeta], query: str, limit: int = 3) -> list[SkillMeta]:
    """Rank the index against a brief; only metadata is compared, never a body."""
    words = {word for word in re.findall(r"[a-z0-9]{3,}", query.lower())}
    scored: list[tuple[int, SkillMeta]] = []
    for meta in metas:
        if not meta.trusted:
            continue
        haystack = " ".join((meta.name, meta.description, *meta.tags)).lower()
        score = sum(1 for word in words if word in haystack)
        if score:
            scored.append((score, meta))
    scored.sort(key=lambda item: (-item[0], item[1].name))
    return [meta for _, meta in scored[: max(1, min(limit, 10))]]


def _injection_markers(text: str) -> list[str]:
    return [pattern.pattern for pattern in INJECTION_PATTERNS if pattern.search(text)]


def load_skill(
    content_dir: Path,
    provenance_path: Path | None,
    name: str,
    *,
    references: tuple[str, ...] | list[str] = (),
    allowed_tools: frozenset[str] | set[str] = frozenset(),
) -> SkillDocument:
    """Read one chosen skill: pinned digest, safe frontmatter, bounded relative references."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
        raise SkillError("skill.name_invalid", "The skill name is not a safe identifier")
    root = content_dir.resolve()
    skill_dir = (root / name).resolve()
    if skill_dir.parent != root or not skill_dir.is_dir():
        raise SkillError("skill.not_found", f"No skill named {name!r}")
    path = skill_dir / "SKILL.md"
    if path.is_symlink() or not path.is_file():
        raise SkillError("skill.not_found", f"No SKILL.md for {name!r}")
    pinned = _pinned_digests(provenance_path).get(name)
    if pinned is None:
        raise SkillError("skill.unpinned", f"Skill {name!r} has no pinned digest")
    raw = path.read_bytes()
    if len(raw) > MAX_SKILL_BYTES:
        raise SkillError("skill.too_large", "SKILL.md exceeds the bounded read size")
    digest = _sha256(raw)
    if digest != pinned:
        raise SkillError("skill.digest_mismatch", "SKILL.md differs from its pinned digest")
    front = _frontmatter(raw)
    for key in DENIED_KEYS:
        if key in front:
            raise SkillError("skill.denied_field", f"SKILL.md declares forbidden field {key!r}")
    declared_tools = front.get("allowed-tools")
    if declared_tools is not None:
        names = (
            declared_tools
            if isinstance(declared_tools, list)
            else str(declared_tools).replace(",", " ").split()
        )
        for tool in names:
            if str(tool) not in allowed_tools:
                raise SkillError("skill.tools_denied", f"Tool {tool!r} is not in the registry")
    markers = _injection_markers(_body(raw))
    if markers:
        raise SkillError("skill.injection_detected", "SKILL.md body carries instruction injection")
    metadata = {key: front[key] for key in sorted(ALLOWED_KEYS) if key in front}
    metadata["user_invocable"] = bool(metadata.pop("user-invocable", False))
    loaded_refs: list[dict[str, Any]] = []
    selected = list(references)[:MAX_REFERENCES]
    for rel in selected:
        ref = (skill_dir / str(rel)).resolve()
        if ref.is_relative_to(skill_dir) is False or ref == skill_dir or not ref.is_file():
            raise SkillError("skill.reference_invalid", f"Reference {rel!r} is outside the skill")
        if ref.is_symlink():
            raise SkillError("skill.reference_invalid", f"Reference {rel!r} is a symlink")
        data = ref.read_bytes()
        if len(data) > MAX_REFERENCE_BYTES:
            raise SkillError("skill.reference_too_large", f"Reference {rel!r} is too large")
        loaded_refs.append(
            {
                "path": str(ref.relative_to(skill_dir)),
                "digest": _sha256(data),
                "bytes": len(data),
                "reference": data.decode("utf-8", "replace"),
            }
        )
    return SkillDocument(
        name=name,
        description=str(front.get("description") or "").strip(),
        tags=tuple(str(tag) for tag in front.get("tags") or () if isinstance(tag, str)),
        digest=digest,
        contract_version=SKILL_CONTRACT_VERSION,
        metadata=metadata,
        references=tuple(loaded_refs),
    )
