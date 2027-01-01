"""``media.render``: one editorial render bundle in, one vertical H.264/AAC MP4 out, on the CPU.

Contract (task type ``media.render``, task class ``render``, so the central ``render`` timeout
applies):

- input slots ``bundle`` (a zip, see :mod:`ve_worker_render.bundle`) and ``narration`` (an
  ``audio.narration`` zip) and output slot ``video``, or ``scenes`` for the per-scene preview
  zip (``render.scenes``, HyperFrames only);
- parameters in :class:`RenderParameters`;
- capability ``media.render``, reported ``validated`` only when every enabled renderer (Remotion,
  and HyperFrames with FFmpeg when ``VE_RENDER_RENDERERS`` lists it) are present;
- the voice is not here: the narration arrives as the audio artifact of the ``media.tts`` task
  (slot ``narration``), spoken once. This task never synthesizes speech;
- progress: phases ``stage``, ``narrate`` (read the narration), ``render``; no percentage;
- cancellation: the whole renderer process group, the browser included, is stopped.

The bundle is untrusted data. It is validated and unpacked by :func:`unpack`; nothing in it
is executed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import shutil
import signal
import subprocess
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from ve_contracts import humanoid
from ve_contracts.render_limits import CEILING_SECONDS
from ve_worker import OutputObject, TaskContext, TaskFailureError, WorkerSettings
from ve_worker.profile import Profiler
from ve_worker_render import audio_archive, bundle, hyperframes, music, output, segments

log = logging.getLogger("ve_worker_render")

CAPABILITY = "media.render"

# The same image-owned probe runs at build and registration; no skill supplies code.
RUNTIME_PROBE = bundle.REMOTION_DIR / "verify-runtime.mjs"
ADAPTER = "remotion-bundle"
THREE_TEMPLATES = (
    "biological_cell",
    "city_blocks",
    "compose",
    "dna_helix",
    "earth_globe",
    "environment_diorama",
    "exploded_assembly",
    "fractal_growth",
    "mechanical_system",
    "model_showcase",
    "molecular_structure",
    "network_graph",
    "optics_lab",
    "orbit_object",
    "particle_flow",
    "phone_mockup",
    "phyllotaxis",
    "scale_comparison",
    "solar_system",
    "terrain_cross_section",
    "wave_field",
)
ADAPTER_VERSION = "1"
# What each backend draws, named as the parity matrix names it (plan §27). HyperFrames reports its
# own list, so the page and this advertisement cannot drift apart.
REMOTION_FEATURES = (
    "2d",
    "captions",
    "transitions",
    "clips",
    "scene-deck@1",
    "story-run@1",
    "story-run-2.5d@1",
    "landscape",
    "scale",
    "compose@1",
    "compose@2",
    "glb",
    "animation-templates",
    "3d-templates",
    humanoid.FEATURE,
)


def renderer_features(enabled: tuple[str, ...]) -> dict[str, list[str]]:
    """What each enabled renderer draws, for the capability advertisement.

    HyperFrames reports its own list, which depends on what its image carries (three's build and the
    shared scene modules), so the server can gate on the deployed backend instead of a static list.
    """
    out: dict[str, list[str]] = {}
    for name in enabled:
        if name == "remotion":
            out[name] = list(REMOTION_FEATURES)
        elif name == "hyperframes":
            out[name] = list(hyperframes.features())
    return out


def renderer_templates(enabled: tuple[str, ...]) -> dict[str, list[str]]:
    """The 3D catalogue each enabled renderer can draw, for the capability advertisement.

    The coarse features say that a backend draws the catalogue; this says which templates are on
    the host, so a Studio package can be gated per template instead of finding the gap at render.
    """
    out: dict[str, list[str]] = {}
    for name in enabled:
        if name == "remotion":
            # Templates are named `<dir>@1` in a bundle, as THREE_TEMPLATES names them.
            out[name] = sorted(
                f"{path.parent.name}@1"
                for path in bundle.THREE_TEMPLATES_DIR.glob("*/template.json")
            )
        elif name == "hyperframes":
            out[name] = list(hyperframes.drawn_templates())
    return out


INPUT_SLOT = "bundle"
NARRATION_SLOT = "narration"
OUTPUT_SLOT = "video"
SCENES_SLOT = "scenes"
STOP_GRACE_SECONDS = 5.0
POLL_SECONDS = 1.0


def _scene_names(source: Path, scenes: list[dict[str, Any]]) -> list[str]:
    """The scene ids of a preview manifest: the bundle's own ids where its scenes carry one.

    ``bundle.unpack`` names the drawn scenes ``scene0``..; a Studio package names them ``S1``..
    in ``bundle.json``, and the preview API addresses each scene by that editorial id.
    """
    names = [str(scene["id"]) for scene in scenes]
    try:
        with zipfile.ZipFile(source) as archive:
            info = archive.getinfo("bundle.json")
            if info.file_size > bundle.MAX_FILE_BYTES:
                return names
            document = json.loads(archive.read(info))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return names
    original = document.get("scenes") if isinstance(document, dict) else None
    if not isinstance(original, list) or len(original) != len(names):
        return names
    return [
        scene["id"]
        if isinstance(scene, dict) and isinstance(scene.get("id"), str) and scene["id"]
        else fallback
        for fallback, scene in zip(names, original, strict=True)
    ]


def _write_scenes(target: Path, manifest: dict[str, Any], files: list[tuple[str, Path]]) -> None:
    """Write a ``render.scenes`` zip: ``manifest.json`` and each scene's MP4, copied as it is."""
    stamp = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(target, "w") as archive:
        entry = zipfile.ZipInfo("manifest.json", stamp)
        entry.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(entry, json.dumps(manifest, ensure_ascii=False, indent=1).encode())
        for name, path in files:
            entry = zipfile.ZipInfo(name, stamp)
            entry.compress_type = zipfile.ZIP_STORED
            with path.open("rb") as source, archive.open(entry, "w") as scene:
                shutil.copyfileobj(source, scene)


def _motion_warnings(target: Path, props: dict[str, Any], ctx: TaskContext) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return warnings
    start = 0
    fps = props["fps"]
    for scene in props["scenes"]:
        for shot in scene.get("shots", ()):
            if shot.get("template") != bundle.COMPOSE_TEMPLATE or not shot["params"]["motions"]:
                continue
            ctx.check()
            duration = shot["frames"] / fps
            try:
                result = subprocess.run(  # noqa: S603
                    [
                        ffmpeg,
                        "-nostdin",
                        "-hide_banner",
                        "-ss",
                        str((start + shot["start"]) / fps),
                        "-i",
                        str(target),
                        "-t",
                        str(duration),
                        "-an",
                        "-threads",
                        "1",
                        "-filter_threads",
                        "1",
                        "-vf",
                        f"freezedetect=n=0.003:d={0.8 * duration}",
                        "-f",
                        "null",
                        "-",
                    ],
                    capture_output=True,
                    timeout=90,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                log.warning("compose motion check unavailable for shot %s: %s", shot["id"], exc)
                continue
            if result.returncode == 0 and b"lavfi.freezedetect.freeze_start" in result.stderr:
                warnings.append({"code": "render.motion_static", "shot": shot["id"]})
            elif result.returncode:
                log.warning(
                    "compose motion check exited %s for shot %s", result.returncode, shot["id"]
                )
        start += scene["frames"]
    return warnings


class RenderSettings(BaseSettings):
    """``VE_RENDER_*``: what this host renders with."""

    model_config = SettingsConfigDict(env_prefix="VE_RENDER_", extra="ignore", frozen=True)

    node_modules: Path = bundle.REMOTION_DIR / "node_modules"
    concurrency: int = Field(default=1, ge=1, le=16)
    # Comma-separated renderers this worker offers. A bundle that asks for another is refused.
    renderers: str = "remotion"
    hyperframes_node_modules: Path = hyperframes.HYPERFRAMES_DIR / "node_modules"
    # Megabytes of rendered scene segments kept on the scratch volume; 0 draws whole videos.
    segment_cache_mb: int = Field(default=5120, ge=0)
    segment_cache_dir: Path | None = None

    @property
    def enabled(self) -> tuple[str, ...]:
        return tuple(r.strip() for r in self.renderers.split(",") if r.strip())


class RenderParameters(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    scale: float = Field(
        default=1.0, ge=0.25, le=1.0, description="1.0 renders at the bundle resolution"
    )
    max_seconds: float | None = Field(
        default=None, gt=0, le=CEILING_SECONDS, description="Longest narration"
    )


class RenderAdapter:
    def __init__(
        self,
        settings: WorkerSettings,
        render: RenderSettings | None = None,
        *,
        allow_chase_preview: bool = False,
        three_d_only: bool = False,
        animation_worker: bool = False,
        universal: bool = False,
        inspector: Callable[[Path, float, tuple[int, int]], Any] = output.inspect,
    ) -> None:
        # Opt in only from a dedicated development worker or local harness.
        self._allow_chase_preview = allow_chase_preview
        self._three_d_only = three_d_only
        self._animation_worker = animation_worker
        # One worker for every style: each bundle is drawn by the composition its version names.
        self._universal = universal
        self._render = render or RenderSettings()
        self._scratch = settings.scratch_dir
        self._inspect = inspector
        self._smoke = self._runtime_proof()
        self._profiler = Profiler(
            settings.local_store, scratch_dir=settings.scratch_dir, media=False
        )

    def _runtime_proof(self) -> dict[str, Any]:
        """Only probe the image's npm-ci tree, never a task or uploaded package."""
        root = self._render.node_modules.parent
        if "remotion" not in self._render.enabled or not (root / "package-lock.json").is_file():
            return {}
        try:
            node = shutil.which("node")
            if not node:
                return {}
            probe = subprocess.run(  # noqa: S603 - fixed image probe, no task input
                [node, str(RUNTIME_PROBE)],
                cwd=root,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=True,
                timeout=12,
                env={"PATH": os.environ.get("PATH", os.defpath)},
            )
            return dict(json.loads(probe.stdout))
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}

    def _missing(self) -> list[str]:
        missing = []
        enabled = self._render.enabled
        if (
            "remotion" in enabled
            and not (self._render.node_modules / ".bin" / "remotion").is_file()
        ):
            missing.append("remotion")
        if "hyperframes" in enabled:
            if not (self._render.hyperframes_node_modules / ".bin" / "hyperframes").is_file():
                missing.append("hyperframes")
            if shutil.which("ffmpeg") is None:
                missing.append("ffmpeg")
        # The backends this host can actually run; ``auto`` in a bundle is a request, not a backend.
        if not enabled or set(enabled) - {"remotion", "hyperframes"}:
            missing.append("renderers")
        if self._allow_chase_preview:
            if enabled != ("remotion",):
                missing.append("remotion-only")
            modules = self._render.node_modules
            for dependency in ("three", "@remotion/three", "@react-three/fiber"):
                if not (modules / dependency / "package.json").is_file():
                    missing.append(dependency)
            for component in ("ChaseBundle", "ChaseScene"):
                if not (modules.parent / f"src/prototype/{component}.tsx").is_file():
                    missing.append(component)
        return missing

    def runtime(self) -> dict[str, Any]:
        return {
            "adapter": ADAPTER,
            "adapter_version": ADAPTER_VERSION,
            **self._profiler.runtime(),
        }

    def capabilities(self) -> list[dict[str, Any]]:
        missing = self._missing()
        if self._universal:
            # One container draws every style, so it advertises each capability with its own
            # tools named: a missing three.js refuses 3D work and nothing else.
            return [
                self._render_report(missing),
                self._three_d_report(missing),
                *self._animation_reports(missing),
            ]
        if self._three_d_only:
            return [self._three_d_report(missing)]
        if self._animation_worker:
            return self._animation_reports(missing)
        return [self._render_report(missing)]

    def _render_report(self, missing: list[str]) -> dict[str, Any]:
        report: dict[str, Any] = {
            "capability": "media.render.chase" if self._allow_chase_preview else CAPABILITY,
            "version": ADAPTER_VERSION,
            "status": "failed" if missing else "validated",
            "details": {
                "path": "cpu",
                "missing": missing,
                "renderers": list(self._render.enabled),
                **({"runtime_smoke": self._smoke} if self._smoke else {}),
                "renderer_features": renderer_features(self._render.enabled),
                "renderer_templates": renderer_templates(self._render.enabled),
            },
        }  # fmt: skip
        if missing:
            report["reason_code"] = "render.tool_missing"
        return report

    def _three_d_report(self, missing: list[str]) -> dict[str, Any]:
        three_missing = self._three_d_missing()
        report: dict[str, Any] = {
            "capability": "media.render.3d",
            "version": ADAPTER_VERSION,
            "status": "failed" if missing or three_missing else "validated",
            "details": {
                "path": "cpu",
                "missing": [*missing, *three_missing],
                "renderers": list(self._render.enabled),
                **({"runtime_smoke": self._smoke} if self._smoke else {}),
                "templates": [f"{name}@1" for name in THREE_TEMPLATES],
            },
        }
        if missing or three_missing:
            report["reason_code"] = "render.three_d_unavailable"
        return report

    def _animation_reports(self, missing: list[str]) -> list[dict[str, Any]]:
        animation_missing = self._animation_missing()
        templates = [] if missing or animation_missing else [bundle.STORY_TEMPLATE]
        if templates and self._story_25d_available():
            templates.append(bundle.STORY_25D_TEMPLATE)
        if templates and self._scene_deck_available():
            templates.append(bundle.SCENE_DECK_TEMPLATE)
        if templates and self._compose_available():
            templates.append(bundle.COMPOSE_TEMPLATE)
            if self._compose2_available():
                templates.append(bundle.COMPOSE_V2_TEMPLATE)
        report: dict[str, Any] = {
            "capability": "media.render.animation",
            "version": ADAPTER_VERSION,
            "status": "failed" if missing or animation_missing else "validated",
            "details": {
                "path": "cpu",
                "missing": [*missing, *animation_missing],
                "renderers": list(self._render.enabled),
                **({"runtime_smoke": self._smoke} if self._smoke else {}),
                "templates": templates,
            },
        }
        if missing or animation_missing:
            report["reason_code"] = "render.animation_unavailable"
        return [
            report,
            *(
                {
                    "capability": f"{report['capability']}.template.{template.replace('@', '.v')}",
                    "version": ADAPTER_VERSION,
                    "status": "validated",
                    "details": {"template": template},
                }
                for template in templates
            ),
        ]

    def _three_d_missing(self) -> list[str]:
        missing = []
        for package in ("three", "@remotion/three", "@react-three/fiber"):
            if not (self._render.node_modules / package / "package.json").is_file():
                missing.append(package)
        for template in THREE_TEMPLATES:
            if not (bundle.THREE_TEMPLATES_DIR / template / "template.json").is_file():
                missing.append(template)
        return missing

    def _animation_missing(self) -> list[str]:
        missing = []
        # The animation compositions exist only in the Remotion project, so the worker must offer
        # it. A worker that also offers HyperFrames still draws these bundles with Remotion (see
        # the renderer choice below), which is what lets one universal worker serve every style.
        if "remotion" not in self._render.enabled:
            missing.append("remotion")
        for dependency in ("three", "@remotion/three", "@react-three/fiber"):
            if not (self._render.node_modules / dependency / "package.json").is_file():
                missing.append(dependency)
        for component in ("ChaseBundle", "ChaseScene", "Toba"):
            if not (self._render.node_modules.parent / f"src/prototype/{component}.tsx").is_file():
                missing.append(component)
        return missing

    def _story_25d_available(self) -> bool:
        prototype = self._render.node_modules.parent / "src/prototype"
        sums = prototype / "SHA256SUMS"
        try:
            expected: dict[str, str] = {}
            for line in sums.read_text().splitlines():
                parts = line.split(maxsplit=1)
                if len(parts) == 2:
                    expected[parts[1].lstrip("* ")] = parts[0]
            return all(
                (path := prototype / name).is_file()
                and expected.get(name) == hashlib.sha256(path.read_bytes()).hexdigest()
                for name in ("ChaseScene.tsx", "ChaseBundle.tsx")
            )
        except OSError:
            return False

    def _scene_deck_available(self) -> bool:
        return self._animation_checksums_match(
            ("ChaseBundle.tsx", "ChaseScene.tsx", "SceneDeck.tsx")
        )

    def _compose_available(self) -> bool:
        return self._animation_checksums_match(
            (
                "ChaseBundle.tsx",
                "../three/compose/ComposeScene.tsx",
                "../three/compose/figure.ts",
                "../three/compose/state.ts",
                "../three/templates/compose/template.json",
                # The evaluator the re-exported modules call: without it the components cannot
                # place anything, so compose is not available either.
                "../shared/scene-3d.js",
                "../three/compose/Person.tsx",
                "../shared/scene-3d-rig.js",
                "../shared/scene-3d-stage.js",
            )
        )

    def _compose2_available(self) -> bool:
        """compose@2 needs its own runtime beside the compose@1 components it draws with."""
        return self._compose_available() and self._animation_checksums_match(
            ("../three/compose2/parts.ts", "../three/compose2/texture.ts")
        )

    def _animation_checksums_match(self, names: tuple[str, ...]) -> bool:
        prototype = self._render.node_modules.parent / "src/prototype"
        sums = prototype / "SHA256SUMS"
        try:
            checksums = {}
            for line in sums.read_text().splitlines():
                parts = line.split(maxsplit=1)
                if len(parts) == 2:
                    checksums[parts[1].lstrip("* ")] = parts[0]
            for name in names:
                component = prototype / name
                if not component.is_file() or hashlib.sha256(
                    component.read_bytes()
                ).hexdigest() != checksums.get(name):
                    return False
            return True
        except OSError:
            return False

    def _auto_renderer(self, props: dict[str, Any], scale: float) -> tuple[str, dict[str, Any]]:
        """The first enabled backend that draws everything this bundle needs.

        ``auto`` is resolved from what the host actually carries, in the operator's order, so a
        Studio package is never swapped for a backend the operator did not choose (plan §27). A
        bundle no enabled backend draws fails by name with the features each one misses.
        """
        needed = bundle.required_features(props, scale)
        missing: dict[str, list[str]] = {}
        for name in self._render.enabled:
            if name == "remotion":
                gaps = [feature for feature in needed if feature not in REMOTION_FEATURES]
            elif name == "hyperframes":
                gaps = list(hyperframes.gaps(props, scale))
            else:
                gaps = list(needed)
            if not gaps:
                return name, {"needed": needed, "missing": missing}
            missing[name] = gaps
        raise TaskFailureError(
            "render.capability_gap",
            failure_class="fatal",
            detail={
                "renderer": "auto",
                "needed": needed,
                "missing": missing,
                "offered": list(self._render.enabled),
            },
        )

    def telemetry(self) -> dict[str, Any]:
        return self._profiler.telemetry()

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        try:
            params = RenderParameters.model_validate(ctx.parameters)
        except ValidationError as exc:
            problems = [".".join(str(p) for p in e["loc"]) or "$" for e in exc.errors()]
            raise TaskFailureError(
                "render.invalid_parameters", failure_class="fatal", detail={"fields": problems}
            ) from None
        outputs = {slot["name"]: slot for slot in ctx.spec.get("outputs", [])}
        preview = set(outputs) == {SCENES_SLOT}
        if (not preview and set(outputs) != {OUTPUT_SLOT}) or sorted(
            i["name"] for i in ctx.inputs
        ) != sorted([INPUT_SLOT, NARRATION_SLOT]):
            raise TaskFailureError(
                "task.contract_mismatch",
                failure_class="fatal",
                detail={
                    "inputs": [INPUT_SLOT, NARRATION_SLOT],
                    "outputs": [OUTPUT_SLOT, SCENES_SLOT],
                },
            )

        ctx.progress("stage")
        source = ctx.stage_input(INPUT_SLOT)
        public = ctx.scratch / "public"
        public.mkdir()
        try:
            props = bundle.unpack(
                source,
                public,
                check=ctx.check,
                chase_preview=self._allow_chase_preview,
                animation_worker=self._animation_worker,
                universal=self._universal,
            )
            # Which composition draws this bundle, decided by the bundle's own version.
            drawn_by_animation = props.pop("animation", self._animation_worker)
            # An explicit request is never replaced by another backend (plan §27): the producer
            # asked for this renderer, so the reason is reported and recoverable.
            renderer = props.pop("renderer")
            fallback = props.pop("renderer_reason")
            track = props.pop("music")
            requested = renderer
            choice: dict[str, Any] | None = None
            if renderer == "auto":
                renderer, choice = self._auto_renderer(props, params.scale)
            elif renderer not in self._render.enabled:
                raise TaskFailureError(
                    "render.renderer_unavailable",
                    failure_class="fatal",
                    detail={"renderer": renderer, "offered": list(self._render.enabled)},
                )
            # A preview is drawn scene by scene and never falls back to the whole video.
            if preview and renderer != "hyperframes":
                raise TaskFailureError(
                    "render.segments_unavailable",
                    failure_class="fatal",
                    detail={"reason": "renderer", "renderer": renderer},
                )
            templates = [
                shot.get("template")
                for scene in props["scenes"]
                for shot in scene.get("shots", [])
                if "template" in shot
            ]
            if (
                self._animation_worker
                and not self._universal
                and (
                    not templates
                    or any(
                        template
                        not in (
                            bundle.STORY_TEMPLATE,
                            bundle.STORY_25D_TEMPLATE,
                            bundle.SCENE_DECK_TEMPLATE,
                            bundle.COMPOSE_TEMPLATE,
                        )
                        for template in templates
                    )
                )
            ):
                raise TaskFailureError("render.animation_story_required", failure_class="fatal")
            animation = {
                bundle.CHASE_TEMPLATE,
                bundle.STORY_TEMPLATE,
                bundle.STORY_25D_TEMPLATE,
                bundle.SCENE_DECK_TEMPLATE,
            }
            if drawn_by_animation or self._allow_chase_preview:
                animation.add(bundle.COMPOSE_TEMPLATE)
            production_three = any(template not in animation for template in templates)
            if self._three_d_only and not production_three:
                raise TaskFailureError("render.three_d_required", failure_class="fatal")
            # The page brings its own three for the declarative shots it draws, so those do not
            # need the Remotion 3D worker; a template it does not draw is the named gap below,
            # reported against the requested backend instead of a different worker.
            if (
                production_three
                and renderer != "hyperframes"
                and not self._three_d_only
                and not self._universal
            ):
                raise TaskFailureError("render.three_d_worker_required", failure_class="fatal")
            chase_preview = any(template in animation for template in templates)
            if renderer == "hyperframes":
                cannot = hyperframes.gaps(props, params.scale)
                if cannot:
                    # What HyperFrames cannot draw fails by name instead of being drawn by
                    # Remotion: a fallback run is not evidence for the requested backend (B4).
                    raise TaskFailureError(
                        "render.capability_gap",
                        failure_class="fatal",
                        detail={"renderer": "hyperframes", "gaps": list(cannot)},
                    )
                hyperframes.check(props, params.scale)
            ctx.progress("narrate")
            seconds, spoken = bundle.apply_narration(
                props, public, ctx.stage_input(NARRATION_SLOT), ctx.check
            )
        except audio_archive.NarrationMismatchError as exc:
            log.error("narration refused: %s", json.dumps(str(exc))[1:-1])
            raise TaskFailureError("render.narration_mismatch", failure_class="fatal") from None
        except (bundle.BundleError, audio_archive.NarrationError) as exc:
            log.error("bundle refused: %s", json.dumps(str(exc))[1:-1])
            raise TaskFailureError(
                "render.bundle_invalid", failure_class="fatal", detail={"issue": str(exc)[:300]}
            ) from None
        limit = params.max_seconds or bundle.duration_limit()
        if seconds > limit:
            raise TaskFailureError(
                "render.too_long",
                failure_class="fatal",
                detail={"seconds": round(seconds, 1), "max_seconds": limit},
            )

        target = ctx.scratch / "output.mp4"
        errors = ctx.scratch / f"{renderer}.log"

        if preview:
            try:
                archive, counts = self._preview_scenes(
                    source, props, public, ctx, errors, params.scale
                )
            except segments.SegmentUnavailableError as exc:
                log.error("a scene preview cannot be drawn on its own: %s", exc.reason)
                raise TaskFailureError(
                    "render.segments_unavailable",
                    failure_class="fatal",
                    detail={"reason": exc.reason},
                ) from None
            return {
                SCENES_SLOT: OutputObject(
                    artifact_type=outputs[SCENES_SLOT]["artifact_type"],
                    path=archive,
                    media_type="application/zip",
                    provenance={
                        "adapter": ADAPTER,
                        "adapter_version": ADAPTER_VERSION,
                        "renderer": renderer,
                        **({"renderer_requested": requested} if requested != renderer else {}),
                        **({"renderer_choice": choice} if choice else {}),
                        "renderer_fallback": fallback,
                        "narration": {
                            k: spoken.get(k)
                            for k in ("engine", "model", "nfe", "voice", "reuse_key")
                        },
                        "music": None,
                        "acceleration": "cpu",
                        "parameters": params.model_dump(),
                        "inputs": [i["artifact_id"] for i in ctx.inputs],
                        "scenes": len(props["scenes"]),
                        "duration_seconds": round(seconds, 3),
                        "timeline": bundle.timeline(props),
                        "segments": counts,
                    },
                )
            }

        def draw() -> int:
            ctx.progress("render")
            if renderer == "hyperframes":
                return self._render_hyperframes(props, public, target, ctx, errors, params.scale)
            if chase_preview:
                props["renderScale"] = params.scale
            props_file = ctx.scratch / "props.json"
            props_file.write_text(json.dumps(props, ensure_ascii=False))
            argv = bundle.command(
                self._render.node_modules.resolve(),
                public,
                props_file,
                target,
                params.scale,
                self._render.concurrency,
                chase_preview=chase_preview,
                animation_worker=drawn_by_animation,
            )
            return run_renderer(
                argv,
                ctx,
                errors,
                cwd=self._render.node_modules.resolve().parent
                if chase_preview or drawn_by_animation
                else None,
            )

        segment_warning: dict[str, str] | None = None
        drawn: dict[str, int] | None = None
        if renderer == "hyperframes" and self._render.segment_cache_mb > 0:
            try:
                drawn = self._render_segments(props, public, target, ctx, errors, params.scale)
            except segments.SegmentUnavailableError as exc:
                log.warning("scene segments unavailable (%s): drawing the whole video", exc.reason)
                segment_warning = {"code": "render.segments_unavailable", "reason": exc.reason}
                target.unlink(missing_ok=True)
                shutil.rmtree(ctx.scratch / "hf-segments", ignore_errors=True)
        code = 0 if drawn is not None else draw()
        pictured = 0
        dropped: dict[str, None] = {}  # the scenes that lost their model, in order
        if code != 0:
            # A registered model that cannot be drawn costs its scene the model, not the video.
            for scene in props["scenes"]:
                for shot in scene.get("shots") or []:
                    if bundle.show_picture(shot):
                        pictured += 1
                        dropped[str(scene.get("id"))] = None
            if pictured:
                tail = errors.read_text(errors="replace")[-2000:]
                log.warning(
                    "render exit code %s; drawing %s model shots as pictures: %s",
                    code,
                    pictured,
                    json.dumps(tail)[1:-1],
                )
                target.unlink(missing_ok=True)
                shutil.rmtree(ctx.scratch / "hf-project", ignore_errors=True)
                shutil.rmtree(ctx.scratch / "hf-segments", ignore_errors=True)
                code = draw()
        if code != 0:
            self._fail(code, errors)
        if not target.is_file() or target.stat().st_size == 0:
            raise TaskFailureError("render.output_invalid", failure_class="fatal")
        if track is not None:
            target = self._mix_music(track, public, target, ctx, errors)
        ctx.progress("verify")
        try:
            self._inspect(target, params.scale, (props["width"], props["height"]))
        except output.OutputError as exc:
            log.error("render output refused: %s", exc.reason)
            raise TaskFailureError(
                "render.output_invalid", failure_class="fatal", detail={"reason": exc.reason}
            ) from None
        warnings = _motion_warnings(target, props, ctx)
        if segment_warning:
            warnings = [*warnings, segment_warning]
        if pictured:
            warnings = [
                *warnings,
                {
                    "code": "render.models_shown_as_pictures",
                    "shots": str(pictured),
                    "scenes": ",".join(dropped),
                },
            ]
        return {
            OUTPUT_SLOT: OutputObject(
                artifact_type=outputs[OUTPUT_SLOT]["artifact_type"],
                path=target,
                media_type="video/mp4",
                provenance={
                    "adapter": ADAPTER,
                    "adapter_version": ADAPTER_VERSION,
                    "renderer": renderer,
                    **({"renderer_requested": requested} if requested != renderer else {}),
                    **({"renderer_choice": choice} if choice else {}),
                    "renderer_fallback": fallback,
                    "narration": {
                        k: spoken.get(k) for k in ("engine", "model", "nfe", "voice", "reuse_key")
                    },
                    "music": (
                        {k: track[k] for k in ("license", "gain_db", "duck")} if track else None
                    ),
                    "acceleration": "cpu",
                    "parameters": params.model_dump(),
                    "inputs": [i["artifact_id"] for i in ctx.inputs],
                    "scenes": len(props["scenes"]),
                    "duration_seconds": round(seconds, 3),
                    "timeline": bundle.timeline(props),
                    **({"segments": drawn} if drawn is not None else {}),
                    **({"warnings": warnings} if warnings else {}),
                },
            )
        }

    def _preview_scenes(
        self,
        source: Path,
        props: dict[str, Any],
        public: Path,
        ctx: TaskContext,
        errors: Path,
        scale: float = 1.0,
    ) -> tuple[Path, dict[str, int]]:
        """One muxed MP4 per scene, zipped with its manifest: the ``render.scenes`` preview.

        Each scene is drawn alone and paired with its own narration, without music. A preview
        never falls back to the whole video: a scene that cannot be drawn alone raises
        :class:`segments.SegmentUnavailableError`.
        """
        scenes = props["scenes"]
        names = _scene_names(source, scenes)
        ctx.progress("render")
        folder = ctx.scratch / "scene-previews"
        folder.mkdir(parents=True)
        files: list[tuple[str, Path]] = []
        entries: list[dict[str, Any]] = []
        reused = 0
        for index, scene in enumerate(scenes):
            ctx.check()
            part, key, kept = self._segment(props, index, public, ctx, errors, scale)
            reused += int(kept)
            audio = ctx.scratch / "hf-segments" / f"scene{index:03d}.wav"
            try:
                hyperframes.narration({**props, "scenes": [scene]}, public, audio)
            except bundle.BundleError as exc:
                log.warning("narration refused: %s", json.dumps(str(exc))[1:-1])
                raise segments.SegmentUnavailableError("narration") from None
            ctx.check()
            name = f"scene{index + 1:03d}.mp4"
            target = folder / name
            code = run_renderer(hyperframes.mux(part, audio, target), ctx, errors, append=True)
            if code != 0 or not target.is_file() or target.stat().st_size == 0:
                raise segments.SegmentUnavailableError("mux")
            try:
                self._inspect(target, scale, (props["width"], props["height"]))
            except output.OutputError as exc:
                log.error("scene preview refused: %s", exc.reason)
                raise segments.SegmentUnavailableError("output") from None
            files.append((name, target))
            entries.append(
                {
                    "id": names[index],
                    "file": name,
                    "key": key,
                    "frames": scene["frames"],
                    "seconds": round(scene["frames"] / props["fps"], 3),
                }
            )
        manifest = {"version": 1, "fps": props["fps"], "scenes": entries}
        archive = ctx.scratch / "scenes.zip"
        _write_scenes(archive, manifest, files)
        return archive, {"total": len(scenes), "reused": reused}

    def _mix_music(
        self, track: dict[str, Any], public: Path, rendered: Path, ctx: TaskContext, errors: Path
    ) -> Path:
        """Mix the version 4 music track under the narration of the finished MP4."""
        ctx.progress("mix")
        mixed = ctx.scratch / "mixed.mp4"
        try:
            argv = music.mix(
                rendered,
                public / track["file"],
                mixed,
                seconds=music.video_seconds(rendered),
                meta=track,
            )
        except music.MusicError as exc:
            log.error("music refused: %s", json.dumps(str(exc))[1:-1])
            raise TaskFailureError("render.output_invalid", failure_class="fatal") from None
        code = run_renderer(argv, ctx, errors, append=True)
        if code != 0 or not mixed.is_file() or mixed.stat().st_size == 0:
            raise TaskFailureError("render.music_failed", failure_class="fatal")
        return mixed

    def _render_hyperframes(
        self,
        props: dict[str, Any],
        public: Path,
        target: Path,
        ctx: TaskContext,
        errors: Path,
        scale: float = 1.0,
    ) -> int:
        """Picture with HyperFrames, narration from the WAV files, muxed with FFmpeg."""
        page = hyperframes.project(props, public, ctx.scratch / "hf-project", scale)
        picture = ctx.scratch / "picture.mp4"
        code = run_renderer(
            hyperframes.command(
                self._render.hyperframes_node_modules.resolve(),
                page,
                picture,
                props["fps"],
                self._render.concurrency,
            ),
            ctx,
            errors,
            cwd=hyperframes.HYPERFRAMES_DIR,
            env={"DO_NOT_TRACK": "1", "HYPERFRAMES_NO_TELEMETRY": "1"},
        )
        if code != 0:
            return code
        try:
            hyperframes.narration(props, public, ctx.scratch / "narration.wav")
        except bundle.BundleError as exc:
            log.error("narration refused: %s", json.dumps(str(exc))[1:-1])
            raise TaskFailureError("render.bundle_invalid", failure_class="fatal") from None
        ctx.check()
        return run_renderer(
            hyperframes.mux(picture, ctx.scratch / "narration.wav", target),
            ctx,
            errors,
            append=True,
        )

    @property
    def _segment_root(self) -> Path:
        return self._render.segment_cache_dir or self._scratch / "scene-segments"

    def _render_segments(
        self,
        props: dict[str, Any],
        public: Path,
        target: Path,
        ctx: TaskContext,
        errors: Path,
        scale: float = 1.0,
    ) -> dict[str, int] | None:
        """Draw the HyperFrames video scene by scene and join the pieces; None draws it whole.

        A video shorter than :data:`segments.SEGMENT_MIN_SECONDS` uses segments only when one of
        them is already cached. A failure after segments were chosen raises
        :class:`segments.SegmentUnavailableError` and the caller draws the whole video instead.
        """
        scenes = props["scenes"]
        total = sum(scene["frames"] for scene in scenes) / props["fps"]
        if total < segments.SEGMENT_MIN_SECONDS and not self._any_cached(props, public, ctx, scale):
            return None
        ctx.progress("render")
        parts: list[Path] = []
        reused = 0
        for index in range(len(scenes)):
            ctx.check()
            part, _, kept = self._segment(props, index, public, ctx, errors, scale)
            parts.append(part)
            reused += int(kept)
        joined = ctx.scratch / "hf-segments" / "joined.mp4"
        ctx.check()
        code = run_renderer(segments.concat(parts, joined), ctx, errors, append=True)
        if code != 0 or not joined.is_file() or joined.stat().st_size == 0:
            raise segments.SegmentUnavailableError("concat")
        narration = ctx.scratch / "hf-segments" / "narration.wav"
        try:
            hyperframes.narration(props, public, narration)
        except bundle.BundleError as exc:
            log.warning("narration refused: %s", json.dumps(str(exc))[1:-1])
            raise segments.SegmentUnavailableError("narration") from None
        ctx.check()
        code = run_renderer(hyperframes.mux(joined, narration, target), ctx, errors, append=True)
        if code != 0 or not target.is_file() or target.stat().st_size == 0:
            raise segments.SegmentUnavailableError("mux")
        return {"total": len(scenes), "reused": reused}

    def _any_cached(
        self, props: dict[str, Any], public: Path, ctx: TaskContext, scale: float
    ) -> bool:
        if not segments.any_stored(self._segment_root):
            return False
        for index in range(len(props["scenes"])):
            _, key = self._scene_page(props, index, public, ctx, scale)
            if segments.has(self._segment_root, key):
                return True
        return False

    def _scene_page(
        self,
        props: dict[str, Any],
        index: int,
        public: Path,
        ctx: TaskContext,
        scale: float,
    ) -> tuple[Path, str]:
        """The one-scene HyperFrames project of a scene and its content key, built once."""
        page = ctx.scratch / "hf-segments" / f"{index:03d}"
        if not page.is_dir():
            single = {**props, "scenes": [props["scenes"][index]]}
            hyperframes.project(single, public, page, scale)
        key = segments.key(page, fps=props["fps"], renderer_lock=hyperframes.lock_digest())
        return page, key

    def _segment(
        self,
        props: dict[str, Any],
        index: int,
        public: Path,
        ctx: TaskContext,
        errors: Path,
        scale: float = 1.0,
    ) -> tuple[Path, str, bool]:
        """One scene drawn alone as a silent MP4: the file, its key, and whether it came from cache.

        Raises :class:`segments.SegmentUnavailableError` when the renderer fails or the segment does
        not have the frame count the bundle declares for that scene.
        """
        page, key = self._scene_page(props, index, public, ctx, scale)
        part = ctx.scratch / "hf-segments" / f"scene{index:03d}.mp4"
        limit = self._render.segment_cache_mb * 1024 * 1024
        if limit > 0 and segments.fetch(self._segment_root, key, part):
            return part, key, True
        ctx.check()
        code = run_renderer(
            hyperframes.command(
                self._render.hyperframes_node_modules.resolve(),
                page,
                part,
                props["fps"],
                self._render.concurrency,
            ),
            ctx,
            errors,
            cwd=hyperframes.HYPERFRAMES_DIR,
            env={"DO_NOT_TRACK": "1", "HYPERFRAMES_NO_TELEMETRY": "1"},
            append=True,
        )
        if code != 0:
            raise segments.SegmentUnavailableError("render")
        if segments.frame_count(part) != props["scenes"][index]["frames"]:
            part.unlink(missing_ok=True)
            raise segments.SegmentUnavailableError("frames")
        if limit > 0:
            segments.store(self._segment_root, key, part, max_bytes=limit)
        return part, key, False

    @staticmethod
    def _fail(code: int, errors: Path) -> None:
        tail = errors.read_text(errors="replace")[-2000:]
        log.error("the renderer failed with exit code %s: %s", code, json.dumps(tail)[1:-1])
        if "No space left on device" in tail or "ENOSPC" in tail:
            raise TaskFailureError("storage.scratch_full", failure_class="transient")
        if code < 0:  # stopped by a signal, for example the memory limit
            raise TaskFailureError(
                "render.killed", failure_class="transient", detail={"signal": -code}
            )
        raise TaskFailureError("render.failed", failure_class="fatal", detail={"exit_code": code})


def run_renderer(
    argv: list[str],
    ctx: TaskContext,
    errors: Path,
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    append: bool = False,
) -> int:
    """Run to completion. Cancellation or fencing stops the renderer and its browser."""
    # The renderer's temporary files stay in the attempt's scratch directory.
    environment = {**os.environ, "TMPDIR": str(ctx.scratch), **(env or {})}
    with errors.open("a" if append else "w") as log_file:
        process = subprocess.Popen(  # noqa: S603  fixed argv, no shell
            argv,
            cwd=cwd or bundle.REMOTION_DIR,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        while True:
            try:
                return process.wait(POLL_SECONDS)
            except subprocess.TimeoutExpired:
                ctx.progress("render")
    finally:
        if process.poll() is None:
            _signal_group(process.pid, signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(STOP_GRACE_SECONDS)
        _signal_group(process.pid, signal.SIGKILL)  # whatever the renderer left behind
        process.wait()


def _signal_group(group: int, sig: signal.Signals) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, sig)
