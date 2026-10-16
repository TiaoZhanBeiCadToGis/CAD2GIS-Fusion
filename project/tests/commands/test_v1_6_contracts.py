import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_working_assets_freeze_exact_execution_and_full_diff_contract():
    assert importlib.util.find_spec("cad2gis.commands.assets_v1_6") is not None, (
        "working assets missing"
    )
    from cad2gis.commands.assets_v1_6 import schema_assets

    assets = schema_assets()
    execution = assets["cad2gis/commands/schemas/v1_6/CommandExecutionV1_6.schema.json"]
    assert "artifact_binding_sha256" in execution["required"]
    for relative, expected in assets.items():
        assert json.loads((ROOT / relative).read_text(encoding="utf-8")) == expected
    commands = {
        x["command_id"]: x
        for x in assets["cad2gis/commands/schemas/v1_6/catalog.json"]["commands"]
    }
    for key in (
        "conversion.commit_working_copy",
        "topology.apply_candidates",
        "review.set_manual_lock",
        "design.recompute_affected",
    ):
        assert commands[key]["agent_exposure"] == "NONE"


def test_working_static_gate_requires_actual_synthetic_executions():
    gate = ROOT / "scripts/check_g1_working_contracts.py"
    assert gate.is_file(), "working static gate missing"
    result = subprocess.run(
        [sys.executable, str(gate)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "G1 WORKING PASS:1.6" in result.stdout


def test_wire_1_6_retains_existing_scene_reads():
    from uuid import uuid4

    from cad2gis.commands.real import ReadSnapshot, RealCommandProvider
    from cad2gis.commands.v1_6 import CommandRequestV1_6
    from tests.topology.test_assembly import package

    snapshot = ReadSnapshot(package=package())
    provider = RealCommandProvider(
        lambda: snapshot,
        allowed_channel="SCRIPT",
        actor_id="reader",
        contract_version="1.6",
    )
    request = CommandRequestV1_6(
        request_id=uuid4(),
        command_id="scene.inspect",
        actor_id="reader",
        channel="SCRIPT",
        context=provider.context(),
        parameters={},
    )
    result = provider.request(request)
    assert result.status == "SUCCEEDED", result.to_record()
