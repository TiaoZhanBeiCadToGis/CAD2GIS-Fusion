from __future__ import annotations

from dataclasses import replace

import pytest
from cad2gis.design import (
    Hca03DesignMode,
    draft_hca03_fibres,
    plan_hca03_capacity,
)
from cad2gis.fibre_topology import (
    ConnectionState,
    Fibre,
    RelationStatus,
    ServiceState,
    TopologyDataset,
)
from tests.design.test_hca03_capacity import _inputs
from tests.design.test_hca03_incremental_planning import NOW


def _capacity(mode: Hca03DesignMode):
    planner_input, scheme, context, registry = _inputs()
    capacity = plan_hca03_capacity(
        planner_input,
        scheme,
        mode=mode,
        registry=registry,
        execution_context=context,
        generated_at=NOW,
    )
    return planner_input, scheme, capacity


def test_conservative_draft_creates_slots_without_fabricating_fibres() -> None:
    planner_input, scheme, capacity = _capacity(Hca03DesignMode.CONSERVATIVE)
    result = draft_hca03_fibres(planner_input, capacity, generated_at=NOW)
    assignment_ids = {item.assignment_id for item in scheme.assignments}

    assert len(result.demand_slots) == 292
    assert all(item.premise_id for item in result.demand_slots)
    assert all(item.pbo_candidate_id for item in result.demand_slots)
    assert all(item.bpe_code for item in result.demand_slots)
    assert all(item.requirement_id for item in result.demand_slots)
    assert {item.scheme_assignment_id for item in result.demand_slots} <= assignment_ids
    assert {item.authority for item in result.demand_slots} == {"PENDING_CONFIRMATION"}
    assert result.tubes == ()
    assert result.fibres == ()
    assert result.endpoints == ()
    assert result.splices == ()
    assert result.terminations == ()
    source_cable_codes = set(planner_input.public_layers["CABLE"]["CODE"].dropna().astype(str))
    assert all(item.cable_candidate_id.startswith("CAND-FIBRE-DRAFT-") for item in result.tubes)
    assert not {item.cable_candidate_id for item in result.tubes} & source_cable_codes


def test_scenario_draft_builds_candidate_matrix_without_claiming_availability() -> None:
    planner_input, _, capacity = _capacity(Hca03DesignMode.SCENARIO_TEST)
    result = draft_hca03_fibres(planner_input, capacity, generated_at=NOW)

    assert len(result.demand_slots) == 292
    assert len(result.tubes) == 156
    assert len(result.fibres) == 624
    assert len(result.endpoints) == 1248
    assert len([item for item in result.fibres if item.service_state is ServiceState.RESERVED]) == 292
    assert all(item.certainty is RelationStatus.CANDIDATE for item in result.fibres)
    assert all(item.connection_state is ConnectionState.UNKNOWN for item in result.fibres)
    assert not any(
        item.service_state is ServiceState.AVAILABLE_CONFIRMED for item in result.fibres
    )
    assert result.splices == ()
    assert result.terminations == ()
    for requirement in capacity.requirements:
        cable_id = next(
            item.cable_candidate_id
            for item in result.tubes
            if item.requirement_id == requirement.requirement_id
        )
        tubes = [item for item in result.tubes if item.cable_candidate_id == cable_id]
        fibres = [item for item in result.fibres if item.cable_candidate_id == cable_id]
        assert len(tubes) == 4
        assert {item.fibre_count for item in tubes} == {4}
        assert {item.module_size for item in tubes} == {4}
        assert len(fibres) == 16
        assert [item.service_state for item in fibres[: requirement.required_fibres]] == [
            ServiceState.RESERVED
        ] * requirement.required_fibres
        assert all(
            item.service_state is ServiceState.UNKNOWN
            for item in fibres[requirement.required_fibres :]
        )


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate_requirement",
        "wrong_capacity",
        "wrong_module",
        "fibre_mismatch",
    ],
)
def test_draft_blocks_malformed_capacity_ledgers(mutation: str) -> None:
    planner_input, _, capacity = _capacity(Hca03DesignMode.SCENARIO_TEST)
    requirements = list(capacity.requirements)
    if mutation == "duplicate_requirement":
        requirements.append(requirements[0])
    elif mutation == "wrong_capacity":
        requirements[0] = replace(requirements[0], selected_capacity=12)
    elif mutation == "wrong_module":
        requirements[0] = replace(requirements[0], module_size=8)
    else:
        requirements[0] = replace(
            requirements[0], required_fibres=requirements[0].required_service_units - 1
        )
    malformed = replace(capacity, requirements=tuple(requirements))

    result = draft_hca03_fibres(planner_input, malformed, generated_at=NOW)

    assert result.report.hard_failure_codes
    assert result.tubes == ()
    assert result.fibres == ()
    assert result.endpoints == ()


def test_candidate_draft_cannot_enter_confirmed_topology_without_adapter() -> None:
    planner_input, _, capacity = _capacity(Hca03DesignMode.SCENARIO_TEST)
    result = draft_hca03_fibres(planner_input, capacity, generated_at=NOW)

    assert not isinstance(result.fibres[0], Fibre)
    with pytest.raises(TypeError, match="Fibre"):
        TopologyDataset(
            dataset_id="forbidden-draft",
            schema_version="1.0",
            project_code="HCA03",
            source_digest=planner_input.public_digest,
            publication_status="CONFIRMED",
            fibres=result.fibres,
        )
