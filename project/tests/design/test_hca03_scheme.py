from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from cad2gis.design import (
    Hca03RoutingObjective,
    StageContractError,
    select_hca03_schemes,
)
from tests.design.test_hca03_corridor import _corridor
from tests.design.test_hca03_incremental_planning import NOW, RULE_DIGEST


def _schemes():
    planner_input, option, corridor = _corridor()
    return planner_input, option, corridor, select_hca03_schemes(
        planner_input,
        option,
        corridor,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )


def test_shortest_scheme_assigns_every_pbo_once_and_conserves_demand() -> None:
    _, option, corridor, schemes = _schemes()
    shortest = next(
        item for item in schemes if item.routing_objective is Hca03RoutingObjective.CORE_LENGTH_MIN
    )
    pbo_objects = [item for item in option.candidate_objects if item.feature_type == "BOITE"]
    first_by_pbo = {}
    for alternative in corridor.alternatives:
        first_by_pbo.setdefault(alternative.pbo_candidate_id, alternative)

    assert len(shortest.assignments) == len(pbo_objects) == 39
    assert len({item.pbo_candidate_id for item in shortest.assignments}) == 39
    assert sum(item.allocated_demand for item in shortest.assignments) == 292
    assert all(
        item.route_alternative_id == first_by_pbo[item.pbo_candidate_id].alternative_id
        for item in shortest.assignments
    )
    assert shortest.report.hard_failure_codes == ()


def test_scheme_rejects_missing_or_duplicate_pbo_alternatives() -> None:
    planner_input, option, corridor = _corridor()
    first_pbo = corridor.alternatives[0].pbo_candidate_id
    missing = replace(
        corridor,
        alternatives=tuple(
            item for item in corridor.alternatives if item.pbo_candidate_id != first_pbo
        ),
    )
    with pytest.raises(StageContractError, match="SCHEME_ALTERNATIVE_MISSING"):
        select_hca03_schemes(
            planner_input,
            option,
            missing,
            rule_digest=RULE_DIGEST,
            generated_at=NOW,
        )

    duplicated_option = replace(
        option,
        candidate_objects=(*option.candidate_objects, option.candidate_objects[0]),
    )
    with pytest.raises(StageContractError, match="SCHEME_PBO_DUPLICATE"):
        select_hca03_schemes(
            planner_input,
            duplicated_option,
            corridor,
            rule_digest=RULE_DIGEST,
            generated_at=NOW,
        )


def test_balanced_scheme_improves_maximum_incremental_bpe_load() -> None:
    _, _, _, schemes = _schemes()
    shortest = next(
        item for item in schemes if item.routing_objective is Hca03RoutingObjective.CORE_LENGTH_MIN
    )
    balanced = next(
        item for item in schemes if item.routing_objective is Hca03RoutingObjective.LOAD_BALANCED
    )

    assert balanced.metrics["maximum_bpe_demand"] < shortest.metrics["maximum_bpe_demand"]
    assert balanced.metrics["total_core_length_m"] >= shortest.metrics["total_core_length_m"]
    assert balanced.metrics["added_length_vs_shortest_m"] == pytest.approx(
        balanced.metrics["total_core_length_m"] - shortest.metrics["total_core_length_m"]
    )
    assert len(balanced.metrics["per_bpe"]) >= 2


def test_failed_milp_emits_no_partial_balanced_scheme(monkeypatch) -> None:
    planner_input, option, corridor = _corridor()
    monkeypatch.setattr(
        "cad2gis.design.hca03_scheme.milp",
        lambda *args, **kwargs: SimpleNamespace(success=False, x=None, fun=None),
    )

    schemes = select_hca03_schemes(
        planner_input,
        option,
        corridor,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )
    balanced = next(
        item for item in schemes if item.routing_objective is Hca03RoutingObjective.LOAD_BALANCED
    )

    assert balanced.assignments == ()
    assert balanced.report.hard_failure_codes == ("SCHEME_OPTIMIZATION_FAILED",)


def test_scheme_selection_is_deterministic_and_reports_load_metrics() -> None:
    planner_input, option, corridor = _corridor()
    baseline = select_hca03_schemes(
        planner_input,
        option,
        corridor,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )
    shuffled_option = replace(option, candidate_objects=tuple(reversed(option.candidate_objects)))
    shuffled_corridor = replace(corridor, alternatives=tuple(reversed(corridor.alternatives)))
    repeated = select_hca03_schemes(
        planner_input,
        shuffled_option,
        shuffled_corridor,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert [item.stage_run.business_digest for item in repeated] == [
        item.stage_run.business_digest for item in baseline
    ]
    assert [[a.assignment_id for a in item.assignments] for item in repeated] == [
        [a.assignment_id for a in item.assignments] for item in baseline
    ]
    for scheme in baseline:
        assert set(scheme.metrics) >= {
            "per_bpe",
            "maximum_bpe_demand",
            "bpe_load_range",
            "bpe_load_variance",
            "total_core_length_m",
            "added_length_vs_shortest_m",
        }
