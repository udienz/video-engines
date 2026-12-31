"""Write docs/architecture/settings-reference.md from ``DEFINITIONS``.

Run ``uv run python scripts/gen_settings_doc.py`` after changing a setting; ``--check`` exits 1
when the file is out of date, so the table cannot drift from the code.
"""

from __future__ import annotations

import sys
from pathlib import Path

from ve_orchestrator.app_settings import DEFINITIONS, Definition

TARGET = Path(__file__).resolve().parent.parent / "docs/architecture/settings-reference.md"


def cell(value: object) -> str:
    text = "-" if value in (None, "") else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def render() -> str:
    lines = [
        "# Settings Reference",
        "",
        "Generated from `DEFINITIONS` in `ve_orchestrator/app_settings.py`"
        " by `scripts/gen_settings_doc.py`; do not edit by hand. The dashboard Settings page edits"
        " these keys; clearing one returns it to its environment value. Design:"
        " [managed configuration](../decisions/mvp-managed-configuration.md).",
        "",
    ]
    groups: dict[str, list[Definition]] = {}
    for definition in DEFINITIONS.values():
        groups.setdefault(definition.group, []).append(definition)
    for group in sorted(groups):
        lines += [
            f"## {group}",
            "",
            "| Key | Kind | Default | Accepted | Meaning |",
            "|---|---|---|---|---|",
        ]
        for d in sorted(groups[group], key=lambda item: item.key):
            accepted = ", ".join(d.allowed_values) if d.allowed_values else d.hint
            lines.append(
                f"| `{d.key}` | {cell(d.kind)} | {cell(d.default)} | {cell(accepted)} |"
                f" {cell(d.description)} |"
            )
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        if not TARGET.exists() or TARGET.read_text(encoding="utf-8") != text:
            print(f"{TARGET} is out of date; run scripts/gen_settings_doc.py")
            return 1
        return 0
    TARGET.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
