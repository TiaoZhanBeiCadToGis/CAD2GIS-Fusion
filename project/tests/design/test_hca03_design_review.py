from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from types import MappingProxyType

import pytest
from cad2gis.design import (
    Hca03DesignMode,
    Hca03RoutingObjective,
    draft_hca03_fibres,
    plan_hca03_capacity,
    review_hca03_detailed_option,
    select_hca03_schemes,
)
from cad2gis.fibre_topology import ConnectionState
from tests.design.test_hca03_capacity import _inputs
from tests.design.test_hca03_incremental_planning import NOW


@lru_cache
def _detailed(mode=Hca03DesignMode.CONSERVATIVE):
    planner_input, _, context, registry = _inputs()
    from tests.design.test_hca03_corridor import _corridor

    planner_input, access, corridor = _corridor()
    scheme = next(
        item
        for item in select_hca03_schemes(
            planner_input,
            access,
            corridor,
            rule_digest=registry.digest,
            generated_at=NOW,
        )
        if item.routing_objective is Hca03RoutingObjective.LOAD_BALANCED
    )
    capacity = plan_hca03_capacity(
        planner_input,
        scheme,
        mode=mode,
        registry=registry,
        execution_context=context,
        generated_at=NOW,
    )
    fibre = draft_hca03_fibres(planner_input, capacity, generated_at=NOW)
    return planner_input, access, corridor, scheme, capacity, fibre


def _review(parts):
    return review_hca03_detailed_option(*parts, generated_at=NOW)


def test_review_recomputes_conservation_and_keeps_unknowns_visible() -> None:
    result = _review(_detailed())

    assert result.report.hard_failure_codes == ()
    assert result.metrics["target_pbo_count"] == 39
    assert result.metrics["target_demand"] == 292
    assert result.metrics["demand_slot_count"] == 292
    assert result.metrics["construction_grade"] is False
    assert {
        "SPLITTER_RULE_MISSING",
        "PORT_RULE_MISSING",
        "CABLE_CATALOGUE_MISSING",
        "UPSTREAM_FIBRE_UNRESOLVED",
    } <= {item.code for item in result.findings}


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        ("demand_loss", "DEMAND_CONSERVATION_FAILED"),
        ("duplicate_pbo", "PBO_ASSIGNMENT_DUPLICATE"),
        ("access_as_route", "ACCESS_GAP_PROMOTED_TO_ROUTE"),
        ("capacity_insufficient", "CAPACITY_INSUFFICIENT"),
        ("fibre_mismatch", "FIBRE_MATRIX_INVALID"),
        ("duplicate_fibre_use", "FIBRE_SERVICE_DUPLICATE"),
        ("upstream_occupancy", "UPSTREAM_OCCUPANCY_FORBIDDEN"),
        ("source_mutation", "SOURCE_MUTATION_DETECTED"),
        ("construction_grade", "CONSTRUCTION_GRADE_FORBIDDEN"),
    ],
)
def test_review_blocks_cross_stage_inconsistencies(mutation: str, expected: str) -> None:
    parts = list(_detailed(Hca03DesignMode.SCENARIO_TEST))
    planner_input, access, corridor, scheme, capacity, fibre = parts
    if mutation == "demand_loss":
        scheme = replace(scheme, assignments=scheme.assignments[1:])
    elif mutation == "duplicate_pbo":
        scheme = replace(scheme, assignments=(*scheme.assignments, scheme.assignments[0]))
    elif mutation == "access_as_route":
        changed = replace(
            corridor.alternatives[0],
            carrier_geometry=corridor.alternatives[0].access_gap.geometry,
            source_object_ids=(
                *corridor.alternatives[0].source_object_ids,
                f"ACCESS_GAP:{corridor.alternatives[0].pbo_candidate_id}",
            ),
        )
        corridor = replace(corridor, alternatives=(changed, *corridor.alternatives[1:]))
    elif mutation == "capacity_insufficient":
        changed = replace(capacity.requirements[0], selected_capacity=None)
        capacity = replace(capacity, requirements=(changed, *capacity.requirements[1:]))
    elif mutation == "fibre_mismatch":
        fibre = replace(fibre, fibres=fibre.fibres[1:])
    elif mutation == "duplicate_fibre_use":
        changed = replace(fibre.fibres[1], service_slot_id=fibre.fibres[0].service_slot_id)
        fibre = replace(fibre, fibres=(fibre.fibres[0], changed, *fibre.fibres[2:]))
    elif mutation == "upstream_occupancy":
        changed = replace(fibre.fibres[0], connection_state=ConnectionState.SPLICED)
        fibre = replace(fibre, fibres=(changed, *fibre.fibres[1:]))
    elif mutation == "source_mutation":
        corridor = replace(
            corridor,
            metrics=MappingProxyType({**dict(corridor.metrics), "source_mutation_count": 1}),
        )
    else:
        corridor = replace(
            corridor,
            metrics=MappingProxyType({**dict(corridor.metrics), "construction_grade": True}),
        )
    result = _review((planner_input, access, corridor, scheme, capacity, fibre))

    assert expected in result.report.hard_failure_codes


def test_review_blocks_hidden_assignment_and_invalid_root() -> None:
    parts = list(_detailed())
    planner_input = parts[0]
    layers = dict(planner_input.public_layers)
    imb = layers["IMB"].copy(deep=True)
    imb.loc[imb.index[0], "BPE_CODE"] = "BPE-SECRET"
    layers["IMB"] = imb
    site = layers["SITE"].copy(deep=True)
    site.loc[site.index[0], "TYPE"] = "NRO"
    layers["SITE"] = site
    parts[0] = replace(planner_input, public_layers=type(planner_input.public_layers)(layers))

    result = _review(tuple(parts))

    assert {"HIDDEN_TRUTH_LEAK_DETECTED", "ROOT_SITE_NOT_UNIQUE"} <= set(
        result.report.hard_failure_codes
    )
