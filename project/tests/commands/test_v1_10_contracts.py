"""Negotiated bounded controls and stable prior wire contracts."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from cad2gis.commands import v1_10

ROOT = Path(__file__).resolve().parents[2]


def location(**changes):
    return {'base_execution_id': uuid4(), 'candidate_uuid': uuid4(),
            'stage_run_id': 'SR-' + '1' * 20, 'before_proposal_digest': '2' * 64,
            'crs': 'EPSG:26191', 'x': 1.0, 'y': 2.0, 'apply_to_all_occurrences': True,
            'output_name': 'manual_copy', 'reason': 'Explicit research location', **changes}


@pytest.mark.parametrize('changes', [{'x': float('nan')}, {'y': float('inf')}, {'x': True},
                                    {'apply_to_all_occurrences': 1}, {'apply_to_all_occurrences': False},
                                    {'output_name': '../outside'}, {'before_proposal_digest': 'arbitrary'}])
def test_invalid_manual_scope_and_nonfinite_coordinates_refused(changes):
    with pytest.raises(ValidationError):
        v1_10.PboLocationParameters.model_validate(location(**changes))


def test_new_writes_require_human_approval_and_old_commands_keep_version():
    rows = {x.command_id: x for x in v1_10.descriptors()}
    for command in ('design.apply_pbo_location', 'review.release_locks', 'review.undo_lock_release'):
        assert rows[command].risk == 'WRITE' and rows[command].agent_exposure == 'NONE'
        assert rows[command].contract_version == '1.10'
    from cad2gis.commands.v1_9 import descriptors
    assert 'design.apply_pbo_location' not in {x.command_id for x in descriptors()}


def test_planning_assets_are_portable_and_match_saved_schemas():
    assert importlib.util.find_spec('cad2gis.commands.assets_v1_10'), '1.10 portable assets missing'
    from cad2gis.commands.assets_v1_10 import schema_assets
    for relative, expected in schema_assets().items():
        assert json.loads((ROOT / relative).read_text(encoding='utf-8')) == expected


def test_generation_reader_advertises_algorithm_before_and_shared_lock_proof():
    row = next(x for x in v1_10.descriptors() if x.command_id == 'design.read_generation')
    properties = row.result_data_schema['$defs']['PlanningCandidateData']['properties']
    assert {'algorithm_proposal_digest', 'algorithm_geometry_wkb', 'algorithm_crs', 'stage_lock_digest'} <= set(properties)


def test_standalone_gate_reads_actual_goldens_without_loading_algorithms():
    gate = ROOT / 'scripts/check_g1_planning_contracts.py'
    assert gate.is_file(), '1.10 standalone gate missing'
    result = subprocess.run([sys.executable, str(gate)], cwd=ROOT, capture_output=True,
                            text=True, encoding='utf-8', timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'G1 PLANNING PASS:1.10' in result.stdout


@pytest.mark.parametrize('command', ['design.apply_pbo_location', 'review.release_locks', 'review.undo_lock_release'])
def test_actual_planning_preview_is_consumable_only_by_negotiated_contract(command):
    from cad2gis.commands.v1_9 import IncrementalPreviewData

    examples = json.loads((ROOT / 'cad2gis/commands/fixtures/v1_10/planning_goldens.json').read_text(encoding='utf-8'))
    example = next(row['result'] for row in examples['examples']
                   if row['result']['command_id'] == command and row['result']['status'] == 'PREVIEW')
    value = v1_10.PREVIEW_PAYLOADS[command].model_validate(example['data'])
    assert value.actual_command_id == command
    with pytest.raises(ValidationError):
        IncrementalPreviewData.model_validate(example['data'])
