"""Catch post-generation-only edits, stale control proofs and revived rejections."""

from dataclasses import replace

import pytest

from cad2gis.design import staged_generation as engine
from cad2gis.design.stages import StageContractError, StageDecision
from cad2gis.scene.models import fingerprint
from tests.design.test_staged_generation import request


def override(first, **changes):
    from cad2gis.design import pbo_overrides

    candidate = first.nodes['pbo'].candidate_objects[0]
    return pbo_overrides.PboLocationOverride(
        candidate_id=candidate.candidate_id,
        before_proposal_digest=fingerprint(candidate.to_record()),
        source_input_binding=first.input_binding,
        source_checkpoint_digest=first.content_digest,
        crs=str(first.nodes['planner'].public_layers['IMB'].crs),
        x=candidate.proposed_geometry.x + 0.00001,
        y=candidate.proposed_geometry.y,
        actor='engineer', reason='Reviewed research location',
        decided_at=request().generated_at, **changes,
    )


@pytest.fixture(scope='module')
def first():
    return engine.generate_effective_staged(request())


def supported():
    assert hasattr(engine, 'generate_overridden_staged'), 'real PBO override executor missing'
    return engine.generate_overridden_staged


def test_real_aggregation_consumes_modified_pbo_and_upstream_facts_stay_unchanged(first):
    generate = supported()
    value = override(first)
    second = generate(request(), previous=first, overrides=[value])
    assert second.executed_stages == (
        'PBO_PLANNING', 'BPE_AGGREGATION', 'LOGICAL_TREE', 'ACCESS_AND_PTECH',
        'CARRIER_ROUTING', 'CABLE_CAPACITY', 'FINAL_REVIEW',
    )
    assert second.input_binding == first.input_binding
    for key in ('audit', 'demand', 'service'):
        assert engine.record(second.nodes[key]) == engine.record(first.nodes[key])
    pbo = second.nodes['pbo']
    original = first.nodes['pbo']
    assert pbo.candidate_objects[0].proposed_geometry.x == value.x
    assert pbo.candidate_objects[0].attributes == original.candidate_objects[0].attributes
    assert engine.record(pbo.candidate_relations) == engine.record(original.candidate_relations)
    assert pbo.stage_run.input_digest == first.result.public_digest
    assert pbo.stage_run.business_digest != original.stage_run.business_digest
    assert pbo.report.report_digest != original.report.report_digest
    assert sum(x.attributes['allocated_demand'] for x in pbo.candidate_objects) == sum(
        x.attributes['allocated_demand'] for x in original.candidate_objects
    )
    for option in second.result.native_result.options:
        assert option.aggregation.stage_run.upstream_decision_digest == pbo.stage_run.business_digest
        access = next(x for x in option.access.candidate_objects
                      if x.attributes['pbo_candidate_id'] == value.candidate_id)
        assert access.proposed_geometry.x == value.x, 'actual downstream access must consume the new location'
    assert not second.result.construction_grade
    assert first.nodes['pbo'].candidate_objects[0].proposed_geometry.x != value.x


def test_override_survives_noop_and_actual_downstream_rerun(first):
    generate = supported()
    value = override(first)
    second = generate(request(), previous=first, overrides=[value])
    noop = generate(request(), previous=second)
    assert noop.executed_stages == ()
    third = generate(request(), previous=second, changed_stages=['CARRIER_ROUTING'])
    assert third.executed_stages == ('CARRIER_ROUTING', 'CABLE_CAPACITY', 'FINAL_REVIEW')
    assert third.nodes['pbo'].candidate_objects[0].proposed_geometry.x == value.x
    assert third.pbo_overrides == (value,)


@pytest.mark.parametrize('changes,code', [
    ({'before_proposal_digest': 'F' * 64}, 'PBO_OVERRIDE_BEFORE_CHANGED'),
    ({'source_input_binding': 'F' * 64}, 'PBO_OVERRIDE_INPUT_CHANGED'),
    ({'crs': 'EPSG:3857'}, 'PBO_OVERRIDE_CRS_MISMATCH'),
    ({'candidate_id': 'RELATION-ONLY'}, 'PBO_OVERRIDE_TARGET_UNSUPPORTED'),
])
def test_stale_or_wrong_scope_override_refused(first, changes, code):
    generate = supported()
    value = replace(override(first), **changes)
    with pytest.raises(StageContractError) as error:
        generate(request(), previous=first, overrides=[value])
    assert error.value.code == code


@pytest.mark.parametrize('changes', [{'x': float('nan')}, {'y': float('inf')},
                                    {'x': True}, {'actor': ''}])
def test_invalid_override_cannot_enter_typed_checkpoint(first, changes):
    supported()
    with pytest.raises((StageContractError, ValueError)):
        replace(override(first), **changes)


@pytest.mark.parametrize('decision', ['LOCK', 'NEEDS_INFORMATION'])
def test_existing_stage_protection_blocks_real_override(first, decision):
    generate = supported()
    candidate = first.nodes['pbo'].candidate_objects[0]
    run = first.nodes['pbo'].stage_run
    reviewed = engine.with_stage_decisions(first, decisions=[StageDecision(
        run.stage_run_id, candidate.candidate_id, decision, 'engineer',
        'Original protection', request().generated_at,
    )])
    with pytest.raises(StageContractError):
        generate(request(), previous=reviewed, overrides=[override(reviewed)])


def test_rejected_a_can_be_changed_to_b_but_cannot_return_to_a(first):
    generate = supported()
    candidate = first.nodes['pbo'].candidate_objects[0]
    rejection = StageDecision(first.nodes['pbo'].stage_run.stage_run_id, candidate.candidate_id,
                              'REJECT', 'engineer', 'Original A is rejected', request().generated_at)
    reviewed = engine.with_stage_decisions(first, decisions=[rejection])
    second = generate(request(), previous=reviewed, overrides=[override(reviewed)])
    assert rejection in second.superseded_decisions
    returning = replace(override(second), x=candidate.proposed_geometry.x,
                        y=candidate.proposed_geometry.y)
    with pytest.raises(StageContractError, match='STAGED_REJECT_REQUIRES_INPUT_CHANGE'):
        generate(request(), previous=second, overrides=[returning])


def test_typed_override_roundtrip_and_legacy_empty_field(first):
    generate = supported()
    from cad2gis.design.checkpoint_storage import (
        checkpoint_from_record,
        checkpoint_to_record,
    )

    second = generate(request(), previous=first, overrides=[override(first)])
    decoded = checkpoint_from_record(checkpoint_to_record(second), config_root=request().config_root)
    assert decoded.pbo_overrides == second.pbo_overrides
    assert decoded.content_digest == second.content_digest
    legacy = checkpoint_to_record(first)
    legacy['payload']['fields'].pop('pbo_overrides', None)
    legacy['payload_digest'] = fingerprint(legacy['payload'])
    decoded = checkpoint_from_record(legacy, config_root=request().config_root)
    assert decoded.pbo_overrides == ()
    assert decoded.content_digest == first.content_digest


def test_invalid_crs_is_a_typed_contract_failure(first):
    supported()
    with pytest.raises(StageContractError):
        replace(override(first), crs='not a coordinate system')
