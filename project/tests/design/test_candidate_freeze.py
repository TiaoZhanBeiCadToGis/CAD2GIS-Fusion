from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace

import pytest

from cad2gis.design import (
    AssignmentScope,
    BuildingBoxAssignment,
    FrozenCandidatePackage,
    StageContractError,
)


def _assignment(
    premise_id: str = "IMB-1",
    box_candidate_id: str = "CANDIDATE-PBO-1",
    allocated_demand: int = 8,
) -> BuildingBoxAssignment:
    return BuildingBoxAssignment.create(
        project_id="HCA03",
        scenario_id="hca03_reuse_v1",
        premise_id=premise_id,
        box_candidate_id=box_candidate_id,
        allocated_demand=allocated_demand,
        source_relation_id=f"REL-{premise_id}-{box_candidate_id}",
        generation_rule="MRC-HCA03-PBO8-001",
    )


def test_assignment_is_immutable_digest_bound_and_json_safe() -> None:
    assignment = _assignment()

    assert assignment.assignment_role == "SERVES_PREMISE"
    assert len(assignment.relation_digest) == 64
    assert json.loads(json.dumps(assignment.to_record(), allow_nan=False))[
        "allocated_demand"
    ] == 8
    with pytest.raises(FrozenInstanceError):
        assignment.premise_id = "OTHER"  # type: ignore[misc]
    with pytest.raises(StageContractError, match="CANDIDATE_FREEZE_DIGEST_MISMATCH"):
        replace(assignment, allocated_demand=7)


def test_package_is_deterministic_sorted_and_rejects_duplicates() -> None:
    first = _assignment("IMB-2", "PBO-2", 4)
    second = _assignment("IMB-1", "PBO-1", 8)
    package = FrozenCandidatePackage.create(
        adapter_id="HCA03_ADAPTER_V1",
        project_id="HCA03",
        scenario_id="hca03_reuse_v1",
        public_digest="A" * 64,
        option_key="DIRECT_ATTACHMENT",
        detail_level="BASE",
        assignment_scope=AssignmentScope.INCREMENTAL_TARGET,
        assignments=(first, second),
        engineering_hard_failure_codes=(),
    )

    assert [item.premise_id for item in package.assignments] == ["IMB-1", "IMB-2"]
    assert package.construction_grade is False
    assert "native_result" not in package.to_record()
    assert "geometry" not in json.dumps(package.to_record(), allow_nan=False).lower()
    assert len(package.package_digest) == 64

    with pytest.raises(StageContractError, match="CANDIDATE_ASSIGNMENT_DUPLICATE"):
        FrozenCandidatePackage.create(
            adapter_id="HCA03_ADAPTER_V1",
            project_id="HCA03",
            scenario_id="hca03_reuse_v1",
            public_digest="A" * 64,
            option_key="DIRECT_ATTACHMENT",
            detail_level="BASE",
            assignment_scope="INCREMENTAL_TARGET",
            assignments=(second, second),
            engineering_hard_failure_codes=(),
        )


@pytest.mark.parametrize("allocated", [0, -1, True, 1.5])
def test_assignment_requires_positive_integral_demand(allocated) -> None:
    with pytest.raises(StageContractError, match="CANDIDATE_ASSIGNMENT_DEMAND_INVALID"):
        _assignment(allocated_demand=allocated)
