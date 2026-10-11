from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace

import pytest

from cad2gis.design import (
    AssignmentScope,
    BuildingBoxAssignment,
    FrozenCandidatePackage,
    StageContractError,
    UnifiedDesignRequest,
    UnifiedDetailLevel,
    freeze_unified_option,
    run_unified_assisted_design,
)
from cad2gis.survey_scenarios import (
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
)
from tests.design.test_eja02_routing import _reuse_scenario as eja02_reuse_scenario
from tests.design.test_hca03_corridor import _carrier_layers
from tests.design.test_pbo_planning import CONFIG, NOW
from tests.design.test_pbo_planning import _scenario as eja02_minimal_scenario
from tests.survey_scenarios.test_hca02_scenarios import _hca02_like_source
from tests.survey_scenarios.test_hca03_scenarios import _hca03_like_source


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


def _synthesized(project: str):
    policy = load_survey_synthesis_policy(
        CONFIG / "survey_scenarios" / f"{project.lower()}_reuse.yaml"
    )
    source = _hca02_like_source() if project == "HCA02" else _hca03_like_source()
    return synthesize_survey_scenario(source, policy)


@pytest.mark.parametrize(
    ("project_id", "scenario", "option_key", "expected_rows", "expected_demand", "scope"),
    [
        (
            "EJA02-MRJ02",
            eja02_reuse_scenario,
            "BALANCED_CAPACITY",
            93,
            804,
            AssignmentScope.FULL_DEMAND,
        ),
        (
            "HCA02",
            lambda: _synthesized("HCA02"),
            "REUSE_FIRST",
            45,
            248,
            AssignmentScope.INCREMENTAL_TARGET,
        ),
        (
            "HCA03",
            lambda: _synthesized("HCA03"),
            "DIRECT_ATTACHMENT",
            39,
            292,
            AssignmentScope.INCREMENTAL_TARGET,
        ),
    ],
)
def test_freeze_unified_base_options_preserves_one_to_many_assignments(
    project_id, scenario, option_key, expected_rows, expected_demand, scope
) -> None:
    result = run_unified_assisted_design(
        UnifiedDesignRequest(project_id, scenario(), CONFIG, NOW)
    )

    package = freeze_unified_option(result, option_key)

    assert package.assignment_scope is scope
    assert len(package.assignments) == expected_rows
    assert sum(item.allocated_demand for item in package.assignments) == expected_demand
    assert package.public_digest == result.public_digest
    assert package.construction_grade is False


def test_freeze_represents_both_one_to_many_and_many_to_one() -> None:
    eja = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW)
    )
    hca02 = run_unified_assisted_design(
        UnifiedDesignRequest("HCA02", _synthesized("HCA02"), CONFIG, NOW)
    )

    eja_package = freeze_unified_option(eja, "BALANCED_CAPACITY")
    hca02_package = freeze_unified_option(hca02, "REUSE_FIRST")

    assert len({item.premise_id for item in eja_package.assignments}) == 47
    assert len(eja_package.assignments) > len(
        {item.premise_id for item in eja_package.assignments}
    )
    assert len({item.premise_id for item in hca02_package.assignments}) == 45
    assert len({item.box_candidate_id for item in hca02_package.assignments}) < 45


def test_hca03_detailed_routing_objectives_keep_same_service_assignments() -> None:
    result = run_unified_assisted_design(
        UnifiedDesignRequest(
            "HCA03",
            _carrier_layers(),
            CONFIG,
            NOW,
            detail_level=UnifiedDetailLevel.DETAILED,
        )
    )
    keys = sorted(
        item.option_key
        for item in result.native_result.options
        if item.option_key.startswith("DIRECT_ATTACHMENT:")
    )

    left = freeze_unified_option(result, keys[0])
    right = freeze_unified_option(result, keys[1])

    assert [item.to_record() for item in left.assignments] == [
        item.to_record() for item in right.assignments
    ]
    assert sum(item.allocated_demand for item in left.assignments) == 292


def test_freeze_rejects_unknown_or_blocked_option() -> None:
    reuse = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW)
    )
    with pytest.raises(StageContractError, match="CANDIDATE_OPTION_INVALID"):
        freeze_unified_option(reuse, "UNKNOWN")

    blocked = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", eja02_minimal_scenario(), CONFIG, NOW)
    )
    with pytest.raises(StageContractError, match="CANDIDATE_FREEZE_BLOCKED"):
        freeze_unified_option(blocked, "BALANCED_CAPACITY")


def test_freeze_rejects_unified_native_digest_mismatch() -> None:
    result = run_unified_assisted_design(
        UnifiedDesignRequest("HCA02", _synthesized("HCA02"), CONFIG, NOW)
    )

    with pytest.raises(StageContractError, match="CANDIDATE_FREEZE_SCOPE_MISMATCH"):
        freeze_unified_option(replace(result, public_digest="B" * 64), "REUSE_FIRST")


def test_freeze_rechecks_assignment_demand_and_serializes_no_truth_payload() -> None:
    result = run_unified_assisted_design(
        UnifiedDesignRequest("HCA02", _synthesized("HCA02"), CONFIG, NOW)
    )
    package = freeze_unified_option(result, "REUSE_FIRST")
    serialized = json.dumps(package.to_record(), sort_keys=True, allow_nan=False)

    assert "PBO-SECRET" not in serialized
    assert "hidden_truth" not in serialized.lower()
    assert "native_result" not in serialized

    option = next(
        item for item in result.native_result.options if item.objective.value == "REUSE_FIRST"
    )
    relation = next(
        item for item in option.candidate_relations if item.relation_type == "PBO_TO_IMB"
    )
    relation.attributes["allocated_demand"] += 1
    with pytest.raises(StageContractError, match="CANDIDATE_ASSIGNMENT_DEMAND_MISMATCH"):
        freeze_unified_option(result, "REUSE_FIRST")
