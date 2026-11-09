"""Read-only candidate handoff validation. Report writes require a new file."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cad2gis.design.validation import validate_design_delivery  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate a candidate package without certifying engineering facts.")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path, help="New JSON report outside the input package (default: stdout only)")
    parser.add_argument("--require-acceptable", action="store_true", help="Fail if any candidate has a technical acceptance blocker")
    args = parser.parse_args(argv)
    report = validate_design_delivery(args.directory)
    text = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)
    if args.output is not None:
        try:
            source = args.directory.resolve()
            destination = args.output.resolve()
            if destination == source or source in destination.parents:
                raise ValueError("Report must be outside the read-only candidate package")
            if args.output.suffix.lower() != ".json":
                raise ValueError("Report output must use .json")
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(text + "\n")
        except (OSError, ValueError) as exc:
            print(json.dumps({"error": "REPORT_OUTPUT_FAILED", "message": str(exc)}, ensure_ascii=True), file=sys.stderr)
            return 2
    # Consistent UTF-8 for QGIS/Windows terminals and redirected subprocess pipes.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    return 0 if report["ok"] and (not args.require_acceptable or report["all_candidates_acceptable"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
