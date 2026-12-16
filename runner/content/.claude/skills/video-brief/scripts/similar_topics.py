"""List existing Topics, Concepts, and Deliverables that overlap a candidate topic.

Usage: similar_topics.py --editorial-root DIR 'candidate title or angle' [--json]

Read-only. Scores each existing item by the share of the candidate's words that
also appear in the item's title, angle, central question, and file name
(body text is ignored: it matched too many unrelated items). OVERLAP also
needs at least two shared words.
The levels are our own defaults, not a measured standard: it finds likely
overlap by words, not by meaning, so a reworded duplicate can slip through.
Exit code: 0 = no overlap found, 1 = at least one OVERLAP, 2 = bad input.
"""
import argparse
import json
import re
import sys
from pathlib import Path

FOLDERS = ("topics", "concepts", "deliverables")
KEYS = ("title", "working_title", "angle", "central_question")
STOP = set("apakah yang dan di ke dari untuk pada dengan adalah ini itu atau tidak bisa apa mengapa bagaimana "
           "kenapa saat ketika lebih akan juga ada para oleh sebuah the of and to in is a for how why what".split())
OVERLAP, RELATED = 0.6, 0.3


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in STOP}


def describe(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    parts = text.split("---", 2)
    front = parts[1] if text.startswith("---") and len(parts) == 3 else ""
    fields = [path.stem.replace("-", " ")]
    for line in front.splitlines():
        key, _, value = line.partition(":")
        if key.strip() in KEYS:
            fields.append(value.strip().strip('"'))
    return " ".join(fields)


def find(root: Path, candidate: str) -> list[dict]:
    wanted = words(candidate)
    if not wanted:
        raise ValueError("candidate has no usable words")
    found = []
    for folder in FOLDERS:
        for path in sorted((root / folder).glob("*.md")):
            if path.name == "README.md":
                continue
            head = describe(path)
            shared = wanted & words(head)
            share = len(shared) / len(wanted)
            level = ("OVERLAP" if share >= OVERLAP and len(shared) >= 2
                     else "RELATED" if share >= RELATED else None)
            if level:
                found.append({"level": level, "share": round(share, 2), "file": f"{folder}/{path.name}", "about": head[:120]})
    return sorted(found, key=lambda item: -item["share"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("candidate")
    parser.add_argument("--editorial-root", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        found = find(args.editorial_root, args.candidate)
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(found, ensure_ascii=False, indent=2))
    else:
        for item in found:
            print(f"{item['level']:8} {item['share']:.2f}  {item['file']}  {item['about']}")
        if not found:
            print("no overlap found by words (a reworded duplicate can still exist)")
    return 1 if any(item["level"] == "OVERLAP" for item in found) else 0


if __name__ == "__main__":
    sys.exit(main())
