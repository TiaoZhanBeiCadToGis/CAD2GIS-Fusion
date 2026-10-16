"""Opt-in archive contracts and static assets remain independent of GIS runtime."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]


def test_archive_contract_assets_and_safe_export_parameters():
    assert importlib.util.find_spec("cad2gis.commands.assets_v1_7") is not None, (
        "archive contract assets missing"
    )
    from cad2gis.commands.assets_v1_7 import schema_assets
    from cad2gis.commands.v1_7 import ExportSnapshotParameters

    assets = schema_assets()
    for relative, expected in assets.items():
        assert json.loads((ROOT / relative).read_text(encoding="utf-8")) == expected
    catalog = assets["cad2gis/commands/schemas/v1_7/catalog.json"]
    rows = {x["command_id"]: x for x in catalog["commands"]}
    for command in (
        "conversion.commit_mapped_working_copy",
        "working.freeze_snapshot",
        "working.export_snapshot",
    ):
        assert (
            rows[command]["risk"] == "WRITE"
            and rows[command]["agent_exposure"] == "NONE"
        )
    parameters = {
        "snapshot_ref": "00000000-0000-0000-0000-000000000001",
        "content_digest": "a" * 64,
        "output_name": "审核副本.json",
        "reason": "local export",
    }
    assert (
        ExportSnapshotParameters.model_validate(parameters).output_name
        == "审核副本.json"
    )
    for name in ("../outside.json", "CON.json", "x.json:stream", "x.json."):
        with pytest.raises(ValidationError):
            ExportSnapshotParameters.model_validate({**parameters, "output_name": name})
    with pytest.raises(ValidationError):
        ExportSnapshotParameters.model_validate({**parameters, "shell": "not allowed"})


def test_archive_gate_checks_actual_execution_goldens_without_gis():
    gate = ROOT / "scripts/check_g1_archive_contracts.py"
    assert gate.is_file(), "archive standalone gate missing"
    result = subprocess.run(
        [sys.executable, str(gate)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "G1 ARCHIVE PASS:1.7" in result.stdout
