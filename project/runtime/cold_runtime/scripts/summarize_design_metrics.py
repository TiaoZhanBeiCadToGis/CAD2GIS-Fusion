"""Read paired UTF-8 CSV observations and write a new, strict JSON summary."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

from cad2gis.design.metrics import REQUIRED_FIELDS, summarize_design_metrics


def _read_records(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        fields = reader.fieldnames
        if not fields or any(not field.strip() for field in fields):
            raise ValueError("CSV requires a nonempty header")
        if len(fields) != len(set(fields)):
            raise ValueError("CSV has duplicate header columns")
        missing = sorted(set(REQUIRED_FIELDS) - set(fields))
        if missing:
            raise ValueError(f"CSV missing required columns: {', '.join(missing)}")
        records = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"CSV line {reader.line_num}: row width does not match header")
            records.append(row)
        return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        records = _read_records(args.input)
        summary = summarize_design_metrics(records)
        # Finish all validation/serialization before opening the output. Exclusive
        # creation also protects existing files, input aliases, and racing writers.
        payload = json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        try:
            with args.output.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
        except FileExistsError as exc:
            raise ValueError("output already exists; choose a new --output path") from exc
    except (ValueError, OSError, UnicodeError, csv.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
