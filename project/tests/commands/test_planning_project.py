"""Real managed planning controls, exact approval and restart recovery."""

import importlib.util
import json
from uuid import uuid4

import pytest

from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from tests.commands.test_incremental_review import service as incremental_service
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def service(tmp_path, eja02_design, *, old=None):
    assert importlib.util.find_spec('cad2gis.commands.adapters.planning'), '1.10 planning adapter missing'
    from cad2gis.commands.adapters.planning import PlanningProjectService

    old = old or incremental_service(tmp_path, eja02_design)
    return PlanningProjectService(
        old.workspace_path, old.bindings, actor_id=old.actor_id,
        allowed_channel=old.allowed_channel, sample_kind=old.sample_kind,
        scratch_root=old.scratch_root, export_root=old.export_root,
        conversion_service=old.conversion_service, network_service=old.network_service,
        impact_service=old.impact_service, project_crs_confirmation=old.project_crs_confirmation,
        generation_template=old.generation_template, generation_root=old.generation_root,
    )


def request(value, command, params):
    from cad2gis.commands.v1_10 import CommandRequestV1_10

    return CommandRequestV1_10(request_id=uuid4(), command_id=command, actor_id=value.actor_id,
                              channel=value.allowed_channel, context=value.read_snapshot().context(), parameters=params)


def approve(value, command, params):
    from cad2gis.commands.v1_10 import CommandExecutionV1_10

    req = request(value, command, params)
    preview = ReviewCommandProvider(service=value).preview(req)
    assert preview.status == 'PREVIEW', preview.error.to_record() if preview.error else preview.to_record()
    execution = CommandExecutionV1_10(
        execution_id=uuid4(), request=req, preview_id=preview.preview.preview_id,
        diff_sha256=preview.preview.diff_sha256, artifact_binding_sha256=preview.preview.artifact_binding_sha256,
        approved_by=value.actor_id, approval_reason='Exact isolated research approval',
    )
    return execution, preview


def execute(value, command, params):
    intent, preview = approve(value, command, params)
    result = value.execute(intent)
    if result.status != 'SUCCEEDED':
        (value.scratch_root / 'failed_result.json').write_text(
            json.dumps(result.to_record(), ensure_ascii=False, indent=2), encoding='utf-8',
        )
    assert result.status == 'SUCCEEDED', result.to_record()
    assert value.execute(intent) == result
    assert result.receipt.scene_fingerprint == value.read_snapshot().context().scene_fingerprint
    path = value.scratch_root / 'wire_goldens.json'
    examples = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    examples.append({'preview': preview.to_record(), 'execution': intent.to_record(), 'result': result.to_record()})
    path.write_text(json.dumps(examples, ensure_ascii=False, indent=2), encoding='utf-8')
    return result, intent, preview


def save_read(value, result):
    path = value.scratch_root / 'wire_reads.json'
    examples = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    examples.append({'result': result.to_record()})
    path.write_text(json.dumps(examples, ensure_ascii=False, indent=2), encoding='utf-8')


def generated(value):
    execute(value, 'project.migrate_review', {})
    return execute(value, 'design.regenerate_working_copy', {'output_name': 'initial', 'reason': 'Initial research'})


def pbo_params(value, execution_id, **changes):
    source = value._generation_source(execution_id)
    candidate = source.checkpoint.nodes['pbo'].candidate_objects[0]
    identity = next(item for entries in source.binding['candidate_identity_map'].values()
                    for key, item in entries.items() if key == candidate.candidate_id)
    return {
        'base_execution_id': str(execution_id), 'candidate_uuid': identity['candidate_uuid'],
        'stage_run_id': source.checkpoint.nodes['pbo'].stage_run.stage_run_id,
        'before_proposal_digest': fingerprint(candidate.to_record()),
        'crs': str(source.checkpoint.nodes['planner'].public_layers['IMB'].crs),
        'x': candidate.proposed_geometry.x + 0.001, 'y': candidate.proposed_geometry.y,
        'apply_to_all_occurrences': True, 'output_name': 'manual_pbo', 'reason': 'Reviewed location', **changes,
    }


def test_manual_position_reaches_real_nodes_and_restart_reuses_upstream(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial, _ = generated(value)
    params = pbo_params(value, initial.execution_id)
    before = value._generation_source(initial.execution_id)
    result, execution, preview = execute(value, 'design.apply_pbo_location', params)
    assert any(x.field == '$pbo_location' for x in preview.preview.diff)
    assert result.data['executed_stages'][0] == 'PBO_PLANNING'
    assert 'INPUT_AUDIT' not in result.data['executed_stages']
    reopened = service(tmp_path, eja02_design, old=value)
    after = reopened._generation_source(execution.execution_id)
    assert after.checkpoint.pbo_overrides[0].actor == value.actor_id
    assert after.checkpoint.nodes['pbo'].candidate_objects[0].proposed_geometry.x == params['x']
    assert after.checkpoint.input_binding == before.checkpoint.input_binding
    assert not after.checkpoint.result.construction_grade
    row = next(item for entries in after.binding['candidate_identity_map'].values()
               for key, item in entries.items() if key == after.checkpoint.pbo_overrides[0].candidate_id)
    read = ReviewCommandProvider(service=reopened).request(request(reopened, 'design.read_generation', {
        'generation_execution_id': str(execution.execution_id), 'candidate_uuid': row['candidate_uuid'],
    }))
    assert read.status == 'SUCCEEDED', read.to_record()
    assert read.data['items'][0]['algorithm_proposal_digest'] == fingerprint(after.checkpoint.nodes['pbo'].candidate_objects[0].to_record())
    save_read(reopened, read)
    assert result.receipt.revision_after == result.receipt.revision_before + 1
    result, partial, _ = execute(reopened, 'design.regenerate_affected', {
        'base_execution_id': str(execution.execution_id), 'changed_stages': ['CARRIER_ROUTING'],
        'output_name': 'manual_partial', 'reason': 'Only route re-evaluation',
    })
    assert result.data['executed_stages'] == ['CARRIER_ROUTING', 'CABLE_CAPACITY', 'FINAL_REVIEW']
    assert reopened._generation_source(partial.execution_id).checkpoint.pbo_overrides == after.checkpoint.pbo_overrides


def test_approved_manual_generation_reopens_sealed_result_without_algorithms(tmp_path, eja02_design, monkeypatch):
    value = service(tmp_path, eja02_design)
    _, initial, _ = generated(value)
    execution, _ = approve(value, 'design.apply_pbo_location', pbo_params(value, initial.execution_id))
    reopened = service(tmp_path, eja02_design, old=value)

    def forbidden(*args, **kwargs):
        raise AssertionError('approved execution must load sealed checkpoint')

    monkeypatch.setattr('cad2gis.design.staged_generation.generate_overridden_staged', forbidden)
    monkeypatch.setattr('cad2gis.design.pbo_planning.plan_eja02_pbos', forbidden)
    result = reopened.execute(execution)
    assert result.status == 'SUCCEEDED', result.to_record()


def test_old_host_refuses_new_override_control_state(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial, _ = generated(value)
    execute(value, 'design.apply_pbo_location', pbo_params(value, initial.execution_id))
    old = incremental_service(tmp_path, eja02_design, old=value)
    with pytest.raises(SceneError, match='CAPABILITY_UNAVAILABLE'):
        old.read_snapshot()


@pytest.mark.parametrize('field,new', [('before_proposal_digest', 'F' * 64), ('crs', 'EPSG:3857'),
                                     ('apply_to_all_occurrences', False)])
def test_invalid_manual_scope_has_no_publication(tmp_path, eja02_design, field, new):
    value = service(tmp_path, eja02_design)
    _, initial, _ = generated(value)
    before = value.read_snapshot().context()
    result = ReviewCommandProvider(service=value).preview(request(
        value, 'design.apply_pbo_location', pbo_params(value, initial.execution_id, **{field: new}),
    ))
    assert result.status == 'FAILED'
    assert value.read_snapshot().context() == before


@pytest.mark.parametrize('action', ['NEEDS_INFORMATION', 'REJECT'])
def test_unadapted_root_native_review_cannot_be_erased_by_shared_override(tmp_path, eja02_design, action):
    value = service(tmp_path, eja02_design)
    _, initial, _ = generated(value)
    params = pbo_params(value, initial.execution_id)
    cid = value._generation_source(initial.execution_id).checkpoint.nodes['pbo'].candidate_objects[0].candidate_id
    option = value._native().workspace.options[0].option_key
    native_key = str(value.bindings.resolve('candidate', cid, scope=option))
    details = {'missing_information': ['Confirmed remaining capacity'], 'responsible_role': 'SITE_ENGINEER'} if action == 'NEEDS_INFORMATION' else {}
    execute(value, 'review.apply_decision', {'candidate_uuid': native_key, 'action': action,
                                           'reason': 'Original option-scoped native review', **details})
    before = value.read_snapshot().context()
    result = ReviewCommandProvider(service=value).preview(request(value, 'design.apply_pbo_location', params))
    assert result.status == 'FAILED', 'shared override must not invalidate an unadapted native review barrier'
    assert value.read_snapshot().context() == before
