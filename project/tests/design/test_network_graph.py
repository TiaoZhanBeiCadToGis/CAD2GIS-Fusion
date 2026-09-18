from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, Polygon

from cad2gis.design.gap_analysis import load_design_profile
from cad2gis.design.input_package import (
    DesignInputManifest,
    DesignInputPackage,
    EvidenceIndex,
    FrozenInputFile,
)
from cad2gis.design.network_graph import EvidenceNetworkGraph


LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")


def _frame(records, crs="EPSG:32631"):
    if records:
        return gpd.GeoDataFrame(records, geometry="geometry", crs=crs)
    return gpd.GeoDataFrame(
        pd.DataFrame({"CODE": pd.Series(dtype="object")}),
        geometry=gpd.GeoSeries([], crs=crs),
        crs=crs,
    )


def supported_package(*, crs="EPSG:32631", crs_status="SOURCE_CONFIRMED"):
    layers = {name: _frame([], crs=crs) for name in LAYERS}
    layers["SITE"] = _frame([
        {"CODE": "S-1", "HANDLE": "HS-1", "geometry": Point(0, 0)},
    ], crs=crs)
    layers["BOITE"] = _frame([
        {
            "CODE": "B-1",
            "HANDLE": "HB-1",
            "CODE_PTC": "P-ROOT",
            "AVAILABLE_PORTS": 1,
            "geometry": Point(0, 0),
        },
    ], crs=crs)
    layers["PTECH"] = _frame([
        {
            "CODE": "P-ROOT", "HANDLE": "HP-ROOT",
            "TOPOLOGY_STATUS": "ON_INFRASTRUCTURE",
            "CONNECTED_INFRASTRUCTURE": "INF-A", "geometry": Point(0, 0),
        },
        {
            "CODE": "P-MID", "HANDLE": "HP-MID",
            "TOPOLOGY_STATUS": "ON_INFRASTRUCTURE",
            "CONNECTED_INFRASTRUCTURE": '["INF-A", "INF-B"]',
            "geometry": Point(5, 0),
        },
        {
            "CODE": "P-NEAR", "HANDLE": "HP-NEAR",
            "TOPOLOGY_STATUS": "ON_INFRASTRUCTURE",
            "CONNECTED_INFRASTRUCTURE": "INF-B", "geometry": Point(10, 0),
        },
        {
            "CODE": "P-X1", "HANDLE": "HP-X1",
            "TOPOLOGY_STATUS": "ON_INFRASTRUCTURE",
            "CONNECTED_INFRASTRUCTURE": "INF-C", "geometry": Point(8, -2),
        },
        {
            "CODE": "P-X2", "HANDLE": "HP-X2",
            "TOPOLOGY_STATUS": "ON_INFRASTRUCTURE",
            "CONNECTED_INFRASTRUCTURE": "INF-C", "geometry": Point(8, 2),
        },
    ], crs=crs)
    layers["IMB"] = _frame([
        {
            "CODE": "I-1", "HANDLE": "HI-1", "BPE_CODE": "B-1",
            "BPE_CODE_STATUS": "CONFIRMED_SERVICE_RELATION",
            "RACCORDEMENT": "AERIEN", "geometry": Point(10, 2),
        },
    ], crs=crs)
    layers["CABLE"] = _frame([
        {
            "CODE": "C-ROOT", "HANDLE": "HC-ROOT",
            "TYPE_CABLE": "DISTRIBUTION", "ORIGINE": "S-1",
            "EXTREMITE": "B-1", "TOPOLOGY_STATUS": "SNAPPED",
            "DELIVERY_STATUS": "CONFIRMED", "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
            "geometry": LineString([(0, -1), (0, 0)]),
        },
    ], crs=crs)
    layers["INFRASTRUCTURE"] = _frame([
        {
            "CODE": "INF-A", "HANDLE": "HINF-A", "TYPE": "AERIEN",
            "SPECIFICATION": "SLING_WIRE", "ORIGINE": "P-ROOT",
            "EXTREMITE": "P-MID", "TOPOLOGY_STATUS": "SNAPPED",
            "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
            "geometry": LineString([(0, 0), (2, 0), (5, 0)]),
        },
        {
            "CODE": "INF-B", "HANDLE": "HINF-B", "TYPE": "AERIEN",
            "SPECIFICATION": "SLING_WIRE", "ORIGINE": "P-MID",
            "EXTREMITE": "P-NEAR", "TOPOLOGY_STATUS": "SNAPPED",
            "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
            "geometry": LineString([(5, 0), (7, 0), (10, 0)]),
        },
        {
            "CODE": "INF-C", "HANDLE": "HINF-C", "TYPE": "AERIEN",
            "SPECIFICATION": "SLING_WIRE", "ORIGINE": "P-X1",
            "EXTREMITE": "P-X2", "TOPOLOGY_STATUS": "SNAPPED",
            "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
            "geometry": LineString([(8, -2), (8, 2)]),
        },
    ], crs=crs)
    layers["ZPM"] = _frame([{
        "CODE": "ZPM-1",
        "geometry": Polygon([(-1, -3), (12, -3), (12, 3), (-1, 3)]),
    }], crs=crs)
    layers["ZNRO"] = _frame([{
        "CODE": "ZNRO-1",
        "geometry": Polygon([(-2, -4), (13, -4), (13, 4), (-2, 4)]),
    }], crs=crs)
    counts = {name: len(frame) for name, frame in layers.items()}
    manifest = DesignInputManifest(
        path=Path("design/design_input_manifest.json"),
        manifest_schema_version="1.0",
        freeze_status="PROVISIONAL",
        conversion_run_id="input-v1",
        rule_version="conversion-rules-v1",
        project_profile="synthetic-supported-route",
        output_crs=crs,
        crs_status=crs_status,
        layer_counts=MappingProxyType(counts),
        absence_reasons=MappingProxyType({
            name: "NOT_PRESENT_IN_SOURCE" for name, count in counts.items() if count == 0
        }),
        evidence_package_ref=(),
        unresolved_items=(),
        files=(FrozenInputFile(
            role="GPKG", reference="facts.gpkg", path=Path("facts.gpkg"),
            sha256="A" * 64, size_bytes=1,
        ),),
        raw=MappingProxyType({}),
        extensions=MappingProxyType({}),
    )
    return DesignInputPackage(
        manifest=manifest,
        layers=MappingProxyType(layers),
        relations=(),
        evidence_index=EvidenceIndex(
            by_role=MappingProxyType({}), by_reference=MappingProxyType({})
        ),
        issues=(),
    )


def routing_profile():
    profile = deepcopy(load_design_profile())
    profile["name"] = "synthetic-supported-route"
    profile["rule_version"] = "DESIGN-ROUTING-TEST-1"
    profile["carrier"].update({
        "allowed_types": ["AERIEN"],
        "allowed_source_subtypes": ["SLING_WIRE"],
        "require_source_subtype": True,
        "type_fields": ["TYPE", "TYPE_LOG"],
        "source_subtype_fields": ["SOURCE_SUBTYPE", "SPECIFICATION"],
        "topology_status_fields": ["TOPOLOGY_STATUS"],
        "accepted_topology_statuses": ["SNAPPED", "CONFIRMED"],
        "semantic_status_fields": ["SEMANTIC_STATUS"],
        "accepted_semantic_statuses": ["SOURCE_CONFIRMED"],
        "ptech_status_fields": ["TOPOLOGY_STATUS"],
        "accepted_ptech_statuses": ["ON_INFRASTRUCTURE"],
        "ptech_infrastructure_reference_fields": ["CONNECTED_INFRASTRUCTURE"],
        "infrastructure_endpoint_fields": ["ORIGINE", "EXTREMITE"],
        "boite_support_reference_fields": ["CODE_PTC"],
    })
    profile["capacity"] = {"available_port_fields": ["AVAILABLE_PORTS"]}
    profile["drop_connection"]["required_premise_mode"] = {
        "field": "RACCORDEMENT",
        "allowed_values": ["AERIEN"],
    }
    return profile


def test_graph_uses_recorded_support_and_does_not_join_nearest_crossing():
    graph = EvidenceNetworkGraph.from_input(supported_package(), routing_profile())

    route = graph.shortest_supported_route("BOITE:B-1", "IMB:I-1")

    assert route.blocking_inputs == ()
    assert route.support_ids == ("PTECH:P-ROOT", "PTECH:P-MID", "PTECH:P-NEAR")
    assert set(route.source_object_ids) >= {
        "BOITE:B-1", "IMB:I-1", "INFRASTRUCTURE:INF-A", "INFRASTRUCTURE:INF-B"
    }
    assert "INFRASTRUCTURE:INF-C" not in route.source_object_ids
    assert list(route.geometry.coords) == [
        (0.0, 0.0), (2.0, 0.0), (5.0, 0.0), (7.0, 0.0),
        (10.0, 0.0), (10.0, 2.0),
    ]
    assert route.length_m == pytest.approx(12.0)
    assert route.working_crs == "EPSG:32631"


def test_graph_returns_explicit_blocker_when_no_profile_authorized_carrier():
    profile = routing_profile()
    profile["carrier"]["allowed_types"] = []
    profile["carrier"]["allowed_source_subtypes"] = []

    route = EvidenceNetworkGraph.from_input(
        supported_package(), profile
    ).shortest_supported_route("BOITE:B-1", "IMB:I-1")

    assert route.blocking_inputs == ("SUPPORTED_CARRIER_PATH",)
    assert route.geometry is None and route.length_m is None


def test_graph_does_not_convert_exact_geometry_contact_into_unrecorded_relation():
    package = supported_package()
    package.layers["PTECH"]["CONNECTED_INFRASTRUCTURE"] = None
    package.layers["INFRASTRUCTURE"]["ORIGINE"] = None
    package.layers["INFRASTRUCTURE"]["EXTREMITE"] = None

    route = EvidenceNetworkGraph.from_input(
        package, routing_profile()
    ).shortest_supported_route("BOITE:B-1", "IMB:I-1")

    assert route.blocking_inputs == ("SUPPORTED_CARRIER_PATH",)
    assert route.geometry is None


def test_graph_blocks_metric_route_when_output_crs_is_not_confirmed():
    package = supported_package(crs=None, crs_status="UNVERIFIED")

    route = EvidenceNetworkGraph.from_input(
        package, routing_profile()
    ).shortest_supported_route("BOITE:B-1", "IMB:I-1")

    assert route.blocking_inputs == ("CONFIRMED_OUTPUT_CRS",)
    assert route.geometry is None


@pytest.mark.parametrize("crs_status", ["", "PROVISIONAL", "FUTURE_STATUS"])
def test_graph_uses_crs_confirmation_allowlist(crs_status):
    package = supported_package(crs="EPSG:32631", crs_status=crs_status)

    route = EvidenceNetworkGraph.from_input(
        package, routing_profile()
    ).shortest_supported_route("BOITE:B-1", "IMB:I-1")

    assert route.blocking_inputs == ("CONFIRMED_OUTPUT_CRS",)
    assert route.geometry is None and route.length_m is None


def test_conflicting_carrier_alias_fields_are_not_silently_accepted():
    package = supported_package()
    package.layers["INFRASTRUCTURE"].loc[0, "TYPE_LOG"] = "SOUTERRAIN"

    route = EvidenceNetworkGraph.from_input(
        package, routing_profile()
    ).shortest_supported_route("BOITE:B-1", "IMB:I-1")

    assert route.blocking_inputs == ("CONFLICTING_CARRIER_EVIDENCE",)
    assert route.geometry is None


def test_gorontalo_network_role_is_not_a_conflicting_physical_type():
    package = supported_package()
    package.layers["INFRASTRUCTURE"]["TYPE_LOG"] = "DISTRIBUTION"
    package.layers["INFRASTRUCTURE"]["CATEGORY_TYPE"] = "stuff"
    package.layers["INFRASTRUCTURE"]["SOURCE_SUBTYPE"] = "SLING_WIRE"
    package.layers["INFRASTRUCTURE"]["SEMANTIC_STATUS"] = "SOURCE_CONFIRMED_NON_OPTICAL_CABLE_CLASS"
    profile = load_design_profile(Path(__file__).resolve().parents[2] / "config/design_profiles/gorontalo_dmph.yaml")
    route = EvidenceNetworkGraph.from_input(package, profile).shortest_supported_route("BOITE:B-1", "IMB:I-1")
    assert route.blocking_inputs == ()
    assert route.geometry is not None


def test_confirmed_geographic_output_uses_recorded_local_metric_working_crs():
    route = EvidenceNetworkGraph.from_input(
        supported_package(crs="EPSG:4326"), routing_profile()
    ).shortest_supported_route("BOITE:B-1", "IMB:I-1")

    assert route.blocking_inputs == ()
    assert route.working_crs == "EPSG:32631"
    assert route.length_m is not None and route.length_m > 1_000_000
    assert list(route.geometry.coords)[-1] == (10.0, 2.0)
