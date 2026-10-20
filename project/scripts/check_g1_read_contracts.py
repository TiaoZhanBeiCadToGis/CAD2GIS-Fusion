"""Standalone 1.1 READ gate: standard Python/Pydantic, no GIS, QGIS or Agent."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cad2gis.commands.assets_v1_1 import schema_assets
from cad2gis.commands.v1_1 import READ_PAYLOADS, CommandResultV1_1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write-schemas",
        action="store_true",
        help="regenerate only version 1.1 schema snapshots",
    )
    args = parser.parse_args()
    assets = schema_assets()
    for relative, expected in assets.items():
        path = ROOT / relative
        if args.write_schemas:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(expected, ensure_ascii=False, sort_keys=True, indent=2)
                + "\n",
                encoding="utf-8",
            )
        if json.loads(path.read_text(encoding="utf-8")) != expected:
            raise ValueError(f"G1 1.1 schema drift: {relative}")
    golden = json.loads(
        (ROOT / "cad2gis/commands/fixtures/v1_1/read_goldens.json").read_text(
            encoding="utf-8"
        )
    )
    if golden["sample_kind"] != "SYNTHETIC_TEST" or golden["contract_version"] != "1.1":
        raise ValueError("invalid golden provenance")
    for example in golden["examples"]:
        result = CommandResultV1_1.model_validate(example["result"])
        if result.status == "SUCCEEDED":
            READ_PAYLOADS[result.command_id].model_validate(result.data)
            if result.sample_kind != "SYNTHETIC_TEST":
                raise ValueError("golden fixture is not synthetic")
        if result.to_record() != example["result"]:
            raise ValueError("golden round-trip drift")
    forbidden = [
        name
        for name in sys.modules
        if name.split(".")[0]
        in {
            "qgis",
            "PyQt5",
            "PyQt6",
            "shapely",
            "geopandas",
            "ezdxf",
            "openai",
            "pyogrio",
        }
        or name.startswith(
            ("cad2gis.design", "cad2gis.ai_design", "cad2gis.fibre_topology")
        )
    ]
    if forbidden:
        raise ValueError(
            f"G1 schema gate loaded domain/runtime dependencies: {forbidden}"
        )
    print(
        f"G1 READ PASS: 1.1; {len(assets)} schema assets, {len(golden['examples'])} synthetic goldens; no GIS/QGIS/Agent"
    )


if __name__ == "__main__":
    main()
