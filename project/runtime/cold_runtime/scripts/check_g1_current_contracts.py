"""Standalone 1.11 schema and synthetic golden gate without runtime algorithms."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cad2gis.commands.assets_v1_11 import schema_assets
from cad2gis.commands.v1_11 import (
    EXECUTION_PAYLOADS,
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    CommandExecutionV1_11,
    CommandResultV1_11,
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
            raise ValueError("contract 1.11 schema drift: " + relative)
    schema_root = ROOT / "cad2gis/commands/schemas/v1_11"
    if {x.name for x in schema_root.glob("*.json")} != {Path(x).name for x in assets}:
        raise ValueError("unexpected or missing 1.11 schema asset")
    count = 0
    if not args.schemas_only:
        golden = json.loads(
            (ROOT / "cad2gis/commands/fixtures/v1_11/current_goldens.json").read_text(
                encoding="utf-8"
            )
        )
        if (
            golden["sample_kind"] != "SYNTHETIC_TEST"
            or golden["contract_version"] != "1.11"
        ):
            raise ValueError("invalid synthetic golden labels")
        required = {
            "design.install_generation",
            "design.read_current",
            "topology.propose_network",
        }
        successful = set()
        executions = set()
        for example in golden["examples"]:
            result = CommandResultV1_11.model_validate(example["result"])
            if result.status in {"PREVIEW", "SUCCEEDED"}:
                table = (
                    EXECUTION_PAYLOADS
                    if result.receipt
                    else {**READ_PAYLOADS, **PREVIEW_PAYLOADS}
                )
                table[result.command_id].model_validate(result.data)
                successful.add(result.command_id)
            if (
                result.sample_kind != "SYNTHETIC_TEST"
                or result.to_record() != example["result"]
            ):
                raise ValueError("synthetic golden roundtrip drift")
            if result.receipt is not None:
                execution = CommandExecutionV1_11.model_validate(example["execution"])
                receipt = result.receipt
                paired = next(
                    row["result"]["preview"]
                    for row in golden["examples"]
                    if (row["result"].get("preview") or {}).get("preview_id")
                    == str(execution.preview_id)
                )
                if (
                    execution.execution_id != receipt.execution_id
                    or execution.request.request_id != receipt.request_id
                    or execution.request.command_id != receipt.command_id
                    or execution.diff_sha256 != receipt.diff_sha256
                    or execution.artifact_binding_sha256
                    != paired["artifact_binding_sha256"]
                    or execution.to_record() != example["execution"]
                ):
                    raise ValueError(
                        "execution golden lost its approved artifact binding"
                    )
                executions.add(result.command_id)
            count += 1
        if not required <= successful:
            raise ValueError("missing successful impact/review/draft goldens")
        if not {"design.install_generation"} <= executions:
            raise ValueError("missing pinned execution goldens")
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
    runtime = (
        "cad2gis.design",
        "cad2gis.agent",
        "cad2gis.fibre_topology",
        "cad2gis.topology.changeset",
        "cad2gis.topology.impact_preview",
        "cad2gis.commands.adapters.review",
        "cad2gis.commands.adapters.working",
        "cad2gis.commands.adapters.archive",
        "cad2gis.commands.adapters.identity_mapping",
        "cad2gis.commands.adapters.working_snapshots",
        "cad2gis.commands.adapters.staged",
        "cad2gis.commands.adapters.incremental",
        "cad2gis.commands.adapters.planning",
        "cad2gis.commands.adapters.planning_proofs",
        "cad2gis.commands.adapters.coordinated_locks",
        "cad2gis.commands.adapters.stage_working",
        "cad2gis.commands.adapters.generation_input",
        "cad2gis.commands.execution_store",
        "cad2gis.commands.adapters.current_design",
        "cad2gis.commands.adapters.current_projection",
        "cad2gis.commands.adapters.current_inputs",
        "cad2gis.commands.adapters.current_reports",
        "cad2gis.commands.adapters.planning_preview",
        "cad2gis.topology.planning_candidates",
        "cad2gis.topology.planning_evidence",
        "cad2gis.topology.planning_paths",
    )
    if any(
        name.split(".")[0] in forbidden or name.startswith(runtime)
        for name in sys.modules
    ):
        raise ValueError("gate loaded runtime algorithms")
    print(
        f"G1 CURRENT PASS:1.11; {len(assets)} schema assets; {count} synthetic goldens; no GIS/QGIS/Agent"
    )


if __name__ == "__main__":
    main()
