"""The runner's agent session: the model comes only from the dashboard's chat routes."""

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
    cli = tmp_path / "editor"
    cli.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
assert "VE_STUDIO_TOKEN" not in os.environ
assert "synthetic-only" not in str(sys.argv)
config = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])
assert config["permission"]["websearch"] == config["permission"]["question"] == "deny"
assert config["permission"]["bash"]["sed *scripts/*.py*"] == "deny"
assert list(config["permission"]["bash"])[-1] == "cat <<*"
assert config["tool_output"]["max_bytes"] <= 16_000
provider = config["provider"]["ninerouter"]
proxied = os.environ["VE_RUNNER_KEY_PROXY"] != "0"
if proxied:
    # The session user never gets the key: the CLI talks to the local proxy with a placeholder.
    assert provider["options"]["apiKey"] == "local-proxy"
    assert provider["options"]["baseURL"].startswith("http://127.0.0.1:")
    assert provider["options"]["baseURL"].endswith("/v1")
else:
    assert provider["options"]["apiKey"].startswith("{file:")
assert provider["models"]["main"]["modalities"] == {"input": ["text"], "output": ["text"]}
assert provider["models"]["main"]["limit"] == {"context": 96_000, "output": 32_000}
# Denying "execute" alone makes the CLI describe every tool behind it.
denied = {k for k, v in config["permission"].items() if v == "deny"}
assert {"execute", "automation_*", "classify", "generate_*", "opencode_*"} <= denied
assert config["permission"]["skill"]["*"] == "deny"
if not proxied and provider["options"]["baseURL"] == "https://first.invalid/v1":
    print(json.dumps({"type":"error", "error":{"status":422, "message":"m: [422]: Budget has been exceeded! Max budget: 5.0"}}))
    sys.exit(1)
assert proxied or provider["options"]["baseURL"] == "https://router.example/v1"
assert sys.argv[1:-1] == ["run", "--standalone", "--auto", "--format", "json", "--model", "ninerouter/main"]
assert "CLAUDE_SKILL_DIR" in sys.argv[-1]
assert ".studio/result.json" in sys.argv[-1]
assert Path(".studio/instructions.md").read_text() == sys.argv[-1]
task = json.loads(Path(".studio/task.json").read_text())
if task["kind"] != "scene_visual":
    assert "This session is stopped after" in sys.argv[-1]
Path(".studio/result.json").write_text(json.dumps({"outcome": "done", "reason": task["preset_key"]}))
print(json.dumps({"type": "step_finish", "part": {"tokens": {"input": 7, "output": 3}}}))
print(json.dumps({"type": "text", "part": {"text": "done"}}))
# A CLI stopped by the deadline after its result exits like `timeout` does.
sys.exit(124 if task["kind"] in ("discover", "develop", "translate") else 0)
""")
    cli.chmod(0o700)
    monkeypatch.setenv("VE_STUDIO_TOKEN", "fixture")
    monkeypatch.setenv("OPENCODE_BIN", str(cli))
    monkeypatch.delenv("RUN_AS", raising=False)
    # The proxy is the default; one case runs it and the rest keep the file key (switch off).
    monkeypatch.setenv(
        "VE_RUNNER_KEY_PROXY", "1" if kind == "develop" and preset == "storytelling-short" else "0"
    )
    prompt = SCRIPT.parent / "prompts" / f"studio-{kind}.md"
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(tmp_path), str(prompt), "30"])
    # The first translate route refuses, so the session moves to the next one.
    hosts = ["first.invalid", "router.example"] if kind == "translate" else ["router.example"]
    routes = [{"base_url": f"https://{host}/v1", "model": "main"} for host in hosts]
    (tmp_path / "claim.json").write_text(json.dumps({"production": {"chat": routes}}))
    (tmp_path / "secrets").mkdir()
    for i in range(len(routes)):
        (tmp_path / "secrets" / f"chat-key-{i}").write_text("synthetic-only")
    heartbeat = tmp_path / "trusted/scripts/studio_client.py"
    heartbeat.parent.mkdir(parents=True)
    heartbeat.write_text("print('{\"cancel_requested\":false}')")
    session.main()
    assert json.loads((studio / "result.json").read_text())["reason"] == preset
    usage = json.loads((tmp_path / "usage.json").read_text())
    assert usage["engine"] == "opencode" and usage["cost_basis"] == "unknown"
    assert usage["usage"]["agents"][0]["model"] == "ninerouter/main"
    assert usage["usage"]["agents"][-1]["tokens"]["input_tokens"] == 7
    assert usage["num_turns"] == 1
    if kind == "translate":
        assert [a["outcome"] for a in usage["usage"]["agents"]] == [
            "budget_exhausted",
            "timeout",
        ]
        assert "synthetic-only" not in json.dumps(usage)


@pytest.mark.parametrize("closes", [True, False])
def test_discovery_out_of_time_writes_its_brief_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closes: bool
) -> None:
    (tmp_path / "work/.studio").mkdir(parents=True)
    cli = tmp_path / "editor"
    cli.write_text(f"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
permission = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])["permission"]
with open("../runs", "a") as runs:
    runs.write("x")
if "research time of this discovery is over" not in sys.argv[-1]:
    assert "webfetch" not in permission
    sys.exit(124)
assert permission["webfetch"] == "deny"
assert permission["bash"]["*find_facts.py*"] == "deny"
assert list(permission["bash"])[-1] == "*find_facts.py --find*"
if not {closes}:
    sys.exit(124)
Path(".studio/result.json").write_text("{{}}")
print(json.dumps({{"type": "text", "part": {{"text": "done"}}}}))
""")
    cli.chmod(0o700)
    monkeypatch.setenv("OPENCODE_BIN", str(cli))
    monkeypatch.delenv("RUN_AS", raising=False)
    prompt = SCRIPT.parent / "prompts" / "studio-discover.md"
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(tmp_path), str(prompt), "900"])
    route = {"base_url": "https://router.example/v1", "model": "main"}
    (tmp_path / "claim.json").write_text(json.dumps({"production": {"chat": [route]}}))
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets/chat-key-0").write_text("synthetic-only")
    heartbeat = tmp_path / "trusted/scripts/studio_client.py"
    heartbeat.parent.mkdir(parents=True)
    heartbeat.write_text("print('{\"cancel_requested\":false}')")
    if closes:
        session.main()
    else:
        with pytest.raises(SystemExit, match=r"opencode\.timeout"):
            session.main()
    assert (tmp_path / "runs").read_text() == "xx"
    told = (tmp_path / "work/.studio/instructions.md").read_text()
    assert "stopped after 11 minutes" in told
    agents = json.loads((tmp_path / "usage.json").read_text())["usage"]["agents"]
    assert [a["outcome"] for a in agents] == ["timeout", "completed" if closes else "timeout"]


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
                    "type": "tool_use",
                    "part": {"tool": "read", "state": {"input": {"filePath": "scenes.json"}}},
                }
            ),
            json.dumps(
                {
                    "type": "tool_use",
                    "part": {
                        "tool": "write",
                        "state": {"input": {"filePath": "videos/v/scenes.json"}},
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
    reason, report = session.decode(output, 0)
    assert reason == "completed"
    # The same names Claude reports: what the cache served is apart, never dropped or counted twice.
    assert report["usage"] == {
        "input_tokens": 150,
        "cache_read_input_tokens": 30,
        "cache_creation_input_tokens": 10,
        "output_tokens": 35,
    }
    assert report["num_turns"] == 2
    assert report["total_cost_usd"] == pytest.approx(0.05)
    # Reading scenes.json marks nothing; the first write does, with the step and what was spent.
    assert report["marks"] == {"script_turn": 2, "script_tokens": 165}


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
    reason, report = session.decode(output, 0)
    assert reason == "completed"
    assert report["usage"]["input_tokens"] == 100 and report["usage"]["output_tokens"] == 20
    assert "total_cost_usd" not in report


@pytest.mark.parametrize(
    "error,reason",
    [
        ({"data": {"statusCode": 503}}, "provider"),
        ({"status": 503, "message": "Service unavailable"}, "provider"),
        ({"status": 422, "message": "[422]: Budget has been exceeded!"}, "budget_exhausted"),
        ({"status": 422, "message": "Unknown field"}, "invalid_result"),
    ],
)
def test_opencode_names_a_provider_failure(error: dict[str, object], reason: str) -> None:
    assert session.decode(json.dumps({"type": "error", "error": error}), 1)[0] == reason


@pytest.mark.parametrize(
    "message,started",
    [
        ("503 policy refusal", False),
        ("503", True),
        ("401", False),
        ("Budget has been exceeded", True),
    ],
)
def test_opencode_does_not_switch_after_tool_use_or_refusal(message: str, started: bool) -> None:
    output = json.dumps({"type": "tool_use"}) + "\n" if started else ""
    output += json.dumps({"type": "error", "error": {"message": message}})
    assert session.decode(output, 1)[0] not in ("provider", "budget_exhausted")


def test_without_a_chat_route_no_agent_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(tmp_path), "unused", "30"])
    with pytest.raises(SystemExit, match="route_unconfigured"):
        session.main()


@pytest.mark.parametrize(
    ("style", "overrides", "dropped"),
    [
        ("cartoon-2d", None, True),
        ("cartoon-2.5d", {"visual_style": "cartoon-2.5d"}, True),
        ("auto", None, False),
        ("full-3d", None, False),
        (None, None, False),  # an unknown style keeps every rule
        ("cartoon-2d", {"visual_style": "full-3d"}, False),  # an override that says otherwise
    ],
)
def test_a_2d_video_is_not_sent_the_model_rules(
    style: str | None, overrides: dict[str, str] | None, dropped: bool
) -> None:
    prompt = (SCRIPT.parent / "prompts" / "studio-develop.md").read_text()
    text = session.without_model_rules(prompt, style, overrides)
    assert ("the scene is about one rigid object" not in text) is dropped
    assert "`render`: one object, plant or rock" in text  # the next bullet is never cut
    assert (len(text) < len(prompt)) is dropped
