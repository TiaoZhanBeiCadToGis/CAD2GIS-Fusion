"""Standalone contract1.3 schemas/goldens gate, without GIS/QGIS/Agent."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cad2gis.commands.assets_v1_3 import schema_assets
from cad2gis.commands.v1_3 import PREVIEW_PAYLOADS, READ_PAYLOADS, CommandResultV1_3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-schemas", action="store_true")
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
                newline="\n",
            )
        if json.loads(path.read_text(encoding="utf-8")) != expected:
            raise ValueError(f"contract1.3 schema drift: {relative}")
    golden = json.loads(
        (ROOT / "cad2gis/commands/fixtures/v1_3/conversion_goldens.json").read_text(
            encoding="utf-8"
        )
    )
    if golden["sample_kind"] != "SYNTHETIC_TEST" or golden["contract_version"] != "1.3":
        raise ValueError("invalid golden labels")
    for example in golden["examples"]:
        result = CommandResultV1_3.model_validate(example["result"])
        if result.status in {"SUCCEEDED", "PREVIEW"}:
            {**READ_PAYLOADS, **PREVIEW_PAYLOADS}[result.command_id].model_validate(
                result.data
            )
        if result.to_record() != example["result"]:
            raise ValueError("golden roundtrip drift")
    forbidden = {
        "qgis",
        "PyQt5",
        "PyQt6",
        "geopandas",
        "shapely",
        "pyogrio",
        "ezdxf",
        "openai",
    }
    if any(
        name.split(".")[0] in forbidden
        or name.startswith(
            ("cad2gis.design", "cad2gis.agent", "cad2gis.fibre_topology")
        )
        for name in sys.modules
    ):
        raise ValueError("gate loaded runtime algorithms")
    print(
        f"G1 PREVIEW PASS:1.3; {len(assets)} schemas; {len(golden['examples'])} synthetic goldens; no GIS/QGIS/Agent"
    )


if __name__ == "__main__":
    main()
