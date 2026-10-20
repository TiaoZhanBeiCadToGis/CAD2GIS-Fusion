"""Actual A13 stage execution must preserve upstream work and manual decisions."""

import importlib.util
import shutil
from dataclasses import replace
from datetime import timedelta

import pytest

from cad2gis.design.stages import (
    AssistedDesignStage as S,
)
from cad2gis.design.stages import (
    StageContractError,
    StageDecision,
)
from cad2gis.design.unified_pipeline import UnifiedDesignRequest
from tests.design.test_candidate_evidence import CONFIG, NOW, eja02_reuse_scenario


def api():
    assert importlib.util.find_spec("cad2gis.design.staged_generation"), (
        "actual staged generation is missing"
    )
    from cad2gis.design import staged_generation

    return staged_generation


def request():
    return UnifiedDesignRequest("EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW)


def test_staged_generation_executes_real_candidates_and_only_affected_downstream():
    engine = api()
    initial = engine.generate_staged(request())
    assert initial.result.option_count == 3
    assert initial.result.native_result.common_stage_runs
    assert any(x.candidate_ids for x in initial.result.native_result.common_stage_runs)
    updated = engine.generate_staged(
        replace(request(), generated_at=NOW + timedelta(minutes=1)),
        previous=initial,
        changed_stages=[S.CARRIER_ROUTING],
    )
    assert set(updated.executed_stages) == {
        "CARRIER_ROUTING",
        "CABLE_CAPACITY",
        "FINAL_REVIEW",
    }
    assert (
        updated.result.native_result.common_stage_runs
        == initial.result.native_result.common_stage_runs
    )
    assert (
        updated.result.native_result.options[0].aggregation
        == initial.result.native_result.options[0].aggregation
    )
    assert updated.result.native_result.options[
        0
    ].routing.stage_run.generated_at == NOW + timedelta(minutes=1)
    assert updated.result.public_digest == initial.result.public_digest


def test_noop_does_not_execute_generators_or_change_candidate_fingerprint():
    engine = api()
    initial = engine.generate_staged(request())
    updated = engine.generate_staged(request(), previous=initial)
    assert updated.executed_stages == ()
    assert updated.result.to_record() == initial.result.to_record()


def test_public_input_change_expands_partial_request_to_full_actual_recompute():
    engine = api()
    req = request()
    initial = engine.generate_staged(req)
    changed = request()
    changed.scenario.public_layers["IMB"].loc[0, "CODE"] = "CHANGED-PREMISE"
    updated = engine.generate_staged(
        changed, previous=initial, changed_stages=[S.CARRIER_ROUTING]
    )
    assert "INPUT_AUDIT" in updated.executed_stages
    assert "DEMAND_NORMALIZATION" in updated.executed_stages
    assert updated.result.public_digest != initial.result.public_digest
    assert req.scenario.public_layers["IMB"].loc[0, "CODE"] != "CHANGED-PREMISE"


def test_mutated_checkpoint_is_rejected_before_reusing_upstream_candidates():
    engine = api()
    initial = engine.generate_staged(request())
    initial.result.native_result.options[0].aggregation.candidate_objects[
        0
    ].design_reason = "TAMPERED"
    with pytest.raises(StageContractError, match="STAGED_CHECKPOINT_CHANGED"):
        engine.generate_staged(
            request(), previous=initial, changed_stages=[S.CARRIER_ROUTING]
        )


def test_checkpoint_detaches_callers_public_input_and_binds_embedded_request():
    engine = api()
    req = request()
    initial = engine.generate_staged(req)
    code = initial.result.request.scenario.public_layers["IMB"].loc[0, "CODE"]
    req.scenario.public_layers["IMB"].loc[0, "CODE"] = "CALLER_CHANGED"
    assert initial.result.request.scenario.public_layers["IMB"].loc[0, "CODE"] == code
    initial.result.request.scenario.public_layers["IMB"].loc[0, "CODE"] = (
        "CHECKPOINT_TAMPERED"
    )
    with pytest.raises(StageContractError, match="STAGED_CHECKPOINT_CHANGED"):
        initial.verify()


def test_needs_information_prevents_regenerating_blocked_downstream():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x for x in initial.result.native_result.common_stage_runs if x.candidate_ids
    )
    decision = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "NEEDS_INFORMATION",
        "designer",
        "missing survey",
        NOW,
    )
    with pytest.raises(StageContractError, match="STAGED_RECOMPUTE_BLOCKED"):
        engine.generate_staged(
            request(),
            previous=initial,
            changed_stages=[S.CARRIER_ROUTING],
            decisions=[decision],
        )


def test_rejected_candidates_are_not_silently_regenerated():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is S.PBO_PLANNING
    )
    decision = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "REJECT",
        "designer",
        "unusable location",
        NOW,
    )
    with pytest.raises(StageContractError, match="STAGED_REJECT_REQUIRES_INPUT_CHANGE"):
        engine.generate_staged(
            request(),
            previous=initial,
            changed_stages=[S.PBO_PLANNING],
            decisions=[decision],
        )


def test_locked_unchanged_candidates_survive_downstream_generation():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is S.PBO_PLANNING
    )
    decision = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "LOCK",
        "designer",
        "survey-confirmed location",
        NOW,
    )
    updated = engine.generate_staged(
        request(),
        previous=initial,
        changed_stages=[S.CARRIER_ROUTING],
        decisions=[decision],
    )
    assert run.candidate_ids[0] in updated.recompute_plan.preserved_locked_candidate_ids
    assert updated.decisions == (decision,)


@pytest.mark.parametrize("stage", ["UNKNOWN", "FIBRE_DRAFT", "SCHEME_SELECTION"])
def test_unsupported_or_unimplemented_stages_do_not_claim_execution(stage):
    engine = api()
    initial = engine.generate_staged(request())
    with pytest.raises(StageContractError):
        engine.generate_staged(request(), previous=initial, changed_stages=[stage])


def test_rule_file_change_forces_full_recompute_even_for_downstream_request(tmp_path):
    engine = api()
    req = request()
    initial = engine.generate_staged(req)
    config = tmp_path / "config"
    shutil.copytree(CONFIG, config)
    rule_file = config / "design/eja02_mvp.yaml"
    rule_file.write_text(
        rule_file.read_text(encoding="utf-8") + "\n# new registered revision\n",
        encoding="utf-8",
    )
    updated = engine.generate_staged(
        replace(req, config_root=config),
        previous=initial,
        changed_stages=[S.CARRIER_ROUTING],
    )
    assert "INPUT_AUDIT" in updated.executed_stages
    assert "PBO_PLANNING" in updated.executed_stages
    assert updated.rule_binding != initial.rule_binding


def test_lock_conflict_rejects_changed_input_and_preserves_previous_checkpoint():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is S.PBO_PLANNING
    )
    decision = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "LOCK",
        "designer",
        "preserve location",
        NOW,
    )
    changed = request()
    changed.scenario.public_layers["IMB"]["CODE"] = [
        "REPLACED-" + str(i) for i in range(len(changed.scenario.public_layers["IMB"]))
    ]
    before = initial.content_digest
    with pytest.raises(StageContractError, match="LOCK_CONFLICT"):
        engine.generate_staged(
            changed,
            previous=initial,
            changed_stages=[S.CARRIER_ROUTING],
            decisions=[decision],
        )
    initial.verify()
    assert initial.content_digest == before


def test_changed_producer_forces_full_regeneration_instead_of_old_cache(monkeypatch):
    engine = api()
    initial = engine.generate_staged(request())
    monkeypatch.setattr(engine, "producer_binding", lambda: "b" * 64, raising=False)
    updated = engine.generate_staged(
        request(), previous=initial, changed_stages=[S.CARRIER_ROUTING]
    )
    assert "INPUT_AUDIT" in updated.executed_stages
    assert "PBO_PLANNING" in updated.executed_stages


def test_invalidated_decisions_stay_auditable_without_blocking_the_next_checkpoint():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x for x in initial.result.native_result.common_stage_runs if x.candidate_ids
    )
    decision = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "ACCEPT",
        "designer",
        "old scope approval",
        NOW,
    )
    changed = request()
    changed.scenario.public_layers["IMB"]["CODE"] = [
        "NEW-" + str(i) for i in range(len(changed.scenario.public_layers["IMB"]))
    ]
    updated = engine.generate_staged(
        changed,
        previous=initial,
        changed_stages=[S.CARRIER_ROUTING],
        decisions=[decision],
    )
    again = engine.generate_staged(changed, previous=updated)
    assert again.executed_stages == ()
    assert decision in updated.superseded_decisions
    assert decision not in updated.decisions


def test_changed_input_can_replace_rejected_candidate_without_resurrecting_it():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is S.PBO_PLANNING
    )
    decision = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "REJECT",
        "designer",
        "old location rejected",
        NOW,
    )
    changed = request()
    changed.scenario.public_layers["IMB"]["CODE"] = [
        "NEW-" + str(i) for i in range(len(changed.scenario.public_layers["IMB"]))
    ]
    updated = engine.generate_staged(
        changed, previous=initial, changed_stages=[S.PBO_PLANNING], decisions=[decision]
    )
    assert decision in updated.superseded_decisions
    assert all(
        run.candidate_ids[0] not in item.candidate_ids
        for item in updated.result.native_result.common_stage_runs
    )


def test_omitting_old_decisions_cannot_drop_a_manual_lock():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is S.PBO_PLANNING
    )
    lock = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "LOCK",
        "designer",
        "preserve location",
        NOW,
    )
    locked = engine.generate_staged(request(), previous=initial, decisions=[lock])
    changed = request()
    changed.scenario.public_layers["IMB"]["CODE"] = [
        "NEW-" + str(i) for i in range(len(changed.scenario.public_layers["IMB"]))
    ]
    with pytest.raises(StageContractError, match="LOCK_CONFLICT"):
        engine.generate_staged(
            changed, previous=locked, changed_stages=[S.PBO_PLANNING], decisions=[]
        )


def test_only_original_stage_lock_owner_can_explicitly_unlock():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is S.PBO_PLANNING
    )
    lock = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "LOCK",
        "designer",
        "preserve location",
        NOW,
    )
    locked = engine.generate_staged(request(), previous=initial, decisions=[lock])
    other = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "ACCEPT",
        "other-designer",
        "unlock someone else's choice",
        NOW + timedelta(seconds=1),
    )
    with pytest.raises(StageContractError, match="LOCK_OWNER_CONFLICT"):
        engine.generate_staged(request(), previous=locked, decisions=[other])
