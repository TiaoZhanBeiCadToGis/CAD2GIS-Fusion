from __future__ import annotations

from datetime import timedelta

import pytest
from cad2gis.design import (
    StageContractError,
    StageDecision,
    plan_eja02_local_recompute,
    run_eja02_assisted_design,
)
from tests.design.test_aggregation import MVP_CONFIG
from tests.design.test_eja02_routing import _reuse_scenario
from tests.design.test_pbo_planning import CONFIG, NOW


def _run():
    result = run_eja02_assisted_design(
        _reuse_scenario(), config_root=CONFIG, mvp_config_path=MVP_CONFIG, generated_at=NOW
    )
    return result, result.options[0]


def test_one_building_change_invalidates_only_its_pbos_parent_branch_and_descendants() -> None:
    result, option = _run()
    changed_premise = option.access.candidate_objects[0].attributes["premise_id"]

    plan = plan_eja02_local_recompute(
        result, option, changed_premise_ids=(changed_premise,)
    )

    changed_pbos = {
        item.attributes["pbo_candidate_id"] for item in option.access.candidate_objects
        if item.attributes["premise_id"] == changed_premise
    }
    assert changed_pbos <= set(plan.invalidated_candidate_ids)
    assert len(changed_pbos) == 2
    assert 0 < len(plan.invalidated_candidate_ids) < sum(
        len(run.candidate_ids) for run in option.stage_runs
    )
    assert len(plan.affected_bpe_ids) == 1


def test_lock_is_preserved_byte_for_byte_and_reject_is_suppressed() -> None:
    result, option = _run()
    access = option.access.candidate_objects[0]
    pbo_id = access.attributes["pbo_candidate_id"]
    premise = access.attributes["premise_id"]
    pbo_run = result.common_stage_runs[-1]
    decisions = (
        StageDecision(pbo_run.stage_run_id, pbo_id, "LOCK", "designer", "keep", NOW),
        StageDecision(
            pbo_run.stage_run_id,
            option.access.candidate_objects[1].attributes["pbo_candidate_id"],
            "REJECT", "designer", "reject", NOW + timedelta(seconds=1),
        ),
    )

    plan = plan_eja02_local_recompute(
        result, option, changed_premise_ids=(premise,), decisions=decisions
    )

    assert pbo_id in plan.preserved_locked_candidate_ids
    assert pbo_id not in plan.invalidated_candidate_ids
    assert decisions[1].candidate_id in plan.suppressed_candidate_ids


def test_incompatible_lock_stops_local_recompute() -> None:
    result, option = _run()
    access = option.access.candidate_objects[0]
    pbo_id = access.attributes["pbo_candidate_id"]
    decision = StageDecision(
        result.common_stage_runs[-1].stage_run_id, pbo_id, "LOCK", "designer", "keep", NOW
    )

    with pytest.raises(StageContractError) as caught:
        plan_eja02_local_recompute(
            result, option,
            changed_premise_ids=(access.attributes["premise_id"],),
            decisions=(decision,), incompatible_locked_candidate_ids=(pbo_id,),
        )
    assert caught.value.code == "LOCK_CONFLICT"

