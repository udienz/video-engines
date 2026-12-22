"""The runner's engine choice: manual when configured, measured-cheapest when the day is tight."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "runner" / "run-session.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_session", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_session"] = module
    spec.loader.exec_module(module)
    return module


session = load()
BUDGET = {
    "daily_limit_usd": 10.0,
    "spent_today_usd": 9.0,
    "remaining_usd": 1.0,
    "engine_avg_usd": {"claude": 0.98, "codex": 0.4},
    "engine_samples": {"claude": 12, "codex": 5},
    "min_samples": 3,
    "measured_days": 30,
}


@pytest.fixture
def automatic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_AI_ENGINE", "auto")
    monkeypatch.setenv("VE_AI_PRIMARY", "claude")
    monkeypatch.setenv("VE_AI_FALLBACK", "codex")
    monkeypatch.setenv("VE_AI_MAX_FALLBACKS", "1")


def test_a_manual_engine_is_never_reordered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_AI_ENGINE", "claude")
    assert session.engines() == ["claude"]
    assert session.budget_order(["claude"], BUDGET) == ["claude"]


@pytest.mark.parametrize(
    ("kind", "preset"),
    [("develop", "storytelling-short")]
    + [
        (kind, "science-short")
        for kind in ("discover", "develop", "translate", "revise", "scene_visual")
    ],
)
def test_opencode_session_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, preset: str
) -> None:
    studio = tmp_path / "work" / ".studio"
    studio.mkdir(parents=True)
    (studio / "task.json").write_text(json.dumps({"kind": kind, "preset_key": preset}))
    key = tmp_path / "key"
    key.write_text("synthetic-only")
    cli = tmp_path / "editor"
    cli.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
assert "VE_STUDIO_TOKEN" not in os.environ
assert "synthetic-only" not in str(sys.argv)
config = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])
assert config["permission"]["websearch"] == config["permission"]["question"] == "deny"
provider = config["provider"]["ninerouter"]
assert provider["options"]["apiKey"].startswith("{file:")
if provider["options"]["baseURL"] == "https://first.invalid/v1":
    print(json.dumps({"type":"error", "error":{"data":{"statusCode":503}}}))
    sys.exit(1)
assert provider["options"]["baseURL"] == "https://router.example/v1"
assert sys.argv[1:-1] == ["run", "--standalone", "--auto", "--format", "json", "--model", "ninerouter/main"]
assert "CLAUDE_SKILL_DIR" in sys.argv[-1]
assert ".studio/result.json" in sys.argv[-1]
task = json.loads(Path(".studio/task.json").read_text())
Path(".studio/result.json").write_text(json.dumps({"outcome": "done", "reason": task["preset_key"]}))
print(json.dumps({"type": "text", "part": {"text": "done"}}))
# A CLI stopped by the deadline after its result exits like `timeout` does.
sys.exit(124 if task["kind"] in ("develop", "translate") else 0)
""")
    cli.chmod(0o700)
    monkeypatch.setenv("VE_AI_ENGINE", "opencode")
    monkeypatch.setenv("VE_STUDIO_TOKEN", "fixture")
    monkeypatch.setenv("VE_9ROUTER_KEY_FILE", str(key))
    monkeypatch.setenv("VE_9ROUTER_URL", "https://router.example/v1")
    monkeypatch.setenv("VE_OPENCODE_MODEL", "ninerouter/main")
    monkeypatch.setenv("OPENCODE_BIN", str(cli))
    monkeypatch.delenv("RUN_AS", raising=False)
    prompt = SCRIPT.parent / "prompts" / f"studio-{kind}.md"
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(tmp_path), str(prompt), "30"])
    if kind == "translate":
        routes = [
            {"base_url": f"https://{host}/v1", "model": "main", "api_key": "synthetic-only"}
            for host in ("first.invalid", "router.example")
        ]
        (tmp_path / "claim.json").write_text(json.dumps({"production": {"chat": routes}}))
        (tmp_path / "secrets").mkdir()
        for i in range(len(routes)):
            (tmp_path / "secrets" / f"chat-key-{i}").write_text("synthetic-only")
        heartbeat = tmp_path / "trusted/scripts/studio_client.py"
        heartbeat.parent.mkdir(parents=True)
        heartbeat.write_text("print('{\"cancel_requested\":false}')")
        monkeypatch.setenv("VE_AI_ENGINE", "claude")
        monkeypatch.setenv("VE_9ROUTER_URL", "https://unconfigured.invalid/v1")
    session.main()
    assert json.loads((studio / "result.json").read_text())["reason"] == preset
    usage = json.loads((tmp_path / "usage.json").read_text())
    assert usage["engine"] == "opencode" and usage["cost_basis"] == "unknown"
    assert usage["usage"]["agents"][0]["model"] == "ninerouter/main"
    if kind == "translate":
        assert [a["outcome"] for a in usage["usage"]["agents"]] == ["provider", "timeout"]
        assert "synthetic-only" not in json.dumps(usage)


def test_opencode_step_finish_reports_tokens_and_positive_cost() -> None:
    output = "\n".join(
        [
            json.dumps(
                {
                    "type": "step_finish",
                    "part": {
                        "type": "step-finish",
                        "cost": 0.02,
                        "tokens": {
                            "input": 100,
                            "output": 20,
                            "reasoning": 5,
                            "cache": {"read": 30, "write": 10},
                        },
                    },
                }
            ),
            json.dumps(
                {
                    "type": "step_finish",
                    "part": {
                        "type": "step-finish",
                        "cost": 0.03,
                        "tokens": {
                            "input": 50,
                            "output": 10,
                            "reasoning": 0,
                            "cache": {"read": 0, "write": 0},
                        },
                    },
                }
            ),
            json.dumps({"type": "text", "part": {"text": "done"}}),
        ]
    )
    reason, report = session.decode("opencode", output, 0)
    assert reason == "completed"
    assert report["usage"] == {"input_tokens": 190, "output_tokens": 35}
    assert report["total_cost_usd"] == pytest.approx(0.05)


def test_opencode_step_finish_zero_cost_stays_unknown() -> None:
    output = "\n".join(
        [
            json.dumps(
                {
                    "type": "step_finish",
                    "part": {
                        "type": "step-finish",
                        "cost": 0,
                        "tokens": {
                            "input": 100,
                            "output": 20,
                            "reasoning": 0,
                            "cache": {"read": 0, "write": 0},
                        },
                    },
                }
            ),
            json.dumps({"type": "text", "part": {"text": "done"}}),
        ]
    )
    reason, report = session.decode("opencode", output, 0)
    assert reason == "completed"
    assert report["usage"] == {"input_tokens": 100, "output_tokens": 20}
    assert "total_cost_usd" not in report


@pytest.mark.parametrize(
    "message,started", [("503 policy refusal", False), ("503", True), ("401", False)]
)
def test_opencode_does_not_switch_after_tool_use_or_refusal(message: str, started: bool) -> None:
    output = json.dumps({"type": "tool_use"}) + "\n" if started else ""
    output += json.dumps({"type": "error", "error": {"message": message}})
    assert session.decode("opencode", output, 1)[0] != "provider"


def test_plenty_of_allowance_keeps_the_configured_order(automatic: None) -> None:
    roomy = {**BUDGET, "remaining_usd": 8.0}
    assert session.budget_order(session.engines(), roomy) == ["claude", "codex"]


def test_a_tight_allowance_starts_with_the_measured_cheapest_engine(automatic: None) -> None:
    assert session.budget_order(session.engines(), BUDGET) == ["codex", "claude"]


def test_no_measurement_or_no_limit_leaves_the_order_alone(automatic: None) -> None:
    unmeasured = {**BUDGET, "engine_avg_usd": {}}
    assert session.budget_order(session.engines(), unmeasured) == ["claude", "codex"]
    unlimited = {**BUDGET, "daily_limit_usd": None, "remaining_usd": None}
    assert session.budget_order(session.engines(), unlimited) == ["claude", "codex"]
    assert session.budget_order(session.engines(), {}) == ["claude", "codex"]


def test_an_unmeasured_engine_stays_a_fallback_in_place(automatic: None) -> None:
    partial = {**BUDGET, "engine_avg_usd": {"codex": 0.4}}
    assert session.budget_order(session.engines(), partial) == ["codex", "claude"]


def test_the_budget_comes_from_the_claim_file(tmp_path: Path) -> None:
    assert session.budget_from(tmp_path) == {}
    (tmp_path / "claim.json").write_text('{"kind": "develop", "budget": {"remaining_usd": 1}}')
    assert session.budget_from(tmp_path) == {"remaining_usd": 1}
    (tmp_path / "claim.json").write_text('{"budget": "not a block"}')
    assert session.budget_from(tmp_path) == {}
