from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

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


def test_the_guard_does_not_stop_the_lab_for_the_ephemeral_stack() -> None:
    # The lab publishes no host port, so a running ephemeral PREPROD collides with nothing.
    projects = {"preprod": ["video-engines-preprod-api-1"], "visual-lab": []}
    expected = visual_lab.expected_ports("visual-lab", {})
    assert expected == ()
    assert (
        visual_lab.guard("visual-lab", projects, {29000: "video-engines-preprod-api-1"}, expected)
        == []
    )


def test_the_preprod_guard_covers_its_whole_port_set() -> None:
    expected = visual_lab.expected_ports("preprod", {})
    problems = visual_lab.guard(
        "preprod", {"preprod": [], "visual-lab": []}, {29443: "other-proxy"}, expected
    )
    assert problems and "29443" in problems[0]


def test_the_guard_refuses_a_debug_port_somebody_else_published() -> None:
    settings = {"VE_VISUAL_LAB_DEBUG": "1"}
    expected = visual_lab.expected_ports("visual-lab", settings)
    assert 29000 in expected
    problems = visual_lab.guard(
        "visual-lab", {"preprod": [], "visual-lab": []}, {29000: "other-api"}, expected
    )
    assert problems and "29000" in problems[0]


def test_the_guard_accepts_the_ports_the_target_stack_itself_publishes() -> None:
    # `make visual-lab-up` must stay idempotent while the lab is already running.
    ports = {29000: "video-engines-visual-lab-api-1"}
    expected = visual_lab.expected_ports("visual-lab", {"VE_VISUAL_LAB_DEBUG": "true"})
    assert visual_lab.guard("visual-lab", {"preprod": [], "visual-lab": []}, ports, expected) == []


def test_the_lab_publishes_nothing_unless_debugging() -> None:
    assert visual_lab.expected_ports("visual-lab", {"VE_VISUAL_LAB_DEBUG": "0"}) == ()
    assert visual_lab.expected_ports("visual-lab", {}) == ()


def test_only_the_preprod_port_set_is_shared() -> None:
    # Both stacks would take the same ports if the lab still published them.
    assert visual_lab.PREPROD_PORTS == (65432, 65379, 29000, 29100, 29443, 29080)


def test_the_env_file_parser_reads_compose_key_values(tmp_path: Path) -> None:
    env = tmp_path / ".env.visual-lab"
    env.write_text(
        '# a comment\n\nVE_IMAGE_TAG=s7-86bd06e\nQUOTED="value"\nNOT_A_SETTING\n',
        encoding="utf-8",
    )
    assert visual_lab.read_env_file(env) == {"VE_IMAGE_TAG": "s7-86bd06e", "QUOTED": "value"}
