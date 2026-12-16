"""Build the intake package for a rendered master MP4, and send it when asked to.

Usage: package.py MASTER.mp4 --handoff PH-ID --editorial-root DIR [--qa-report FILE]
                  [--url URL --token-file FILE [--ca-file FILE]] [--out DIR]

Refuses unless evaluate_gates.py says AUTO_ACCEPT and the QA report has no FAIL.
Writes package.json and decision.json (same shapes as send_handoff.py, with the
asset role `master`) under --out (default: a package/ folder next to the master).
Without --url and --token-file nothing is sent: that is a technical gate, not a
failure. The local package files are previews; the canonical sender rebuilds the
actual intake payload after registering the master asset. When sending, the sender
records the intake answer in the handoff ledger. Destination policy may trigger an upload.
Exit code: 0 sent and accepted, 4 package built but not sent, 3 a gate is not green, 1 an error.
"""
import argparse
import hashlib
import importlib.util
import json
import sys
import tempfile
from pathlib import Path


def load(root: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, root / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(root / "scripts"))
    spec.loader.exec_module(module)
    return module


def qa_failures(report: dict) -> list[str]:
    return [f"{c['check']}: {c['detail']}" for c in report.get("checks", []) if c["status"] == "FAIL"]


def master_package(package: dict, deliverable_id: str, master: Path) -> tuple[dict, str]:
    """Swap the bundle asset of a package for the master video; returns the package and the asset id."""
    asset_id = f"AST-{deliverable_id}-MASTER"
    sha = hashlib.sha256(master.read_bytes()).hexdigest()
    package = {**package, "assets": [{"asset_id": asset_id, "role": "master", "required": True,
                                      "rights": "milik proyek, hak dilindungi", "sha256": sha,
                                      "size_bytes": master.stat().st_size}]}
    return package, asset_id


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("master", type=Path)
    parser.add_argument("--handoff", required=True)
    parser.add_argument("--editorial-root", type=Path, required=True)
    parser.add_argument("--qa-report", type=Path)
    parser.add_argument("--url")
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--ca-file")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    root = args.editorial_root.resolve()
    if not args.master.is_file():
        print(f"error: {args.master} is not a file", file=sys.stderr)
        return 1
    qa_path = args.qa_report or args.master.parent / "qa/report.json"
    if not qa_path.is_file():
        print(f"not packaging: no QA report at {qa_path}; run video-qa first", file=sys.stderr)
        return 3
    failures = qa_failures(json.loads(qa_path.read_text(encoding="utf-8")))
    if failures:
        print("not packaging: QA has failures:\n  " + "\n  ".join(failures), file=sys.stderr)
        return 3
    try:
        load(root, "evaluate_gates")
        bb, send = load(root, "build_bundle"), load(root, "send_handoff")
        with tempfile.TemporaryDirectory() as tmp:  # builds the bundle only to read the checked review and handoff
            built = bb.build(root, args.handoff, Path(tmp) / "check.zip")
        built["front"].setdefault("handoff_id", args.handoff)
        package, decision = send.documents(built, "pending")
    except Exception as error:  # BundleError, missing review, and so on: say why, do not guess
        print(f"not packaging: {error}", file=sys.stderr)
        return 3
    if decision["outcome"] != "AUTO_ACCEPT":
        print(f"not packaging: outcome {decision['outcome']}", file=sys.stderr)
        return 3
    package, asset_id = master_package(package, built["scenes"]["deliverable_id"], args.master)
    out = args.out or args.master.parent / "package"
    out.mkdir(parents=True, exist_ok=True)
    (out / "package.json").write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "decision.json").write_text(json.dumps(decision, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"package built in {out} (asset {asset_id})")
    if not (args.url and args.token_file):
        print("not sent: no --url and --token-file (technical gate). After checking intake status, send with\n"
              f"  python3 {root}/scripts/send_handoff.py {args.handoff} --master {args.master} "
              f"--url <URL> --token-file <FILE> --root {root}")
        return 4
    send_args = [
        args.handoff,
        "--master", str(args.master),
        "--url", args.url,
        "--token-file", str(args.token_file),
        "--root", str(root),
    ]
    if args.ca_file:
        send_args.extend(["--ca-file", args.ca_file])
    receipt = send.record_path(root, args.handoff, package["package_revision"])
    if receipt.exists():
        print(f"Not sent. Review existing receipt {receipt} before creating another revision.", file=sys.stderr)
        return 3
    pattern = f"{receipt.stem}-*.json"
    previous = set(receipt.parent.glob(pattern))
    code = send.main(send_args)
    if code == 0:
        if not receipt.is_file():
            print("Sender returned success without a receipt. Check intake before retrying.", file=sys.stderr)
            return 1
        recorded_path = receipt
    else:
        rejected = set(receipt.parent.glob(pattern)) - previous
        if len(rejected) != 1:
            return code
        recorded_path = rejected.pop()
    recorded = json.loads(recorded_path.read_text(encoding="utf-8"))
    (out / "intake-response.json").write_text(
        json.dumps(recorded["intake"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return code


if __name__ == "__main__":
    sys.exit(main())
