# -*- coding: utf-8 -*-
"""Compile the GIS team's locked Morocco/Indonesia review workbooks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from cad2gis.regression_ground_truth import (
    compile_locked_workbook,
    write_ground_truth_version,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--morocco", type=Path, required=True)
    parser.add_argument("--indonesia", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", default="v1")
    parser.add_argument(
        "--overrides",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "config" / "regression_ground_truth_overrides.json",
    )
    args = parser.parse_args()
    overrides = json.loads(args.overrides.read_text(encoding="utf-8"))
    report = {}
    for country, workbook in (("morocco", args.morocco), ("indonesia", args.indonesia)):
        result = compile_locked_workbook(country, workbook, overrides)
        manifest = write_ground_truth_version(
            country, args.version, workbook, result, args.output,
        )
        report[country] = manifest
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
