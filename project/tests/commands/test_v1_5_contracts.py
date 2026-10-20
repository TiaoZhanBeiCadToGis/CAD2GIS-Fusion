import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_v1_5_assets_include_actual_execution_and_receipt_models():
    from cad2gis.commands.assets_v1_5 import schema_assets

    assets = schema_assets()
    assert (
        "artifact_binding_sha256"
        in assets["cad2gis/commands/schemas/v1_5/CommandExecutionV1_5.schema.json"][
            "required"
        ]
    )
    root = ROOT / "cad2gis/commands/schemas/v1_5"
    assert {
        "CommandReceiptV1_5.schema.json",
        "CommandExecutionV1_5.schema.json",
        "ReviewPreviewData.schema.json",
        "ReviewExecutionData.schema.json",
    } <= {Path(x).name for x in assets}
    assert {x.name for x in root.glob("*.json")} == {Path(x).name for x in assets}
    for relative, expected in assets.items():
        assert json.loads((ROOT / relative).read_text(encoding="utf-8")) == expected
    commands = {
        x["command_id"]: x
        for x in assets["cad2gis/commands/schemas/v1_5/catalog.json"]["commands"]
    }
    assert commands["project.migrate_review"]["risk"] == "WRITE"
    assert commands["project.migrate_review"]["agent_exposure"] == "NONE"
    assert (
        commands["review.apply_decision"]["execution_data_schema"]["title"]
        == "ReviewExecutionData"
    )


def test_v1_5_static_gate_without_runtime_algorithms():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_g1_review_contracts.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "G1 REVIEW PASS:1.5" in result.stdout
