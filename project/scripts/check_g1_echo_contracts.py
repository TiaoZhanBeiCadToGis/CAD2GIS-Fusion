"""Standalone1.12 schema/golden check without spatial or optimizer imports."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cad2gis.commands.assets_v1_12 import schema_assets
from cad2gis.commands.v1_12 import (
    EXECUTION_PAYLOADS,
    PREVIEW_PAYLOADS,
    CommandExecutionV1_12,
    CommandResultV1_12,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-schemas", action="store_true")
    parser.add_argument("--schemas-only", action="store_true")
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
            raise ValueError("1.12 schema drift: " + relative)
    actual = {x.name for x in (ROOT / "cad2gis/commands/schemas/v1_12").glob("*.json")}
    if actual != {Path(x).name for x in assets}:
        raise ValueError("unexpected/missing1.12 assets")
    count = 0
    if not args.schemas_only:
        golden = json.loads(
            (ROOT / "cad2gis/commands/fixtures/v1_12/echo_goldens.json").read_text(
                encoding="utf-8"
            )
        )
        if (
            golden["sample_kind"] != "SYNTHETIC_TEST"
            or golden["contract_version"] != "1.12"
        ):
            raise ValueError("invalid ECHO golden labels")
        seen = set()
        previews = {}
        for row in golden["examples"]:
            result = CommandResultV1_12.model_validate(row["result"])
            if (
                result.to_record() != row["result"]
                or result.sample_kind != "SYNTHETIC_TEST"
            ):
                raise ValueError("golden roundtrip/label drift")
            if result.status not in {"PREVIEW", "SUCCEEDED"}:
                continue
            if result.preview:
                PREVIEW_PAYLOADS[result.command_id].model_validate(result.data)
                previews[str(result.preview.preview_id)] = result.preview
            if result.receipt:
                EXECUTION_PAYLOADS[result.command_id].model_validate(result.data)
                execution = CommandExecutionV1_12.model_validate(row["execution"])
                preview = previews[str(execution.preview_id)]
                if (
                    execution.execution_id != result.receipt.execution_id
                    or execution.request.request_id != result.request_id
                    or execution.diff_sha256 != result.receipt.diff_sha256
                    or execution.artifact_binding_sha256
                    != preview.artifact_binding_sha256
                    or execution.to_record() != row["execution"]
                ):
                    raise ValueError("golden lost exact approval binding")
            seen.add(result.command_id)
            count += 1
        if not {"design.propose_echo", "design.transfer_echo"} <= seen:
            raise ValueError("missing real synthetic ECHO examples")
    forbidden = (
        "cad2gis.design",
        "cad2gis.agent",
        "cad2gis.commands.adapters",
        "scipy",
        "geopandas",
        "shapely",
        "qgis",
        "PyQt",
    )
    loaded = [key for key in sys.modules if key.startswith(forbidden)]
    if loaded:
        raise ValueError(
            "runtime algorithms imported by contract gate: " + ",".join(loaded)
        )
    print(
        f"1.12 portable schemasPASS ({len(assets)} assets), {count} synthetic examples"
    )


if __name__ == "__main__":
    main()
