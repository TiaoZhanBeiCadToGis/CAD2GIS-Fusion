from __future__ import annotations

import json
import math
from dataclasses import FrozenInstanceError, replace

import pytest

from cad2gis.design.candidate_evidence import (
    BoxEngineeringFact,
    CandidateDeploymentRole,
    CandidateEngineeringSnapshot,
    CapacityEvidenceStatus,
    EngineeringConstraintFact,
    EngineeringFactStatus,
    FibreEngineeringSummary,
    PremiseDemandFact,
    RouteEngineeringFact,
    RouteEvidenceStatus,
)
from cad2gis.design.candidate_freeze import AssignmentScope
from cad2gis.design.stages import StageContractError


def _premise(
    premise_id: str = "IMB-1", expected_demand: int = 8
) -> PremiseDemandFact:
    return PremiseDemandFact.create(
        premise_id=premise_id,
        expected_demand=expected_demand,
        demand_authority="SOURCE_FACT",
        source_ref=f"IMB:{premise_id}",
    )


def _box(
    box_id: str = "CAND-PBO-1",
    *,
    allocated: int = 8,
    capacity: int | None = 8,
    status: str = "ASSUMPTION_GATED",
    served: int = 1,
) -> BoxEngineeringFact:
    return BoxEngineeringFact.create(
        box_candidate_id=box_id,
        allocated_demand=allocated,
        capacity=capacity,
        capacity_status=status,
        deployment_role="NEW",
        served_premise_count=served,
        rule_refs=("RULE-PBO8@1",),
    )


def _route(
    box_id: str = "CAND-PBO-1",
    route_id: str = "ROUTE-1",
) -> RouteEngineeringFact:
    return RouteEngineeringFact.create(
        route_id=route_id,
        box_candidate_id=box_id,
        route_status="REVIEW_GAP",
        carrier_length_m=100.0,
        access_gap_length_m=3.0,
        root_reachable=True,
        reuse_length_m=100.0,
        new_length_m=None,
        source_refs=("INFRASTRUCTURE:INF-1",),
        rule_refs=("ROUTE-RULE@1",),
    )


def _constraint(
    code: str = "SOURCE_IMMUTABILITY",
    status: str = "PASS",
) -> EngineeringConstraintFact:
    return EngineeringConstraintFact.create(
        code=code,
        status=status,
        hard_constraint=True,
        rule_refs=("AUDIT-RULE@1",),
        object_refs=("PUBLIC_INPUT",),
        basis="The public candidate input remained unchanged.",
    )


def _fibre() -> FibreEngineeringSummary:
    return FibreEngineeringSummary.create(
        required_service_units=8,
        capacity_requirement_count=1,
        selected_capacity_count=0,
        demand_slot_count=8,
        allocated_fibre_count=0,
        reserved_fibre_count=0,
        upstream_occupancy_resolved=False,
        product_structure_confirmed=False,
        rule_refs=("FIBRE-RULE@1",),
    )


def _snapshot(
    *,
    premises: tuple[PremiseDemandFact, ...] | None = None,
    boxes: tuple[BoxEngineeringFact, ...] | None = None,
    routes: tuple[RouteEngineeringFact, ...] | None = None,
    constraints: tuple[EngineeringConstraintFact, ...] | None = None,
) -> CandidateEngineeringSnapshot:
    return CandidateEngineeringSnapshot.create(
        adapter_id="HCA03_ADAPTER_V1",
        project_id="HCA03",
        scenario_id="hca03_reuse_v1",
        public_digest="A" * 64,
        option_key="DIRECT_ATTACHMENT",
        detail_level="BASE",
        assignment_scope=AssignmentScope.INCREMENTAL_TARGET,
        candidate_package_digest="B" * 64,
        premise_demands=premises or (_premise(),),
        boxes=boxes or (_box(),),
        routes=routes or (_route(),),
        constraints=constraints or (_constraint(),),
        fibre_summary=_fibre(),
        missing_input_codes=("UPSTREAM_FIBRE_UNRESOLVED",),
    )


def test_fact_contracts_are_immutable_digest_bound_and_json_safe() -> None:
    premise = _premise()
    box = _box()

    assert premise.expected_demand == 8
    assert box.capacity_status is CapacityEvidenceStatus.ASSUMPTION_GATED
    assert box.deployment_role is CandidateDeploymentRole.NEW
    assert len(premise.fact_digest) == len(box.fact_digest) == 64
    assert json.loads(json.dumps(box.to_record(), allow_nan=False))["capacity"] == 8
    with pytest.raises(FrozenInstanceError):
        premise.expected_demand = 9  # type: ignore[misc]
    with pytest.raises(
        StageContractError, match="CANDIDATE_EVIDENCE_DIGEST_MISMATCH"
    ):
        replace(box, allocated_demand=9)


def test_route_constraint_and_fibre_contracts_normalize_public_enums() -> None:
    route = _route()
    constraint = _constraint()
    fibre = _fibre()

    assert route.route_status is RouteEvidenceStatus.REVIEW_GAP
    assert constraint.status is EngineeringFactStatus.PASS
    assert route.to_record()["root_reachable"] is True
    assert fibre.to_record()["required_service_units"] == 8
    assert len(route.fact_digest) == len(constraint.fact_digest) == 64
    assert len(fibre.fact_digest) == 64


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_premise_demand_requires_positive_integer(value) -> None:
    with pytest.raises(StageContractError, match="CANDIDATE_EVIDENCE_VALUE_INVALID"):
        _premise(expected_demand=value)


@pytest.mark.parametrize("value", [0, -1, True, math.inf, math.nan])
def test_box_capacity_requires_positive_finite_integer(value) -> None:
    with pytest.raises(StageContractError, match="CANDIDATE_EVIDENCE_VALUE_INVALID"):
        _box(capacity=value)


def test_unknown_box_capacity_is_explicit_and_other_missing_capacity_is_rejected() -> None:
    unknown = _box(capacity=None, status="UNKNOWN")
    assert unknown.capacity is None
    assert unknown.capacity_status is CapacityEvidenceStatus.UNKNOWN

    with pytest.raises(StageContractError, match="CANDIDATE_CAPACITY_STATUS_INVALID"):
        _box(capacity=None, status="KNOWN")


@pytest.mark.parametrize("served", [0, -1, True])
def test_box_served_premise_count_requires_positive_integer(served) -> None:
    with pytest.raises(StageContractError, match="CANDIDATE_EVIDENCE_VALUE_INVALID"):
        _box(served=served)


@pytest.mark.parametrize("value", [-0.1, math.inf, math.nan, True])
def test_route_lengths_require_non_negative_finite_numbers(value) -> None:
    with pytest.raises(StageContractError, match="CANDIDATE_EVIDENCE_VALUE_INVALID"):
        RouteEngineeringFact.create(
            route_id="ROUTE-1",
            box_candidate_id="CAND-PBO-1",
            route_status="REVIEW_GAP",
            carrier_length_m=value,
            access_gap_length_m=0.0,
            root_reachable=None,
            reuse_length_m=None,
            new_length_m=None,
            source_refs=("INFRASTRUCTURE:INF-1",),
            rule_refs=("ROUTE-RULE@1",),
        )


def test_fact_contracts_reject_invalid_enums_and_empty_references() -> None:
    with pytest.raises(StageContractError, match="CANDIDATE_EVIDENCE_ENUM_INVALID"):
        _box(status="CONFIRMED_BY_MAGIC")
    with pytest.raises(StageContractError, match="CANDIDATE_EVIDENCE_FIELD_INVALID"):
        BoxEngineeringFact.create(
            box_candidate_id="CAND-PBO-1",
            allocated_demand=8,
            capacity=8,
            capacity_status="KNOWN",
            deployment_role="NEW",
            served_premise_count=1,
            rule_refs=(),
        )


def test_fibre_summary_rejects_inconsistent_counts() -> None:
    with pytest.raises(StageContractError, match="CANDIDATE_FIBRE_SUMMARY_INVALID"):
        FibreEngineeringSummary.create(
            required_service_units=8,
            capacity_requirement_count=1,
            selected_capacity_count=2,
            demand_slot_count=7,
            allocated_fibre_count=1,
            reserved_fibre_count=2,
            upstream_occupancy_resolved=False,
            product_structure_confirmed=False,
            rule_refs=("FIBRE-RULE@1",),
        )


def test_snapshot_is_order_independent_scope_bound_and_truth_free() -> None:
    premises = (_premise("IMB-2", 4), _premise("IMB-1", 8))
    boxes = (
        _box("CAND-PBO-2", allocated=4, capacity=8),
        _box("CAND-PBO-1", allocated=8, capacity=8),
    )
    routes = (_route("CAND-PBO-2", "ROUTE-2"), _route())
    constraints = (
        _constraint("HIDDEN_TRUTH_ISOLATION"),
        _constraint("SOURCE_IMMUTABILITY"),
    )

    left = _snapshot(
        premises=premises,
        boxes=boxes,
        routes=routes,
        constraints=constraints,
    )
    right = _snapshot(
        premises=tuple(reversed(premises)),
        boxes=tuple(reversed(boxes)),
        routes=tuple(reversed(routes)),
        constraints=tuple(reversed(constraints)),
    )

    assert left.snapshot_digest == right.snapshot_digest
    assert left.to_record() == right.to_record()
    assert left.assignment_scope is AssignmentScope.INCREMENTAL_TARGET
    assert left.construction_grade is False
    payload = json.dumps(left.to_record(), sort_keys=True, allow_nan=False).upper()
    for forbidden in (
        "BPE_CODE",
        "TRUTH_HANDLE",
        "NATIVE_RESULT",
        "WKB",
        "GEOMETRY",
    ):
        assert forbidden not in payload
    assert "HIDDEN_TRUTH_ISOLATION" in payload


@pytest.mark.parametrize(
    ("field", "values", "code"),
    [
        ("premises", (_premise(), _premise()), "CANDIDATE_EVIDENCE_DUPLICATE"),
        ("boxes", (_box(), _box()), "CANDIDATE_EVIDENCE_DUPLICATE"),
        ("routes", (_route(), _route()), "CANDIDATE_EVIDENCE_DUPLICATE"),
        (
            "constraints",
            (_constraint(), _constraint(status="FAIL")),
            "CANDIDATE_CONSTRAINT_CONFLICT",
        ),
    ],
)
def test_snapshot_rejects_duplicate_or_conflicting_fact_identities(
    field, values, code
) -> None:
    kwargs = {field: values}
    with pytest.raises(StageContractError, match=code):
        _snapshot(**kwargs)


def test_snapshot_rejects_route_for_unknown_box() -> None:
    with pytest.raises(StageContractError, match="CANDIDATE_EVIDENCE_REFERENCE_INVALID"):
        _snapshot(routes=(_route("CAND-PBO-404", "ROUTE-404"),))


@pytest.mark.parametrize(
    ("factory", "field"),
    [
        (
            lambda: PremiseDemandFact.create(
                premise_id="IMB-1",
                expected_demand=8,
                demand_authority="SOURCE_FACT",
                source_ref="HIDDEN_TRUTH:IMB-1",
            ),
            "source_ref",
        ),
        (
            lambda: EngineeringConstraintFact.create(
                code="SAFE",
                status="PASS",
                hard_constraint=True,
                rule_refs=("RULE@1",),
                object_refs=("PUBLIC",),
                basis="Copied from native_result",
            ),
            "basis",
        ),
        (
            lambda: RouteEngineeringFact.create(
                route_id="ROUTE-1",
                box_candidate_id="CAND-PBO-1",
                route_status="REVIEW_GAP",
                carrier_length_m=1.0,
                access_gap_length_m=0.0,
                root_reachable=None,
                reuse_length_m=None,
                new_length_m=None,
                source_refs=("GEOMETRY:SECRET",),
                rule_refs=("RULE@1",),
            ),
            "source_refs",
        ),
    ],
)
def test_fact_contracts_reject_forbidden_nested_payload(factory, field) -> None:
    with pytest.raises(
        StageContractError, match="CANDIDATE_EVIDENCE_FORBIDDEN_PAYLOAD"
    ) as exc:
        factory()
    assert exc.value.context["field"] == field


def test_snapshot_rejects_digest_tampering_and_construction_grade_claim() -> None:
    snapshot = _snapshot()
    with pytest.raises(StageContractError, match="STAGE_DIGEST_INVALID"):
        replace(snapshot, snapshot_digest="BAD")
    with pytest.raises(StageContractError, match="CONSTRUCTION_GRADE_FORBIDDEN"):
        replace(snapshot, construction_grade=True)
