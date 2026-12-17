from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "visual_lab.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("visual_lab", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["visual_lab"] = module
    spec.loader.exec_module(module)
    return module


visual_lab = load()


def test_the_guard_is_quiet_when_both_stacks_are_down() -> None:
    assert visual_lab.guard("visual-lab", {"preprod": [], "visual-lab": []}, {}) == []


@pytest.mark.parametrize("target", ["preprod", "visual-lab"])
def test_the_guard_refuses_while_the_other_stack_runs(target: str) -> None:
    other = "visual-lab" if target == "preprod" else "preprod"
    projects = {"preprod": [], "visual-lab": []}
    projects[other] = [f"video-engines-{other}-api-1"]
    problems = visual_lab.guard(target, projects, {})
    assert problems and visual_lab.PROJECTS[other] in problems[0]


def test_the_guard_refuses_a_port_somebody_else_published() -> None:
    problems = visual_lab.guard(
        "visual-lab", {"preprod": [], "visual-lab": []}, {29000: "other-api"}
    )
    assert problems and "29000" in problems[0]


def test_the_guard_accepts_the_ports_the_target_stack_itself_publishes() -> None:
    # `make visual-lab-up` must stay idempotent while the lab is already running.
    ports = {29000: "video-engines-visual-lab-api-1"}
    assert visual_lab.guard("visual-lab", {"preprod": [], "visual-lab": []}, ports) == []


def test_only_the_preprod_port_set_is_shared() -> None:
    # Both stacks publish the same ports, so a new one has to be added to the guard as well.
    assert visual_lab.SHARED_PORTS == (65432, 65379, 29000, 29100, 29443, 29080)


def test_the_env_file_parser_reads_compose_key_values(tmp_path: Path) -> None:
    env = tmp_path / ".env.visual-lab"
    env.write_text(
        '# a comment\n\nVE_IMAGE_TAG=s7-86bd06e\nQUOTED="value"\nNOT_A_SETTING\n',
        encoding="utf-8",
    )
    assert visual_lab.read_env_file(env) == {"VE_IMAGE_TAG": "s7-86bd06e", "QUOTED": "value"}
