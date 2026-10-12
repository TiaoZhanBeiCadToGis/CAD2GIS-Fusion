from __future__ import annotations

from types import MappingProxyType

import geopandas as gpd
from cad2gis.design import (
    Eja02PlannerInput,
    PublicCarrierGraph,
    RuleExecutionContext,
    RuleExecutionMode,
    audit_eja02_input,
    build_eja02_logical_tree,
    generate_eja02_aggregation_plans,
    load_engineering_rule_registry,
    normalize_eja02_demands,
    plan_eja02_access_points,
    plan_eja02_carrier_routes,
    plan_eja02_pbos,
    plan_eja02_service_domain,
)
from cad2gis.survey_scenarios import EvidenceRecord, FactStatus, ProjectedSurveyScenario
from shapely.geometry import LineString, Point
from tests.design.test_aggregation import MVP_CONFIG
from tests.design.test_pbo_planning import CONFIG, NOW, _scenario


def _full_pipeline(scenario):
    planner_input = Eja02PlannerInput.from_scenario(
        scenario,
        project_id="EJA02-MRJ02",
        execution_mode=RuleExecutionMode.SCENARIO,
        public_source_roles=("SURVEY_INPUT", "EXISTING_RESOURCE"),
    )
    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
        scenario_id="eja02_mvp_v1",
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
    pbo = plan_eja02_pbos(
        planner_input, demand, service, registry=registry, execution_context=context, generated_at=NOW
    )
    aggregation = generate_eja02_aggregation_plans(
        planner_input, pbo, registry=registry, execution_context=context,
        config_path=MVP_CONFIG, generated_at=NOW,
    )[0]
    tree = build_eja02_logical_tree(
        planner_input, pbo, aggregation, rule_digest=registry.digest, generated_at=NOW
    )
    access = plan_eja02_access_points(
        planner_input, pbo, tree, rule_digest=registry.digest, generated_at=NOW
    )
    return planner_input, registry, aggregation, access


def _reuse_scenario():
    base = _scenario()
    layers = {layer: frame.copy(deep=True) for layer, frame in base.public_layers.items()}
    ptech_codes = ["PT-1", "PT-2", "PT-3", "PT-4", "PT-5"]
    points = [
        Point(-8.5337, 33.22), Point(-8.5298, 33.22), Point(-8.5294, 33.22),
        Point(-8.5298, 33.219), Point(-8.5298, 33.221),
    ]
    layers["PTECH"] = gpd.GeoDataFrame(
        {"CODE": ptech_codes, "TYPE": ["CHAMBRE"] * 5, "STATUT": ["DEPLOYE"] * 5},
        geometry=points,
        crs="EPSG:4326",
    )
    layers["INFRASTRUCTURE"] = gpd.GeoDataFrame(
        {
            "CODE": ["INF-1", "INF-2", "INF-X"],
            "TYPE": ["SOUTERRAIN"] * 3,
            "STATUT": ["DEPLOYE"] * 3,
            "ORIGINE": ["PT-1", "PT-2", "PT-4"],
            "EXTREMITE": ["PT-2", "PT-3", "PT-5"],
        },
        geometry=[
            LineString([points[0], points[1]]),
            LineString([points[1], points[2]]),
            LineString([points[3], points[4]]),
        ],
        crs="EPSG:4326",
    )
    evidence = tuple(
        EvidenceRecord(
            layer, code, "__SELECTION__", FactStatus.SYNTHETIC,
            "policy:eja02_reuse_v1", "TEST_ASSUMPTION:SOURCE_RESOURCE_SUBSET", "PUBLIC",
        )
        for layer, codes in (("PTECH", ptech_codes), ("INFRASTRUCTURE", ["INF-1", "INF-2", "INF-X"]))
        for code in codes
    )
    return ProjectedSurveyScenario(
        scenario_id="eja02_reuse_v1",
        profile_id=base.profile_id,
        random_seed=302,
        public_layers=MappingProxyType(layers),
        hidden_layers=base.hidden_layers,
        evidence=evidence,
        correspondences=(),
        masked_fields=base.masked_fields,
        source_fingerprints=base.source_fingerprints,
        semantic_digest="D" * 64,
        transformations=(),
    )


def test_minimal_scene_stops_without_fabricating_carrier_geometry() -> None:
    planner_input, registry, aggregation, access = _full_pipeline(_scenario())

    routing = plan_eja02_carrier_routes(
        planner_input, aggregation, access, rule_digest=registry.digest, generated_at=NOW
    )

    assert routing.candidate_objects == ()
    assert routing.report.hard_failure_codes == ("ROUTABLE_CARRIER_MISSING",)
    assert routing.report.metrics["total_branch_count"] == len(aggregation.candidate_objects)
    assert routing.report.metrics["failed_branch_count"] == len(aggregation.candidate_objects)
    assert routing.report.metrics["construction_grade"] is False


def test_reuse_routes_use_only_explicit_public_carrier_and_crossing_does_not_connect() -> None:
    planner_input, registry, aggregation, access = _full_pipeline(_reuse_scenario())
    graph = PublicCarrierGraph.from_planner_input(planner_input)

    assert graph.shortest_path("PT-1", "PT-3") is not None
    assert graph.shortest_path("PT-1", "PT-4") is None
    assert graph.nearest_nodes(Point(-8.5298, 33.22), tolerance=1e-12) == ("PT-2",)

    routing = plan_eja02_carrier_routes(
        planner_input, aggregation, access, rule_digest=registry.digest, generated_at=NOW
    )

    assert routing.report.metrics["construction_grade"] is False
    assert routing.report.metrics["routed_branch_count"] > 0
    assert routing.report.metrics["routed_branch_count"] + routing.report.metrics["failed_branch_count"] == len(
        aggregation.candidate_objects
    )
    assert all(item.feature_type == "CABLE" for item in routing.candidate_objects)
    assert all(item.proposed_geometry is not None for item in routing.candidate_objects)
    assert all(item.attributes["source_object_ids"] for item in routing.candidate_objects)
    assert all(item.attributes["support_ids"] for item in routing.candidate_objects)
    assert all(
        set(item.attributes["support_ids"]) <= {"INFRASTRUCTURE:INF-1", "INFRASTRUCTURE:INF-2"}
        for item in routing.candidate_objects
    )


def test_unmodelled_site_and_bpe_access_links_are_not_reported_as_complete_routes() -> None:
    """Catches nearest-node snapping being mistaken for end-to-end constructability."""
    planner_input, registry, aggregation, access = _full_pipeline(_reuse_scenario())

    routing = plan_eja02_carrier_routes(
        planner_input, aggregation, access, rule_digest=registry.digest, generated_at=NOW
    )

    assert routing.report.metrics["carrier_core_reachable_branch_count"] > 0
    assert routing.report.metrics["end_to_end_complete_branch_count"] == 0
    assert routing.report.metrics["root_access_gap_m"] > 0
    assert routing.report.metrics["max_branch_access_gap_m"] > 0
    assert "ACCESS_LINK_EVIDENCE_MISSING" in routing.report.unverifiable_codes
    assert all(item.attributes["end_to_end_complete"] is False for item in routing.candidate_objects)
