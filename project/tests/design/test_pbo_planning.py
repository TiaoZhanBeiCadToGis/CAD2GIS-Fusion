from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import pytest
from cad2gis.design import (
    AssistedDesignStage,
    CandidateKind,
    Eja02PlannerInput,
    RuleExecutionContext,
    RuleExecutionMode,
    audit_eja02_input,
    load_engineering_rule_registry,
    normalize_eja02_demands,
    plan_eja02_pbos,
    plan_eja02_service_domain,
    required_pbo_count,
)
from cad2gis.survey_scenarios import ProjectedSurveyScenario
from scripts.freeze_design_input import BUSINESS_LAYERS
from shapely.geometry import MultiPoint, Point

NOW = datetime(2026, 9, 30, 12, 0, tzinfo=timezone.utc)
CONFIG = Path(__file__).parents[2] / "config"


def _empty():
    return gpd.GeoDataFrame(
        {"CODE": pd.Series(dtype="object")},
        geometry=gpd.GeoSeries([], crs="EPSG:4326"),
        crs="EPSG:4326",
    )


def _scenario() -> ProjectedSurveyScenario:
    demands = [16] * 19 + [20] * 18 + [14] * 8 + [18, 10]
    layers = {layer: _empty() for layer in BUSINESS_LAYERS}
    layers["SITE"] = gpd.GeoDataFrame(
        {"CODE": ["EJA02-MRJ02"], "TYPE": ["PM"]},
        geometry=[Point(-8.5337, 33.2280)],
        crs="EPSG:4326",
    )
    layers["IMB"] = gpd.GeoDataFrame(
        {
            "CODE": [f"EJA02-MRJ02-BAT-{index:05d}" for index in range(1, 48)],
            "TYPE_BATIM": ["IMMEUBLE"] * 47,
            "TYPE_CLIEN": ["RESIDENTIEL"] * 47,
            "NB_LOC_RES": demands,
            "NB_LOC_PRO": [0] * 47,
            "NB_LOC_TOT": demands,
            "NB_ETAGE": [4] * 47,
            "COL_MONTAN": ["OUI"] * 47,
            "SOUS_SOL": ["NON"] * 47,
            "SOUS_SOL_C": ["NON"] * 47,
            "RACCORDEME": ["COLONNE MONTANTE"] * 47,
            "BPE_CODE": [None] * 47,
        },
        geometry=[Point(-8.53 + index / 100000, 33.22 + (index % 4) / 100000) for index in range(47)],
        crs="EPSG:4326",
    )
    return ProjectedSurveyScenario(
        scenario_id="eja02_minimal_v1",
        profile_id="eja02_building_access",
        random_seed=301,
        public_layers=MappingProxyType(layers),
        hidden_layers=MappingProxyType({layer: frame.iloc[0:0].copy() for layer, frame in layers.items()}),
        evidence=(),
        correspondences=(),
        masked_fields=("IMB.BPE_CODE",),
        source_fingerprints=MappingProxyType({"public-survey": "B" * 64}),
        semantic_digest="C" * 64,
        transformations=(),
    )


def _pipeline():
    planner_input = Eja02PlannerInput.from_scenario(
        _scenario(),
        project_id="EJA02-MRJ02",
        execution_mode=RuleExecutionMode.RESEARCH,
        public_source_roles=("SURVEY_INPUT",),
    )
    context = RuleExecutionContext(
        mode=RuleExecutionMode.RESEARCH,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
    )
    registry = load_engineering_rule_registry(
        CONFIG / "engineering_rules" / "base.yaml",
        CONFIG / "engineering_rules" / "research" / "morocco_observed.yaml",
        execution_context=context,
    )
    audit = audit_eja02_input(planner_input, rule_digest=registry.digest, generated_at=NOW)
    demand = normalize_eja02_demands(
        planner_input, audit.stage_run, rule_digest=registry.digest, generated_at=NOW
    )
    service = plan_eja02_service_domain(
        planner_input, demand, rule_digest=registry.digest, generated_at=NOW
    )
    return planner_input, registry, context, demand, service


def test_single_pm_service_domain_contains_all_buildings_without_hidden_zpm_geometry() -> None:
    planner_input, _, _, demand, service = _pipeline()

    assert service.stage_run.stage is AssistedDesignStage.SERVICE_DOMAIN
    assert service.report.hard_failure_codes == ()
    assert service.candidate is not None
    assert service.candidate.candidate_kind is CandidateKind.DESIGN_CANDIDATE
    assert service.candidate.feature_type == "ZPM"
    assert service.candidate.attributes["root_site_id"] == "EJA02-MRJ02"
    assert service.candidate.attributes["premise_count"] == 47
    assert service.candidate.attributes["boundary_role"] == "RESEARCH_ENVELOPE"
    assert service.candidate.attributes["hidden_zpm_used"] is False
    expected = MultiPoint(planner_input.public_layers["IMB"].geometry.tolist()).convex_hull
    assert service.candidate.proposed_geometry.equals(expected)
    assert set(service.candidate.source_objects) == {
        "SITE:EJA02-MRJ02",
        *(f"IMB:{item.premise_id}" for item in demand.demands),
    }
    assert "ZPM-ANSWER" not in repr(service.candidate.to_record())


@pytest.mark.parametrize(
    ("demand", "expected"),
    [(10, 1), (14, 2), (16, 2), (18, 2), (20, 2)],
)
def test_required_pbo_count_uses_ceiling_capacity_rule(demand, expected) -> None:
    assert required_pbo_count(demand, 12) == expected


def test_eja02_pbo_plan_produces_93_capacity_checked_candidates_and_relations() -> None:
    planner_input, registry, context, demand, service = _pipeline()

    result = plan_eja02_pbos(
        planner_input,
        demand,
        service,
        registry=registry,
        execution_context=context,
        generated_at=NOW,
    )

    assert result.stage_run.stage is AssistedDesignStage.PBO_PLANNING
    assert result.report.hard_failure_codes == ()
    assert len(result.candidate_objects) == 93
    assert len(result.candidate_relations) == 93
    assert sum(item.attributes["allocated_demand"] for item in result.candidate_objects) == 804
    assert sum(item.attributes["capacity"] for item in result.candidate_objects) == 1116
    assert result.report.metrics["logical_reserve"] == 312
    assert all(0 < item.attributes["allocated_demand"] <= 12 for item in result.candidate_objects)
    assert all(item.attributes["logical_location_only"] is True for item in result.candidate_objects)
    assert all(item.attributes["construction_length_m"] is None for item in result.candidate_objects)
    assert all(item.code is None for item in result.candidate_objects)
    assert {item.relation_type for item in result.candidate_relations} == {"SERVES_PREMISE"}

    assigned = {}
    for item in result.candidate_objects:
        assigned[item.attributes["premise_id"]] = (
            assigned.get(item.attributes["premise_id"], 0) + item.attributes["allocated_demand"]
        )
    assert assigned == {item.premise_id: item.total_demand for item in demand.demands}


def test_multiple_pbos_keep_same_building_geometry_and_bpe_bait_is_never_read() -> None:
    planner_input, registry, context, demand, service = _pipeline()
    baseline = plan_eja02_pbos(
        planner_input, demand, service, registry=registry, execution_context=context, generated_at=NOW
    )

    planner_input.public_layers["IMB"]["BPE_CODE"] = "PBO-BAIT-MUST-NOT-BE-READ"
    baited = plan_eja02_pbos(
        planner_input, demand, service, registry=registry, execution_context=context, generated_at=NOW
    )

    assert [item.candidate_id for item in baited.candidate_objects] == [
        item.candidate_id for item in baseline.candidate_objects
    ]
    assert [item.attributes for item in baited.candidate_objects] == [
        item.attributes for item in baseline.candidate_objects
    ]
    assert "PBO-BAIT" not in repr(
        [item.to_record() for item in baited.candidate_objects]
        + [item.to_record() for item in baited.candidate_relations]
    )
    first_premise = demand.demands[0].premise_id
    same_building = [
        item for item in baited.candidate_objects if item.attributes["premise_id"] == first_premise
    ]
    assert len(same_building) == 2
    assert same_building[0].candidate_id != same_building[1].candidate_id
    assert same_building[0].proposed_geometry.equals(same_building[1].proposed_geometry)
