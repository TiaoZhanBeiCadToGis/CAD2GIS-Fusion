from __future__ import annotations

import geopandas as gpd
import pytest
from cad2gis.design import (
    Eja02PlannerInput,
    PublicCarrierGraph,
    RuleExecutionMode,
    StageContractError,
    build_eja02_logical_tree,
    generate_eja02_aggregation_plans,
    plan_eja02_access_points,
)
from shapely.geometry import LineString, Point
from tests.design.test_aggregation import MVP_CONFIG, NOW, _scenario_pipeline
from tests.design.test_eja02_routing import _reuse_scenario


def _access_pipeline():
    planner_input, registry, context, pbo = _scenario_pipeline()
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
    return planner_input, registry, context, pbo, aggregation, tree, access


def test_each_pbo_gets_distinct_logical_indoor_ptech_even_when_colocated() -> None:
    _, _, _, pbo, _, _, access = _access_pipeline()

    assert access.report.hard_failure_codes == ()
    assert len(access.candidate_objects) == len(pbo.candidate_objects) == 93
    assert len({item.candidate_id for item in access.candidate_objects}) == 93
    assert all(item.feature_type == "PTECH" for item in access.candidate_objects)
    assert all(item.attributes["TYPE"] == "IMMEUBLE" for item in access.candidate_objects)
    assert all(item.attributes["logical_location_only"] is True for item in access.candidate_objects)
    first_premise = pbo.candidate_objects[0].attributes["premise_id"]
    colocated = [
        item for item in access.candidate_objects if item.attributes["premise_id"] == first_premise
    ]
    assert len(colocated) == 2
    assert colocated[0].candidate_id != colocated[1].candidate_id
    assert colocated[0].proposed_geometry.equals(colocated[1].proposed_geometry)


def test_generic_carrier_layers_match_the_eja02_adapter() -> None:
    planner_input = Eja02PlannerInput.from_scenario(
        _reuse_scenario(),
        project_id="EJA02-MRJ02",
        execution_mode=RuleExecutionMode.SCENARIO,
        public_source_roles=("SURVEY_INPUT", "EXISTING_RESOURCE"),
    )

    adapted = PublicCarrierGraph.from_planner_input(planner_input)
    generic = PublicCarrierGraph.from_layers(
        planner_input.public_layers["PTECH"],
        planner_input.public_layers["INFRASTRUCTURE"],
    )

    assert generic.node_ids == adapted.node_ids == ("PT-1", "PT-2", "PT-3", "PT-4", "PT-5")
    assert generic.edge_count == adapted.edge_count == 3
    assert generic.connected_components() == (("PT-1", "PT-2", "PT-3"), ("PT-4", "PT-5"))
    assert generic.node_point("PT-2").equals(Point(-8.5298, 33.22))
    assert generic.shortest_path("PT-1", "PT-3") == adapted.shortest_path("PT-1", "PT-3")


def test_generic_carrier_filters_wrong_type_status_and_explicit_endpoint() -> None:
    points = [Point(0, 0), Point(1, 0), Point(2, 0), Point(3, 0)]
    ptech = gpd.GeoDataFrame(
        {
            "CODE": ["A", "B", "C", "D"],
            "TYPE": ["CHAMBRE", "CHAMBRE", "POTEAU", "CHAMBRE"],
            "STATUT": ["DEPLOYE", "DEPLOYE", "DEPLOYE", "EN PROJET"],
        },
        geometry=points,
        crs="EPSG:3857",
    )
    infrastructure = gpd.GeoDataFrame(
        {
            "CODE": ["KEEP", "WRONG-TYPE", "WRONG-STATUS", "MISSING-END"],
            "TYPE": ["SOUTERRAIN", "AERIEN", "SOUTERRAIN", "SOUTERRAIN"],
            "STATUT": ["DEPLOYE", "DEPLOYE", "EN PROJET", "DEPLOYE"],
            "ORIGINE": ["A", "A", "A", "A"],
            "EXTREMITE": ["B", "B", "B", "Z"],
        },
        geometry=[LineString([points[0], points[1]])] * 4,
        crs="EPSG:3857",
    )

    graph = PublicCarrierGraph.from_layers(ptech, infrastructure)

    assert graph.node_ids == ("A", "B")
    assert graph.edge_count == 1
    assert graph.shortest_path("A", "B").support_ids == ("INFRASTRUCTURE:KEEP",)


def test_generic_carrier_rejects_missing_mismatched_crs_and_duplicate_node_codes() -> None:
    ptech = gpd.GeoDataFrame(
        {
            "CODE": ["A", "B"],
            "TYPE": ["CHAMBRE", "CHAMBRE"],
            "STATUT": ["DEPLOYE", "DEPLOYE"],
        },
        geometry=[Point(0, 0), Point(1, 0)],
        crs="EPSG:3857",
    )
    infrastructure = gpd.GeoDataFrame(
        {
            "CODE": ["I-1"],
            "TYPE": ["SOUTERRAIN"],
            "STATUT": ["DEPLOYE"],
            "ORIGINE": ["A"],
            "EXTREMITE": ["B"],
        },
        geometry=[LineString([(0, 0), (1, 0)])],
        crs="EPSG:3857",
    )

    with pytest.raises(StageContractError, match="CARRIER_CRS_MISSING"):
        PublicCarrierGraph.from_layers(ptech.set_crs(None, allow_override=True), infrastructure)
    with pytest.raises(StageContractError, match="CARRIER_CRS_MISMATCH"):
        PublicCarrierGraph.from_layers(ptech, infrastructure.to_crs("EPSG:4326"))

    duplicated = gpd.GeoDataFrame(
        {
            "CODE": ["A", "A", "B"],
            "TYPE": ["CHAMBRE"] * 3,
            "STATUT": ["DEPLOYE"] * 3,
        },
        geometry=[Point(0, 0), Point(2, 0), Point(1, 0)],
        crs="EPSG:3857",
    )
    with pytest.raises(StageContractError, match="CARRIER_NODE_CODE_DUPLICATE"):
        PublicCarrierGraph.from_layers(duplicated, infrastructure)


def test_generic_carrier_does_not_join_crossings_without_shared_endpoint_codes() -> None:
    ptech = gpd.GeoDataFrame(
        {
            "CODE": ["A", "B", "C", "D"],
            "TYPE": ["CHAMBRE"] * 4,
            "STATUT": ["DEPLOYE"] * 4,
        },
        geometry=[Point(0, 1), Point(2, 1), Point(1, 0), Point(1, 2)],
        crs="EPSG:3857",
    )
    infrastructure = gpd.GeoDataFrame(
        {
            "CODE": ["H", "V"],
            "TYPE": ["SOUTERRAIN"] * 2,
            "STATUT": ["DEPLOYE"] * 2,
            "ORIGINE": ["A", "C"],
            "EXTREMITE": ["B", "D"],
        },
        geometry=[LineString([(0, 1), (2, 1)]), LineString([(1, 0), (1, 2)])],
        crs="EPSG:3857",
    )

    graph = PublicCarrierGraph.from_layers(ptech, infrastructure)

    assert graph.connected_components() == (("A", "B"), ("C", "D"))
    assert graph.shortest_path("A", "D") is None
