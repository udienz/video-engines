"""Run at most two CLIs inside a single Studio claim. Only the runner reads the claim."""

import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

PROVIDER = re.compile(
    r"^(?:API Error: |unexpected status )?(?:429\b|50[0234]\b|529\b|rate_limit_error\b|"
    r"overloaded_error\b|you[’']ve (?:hit|reached) your (?:usage |session )?limit\b|"
    r"there's an issue with the selected model \(|usage limit reached|claude (?:ai )?usage limit reached)",
    re.IGNORECASE,
)


def engines():
    mode = os.getenv("VE_AI_ENGINE", "claude")
    order = (
        [mode]
        if mode != "auto"
        else [
            os.getenv("VE_AI_PRIMARY", "claude"),
            os.getenv("VE_AI_FALLBACK", "codex"),
        ]
    )
    # Optional last resort (free models through 9Router); reached only with VE_AI_MAX_FALLBACKS=2.
    if mode == "auto" and os.getenv("VE_AI_LAST"):
        order.append(os.environ["VE_AI_LAST"])
    limit = os.getenv("VE_AI_MAX_FALLBACKS", "1")
    if (
        limit not in ("0", "1", "2")
        or len(set(order)) != len(order)
        or any(name not in ("claude", "codex", "opencode") for name in order)
    ):
        raise SystemExit("Invalid Studio engine configuration")
    return order[: 1 + int(limit)]


def budget_order(order, budget):
    """Start with the cheapest engine once the day's allowance is nearly spent.

    ``budget`` comes from the claim and holds measured averages, never a price list. Without a
    limit, without enough samples for an engine, or with plenty left, the configured order
    stands. A manual ``VE_AI_ENGINE`` never reaches here.
    """
    if os.getenv("VE_AI_ENGINE", "claude") != "auto":
        return order
    if not isinstance(budget, dict):
        return order
    remaining = budget.get("remaining_usd")
    limit = budget.get("daily_limit_usd")
    averages = budget.get("engine_avg_usd")
    if not isinstance(remaining, int | float) or not isinstance(limit, int | float) or not limit:
        return order
    if not isinstance(averages, dict):
        return order
    try:
        tight = float(os.getenv("VE_AI_BUDGET_TIGHT", "0.2"))
    except ValueError:
        raise SystemExit("Invalid Studio budget configuration") from None
    if remaining > limit * tight:
        return order
    measured = [e for e in order if isinstance(averages.get(e), int | float)]
    if not measured:
        return order
    cheapest = sorted(measured, key=lambda engine: averages[engine])
    return cheapest + [engine for engine in order if engine not in cheapest]


def budget_from(root):
    """The budget block of this claim, or {} when there is none."""
    try:
        claim = json.loads((root / "claim.json").read_text())
    except (OSError, ValueError):
        return {}
    budget = claim.get("budget")
    return budget if isinstance(budget, dict) else {}


def decode(engine, output, status):
    # Never feed tool transcripts or raw stderr to Studio.
    error = ""
    started = False
    report = {}
    complete = False
    if engine == "claude":
        data = json.loads(output or "{}")
        report = {
            key: data[key]
            for key in ("total_cost_usd", "modelUsage", "usage", "num_turns")
            if key in data
        }
        complete = data.get("type") == "result" and not data.get("is_error")
        if data.get("is_error"):
            api_status = data.get("api_error_status")
            error = (
                str(api_status)
                if api_status in (429, 500, 502, 503, 504, 529)
                else data.get("result", "")
            )
            started = data.get("num_turns") not in (0, 1)
    elif engine == "opencode":
        text = False
        for line in output.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "tool_use":
                started = True
            elif event.get("type") == "text":
                text = True
            elif event.get("type") == "error":
                detail = event.get("error") or {}
                error = detail.get("message", "") if isinstance(detail, dict) else str(detail)
        complete = text and not error
    else:
        for line in output.splitlines():
            event = json.loads(line)
            if event.get("item", {}).get("type") not in (
                None,
                "agent_message",
                "reasoning",
            ):
                started = True
            if event["type"] == "turn.failed":
                error = event["error"]["message"]
            complete = event["type"] == "turn.completed"
            if complete:
                report["usage"] = event.get("usage") or {}
    if status == 0 and complete and not error:
        return "completed", report
    if not started and PROVIDER.match(error.strip()):
        return "provider", report
    return f"exit_{status}" if status else "invalid_result", report


def changed(work):
    """True when the session left anything outside ``.studio/`` in the workspace."""
    listing = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=work,
        capture_output=True,
        text=True,
        check=False,
    )
    if listing.returncode:
        return False
    return any(
        line[3:].strip() and not line[3:].strip().startswith(".studio/")
        for line in listing.stdout.splitlines()
    )

def recover_result(work):
    """Write the result file the session forgot, from what it actually left behind.

    A CLI that exits 0 without writing ``.studio/result.json`` used to cost the whole attempt: the
    client refuses a claim without a result, so hours of work were thrown away and the task came
    back as ``result.missing``. Its work is not a decision: Studio's own gates judge the documents.
    Only a session that changed nothing is held for a person, because nobody can say what it did.
    Returns the outcome written, or None when the file was already there.
    """
    path = work / ".studio/result.json"
    if path.is_file():
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if changed(work):
            result = {"outcome": "done", "reason": "runner: session finished without a result file"}
        else:
            result = {
                "outcome": "needs_human",
                "reason": "the session finished without changing the workspace",
            }
        path.write_text(json.dumps(result))
    except OSError:
        return None
    return result["outcome"]

def main():
    if sys.argv[1] == "--check":
        engines()
        return
    root = Path(sys.argv[1]).resolve()
    order = budget_order(engines(), budget_from(root))
    work = root / "work"
    prompt = Path(sys.argv[2]).read_text()
    start = time.monotonic()
    deadline = start + int(sys.argv[3])
    prefix = shlex.split(os.getenv("RUN_AS", ""))
    # A separate OS user owns the agent credentials. Do not pass any Studio variables.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("VE_STUDIO_")
    }
    history = []
    cost = None
    for engine in order:
        binary = os.getenv(engine.upper() + "_BIN") or engine
        model = os.getenv("VE_" + engine.upper() + "_MODEL")
        if engine == "codex" and history:
            # A personal login on the host does not authenticate the isolated editor.
            auth = subprocess.run(
                ["timeout", "10s", *prefix, binary, "login", "status"],
                cwd=work,
                env=env,
                capture_output=True,
                check=False,
            )
            if auth.returncode:
                print("engine=codex outcome=login_unavailable", flush=True)
                raise SystemExit(f"{history[0]['engine']}.{history[0]['outcome']}")
        if engine == "opencode":
            # The key is read from a file by the agent's own user; it never appears in argv.
            keyfile = os.getenv("VE_9ROUTER_KEY_FILE", "")
            if not keyfile or subprocess.run(
                ["timeout", "10s", *prefix, "test", "-r", keyfile], check=False
            ).returncode:
                print("engine=opencode outcome=key_unavailable", flush=True)
                last = history[-1] if history else {"engine": "opencode", "outcome": "key_unavailable"}
                raise SystemExit(f"{last['engine']}.{last['outcome']}")
            model = model or "ninerouter/last-resort"
            config = {
                "provider": {
                    "ninerouter": {
                        "npm": "@ai-sdk/openai-compatible",
                        "name": "9Router",
                        "options": {
                            "baseURL": os.getenv("VE_9ROUTER_URL", "http://127.0.0.1:20128/v1"),
                            "apiKey": "{file:" + keyfile + "}",
                        },
                        "models": {model.split("/", 1)[1]: {"name": model.split("/", 1)[1]}},
                    }
                }
            }
            extra_env = ["OPENCODE_CONFIG_CONTENT=" + json.dumps(config)]
        else:
            extra_env = []
        if engine == "opencode":
            # The message goes last; the private server inherits the config above.
            cmd = [binary, "run", "--standalone", "--auto", "--format", "json", "--model", model]
        elif engine == "claude":
            cmd = [
                binary,
                "-p",
                prompt,
                "--output-format",
                "json",
                "--permission-mode",
                "bypassPermissions",
            ]
        else:
            cmd = [
                binary,
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "--approve-for-me",
                "--json",
            ]
        if model and engine != "opencode":
            cmd += ["--model", model]
        if engine == "codex":
            cmd += ["-"]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SystemExit("agent.timeout")
        # Keep the original RUN_AS boundary, umask and private logs. Image settings are
        # passed after sudo because its environment is reset.
        launch = [
            "timeout",
            "-k",
            "15s",
            str(remaining),
            *prefix,
            "env",
            *sys.argv[4:],
            *extra_env,
            "sh",
            "-c",
            'umask 022; command -v "$1" >/dev/null || { printf studio.cli_missing; exit 126; }; exec "$@"',
            "sh",
            *cmd,
        ]
        instructions = prompt + (
            "\nRead named skills from .claude/skills/<name>/SKILL.md. Use Studio mode only. "
            "Never push, commit, publish or call Studio directly. Write .studio/result.json."
        )
        if engine == "opencode":
            launch.append(instructions)
        with (root / f"{engine}.err").open("w") as err:
            proc = subprocess.run(
                launch,
                cwd=work,
                env=env,
                check=False,
                text=True,
                stdout=subprocess.PIPE,
                stderr=err,
                input=instructions if engine == "codex" else "",
            )
        if proc.returncode == 124:
            reason, report = "timeout", {}
        elif proc.returncode == 126 and proc.stdout == "studio.cli_missing":
            reason, report = "missing_cli", {}
        else:
            try:
                reason, report = decode(engine, proc.stdout, proc.returncode)
            except (ValueError, KeyError, TypeError, AttributeError):
                reason, report = "invalid_result", {}
        tokens = report.get("usage") or {}
        history.append(
            {
                "engine": engine,
                "model": model or next(iter(report.get("modelUsage") or {}), "default"),
                "outcome": reason,
                "tokens": tokens,
            }
        )
        print(f"engine={engine} outcome={reason}", flush=True)
        if "total_cost_usd" in report:
            cost = (cost or 0) + report["total_cost_usd"]
        if cost is not None:
            report["total_cost_usd"] = cost
        report["usage"] = {**tokens, "agents": history}
        report["duration_ms"] = int((time.monotonic() - start) * 1000)
        # Which engine did the work, and how sure we are about what it cost. Claude reports a
        # real amount; the other CLIs report none, and that stays "unknown" rather than a guess.
        report["engine"] = engine
        report["cost_basis"] = (
            "actual" if isinstance(report.get("total_cost_usd"), int | float) else "unknown"
        )
        (root / "usage.json").write_text(json.dumps(report))
        if reason == "completed":
            recovered = recover_result(work)
            if recovered is not None:
                print(f"result={recovered} (written by the runner)", flush=True)
            return
        if (
            engine == order[-1]
            or reason not in ("provider", "missing_cli")
            or any(
                os.path.lexists(work / ".studio" / name)
                for name in ("result.json", "image-costs.jsonl")
            )
        ):
            raise SystemExit(f"{engine}.{reason}")
        if deadline <= time.monotonic():
            raise SystemExit("agent.timeout")
        heartbeat = subprocess.run(
            [
                sys.executable,
                str(root / "trusted/scripts/studio_client.py"),
                "heartbeat",
                str(root / "claim.json"),
            ],
            capture_output=True,
            check=False,
            timeout=min(15, deadline - time.monotonic()),
        )
        if (
            heartbeat.returncode
            or json.loads(heartbeat.stdout).get("cancel_requested") is not False
        ):
            raise SystemExit("agent.lease_unavailable")


if __name__ == "__main__":
    main()
