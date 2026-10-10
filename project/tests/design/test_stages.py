from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from cad2gis.design import (
    DEFAULT_STAGE_DEPENDENCIES,
    AssistedDesignStage,
    RecomputePlan,
    RuleExecutionMode,
    StageContractError,
    StageDecision,
    StageDecisionKind,
    StageDependency,
    StageReviewReport,
    StageRun,
    plan_stage_recompute,
    stable_candidate_id,
    validate_decision_history,
    validate_stage_dependencies,
)

NOW = datetime(2026, 9, 30, 12, 0, tzinfo=timezone.utc)
DIGEST_A = "A" * 64
DIGEST_B = "B" * 64
DIGEST_C = "C" * 64
DIGEST_D = "D" * 64


def _run(stage: AssistedDesignStage, candidates=()) -> StageRun:
    return StageRun.create(
        scenario_id="eja02_mvp_v1",
        stage=stage,
        input_digest=DIGEST_A,
        rule_digest=DIGEST_B,
        execution_context=RuleExecutionMode.SCENARIO,
        upstream_decision_digest=DIGEST_C,
        candidate_ids=tuple(candidates),
        review_report_digest=DIGEST_D,
        blocked_reason_codes=(),
        generated_at=NOW,
    )


def test_assisted_design_stage_order_is_fixed() -> None:
    assert [item.value for item in AssistedDesignStage] == [
        "INPUT_AUDIT",
        "DEMAND_NORMALIZATION",
        "SERVICE_DOMAIN",
        "PBO_PLANNING",
        "BPE_AGGREGATION",
        "LOGICAL_TREE",
        "ACCESS_AND_PTECH",
        "CARRIER_ROUTING",
        "SCHEME_SELECTION",
        "CABLE_CAPACITY",
        "FIBRE_DRAFT",
        "FINAL_REVIEW",
    ]


def test_stage_run_identity_excludes_time_and_input_order_and_round_trips() -> None:
    first = _run(AssistedDesignStage.PBO_PLANNING, ("C-2", "C-1"))
    later = StageRun.create(
        scenario_id="eja02_mvp_v1",
        stage="PBO_PLANNING",
        input_digest=DIGEST_A,
        rule_digest=DIGEST_B,
        execution_context="SCENARIO",
        upstream_decision_digest=DIGEST_C,
        candidate_ids=("C-1", "C-2"),
        review_report_digest=DIGEST_D,
        blocked_reason_codes=(),
        generated_at=NOW + timedelta(hours=1),
    )

    assert first.stage_run_id == later.stage_run_id
    assert first.business_digest == later.business_digest
    assert first.generated_at != later.generated_at
    assert first.candidate_ids == ("C-1", "C-2")
    assert StageRun.from_record(first.to_record()) == first
    with pytest.raises(StageContractError) as caught:
        StageRun.from_record({**first.to_record(), "unknown": True})
    assert caught.value.code == "UNKNOWN_STAGE_FIELD"


def test_stage_contracts_require_aware_time_and_json_safe_records() -> None:
    with pytest.raises(StageContractError) as caught:
        StageDecision(
            stage_run_id="SR-" + "1" * 20,
            candidate_id="C-1",
            decision=StageDecisionKind.ACCEPT,
            actor="designer",
            reason="reviewed",
            decided_at=datetime(2026, 9, 30, 12, 0),  # noqa: DTZ001 - intentional invalid input
        )
    assert caught.value.code == "STAGE_TIMEZONE_REQUIRED"

    with pytest.raises(StageContractError) as caught:
        StageReviewReport.create(
            stage="INPUT_AUDIT",
            hard_failure_codes=(),
            warning_codes=(),
            unverifiable_codes=(),
            rule_refs=("RULE-1",),
            object_refs=("SITE:1",),
            metrics={"invalid": float("nan")},
            generated_at=NOW,
        )
    assert caught.value.code == "STAGE_JSON_INVALID"


def test_candidate_identity_is_stable_and_does_not_use_designed_codes() -> None:
    left = stable_candidate_id(
        "eja02_mvp_v1", "PBO_PLANNING", "MRC-EJA02-PBO-PER-BUILDING-001@1.0.0",
        ("IMB:002", "IMB:001"), 2,
    )
    right = stable_candidate_id(
        "eja02_mvp_v1", AssistedDesignStage.PBO_PLANNING,
        "MRC-EJA02-PBO-PER-BUILDING-001@1.0.0", ("IMB:001", "IMB:002"), 2,
    )

    assert left == right
    assert left.startswith("CAND-PBO-PLANNING-")
    assert "PBO-EJA02" not in left


def test_dependency_validation_rejects_missing_duplicate_and_cycle() -> None:
    validate_stage_dependencies(DEFAULT_STAGE_DEPENDENCIES)

    with pytest.raises(StageContractError) as missing:
        validate_stage_dependencies((StageDependency("PBO_PLANNING", ("SERVICE_DOMAIN",)),))
    assert missing.value.code == "STAGE_DEPENDENCY_MISSING"

    with pytest.raises(StageContractError) as duplicate:
        validate_stage_dependencies(
            (
                StageDependency("INPUT_AUDIT", ()),
                StageDependency("INPUT_AUDIT", ()),
            )
        )
    assert duplicate.value.code == "STAGE_DEPENDENCY_DUPLICATE"

    cyclic = list(DEFAULT_STAGE_DEPENDENCIES)
    cyclic[0] = StageDependency("INPUT_AUDIT", ("FINAL_REVIEW",))
    with pytest.raises(StageContractError) as cycle:
        validate_stage_dependencies(tuple(cyclic))
    assert cycle.value.code == "STAGE_DEPENDENCY_CYCLE"


def test_review_report_digest_is_order_independent_and_round_trips() -> None:
    first = StageReviewReport.create(
        stage="PBO_PLANNING",
        hard_failure_codes=("CAPACITY", "DEMAND"),
        warning_codes=("LOCATION_LOGICAL",),
        unverifiable_codes=("PRODUCT_UNIT",),
        rule_refs=("R-2", "R-1"),
        object_refs=("IMB:2", "IMB:1"),
        metrics={"total": 804, "capacity": 1116},
        generated_at=NOW,
    )
    second = StageReviewReport.create(
        stage=AssistedDesignStage.PBO_PLANNING,
        hard_failure_codes=("DEMAND", "CAPACITY"),
        warning_codes=("LOCATION_LOGICAL",),
        unverifiable_codes=("PRODUCT_UNIT",),
        rule_refs=("R-1", "R-2"),
        object_refs=("IMB:1", "IMB:2"),
        metrics={"capacity": 1116, "total": 804},
        generated_at=NOW + timedelta(minutes=1),
    )

    assert first.report_digest == second.report_digest
    assert StageReviewReport.from_record(first.to_record()) == first


def test_decision_history_enforces_transitions_and_reject_is_terminal() -> None:
    run = _run(AssistedDesignStage.PBO_PLANNING, ("C-1",))
    accepted = StageDecision(run.stage_run_id, "C-1", "ACCEPT", "designer", "ok", NOW)
    locked = StageDecision(
        run.stage_run_id, "C-1", "LOCK", "designer", "preserve", NOW + timedelta(seconds=1)
    )
    validate_decision_history((locked, accepted), (run,))

    rejected = StageDecision(run.stage_run_id, "C-1", "REJECT", "designer", "bad", NOW)
    later_accept = StageDecision(
        run.stage_run_id, "C-1", "ACCEPT", "designer", "retry", NOW + timedelta(seconds=1)
    )
    with pytest.raises(StageContractError) as caught:
        validate_decision_history((rejected, later_accept), (run,))
    assert caught.value.code == "STAGE_DECISION_TRANSITION_INVALID"


def test_decision_business_digest_excludes_decided_at_and_round_trips() -> None:
    run = _run(AssistedDesignStage.PBO_PLANNING, ("C-1",))
    first = StageDecision(run.stage_run_id, "C-1", "LOCK", "designer", "preserve", NOW)
    later = StageDecision(
        run.stage_run_id,
        "C-1",
        "LOCK",
        "designer",
        "preserve",
        NOW + timedelta(hours=2),
    )

    assert first.business_digest == later.business_digest
    assert StageDecision.from_record(first.to_record()) == first


def test_recompute_plan_invalidates_only_descendants_preserves_locks_and_blocks_needs_info() -> None:
    audit = _run(AssistedDesignStage.INPUT_AUDIT, ("AUDIT",))
    demand = _run(AssistedDesignStage.DEMAND_NORMALIZATION, ("DEM-1",))
    service = _run(AssistedDesignStage.SERVICE_DOMAIN, ("DOMAIN",))
    pbo = _run(AssistedDesignStage.PBO_PLANNING, ("PBO-1", "PBO-2", "PBO-3"))
    bpe = _run(AssistedDesignStage.BPE_AGGREGATION, ("BPE-1",))
    decisions = (
        StageDecision(pbo.stage_run_id, "PBO-1", "LOCK", "designer", "fixed", NOW),
        StageDecision(pbo.stage_run_id, "PBO-2", "REJECT", "designer", "bad", NOW),
        StageDecision(
            service.stage_run_id, "DOMAIN", "NEEDS_INFORMATION", "designer", "boundary", NOW
        ),
    )

    plan = plan_stage_recompute(
        stage_runs=(bpe, audit, pbo, service, demand),
        dependencies=DEFAULT_STAGE_DEPENDENCIES,
        changed_stages=(AssistedDesignStage.PBO_PLANNING,),
        decisions=decisions,
    )

    assert AssistedDesignStage.INPUT_AUDIT not in plan.invalidated_stages
    assert AssistedDesignStage.DEMAND_NORMALIZATION not in plan.invalidated_stages
    assert AssistedDesignStage.PBO_PLANNING in plan.invalidated_stages
    assert AssistedDesignStage.FINAL_REVIEW in plan.invalidated_stages
    assert plan.preserved_locked_candidate_ids == ("PBO-1",)
    assert plan.suppressed_candidate_ids == ("PBO-2",)
    assert "PBO-1" not in plan.invalidated_candidate_ids
    assert AssistedDesignStage.PBO_PLANNING in plan.blocked_stages
    assert RecomputePlan.from_record(plan.to_record()) == plan

    with pytest.raises(StageContractError) as conflict:
        plan_stage_recompute(
            stage_runs=(audit, demand, service, pbo, bpe),
            dependencies=DEFAULT_STAGE_DEPENDENCIES,
            changed_stages=(AssistedDesignStage.PBO_PLANNING,),
            decisions=decisions,
            incompatible_locked_candidate_ids=("PBO-1",),
        )
    assert conflict.value.code == "LOCK_CONFLICT"
