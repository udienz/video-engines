#!/usr/bin/env python3
"""Client of the Studio runner protocol (Video Engines ``/v1/studio/runner``).

    claim [--kinds develop,revise] [--wait 20] --out claim.json   exit 3 when there is no task
    materialize claim.json WORKDIR      write the files of the claim into WORKDIR
    heartbeat claim.json                extend the lease
    collect WORKDIR claim.json [--usage-file out.json]   upload changes and complete the attempt
    fail claim.json --class retryable|input|fatal --reason CODE [--detail TEXT]
    image-env claim.json SCRATCH        print the image settings of the claim as NAME=value lines

Settings: VE_STUDIO_URL, VE_STUDIO_TOKEN_FILE (a ``vsr_`` runner token), VE_CA_FILE (optional).
A claim from a newer engine may carry ``production`` (the dashboard's "Studio: Produksi" settings):
``materialize`` writes its non-secret part to ``.studio/production.json`` and ``image-env`` gives the
image router settings to the runner, which passes them to the session. Without it nothing changes.
The session never calls this: only the runner does. Protocol: docs/architecture/studio.md in
the video-engines repository.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import build_bundle

RETRY_STATUS = (502, 503, 504)
ATTEMPTS = 5
USER_AGENT = "video-engines-studio/1.0"
WATCHED = ("videos/", "families/", "topics/", "research/", "concepts/", "story-treatments/")
SNAPSHOT = "materialized.json"  # runner-owned, beside the claim and outside the editor workspace
RESULT = ".studio/result.json"
NO_TASK = 3
PACKAGE_FILE = re.compile(r"^videos/[^/]+/package/")
# Map zoom clips kept for reuse (scene_maps.py): the render bundle already holds them.
MAP_CACHE = re.compile(r"^videos/[^/]+/package/maps/")
ASSET = re.compile(
    r"^(videos|families)/[^/]+/assets/(?!ASSET-MANIFEST\.md$)(?!src/).+"
    r"|^videos/[^/]+/package/(render-bundle\.zip|narration-script\.json|thumbnail\.jpg)$"
)
IMAGE_COST_LOG = ".studio/image-costs.jsonl"
IMAGE_PROVENANCE_LOG = ".studio/image-provenance.jsonl"
PRODUCTION = ".studio/production.json"
PHOTO_LOOKS = ".studio/photo-looks.json"  # why a photo should be replaced, by file name
PHOTO_LOOKS_SHA = ".studio/photo-looks-sha.json"  # the exact bytes Studio looked at, by file name
IMAGE_KEY_FILE = "image-key"
FALLBACK_IMAGE_KEY_FILE = "image-fallback-key"
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
USAGE_KEYS = (
    "total_cost_usd",
    "duration_ms",
    "num_turns",
    "usage",
    "modelUsage",
    "engine",
    "cost_basis",
    "marks",
    "skill",
)


class StudioError(Exception):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def settings() -> tuple[str, str, ssl.SSLContext | None]:
    url = os.environ.get("VE_STUDIO_URL", "").rstrip("/")
    token_file = os.environ.get("VE_STUDIO_TOKEN_FILE", "")
    if not url or not token_file:
        raise StudioError("set VE_STUDIO_URL and VE_STUDIO_TOKEN_FILE")
    token = Path(token_file).read_text().strip()
    ca = os.environ.get("VE_CA_FILE")
    return url, token, ssl.create_default_context(cafile=ca) if ca else None


def call(
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict | None = None,
    query: dict | None = None,
) -> tuple[int, bytes]:
    """One request to the runner API, repeating 502, 503, 504 and network errors."""
    url, token, context = settings()
    full = f"{url}/v1/studio/runner{path}"
    if query:
        full += "?" + urllib.parse.urlencode(query, doseq=True)
    problem = ""
    for attempt in range(1, ATTEMPTS + 1):
        req = urllib.request.Request(
            full,
            data=body,
            method=method,
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": USER_AGENT,
                **(headers or {}),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=120, context=context) as reply:
                return reply.status, reply.read()
        except urllib.error.HTTPError as exc:
            data = exc.read()
            if exc.code not in RETRY_STATUS:
                return exc.code, data
            problem = f"HTTP {exc.code}"
        except OSError as exc:
            problem = str(exc)
        if attempt < ATTEMPTS:
            time.sleep(min(2**attempt, 30))
    raise StudioError(f"{method} {path} failed after {ATTEMPTS} attempts: {problem}")


def call_json(method: str, path: str, payload: dict | None = None, **kw) -> dict:
    body = json.dumps(payload).encode() if payload is not None else None
    status, data = call(method, path, body=body, headers={"Content-Type": "application/json"}, **kw)
    if status >= 300:
        raise StudioError(f"{method} {path}: HTTP {status}: {data.decode(errors='replace')[:500]}")
    return json.loads(data) if data else {}


def load_claim(path: str) -> dict:
    return json.loads(Path(path).read_text())


GENERATED = (
    "original-input.md",
    ".studio/task.json",
    ".studio/scene-visuals.json",
    ".studio/visual-bindings.json",
)
# The frozen versions a package renders: `.studio/visual-assets/<requirement_key>/<file>`. The names
# come from the asset registry and the requirement sidecar, so only their shape is checked here; the
# hash in the bindings manifest decides whether the bytes are the approved ones.
VISUAL_ASSETS = re.compile(
    r"\.studio/visual-assets/[A-Za-z0-9][A-Za-z0-9_-]*/(?:[A-Za-z0-9_-]+/)?[^/]+"
)
# The Jolteon still of a bound model, `.studio/renders/<requirement_key>.png`.
RENDERS = re.compile(r"\.studio/renders/[A-Za-z0-9][A-Za-z0-9_-]*\.png")
# A custom skill version materialized into the session workspace: SKILL.md and the supporting
# files of that version, under the skill's own directory only.
CUSTOM_SKILL = re.compile(
    r"\.claude/skills/[a-z][a-z0-9-]{1,63}/[A-Za-z0-9][A-Za-z0-9._-]*"
    r"(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*"
)


def safe_target(workdir: Path, rel: str) -> Path:
    """A place inside the workdir for a file Studio sent: content folders and generated files."""
    parts = Path(rel).parts
    allowed = (
        rel in GENERATED
        or re.fullmatch(r"\.studio/models/[a-f0-9]{64}\.glb", rel)
        or RENDERS.fullmatch(rel) is not None
        or (".." not in parts and VISUAL_ASSETS.fullmatch(rel) is not None)
        or (".." not in parts and CUSTOM_SKILL.fullmatch(rel) is not None)
        or (rel.startswith(WATCHED) and not any(p.startswith(".") for p in parts))
    )
    if rel.startswith("/") or ".." in parts or not allowed:
        raise StudioError(f"unsafe path {rel!r}")
    target = (workdir / rel).resolve()
    if workdir.resolve() not in target.parents:
        raise StudioError(f"unsafe path {rel!r}")
    return target


def reject_symlinks(workdir: Path, rel: str) -> None:
    """No component of workdir/rel may be a symbolic link (checked before anything is resolved)."""
    current = workdir
    for part in Path(rel).parts:
        current = current / part
        if current.is_symlink():
            raise StudioError(f"{rel} goes through a symbolic link")


def write_file(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def read_regular(path: Path) -> bytes | None:
    """The bytes of a regular file, or None for a link, hard link, pipe, device, or anything else."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:  # a hard link may be a host file
            return None
        return handle.read()


def cmd_claim(args: argparse.Namespace) -> int:
    query: dict = {"wait": args.wait}
    if args.kinds:
        query["kinds"] = args.kinds.split(",")
    status, data = call("POST", "/claim", query=query)
    if status == 204:
        return NO_TASK
    if status != 200:
        raise StudioError(f"claim: HTTP {status}: {data.decode(errors='replace')[:500]}")
    Path(args.out).write_bytes(data)
    claim = json.loads(data)
    print(f"claimed {claim['kind']} task {claim['task_id']} attempt {claim['attempt_id']}")
    return 0


def cmd_materialize(args: argparse.Namespace) -> int:
    claim = load_claim(args.claim)
    workdir = Path(args.workdir)
    snapshot = {}
    repaired: set[str] = set()
    for item in claim["materialize"]:
        status, data = call(
            "GET",
            f"/attempts/{claim['attempt_id']}/files/{item['sha256']}",
            query={"generation": claim["generation"]},
        )
        if status != 200 or sha256(data) != item["sha256"]:
            raise StudioError(f"could not fetch {item['path']} (HTTP {status})")
        target = safe_target(workdir, item["path"])
        reject_symlinks(workdir, item["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        reject_symlinks(workdir, item["path"])
        write_file(target, data)
        if item["kind"] == "repair":
            repaired.add(item["path"])  # not a baseline: the session's fix must upload it
        else:
            snapshot[item["path"]] = item["sha256"]
    (workdir / ".studio").mkdir(exist_ok=True)
    # Files that came with the checkout (existing topics, research) are the baseline too.
    for path, data in regular_files(workdir):
        rel = path.relative_to(workdir).as_posix()
        if rel not in repaired:
            snapshot.setdefault(rel, sha256(data))
    Path(args.claim).with_name(SNAPSHOT).write_text(json.dumps(snapshot, sort_keys=True))
    production = public_production(claim)
    if production:
        write_file(workdir / PRODUCTION, json.dumps(production, sort_keys=True).encode())
    print(f"materialized {len(snapshot)} files")
    return 0


def public_production(claim: dict) -> dict:
    """The settings of the claim a session or a build may read: never the image key."""
    production = claim.get("production") or {}
    found = {}
    if isinstance(production.get("renderer"), str):
        found["renderer"] = production["renderer"]
    if isinstance(production.get("nearby_picture"), bool):
        found["nearby_picture"] = production["nearby_picture"]
    image = production.get("image") or {}
    if isinstance(image.get("strategy"), str):
        found["image_strategy"] = image["strategy"]
    return found


def cmd_image_env(args: argparse.Namespace) -> int:
    """Print VE_IMAGE_* lines for the session's environment; the key goes to a 0600 file in SCRATCH.

    Prints nothing when the claim carries no image settings, so the session keeps the old
    environment variables of its user. The runner deletes SCRATCH when the task ends.
    """
    production = load_claim(args.claim).get("production") or {}
    for index, route in enumerate(production.get("chat", [])):
        scratch = Path(args.scratch)
        scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = scratch / f"chat-key-{index}"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(route["api_key"])
    image = production.get("image")
    if not image:
        return 0
    scratch = Path(args.scratch)
    scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
    key_file = scratch / IMAGE_KEY_FILE
    fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(str(image["api_key"]))
    values = {
        "VE_IMAGE_URL": image.get("base_url"),
        "VE_IMAGE_MODEL": image.get("model"),
        "VE_IMAGE_KEY_FILE": str(key_file),
        "VE_IMAGE_STRATEGY": image.get("strategy"),
    }
    price = image.get("price_usd")
    if isinstance(price, int | float) and not isinstance(price, bool):
        values["VE_IMAGE_COST_USD"] = str(price)
    fallback = image.get("fallback")
    if isinstance(fallback, dict) and fallback.get("base_url") and fallback.get("model"):
        fallback_file = scratch / FALLBACK_IMAGE_KEY_FILE
        fd = os.open(fallback_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(str(fallback.get("api_key", "")))
        values["VE_IMAGE_FALLBACK_URL"] = fallback["base_url"]
        values["VE_IMAGE_FALLBACK_MODEL"] = fallback["model"]
        values["VE_IMAGE_FALLBACK_KEY_FILE"] = str(fallback_file)
    lines = []
    for name, value in values.items():
        if not isinstance(value, str) or not value or any(c in value for c in "\n\r\0"):
            raise StudioError(f"the claim's image settings have no valid {name}")
        lines.append(f"{name}={value}")
    print("\n".join(lines))
    return 0


def wanted_of(photo: Path) -> list[str]:
    """What a photo must show: the search terms of the scenes that show it, or nothing known."""
    try:
        manifest = (photo.parent / "ASSET-MANIFEST.md").read_text(encoding="utf-8")
        scenes = json.loads((photo.parent.parent / "scenes.json").read_text(encoding="utf-8"))[
            "scenes"
        ]
        refs = re.findall(rf"^\| (\S+) \| `{re.escape(photo.name)}` \|", manifest, re.M)
        terms = [
            " ".join(term.split())[:80]
            for scene in scenes
            if set(refs) & set(scene.get("assets") or [])
            for term in (scene.get("visual") or {}).get("search_terms") or []
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    return list(dict.fromkeys(terms))[:10]


def chosen_library_pictures(workdir: Path) -> set[str]:
    """The library illustrations that a scene of the worktree chose in ``visual.library_picture``."""
    chosen: set[str] = set()
    for path in workdir.glob("videos/*/scenes.json"):
        try:
            scenes = json.loads(path.read_text(encoding="utf-8")).get("scenes") or []
        except (OSError, ValueError, AttributeError):
            continue
        for scene in scenes:
            visual = scene.get("visual") if isinstance(scene, dict) else None
            name = visual.get("library_picture") if isinstance(visual, dict) else None
            if isinstance(name, str):
                chosen.add(name)
    return chosen


def cmd_photo_looks(args: argparse.Namespace) -> int:
    """Ask Studio to look at the photos and AI pictures of a package, so an unfit one is replaced."""
    claim = load_claim(args.claim)
    problems = {}
    looked = {}
    chosen = chosen_library_pictures(Path(args.workdir))
    for item in claim["materialize"]:
        name = Path(item["path"]).name
        kind = "ai" if re.fullmatch(r"ai-[^/]+\.jpg", name) else "photo"
        if item["path"] in chosen:
            kind = "library"  # an illustration an earlier Video made: looked at once, ever
        elif kind == "photo" and not re.fullmatch(r"photo-[^/]+\.(jpg|png)", name):
            continue
        look = call_json(
            "POST",
            f"/attempts/{claim['attempt_id']}/photo-looks/{item['sha256']}",
            {
                "generation": claim["generation"],
                "wanted": wanted_of(Path(args.workdir) / item["path"]),
                "kind": kind,
            },
        )
        if not look["checked"]:
            print("photos not looked at: no picture reader answered", file=sys.stderr)
            break
        if look["problem"]:
            problems[name] = look["problem"]
            looked[name] = item["sha256"]  # the verdict describes these exact bytes, not the name
    write_file(Path(args.workdir) / PHOTO_LOOKS, json.dumps(problems).encode())
    write_file(Path(args.workdir) / PHOTO_LOOKS_SHA, json.dumps(looked).encode())
    return 0


def cmd_heartbeat(args: argparse.Namespace) -> int:
    claim = load_claim(args.claim)
    reply = call_json(
        "POST", f"/attempts/{claim['attempt_id']}/heartbeat", {"generation": claim["generation"]}
    )
    print(json.dumps(reply))
    return 0


def regular_files(workdir: Path) -> list[tuple[Path, bytes]]:
    """Every regular file under the content folders with its bytes, each read once.

    Symbolic links are never followed: a link in the session's output must not carry a file
    of the host into Studio.
    """
    root = workdir.resolve()
    found = []
    for prefix in WATCHED:
        top = workdir / prefix
        if top.is_symlink() or not top.is_dir():
            continue
        for folder, dirs, names in os.walk(top, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not (Path(folder) / d).is_symlink())
            for name in sorted(names):
                path = Path(folder) / name
                data = read_regular(path)
                if data is not None and root in path.resolve().parents:
                    found.append((path, data))
    return found


def changed_files(workdir: Path, snapshot_path: Path) -> list[tuple[Path, bytes]]:
    """Files that are new or differ from the baseline written by ``materialize``."""
    snapshot = json.loads(snapshot_path.read_text())
    changed = []
    for path, data in regular_files(workdir):
        rel = path.relative_to(workdir).as_posix()
        # Engines skips directory markers in completion; never upload them as assets.
        if (
            path.name != ".gitkeep"
            and not MAP_CACHE.match(rel)
            and snapshot.get(rel) != sha256(data)
        ):
            changed.append((path, data))
    return changed


def validate_local(workdir: Path, files: list[tuple[Path, bytes]]) -> None:
    for path, data in files:
        if path.name == "scenes.json" and path.parent.parent.name == "videos":
            try:
                build_bundle.validate_scenes(json.loads(data))
            except (build_bundle.BundleError, ValueError) as exc:
                raise StudioError(f"{path.relative_to(workdir)}: {exc}") from exc


def usage_from(path: str | None) -> dict:
    if not path or not Path(path).is_file():
        return {}
    try:
        raw = json.loads(Path(path).read_text())
    except ValueError:
        return {}
    return {k: raw[k] for k in USAGE_KEYS if isinstance(raw, dict) and k in raw}


def image_cost_from(workdir: Path) -> float:
    """Dollars of image generation, from the lines ``generate_image.py`` appended to the cost log."""
    log = workdir / IMAGE_COST_LOG
    total = 0.0
    if log.is_file() and not log.is_symlink():
        for line in log.read_text(errors="replace").splitlines()[:1000]:
            try:
                value = json.loads(line).get("usd")
            except (ValueError, AttributeError):
                continue
            if isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= 100:
                total += float(value)
    return round(total, 6)


def image_provenance_from(workdir: Path) -> list[dict]:
    """Model and prompt per AI image, from the lines ``generate_image.py`` appended to its log."""
    log = workdir / IMAGE_PROVENANCE_LOG
    found = []
    if log.is_file() and not log.is_symlink():
        for line in log.read_text(errors="replace").splitlines()[:200]:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(item, dict)
                and isinstance(item.get("sha256"), str)
                and SHA256_HEX.match(item["sha256"])
                and isinstance(item.get("model"), str)
                and 0 < len(item["model"]) <= 100
                and isinstance(item.get("prompt"), str)
                and len(item["prompt"]) <= 2000
            ):
                found.append({k: item[k] for k in ("sha256", "model", "prompt")})
    return found[:100]


def package_reports(workdir: Path, claim: dict) -> dict:
    """gates, package, decision, shown models, moving scenes, borrowings and fallbacks of ``studio_package.py``, for the pre-handoff gate."""
    folder = workdir / "videos" / claim["video_id"] / "package"
    reports = {}
    for key, name in (
        ("gates", "gates.json"),
        ("package", "package.json"),
        ("decision", "decision.json"),
        ("models", "models.json"),
        ("moving", "moving.json"),
        ("borrowed", "borrowed.json"),
        ("fallbacks", "fallbacks.json"),
    ):
        data = read_regular(folder / name)
        if data is not None:
            reports[key] = json.loads(data)
    if images := image_provenance_from(workdir):
        reports["images"] = images
    return reports


REJECTED_LIMIT = 400_000  # bytes of text a failed attempt may hand back for its repair run


def rejected_documents(workdir: Path, files: list[tuple[Path, bytes]]) -> dict[str, str]:
    """The text documents of a rejected attempt, so its repair run corrects them, not rewrites."""
    kept: dict[str, str] = {}
    total = 0
    for path, data in files:
        rel = path.relative_to(workdir).as_posix()
        if ASSET.match(rel) or PACKAGE_FILE.match(rel):
            continue
        try:
            body = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        total += len(data)
        if total > REJECTED_LIMIT:
            return {}
        kept[rel] = body
    return kept


def cmd_fail(args: argparse.Namespace, rejected: dict[str, str] | None = None) -> int:
    """Report a failed attempt; ``rejected`` is the text of the documents Studio refused."""
    claim = load_claim(args.claim)
    reply = call_json(
        "POST",
        f"/attempts/{claim['attempt_id']}/fail",
        {
            "generation": claim["generation"],
            "failure_class": args.failure_class,
            "reason_code": args.reason,
            **({"detail": args.detail[:2000]} if args.detail else {}),
            **({"files": rejected} if rejected else {}),
        },
    )
    print(f"failed: task is now {reply.get('status')}")
    return 0


def cmd_collect(args: argparse.Namespace) -> int:
    claim = load_claim(args.claim)
    workdir = Path(args.workdir)
    raw = None if (workdir / ".studio").is_symlink() else read_regular(workdir / RESULT)
    try:
        result = json.loads(raw) if raw is not None else None
    except ValueError:
        result = None
    payload = result if isinstance(result, dict) else None
    outcome = payload.get("outcome") if payload is not None else None
    if payload is not None and outcome == "needs_human":
        args.failure_class, args.reason = "input", "needs_human"
        if payload.get("cause") == "unsourced_claim":
            args.reason = "claim.unsourced"
        args.detail = str(payload.get("reason", "The session requested editorial input"))
        return cmd_fail(args)
    recovery = None
    if outcome != "done":
        recovery = "result.invalid" if raw is not None else "result.missing"
        if claim["kind"] not in ("develop", "revise"):
            args.failure_class = "retryable" if raw is None else "input"
            args.reason = recovery
            args.detail = "The session did not write a valid result. Review the task and retry."
            return cmd_fail(args)
    base = f"/attempts/{claim['attempt_id']}"
    files = changed_files(workdir, Path(args.claim).with_name(SNAPSHOT))
    if claim.get("kind") != "package":
        # Only a package task writes package files: drop a stray one, keep the rest of the work.
        for stray in [p for p, _ in files if PACKAGE_FILE.match(p.relative_to(workdir).as_posix())]:
            print(f"ignored: {stray.relative_to(workdir).as_posix()} (package task only)")
        files = [f for f in files if not PACKAGE_FILE.match(f[0].relative_to(workdir).as_posix())]
    if claim["kind"] in ("develop", "revise") and not files:
        # No result and no file at all is an empty model answer, worth another attempt.
        args.failure_class = "retryable" if recovery == "result.missing" else "input"
        args.reason = recovery or "studio.output_missing"
        args.detail = "The session submitted no editorial output. Review the task and retry."
        return cmd_fail(args)
    try:
        validate_local(workdir, files)
    except StudioError as exc:
        args.failure_class, args.reason, args.detail = "input", "scenes.invalid", str(exc)
        return cmd_fail(args, rejected_documents(workdir, files))
    entries = []
    for path, data in files:
        rel = path.relative_to(workdir).as_posix()
        entry = {"path": rel, "sha256": sha256(data)}
        if ASSET.match(rel):
            status, text = call(
                "PUT",
                f"{base}/assets/{entry['sha256']}",
                body=data,
                headers={
                    "X-VE-Generation": str(claim["generation"]),
                    "X-VE-Path": rel,
                    "Content-Type": "application/octet-stream",
                },
            )
            if status >= 300:
                raise StudioError(
                    f"upload {rel}: HTTP {status}: {text.decode(errors='replace')[:300]}"
                )
            entry["media_type"] = "application/octet-stream"
        else:
            try:
                entry["body"] = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise StudioError(f"{rel} is not UTF-8 text and is not an asset path") from exc
            entry["media_type"] = "application/json" if rel.endswith(".json") else "text/markdown"
        entries.append(entry)
    usage = usage_from(args.usage_file)
    image_cost = image_cost_from(workdir)
    if image_cost:
        usage["image_cost_usd"] = image_cost
    body = {"generation": claim["generation"], "files": entries, "usage": usage}
    if claim["kind"] == "package":
        body["reports"] = package_reports(workdir, claim)
    else:
        reports: dict[str, object] = {}
        if images := image_provenance_from(workdir):
            reports["images"] = images
        if recovery:
            reports["result_recovery"] = recovery
        if reports:
            body["reports"] = reports
    status, data = call(
        "POST",
        f"{base}/complete",
        body=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    if status in (409, 422):
        error = json.loads(data).get("error", {})
        code = error.get("code", "studio.result_rejected")
        if code in ("attempt.stale", "attempt.cancelled"):
            print(f"completion refused: {code}, attempt={claim['attempt_id']}")
            return 0
        args.failure_class, args.reason = "input", code
        gaps = (error.get("details") or {}).get("documents", [])
        args.detail = str(error.get("message", "Studio rejected the editorial output"))
        if gaps:
            args.detail += ": " + "; ".join(f"{doc['path']}: {doc['problem']}" for doc in gaps)
        return cmd_fail(args)
    if status >= 300:
        raise StudioError(f"POST {base}/complete: HTTP {status}")
    reply = json.loads(data)
    if recovery and reply.get("status") == "succeeded":
        print(f"{recovery}: Studio accepted the editorial output, attempt={claim['attempt_id']}")
    print(f"completed: {json.dumps(reply)}")
    return 0


def cmd_request(args: argparse.Namespace) -> int:
    """Ask Studio to make a new Video. Uses a request token (not the runner token)."""
    text = Path(args.file).read_text() if args.file else args.text
    if not text or not text.strip():
        raise StudioError("give --text or --file with the brief or the script")
    payload = {"input_type": args.input_type, "input_text": text, "preset_key": args.preset}
    for key in ("mode", "language"):
        if getattr(args, key):
            payload[key] = getattr(args, key)
    body = json.dumps(payload).encode()
    url, token, context = settings()
    key = args.key or "cli-" + sha256(body)[:32]  # the same request twice is one request
    req = urllib.request.Request(
        f"{url}/v1/studio/requests",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Idempotency-Key": key,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120, context=context) as reply:
            print(reply.read().decode())
        return 0
    except urllib.error.HTTPError as exc:
        raise StudioError(
            f"request: HTTP {exc.code}: {exc.read().decode(errors='replace')[:500]}"
        ) from exc
    except OSError as exc:
        raise StudioError(f"request failed: {exc}") from exc


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("claim")
    c.add_argument("--kinds")
    c.add_argument("--wait", type=int, default=0)
    c.add_argument("--out", required=True)
    c.set_defaults(run=cmd_claim)
    m = sub.add_parser("materialize")
    m.add_argument("claim")
    m.add_argument("workdir")
    m.set_defaults(run=cmd_materialize)
    h = sub.add_parser("heartbeat")
    h.add_argument("claim")
    h.set_defaults(run=cmd_heartbeat)
    k = sub.add_parser("collect")
    k.add_argument("workdir")
    k.add_argument("claim")
    k.add_argument("--usage-file")
    k.set_defaults(run=cmd_collect)
    f = sub.add_parser("fail")
    f.add_argument("claim")
    f.add_argument(
        "--class", dest="failure_class", required=True, choices=["retryable", "input", "fatal"]
    )
    f.add_argument("--reason", required=True)
    f.add_argument("--detail")
    f.set_defaults(run=cmd_fail)
    e = sub.add_parser(
        "image-env", help="image settings of the claim for the session (runner only)"
    )
    e.add_argument("claim")
    e.add_argument("scratch")
    e.set_defaults(run=cmd_image_env)
    o = sub.add_parser(
        "photo-looks", help="which photos of a package carry foreign text or show another thing"
    )
    o.add_argument("claim")
    o.add_argument("workdir")
    o.set_defaults(run=cmd_photo_looks)
    r = sub.add_parser(
        "request", help="ask Studio for a new Video (a request token, not a runner token)"
    )
    r.add_argument("--preset", required=True)
    r.add_argument("--input-type", choices=["brief", "raw_script"], default="brief")
    r.add_argument("--text")
    r.add_argument("--file")
    r.add_argument("--mode", choices=["automatic", "assisted", "manual"])
    r.add_argument("--language")
    r.add_argument("--key", help="Idempotency-Key; default: a hash of the request")
    r.set_defaults(run=cmd_request)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except StudioError as exc:
        print(f"studio_client: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
