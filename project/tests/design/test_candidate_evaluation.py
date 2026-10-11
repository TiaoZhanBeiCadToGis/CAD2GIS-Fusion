from __future__ import annotations

import json
import math
from dataclasses import FrozenInstanceError, replace

import pytest

from cad2gis.design.candidate_evaluation import (
    CandidateEngineeringScorecard,
    CandidateMetric,
    CandidateMetricCategory,
    evaluate_candidate_engineering,
)
from cad2gis.design.candidate_evidence import (
    BoxEngineeringFact,
    CandidateEngineeringSnapshot,
    EngineeringConstraintFact,
    PremiseDemandFact,
    RouteEngineeringFact,
    freeze_candidate_engineering_snapshot,
)
from cad2gis.design.candidate_freeze import (
    AssignmentScope,
    BuildingBoxAssignment,
    FrozenCandidatePackage,
    freeze_unified_option,
)
from cad2gis.design.stages import StageContractError
from cad2gis.design.unified_pipeline import (
    UnifiedDesignRequest,
    UnifiedDetailLevel,
    run_unified_assisted_design,
)
from tests.design.test_candidate_evidence import (
    CONFIG,
    NOW,
    _carrier_layers,
    _synthesized,
    eja02_reuse_scenario,
)


def _assignment(
    premise_id: str = "IMB-1",
    box_id: str = "PBO-1",
    demand: int = 8,
    relation_id: str | None = None,
) -> BuildingBoxAssignment:
    return BuildingBoxAssignment.create(
        project_id="HCA03",
        scenario_id="scenario-1",
        premise_id=premise_id,
        box_candidate_id=box_id,
        allocated_demand=demand,
        source_relation_id=relation_id or f"REL-{premise_id}-{box_id}",
        generation_rule="TEST-ASSIGNMENT-RULE",
    )


def _premise(premise_id: str = "IMB-1", demand: int = 8) -> PremiseDemandFact:
    return PremiseDemandFact.create(
        premise_id=premise_id,
        expected_demand=demand,
        demand_authority="SOURCE_FACT",
        source_ref=f"IMB:{premise_id}:NB_LOC_TOT",
    )


def _box(
    box_id: str = "PBO-1",
    *,
    allocated: int = 8,
    capacity: int | None = 8,
    capacity_status: str = "KNOWN",
    served: int = 1,
) -> BoxEngineeringFact:
    return BoxEngineeringFact.create(
        box_candidate_id=box_id,
        allocated_demand=allocated,
        capacity=capacity,
        capacity_status=capacity_status,
        deployment_role="NEW",
        served_premise_count=served,
        rule_refs=("TEST-CAPACITY-RULE@1",),
    )


def _route(
    box_id: str = "PBO-1",
    *,
    route_id: str = "ROUTE-1",
    route_status: str = "EVIDENCE_BACKED",
    carrier: float | None = 100.0,
    access_gap: float | None = 2.0,
    reachable: bool | None = True,
) -> RouteEngineeringFact:
    if route_status == "UNAVAILABLE":
        carrier = None
        access_gap = None
        reachable = None
    return RouteEngineeringFact.create(
        route_id=route_id,
        box_candidate_id=box_id,
        route_status=route_status,
        carrier_length_m=carrier,
        access_gap_length_m=access_gap,
        root_reachable=reachable,
        reuse_length_m=carrier,
        new_length_m=None,
        source_refs=("PUBLIC_RESOURCE:INF-1",),
        rule_refs=("TEST-ROUTE-RULE@1",),
    )


def _constraint(code: str, status: str = "PASS") -> EngineeringConstraintFact:
    return EngineeringConstraintFact.create(
        code=code,
        status=status,
        hard_constraint=True,
        rule_refs=("TEST-SAFETY-RULE@1",),
        object_refs=("PUBLIC_PROJECTION",),
        basis=f"Explicit safety evidence reported {status}.",
    )


def _artifacts(
    *,
    assignments: tuple[BuildingBoxAssignment, ...] | None = None,
    premises: tuple[PremiseDemandFact, ...] | None = None,
    boxes: tuple[BoxEngineeringFact, ...] | None = None,
    routes: tuple[RouteEngineeringFact, ...] | None = None,
    constraints: tuple[EngineeringConstraintFact, ...] | None = None,
    missing: tuple[str, ...] = (),
) -> tuple[FrozenCandidatePackage, CandidateEngineeringSnapshot]:
    package = FrozenCandidatePackage.create(
        adapter_id="HCA03_ADAPTER_V1",
        project_id="HCA03",
        scenario_id="scenario-1",
        public_digest="A" * 64,
        option_key="DIRECT_ATTACHMENT",
        detail_level="BASE",
        assignment_scope=AssignmentScope.INCREMENTAL_TARGET,
        assignments=assignments or (_assignment(),),
        engineering_hard_failure_codes=(),
    )
    snapshot = CandidateEngineeringSnapshot.create(
        adapter_id=package.adapter_id,
        project_id=package.project_id,
        scenario_id=package.scenario_id,
        public_digest=package.public_digest,
        option_key=package.option_key,
        detail_level=package.detail_level,
        assignment_scope=package.assignment_scope,
        candidate_package_digest=package.package_digest,
        premise_demands=premises or (_premise(),),
        boxes=boxes or (_box(),),
        routes=routes if routes is not None else (_route(),),
        constraints=constraints
        or (
            _constraint("SOURCE_IMMUTABILITY"),
            _constraint("HIDDEN_TRUTH_ISOLATION"),
        ),
        fibre_summary=None,
        missing_input_codes=missing,
    )
    return package, snapshot


def _metric(scorecard: CandidateEngineeringScorecard, code: str) -> CandidateMetric:
    return next(item for item in scorecard.metrics if item.code == code)


def test_evaluator_requires_matching_immutable_artifacts() -> None:
    package, snapshot = _artifacts()
    scorecard = evaluate_candidate_engineering(package, snapshot)

    assert scorecard.candidate_package_digest == package.package_digest
    assert scorecard.snapshot_digest == snapshot.snapshot_digest
    assert scorecard.total_score is None
    assert scorecard.rank is None
    assert scorecard.construction_grade is False
    assert [item.code for item in scorecard.metrics] == sorted(
        item.code for item in scorecard.metrics
    )
    assert json.loads(json.dumps(scorecard.to_record(), allow_nan=False))["rank"] is None
    with pytest.raises(FrozenInstanceError):
        scorecard.rank = 1  # type: ignore[misc]

    other_package = FrozenCandidatePackage.create(
        adapter_id=package.adapter_id,
        project_id=package.project_id,
        scenario_id=package.scenario_id,
        public_digest="B" * 64,
        option_key=package.option_key,
        detail_level=package.detail_level,
        assignment_scope=package.assignment_scope,
        assignments=package.assignments,
        engineering_hard_failure_codes=(),
    )
    with pytest.raises(StageContractError, match="CANDIDATE_EVALUATION_SCOPE_MISMATCH"):
        evaluate_candidate_engineering(other_package, snapshot)


def test_metric_and_scorecard_are_digest_bound_and_reject_nonfinite_values() -> None:
    metric = CandidateMetric.create(
        code="TEST_METRIC",
        category=CandidateMetricCategory.QUALITY,
        status="PASS",
        hard=False,
        raw_value=1.0,
        unit="RATIO",
        numerator=1.0,
        denominator=1.0,
        normalized_value=None,
        basis="Synthetic contract test.",
        rule_refs=("TEST-RULE@1",),
        unavailable_code=None,
    )
    assert len(metric.metric_digest) == 64
    with pytest.raises(StageContractError, match="CANDIDATE_METRIC_DIGEST_MISMATCH"):
        replace(metric, raw_value=2.0)
    for value in (math.nan, math.inf, -math.inf):
        with pytest.raises(StageContractError, match="CANDIDATE_METRIC_VALUE_INVALID"):
            CandidateMetric.create(
                code="BAD_METRIC",
                category="QUALITY",
                status="PASS",
                hard=False,
                raw_value=value,
                unit="COUNT",
                numerator=None,
                denominator=None,
                normalized_value=None,
                basis="Non-finite value must fail.",
                rule_refs=("TEST-RULE@1",),
                unavailable_code=None,
            )

    package, snapshot = _artifacts()
    scorecard = evaluate_candidate_engineering(package, snapshot)
    with pytest.raises(StageContractError, match="CANDIDATE_SCORECARD_DIGEST_MISMATCH"):
        replace(scorecard, warning_codes=("TAMPERED",))


def test_demand_assignment_and_box_allocation_conservation_states() -> None:
    package, snapshot = _artifacts()
    passed = evaluate_candidate_engineering(package, snapshot)
    assert _metric(passed, "DEMAND_ASSIGNMENT_CONSERVATION").status.value == "PASS"
    assert _metric(passed, "ASSIGNMENT_IDENTITY_UNIQUENESS").status.value == "PASS"
    assert _metric(passed, "BOX_ALLOCATION_CONSERVATION").status.value == "PASS"

    _, demand_mismatch = _artifacts(premises=(_premise(demand=9),))
    failed_demand = evaluate_candidate_engineering(package, demand_mismatch)
    assert _metric(failed_demand, "DEMAND_ASSIGNMENT_CONSERVATION").status.value == "FAIL"

    _, box_mismatch = _artifacts(boxes=(_box(allocated=7),))
    failed_box = evaluate_candidate_engineering(package, box_mismatch)
    assert _metric(failed_box, "BOX_ALLOCATION_CONSERVATION").status.value == "FAIL"


@pytest.mark.parametrize(
    ("box", "status", "warning"),
    [
        (_box(), "PASS", False),
        (_box(allocated=9, capacity=8), "FAIL", False),
        (_box(capacity_status="ASSUMPTION_GATED"), "PASS", True),
        (_box(capacity=None, capacity_status="UNKNOWN"), "UNVERIFIABLE", False),
    ],
)
def test_box_capacity_compliance_and_assumption_gate(box, status, warning) -> None:
    package, snapshot = _artifacts(boxes=(box,))
    scorecard = evaluate_candidate_engineering(package, snapshot)

    assert _metric(scorecard, "BOX_CAPACITY_COMPLIANCE").status.value == status
    assert ("ASSUMPTION_GATED_CAPACITY" in scorecard.warning_codes) is warning
    if warning:
        assert scorecard.approval_ready is False


@pytest.mark.parametrize(
    ("routes", "reachability", "completeness"),
    [
        ((_route(),), "PASS", "PASS"),
        ((_route(reachable=False),), "FAIL", "PASS"),
        ((_route(reachable=None),), "UNVERIFIABLE", "PASS"),
        ((_route(route_status="REVIEW_GAP"),), "PASS", "UNVERIFIABLE"),
        ((_route(route_status="LOGICAL_ONLY"),), "PASS", "UNVERIFIABLE"),
        ((_route(route_status="UNAVAILABLE"),), "UNVERIFIABLE", "UNVERIFIABLE"),
        ((), "UNVERIFIABLE", "UNVERIFIABLE"),
    ],
)
def test_route_reachability_and_completeness_states(
    routes, reachability, completeness
) -> None:
    package, snapshot = _artifacts(routes=routes)
    scorecard = evaluate_candidate_engineering(package, snapshot)

    assert _metric(scorecard, "ROOT_REACHABILITY").status.value == reachability
    assert _metric(scorecard, "ROUTE_COMPLETENESS").status.value == completeness


def test_safety_constraints_and_hard_unverifiable_control_eligibility() -> None:
    package, snapshot = _artifacts()
    passed = evaluate_candidate_engineering(package, snapshot)
    assert _metric(passed, "SOURCE_IMMUTABILITY").status.value == "PASS"
    assert _metric(passed, "HIDDEN_TRUTH_ISOLATION").status.value == "PASS"
    assert _metric(passed, "CONSTRUCTION_GRADE_FORBIDDEN").status.value == "PASS"
    assert passed.structurally_valid is True
    assert passed.engineering_eligible is True
    assert passed.approval_ready is False

    _, failed_snapshot = _artifacts(
        constraints=(
            _constraint("SOURCE_IMMUTABILITY", "ERROR"),
            _constraint("HIDDEN_TRUTH_ISOLATION"),
        )
    )
    failed = evaluate_candidate_engineering(package, failed_snapshot)
    assert failed.structurally_valid is False
    assert failed.engineering_eligible is False

    _, unavailable_snapshot = _artifacts(routes=())
    unavailable = evaluate_candidate_engineering(package, unavailable_snapshot)
    assert unavailable.structurally_valid is True
    assert unavailable.engineering_eligible is False
    assert unavailable.to_record()["metrics"]


def test_shared_route_counts_coverage_per_box_but_length_once() -> None:
    assignments = (
        _assignment("IMB-1", "PBO-1", 8),
        _assignment("IMB-2", "PBO-2", 8),
    )
    package, snapshot = _artifacts(
        assignments=assignments,
        premises=(_premise("IMB-1", 8), _premise("IMB-2", 8)),
        boxes=(_box("PBO-1"), _box("PBO-2")),
        routes=(
            _route("PBO-1", route_id="ROUTE-1", carrier=100.0),
            _route("PBO-2", route_id="ROUTE-1", carrier=100.0),
        ),
    )
    scorecard = evaluate_candidate_engineering(package, snapshot)

    coverage = _metric(scorecard, "ROUTE_BOX_COVERAGE_RATIO")
    length = _metric(scorecard, "UNIQUE_CARRIER_LENGTH_M")
    assert (coverage.numerator, coverage.denominator) == (2.0, 2.0)
    assert length.raw_value == 100.0

    conflicting = replace(
        snapshot,
        routes=(
            _route("PBO-1", route_id="ROUTE-1", carrier=100.0),
            _route("PBO-2", route_id="ROUTE-1", carrier=101.0),
        ),
        snapshot_digest=CandidateEngineeringSnapshot.create(
            adapter_id=snapshot.adapter_id,
            project_id=snapshot.project_id,
            scenario_id=snapshot.scenario_id,
            public_digest=snapshot.public_digest,
            option_key=snapshot.option_key,
            detail_level=snapshot.detail_level,
            assignment_scope=snapshot.assignment_scope,
            candidate_package_digest=snapshot.candidate_package_digest,
            premise_demands=snapshot.premise_demands,
            boxes=snapshot.boxes,
            routes=(
                _route("PBO-1", route_id="ROUTE-1", carrier=100.0),
                _route("PBO-2", route_id="ROUTE-1", carrier=101.0),
            ),
            constraints=snapshot.constraints,
            fibre_summary=None,
            missing_input_codes=(),
        ).snapshot_digest,
    )
    with pytest.raises(StageContractError, match="CANDIDATE_ROUTE_FACT_CONFLICT"):
        evaluate_candidate_engineering(package, conflicting)


def test_soft_unavailable_route_length_is_not_numeric_zero() -> None:
    package, snapshot = _artifacts(routes=(_route(route_status="UNAVAILABLE"),))
    scorecard = evaluate_candidate_engineering(package, snapshot)
    metric = _metric(scorecard, "UNIQUE_CARRIER_LENGTH_M")

    assert metric.status.value == "UNVERIFIABLE"
    assert metric.raw_value is None
    assert metric.unavailable_code == "ROUTE_LENGTH_UNAVAILABLE"


@pytest.mark.parametrize(
    ("project_id", "scenario", "option_key", "detail_level", "demand"),
    [
        (
            "EJA02-MRJ02",
            eja02_reuse_scenario,
            "BALANCED_CAPACITY",
            UnifiedDetailLevel.BASE,
            804,
        ),
        (
            "HCA02",
            lambda: _synthesized("HCA02"),
            "REUSE_FIRST",
            UnifiedDetailLevel.BASE,
            248,
        ),
        (
            "HCA03",
            lambda: _synthesized("HCA03"),
            "DIRECT_ATTACHMENT",
            UnifiedDetailLevel.BASE,
            292,
        ),
        (
            "HCA03",
            _carrier_layers,
            "DIRECT_ATTACHMENT:CORE_LENGTH_MIN",
            UnifiedDetailLevel.DETAILED,
            292,
        ),
    ],
)
def test_real_project_snapshots_preserve_demand_and_remain_review_gated(
    project_id, scenario, option_key, detail_level, demand
) -> None:
    result = run_unified_assisted_design(
        UnifiedDesignRequest(
            project_id,
            scenario(),
            CONFIG,
            NOW,
            detail_level=detail_level,
        )
    )
    package = freeze_unified_option(result, option_key)
    snapshot = freeze_candidate_engineering_snapshot(result, package)

    scorecard = evaluate_candidate_engineering(package, snapshot)

    conservation = _metric(scorecard, "DEMAND_ASSIGNMENT_CONSERVATION")
    assert conservation.status.value == "PASS"
    assert conservation.numerator == conservation.denominator == demand
    assert scorecard.structurally_valid is True
    assert scorecard.engineering_eligible is False
    assert scorecard.approval_ready is False
    assert scorecard.total_score is None
