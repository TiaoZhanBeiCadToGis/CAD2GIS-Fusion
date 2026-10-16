"""Negotiated staged commands remain portable and reject ambiguous intents."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]


def test_staged_assets_match_checked_in_portable_schemas():
    assert importlib.util.find_spec("cad2gis.commands.assets_v1_8"), (
        "staged assets missing"
    )
    from cad2gis.commands.assets_v1_8 import schema_assets

    for relative, expected in schema_assets().items():
        assert json.loads((ROOT / relative).read_text(encoding="utf-8")) == expected


def test_staged_gate_validates_actual_execution_goldens_without_gis():
    gate = ROOT / "scripts/check_g1_staged_contracts.py"
    assert gate.is_file(), "staged gate missing"
    result = subprocess.run(
        [sys.executable, str(gate)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "G1 STAGED PASS:1.8" in result.stdout


@pytest.mark.parametrize("name", ["../outside", "CON", "x:stream", "x.", "x/y"])
def test_regeneration_names_stay_in_registered_root(name):
    from cad2gis.commands.v1_8 import RegenerateWorkingParameters

    with pytest.raises(ValidationError):
        RegenerateWorkingParameters(output_name=name, reason="explicit approval")


@pytest.mark.parametrize(
    "overrides",
    [
        {"action": "ACCEPT", "proposed_changes": {"capacity": 12}},
        {"action": "MODIFY"},
        {"action": "REJECT", "responsible_role": "DESIGN_ENGINEER"},
        {"action": "NEEDS_INFORMATION"},
        {"action": "UNDO"},
    ],
)
def test_batch_does_not_silently_ignore_action_fields(overrides):
    from cad2gis.commands.v1_8 import BatchReviewParameters

    with pytest.raises(ValidationError):
        BatchReviewParameters(
            intents=[{"candidate_uuid": uuid4(), "action": "ACCEPT", **overrides}],
            reason="ordered review",
        )


def test_batch_rejects_duplicates_and_agent_exposure():
    from cad2gis.commands.v1_8 import BatchReviewParameters, descriptors

    item = {"candidate_uuid": uuid4(), "action": "REJECT"}
    with pytest.raises(ValidationError):
        BatchReviewParameters(intents=[item, item], reason="ordered review")
    assert all(
        x.agent_exposure == "NONE"
        for x in descriptors()
        if x.command_id in {"review.apply_batch", "design.regenerate_working_copy"}
    )
