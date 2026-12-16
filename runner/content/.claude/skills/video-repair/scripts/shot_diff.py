"""Show which scenes a repair changed, and check it against which scenes it was meant to change.

Usage: shot_diff.py OLD_PLAN.json NEW_PLAN.json [--expect S2,S3]

A scene counts as changed when its hash differs (the hash covers its text, images,
caption timing, frame count, and the look of the scene). Scenes that moved later in
the video only because an earlier scene got longer are reported as shifted, not changed:
their shots are reused as they are. With --expect, exit 1 when the changed set is not
exactly the expected one. Exit 2 on bad input. Standard library only.
"""
import argparse
import json
import sys
from pathlib import Path


def diff(old: dict, new: dict) -> dict:
    before = {s["id"]: s for s in old["scenes"]}
    after = {s["id"]: s for s in new["scenes"]}
    return {
        "changed": sorted(i for i in after if i in before and after[i]["hash"] != before[i]["hash"]),
        "added": sorted(set(after) - set(before)),
        "removed": sorted(set(before) - set(after)),
        "shifted": sorted(i for i in after if i in before and after[i]["hash"] == before[i]["hash"]
                          and after[i]["start_frame"] != before[i]["start_frame"]),
        "unchanged": sorted(i for i in after if i in before and after[i]["hash"] == before[i]["hash"]
                            and after[i]["start_frame"] == before[i]["start_frame"]),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--expect", help="comma-separated ids the repair was meant to change")
    args = parser.parse_args(argv)
    try:
        result = diff(json.loads(args.old.read_text(encoding="utf-8")), json.loads(args.new.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for name, ids in result.items():
        print(f"{name:9} {', '.join(ids) or '-'}")
    if args.expect is None:
        return 0
    touched = sorted(set(result["changed"]) | set(result["added"]) | set(result["removed"]))
    wanted = sorted(i for i in args.expect.split(",") if i)
    if touched != wanted:
        print(f"FAIL: expected {', '.join(wanted) or 'no scenes'} to change, but {', '.join(touched) or 'no scenes'} changed",
              file=sys.stderr)
        return 1
    print("OK: only the expected scenes changed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
