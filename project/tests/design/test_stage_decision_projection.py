"""Stage choices survive native projection without becoming approved facts."""

import importlib.util
from dataclasses import replace

import pytest

from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import EngineeringWorkspaceError
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.engineering_workspace_review import EngineeringReviewSession
from cad2gis.design.models import DesignStatus
from cad2gis.design.qgis_adapter import QgisReviewRequest
from cad2gis.design.review import ReviewError, ReviewService
from cad2gis.design.staged_generation import generate_staged
from cad2gis.design.stages import AssistedDesignStage, StageDecision
from cad2gis.scene.models import fingerprint
from tests.design.test_engineering_workspace_review import POLICY_PATH
from tests.design.test_staged_generation import request


def api():
    assert importlib.util.find_spec("cad2gis.design.stage_decisions"), (
        "stage decision native projection missing"
    )
    from cad2gis.design.stage_decisions import project_stage_decisions

    return project_stage_decisions


@pytest.fixture(scope="module")
def baseline():
    checkpoint = generate_staged(request())
    options = build_engineering_options(
        checkpoint.result, load_candidate_scoring_policy(POLICY_PATH)
    )
    run = next(
        x for x in checkpoint.result.native_result.common_stage_runs
        if x.stage is AssistedDesignStage.PBO_PLANNING
    )
    candidate = checkpoint.nodes["pbo"].candidate_objects[0].candidate_id
    return checkpoint, options, run, candidate


def chosen(baseline, action):
    checkpoint, options, run, candidate = baseline
    decision = StageDecision(
        run.stage_run_id, candidate, action, "surveyor", "Unconfirmed road crossing",
        checkpoint.result.request.generated_at,
    )
    return generate_staged(
        checkpoint.result.request, previous=checkpoint, decisions=[decision]
    ), options, decision


def test_reject_projects_to_every_native_option_and_retains_original_audit(baseline):
    checkpoint, options, decision = chosen(baseline, "REJECT")
    before = [x.scenario.to_record() for x in options]
    result = api()(checkpoint, options, contexts={})
    assert len(result) == 3
    for option in result:
        candidate = next(
            x for x in option.scenario.candidate_objects
            if x.candidate_id == decision.candidate_id
        )
        assert candidate.design_status is DesignStatus.REJECTED
        choice = option.scenario.metadata["staged_review_choices"][decision.candidate_id]
        assert choice["decision"] == decision.to_record()
        assert choice["missing_information"] == []
        assert choice["responsible_role"] is None
    assert [x.scenario.to_record() for x in options] == before
    checkpoint.verify()


def test_information_projects_facts_role_and_blocks_downstream_approval(baseline):
    checkpoint, options, decision = chosen(baseline, "NEEDS_INFORMATION")
    context = {fingerprint(decision.to_record()): {
        "missing_information": ["Confirmed remaining duct capacity"],
        "responsible_role": "SITE_ENGINEER",
    }}
    result = api()(checkpoint, options, contexts=context)
    scenario = result[0].scenario
    choice = scenario.metadata["staged_review_choices"][decision.candidate_id]
    assert choice["missing_information"] == ["Confirmed remaining duct capacity"]
    assert choice["responsible_role"] == "SITE_ENGINEER"
    candidates = {x.candidate_id: x for x in (
        *scenario.candidate_objects, *scenario.candidate_relations
    )}
    assert candidates[decision.candidate_id].design_status is DesignStatus.NEEDS_INFORMATION
    other = next(x for x in choice["blocked_candidate_ids"] if x != decision.candidate_id)
    service = ReviewService([scenario])
    with pytest.raises(ReviewError) as error:
        service.preview(QgisReviewRequest(
            scenario.scenario_id, other, "ACCEPT", "another-designer", "do not bypass",
            scenario.input_version, scenario.rule_version,
        ))
    assert error.value.code == "REVIEW_STAGE_INFORMATION_REQUIRED"


@pytest.mark.parametrize("context", [{}, {"wrong-key": {
    "missing_information": ["Capacity"], "responsible_role": "ENGINEER",
}}])
def test_information_without_exact_original_decision_context_is_refused(baseline, context):
    checkpoint, options, _ = chosen(baseline, "NEEDS_INFORMATION")
    with pytest.raises(EngineeringWorkspaceError) as error:
        api()(checkpoint, options, contexts=context)
    assert error.value.code == "REGENERATION_STAGE_INFORMATION_CONTEXT_REQUIRED"


def test_invalid_stage_candidate_reference_is_not_silently_dropped(baseline):
    checkpoint, options, run, _ = baseline
    decision = StageDecision(
        run.stage_run_id, "NONEXISTENT", "REJECT", "surveyor", "bad reference",
        checkpoint.result.request.generated_at,
    )
    changed = replace(checkpoint, decisions=(decision,), content_digest="")
    changed = replace(changed, content_digest=fingerprint(changed.basis()))
    with pytest.raises(EngineeringWorkspaceError) as error:
        api()(changed, options, contexts={})
    assert error.value.code == "REGENERATION_STAGE_DECISION_INVALID"


def test_projected_choices_are_deterministic_detached_snapshots(baseline):
    checkpoint, options, _ = chosen(baseline, "REJECT")
    first = api()(checkpoint, options, contexts={})
    second = api()(checkpoint, options, contexts={})
    assert [x.scenario.to_record() for x in first] == [x.scenario.to_record() for x in second]
    first[0].scenario.metadata.clear()
    assert second[0].scenario.metadata["staged_review_choices"]
    assert "staged_review_choices" not in options[0].scenario.metadata


def test_explicit_reviewed_native_bridge_reopens_rejected_choices(tmp_path, baseline):
    from cad2gis.design import native_regeneration as bridge
    from cad2gis.design.engineering_workspace import write_engineering_workspace
    from tests.design.workspace_source_fixture import bind_public_source

    assert hasattr(bridge, "prepare_reviewed_regeneration"), "explicit stage bridge missing"
    checkpoint, _options, decision = chosen(baseline, "REJECT")
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    source = inputs / "source.gpkg"
    import pyogrio

    for name, frame in checkpoint.result.request.scenario.public_layers.items():
        pyogrio.write_dataframe(frame, source, layer=name, driver="GPKG")
    bound = bind_public_source(checkpoint.result, source)
    # Bind public source before creating the executable checkpoint and its choice.
    base = generate_staged(bound.request)
    run = next(x for x in base.result.native_result.common_stage_runs
               if x.stage is AssistedDesignStage.PBO_PLANNING)
    decision = replace(decision, stage_run_id=run.stage_run_id)
    checkpoint = generate_staged(base.result.request, previous=base, decisions=[decision])
    parent = write_engineering_workspace(
        base.result, build_engineering_options(base.result, load_candidate_scoring_policy(POLICY_PATH)),
        source, tmp_path / "parent",
        output_crs=str(base.result.request.scenario.public_layers["IMB"].crs),
        generated_at=base.result.request.generated_at,
    )
    output = tmp_path / "generated"
    output.mkdir()
    preview = bridge.prepare_reviewed_regeneration(
        checkpoint, parent.path, source, load_candidate_scoring_policy(POLICY_PATH),
        output_root=output, output_name="rejected", actor="surveyor",
        reason="Retain the original rejection", stage_decision_contexts={},
    )
    child = bridge.persist_regeneration(
        preview, approved_digest=preview.content_digest, approved_by="surveyor",
    )
    reopened = EngineeringReviewSession.open(child.path)
    for key in reopened.options():
        candidate = next(x for x in reopened.scenario(key).candidate_objects
                         if x.candidate_id == decision.candidate_id)
        assert candidate.design_status is DesignStatus.REJECTED
    assert not reopened._events


def test_pure_stage_review_does_not_invoke_generation_or_read_current_rules(baseline, monkeypatch):
    from cad2gis.design import staged_generation

    assert hasattr(staged_generation, "with_stage_decisions"), "pure checkpoint review missing"
    checkpoint, _, run, candidate = baseline
    decision = StageDecision(run.stage_run_id, candidate, "NEEDS_INFORMATION", "surveyor",
                             "Need site evidence", checkpoint.result.request.generated_at)
    monkeypatch.setattr(staged_generation, "_generate_staged", lambda *a, **kw: pytest.fail("READ generated new data"))
    reviewed = staged_generation.with_stage_decisions(checkpoint, decisions=[decision])
    assert reviewed.executed_stages == ()
    assert "CARRIER_ROUTING" in reviewed.recompute_plan.blocked_stages
    assert reviewed.decisions == (decision,)
    checkpoint.verify()


def test_pure_stage_review_keeps_original_checkpoint_detached(baseline):
    from cad2gis.design import staged_generation

    assert hasattr(staged_generation, "with_stage_decisions"), "pure checkpoint review missing"
    checkpoint, _, run, candidate = baseline
    decision = StageDecision(run.stage_run_id, candidate, "REJECT", "surveyor",
                             "Reject this proposal", checkpoint.result.request.generated_at)
    reviewed = staged_generation.with_stage_decisions(checkpoint, decisions=[decision])
    reviewed.nodes["pbo"].candidate_objects[0].design_reason = "caller mutation"
    checkpoint.verify()
    with pytest.raises(Exception, match="STAGED_CHECKPOINT_CHANGED"):
        reviewed.verify()


def test_information_on_a_stage_relation_blocks_routing_stage_acceptance(baseline):
    from cad2gis.design.staged_generation import with_stage_decisions
    checkpoint, options, run, _ = baseline
    relation = checkpoint.nodes['pbo'].candidate_relations[0]
    decision = StageDecision(run.stage_run_id, relation.candidate_id, 'NEEDS_INFORMATION',
                             'surveyor', 'Confirm building connection', checkpoint.result.request.generated_at)
    reviewed = with_stage_decisions(checkpoint, decisions=[decision])
    projected = api()(reviewed, options, contexts={fingerprint(decision.to_record()): {
        'missing_information': ['Confirmed building connection'], 'responsible_role': 'SITE_ENGINEER',
    }})
    assert projected
    for option in projected:
        scene = option.scenario
        service = ReviewService([scene])
        routing = next(x.routing for x in checkpoint.result.native_result.options
                       if x.objective == option.candidate_package.option_key)
        known = {x.candidate_id for x in (*scene.candidate_objects, *scene.candidate_relations)}
        candidates = [x for x in routing.candidate_objects if x.candidate_id in known]
        assert candidates
        for candidate in candidates:
            with pytest.raises(ReviewError) as error:
                service.preview(QgisReviewRequest(scene.scenario_id, candidate.candidate_id, 'ACCEPT',
                    'designer', 'Downstream stage remains blocked', scene.input_version, scene.rule_version))
            assert error.value.code == 'REVIEW_STAGE_INFORMATION_REQUIRED'
