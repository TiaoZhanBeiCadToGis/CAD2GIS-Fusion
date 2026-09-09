from __future__ import annotations

import json
import pytest

from shapely.geometry import LineString, Point

from cad2gis.models import GISFeature
from cad2gis.field_evidence import evidence_for
from cad2gis.multi_root_cable_delivery import (
    assemble_optical_device_links,
    finalize_multi_root_cable_fields,
    restore_source_walk_carriers,
)


STANDARD_CODES = {
    "SITE": "4102011",
    "BOITE": "4103011",
    "PTECH": "4104011",
    "IMB": "4101011",
    "CABLE": "4203011",
    "INFRASTRUCTURE": "4204011",
}


def _feature(layer: str, handle: str, geometry, props=None) -> GISFeature:
    return GISFeature(
        handle=handle,
        feature_type=layer,
        standard_code=STANDARD_CODES[layer],
        layer=layer,
        source_file="drawing.dwg",
        geometry=geometry,
        fixed_props=dict(props or {}),
        instance_id=(props or {}).get("CODE"),
    )


def test_assembly_merges_transit_fragments_between_two_devices() -> None:
    root = _feature("SITE", "ROOT", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    fat = _feature("BOITE", "FAT", Point(20, 0), {"CODE": "DMPH-1.010.A01", "TYPE": "FAT"})
    left = _feature("CABLE", "A", LineString([(0, 0), (10, 0)]), {"CAPACITE": 24})
    right = _feature("CABLE", "B", LineString([(10, 0), (20, 0)]), {"CAPACITE": 24})
    features = [root, fat, left, right]
    review = []

    report = assemble_optical_device_links(
        features, contact_tolerance=0.01, review_features=review,
    )

    cables = [item for item in features if item.standard_code == "4203011"]
    assert len(cables) == 1
    cable = cables[0]
    assert cable.geometry.equals(LineString([(0, 0), (10, 0), (20, 0)]))
    assert json.loads(cable.fixed_props["SOURCE_CABLE_HANDLES"]) == ["A", "B"]
    assert len(json.loads(cable.fixed_props["SOURCE_CABLE_WKTS"])) == 2
    assert cable.fixed_props["ASSEMBLY_RULE_ID"] == "DEVICE_TO_DEVICE_PATH_V1"
    assert cable.fixed_props["ENDPOINT_A_HANDLE"] == "ROOT"
    assert cable.fixed_props["ENDPOINT_B_HANDLE"] == "FAT"
    assert cable.fixed_props["CAPACITE"] == 24
    assert "ORIGINE" not in cable.fixed_props
    assert "EXTREMITE" not in cable.fixed_props
    assert review == []
    assert report["assembled_assets"] == 1


def test_assembly_splits_route_at_intermediate_boite() -> None:
    root = _feature("SITE", "ROOT", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    first = _feature("BOITE", "B1", Point(10, 0), {"CODE": "DMPH-1.010.A01", "TYPE": "FAT"})
    second = _feature("BOITE", "B2", Point(20, 0), {"CODE": "DMPH-1.010.A02", "TYPE": "FAT"})
    route = _feature(
        "CABLE", "ROUTE", LineString([(0, 0), (10, 0), (20, 0)]),
        {"CAPACITE": 24},
    )
    features = [root, first, second, route]

    report = assemble_optical_device_links(features, contact_tolerance=0.01)

    cables = [item for item in features if item.standard_code == "4203011"]
    assert len(cables) == 2
    endpoint_pairs = {
        frozenset((item.fixed_props["ENDPOINT_A_HANDLE"], item.fixed_props["ENDPOINT_B_HANDLE"]))
        for item in cables
    }
    assert endpoint_pairs == {frozenset(("ROOT", "B1")), frozenset(("B1", "B2"))}
    assert report["assembled_assets"] == 2


def test_ordered_branch_evidence_resolves_same_handle_bare_junction() -> None:
    root = _feature(
        "SITE", "ROOT", Point(0, 0),
        {"CODE": "FDT-01", "TYPE": "FDT", "TOPOLOGY_TREE_ROOT": "TREE-1"},
    )
    first = _feature(
        "BOITE", "B1", Point(20, 0),
        {
            "CODE": "BOX-01", "TYPE": "FAT", "TOPOLOGY_TREE_ROOT": "TREE-1",
            "TOPOLOGY_BRANCH": "A", "TOPOLOGY_BRANCH_INDEX": 1,
            "CONNECTED_CABLE_HANDLE": "ROUTE",
        },
    )
    second = _feature(
        "BOITE", "B2", Point(10, 10),
        {
            "CODE": "BOX-02", "TYPE": "FAT", "TOPOLOGY_TREE_ROOT": "TREE-1",
            "TOPOLOGY_BRANCH": "A", "TOPOLOGY_BRANCH_INDEX": 2,
            "CONNECTED_CABLE_HANDLE": "ROUTE",
        },
    )
    routes = [
        _feature("CABLE", "ROUTE", LineString([(0, 0), (10, 0)]), {"CAPACITE": 24}),
        _feature("CABLE", "ROUTE", LineString([(10, 0), (20, 0)]), {"CAPACITE": 24}),
        _feature("CABLE", "ROUTE", LineString([(10, 0), (10, 10)]), {"CAPACITE": 24}),
    ]
    features = [root, first, second, *routes]
    review = []

    report = assemble_optical_device_links(
        features,
        contact_tolerance=0.01,
        review_features=review,
        use_ordered_branch_evidence=True,
    )

    cables = [item for item in features if item.standard_code == "4203011"]
    assert len(cables) == 2
    assert [item.fixed_props["ASSEMBLY_RULE_ID"] for item in cables] == [
        "ORDERED_TOPOLOGY_BRANCH_PATH_V1",
        "ORDERED_TOPOLOGY_BRANCH_PATH_V1",
    ]
    assert {
        (item.fixed_props["ENDPOINT_A_HANDLE"], item.fixed_props["ENDPOINT_B_HANDLE"])
        for item in cables
    } == {("ROOT", "B1"), ("ROOT", "B2")}
    assert report["ordered_branch_groups"] == 1
    assert report["ordered_branch_assets"] == 2
    assert report["ordered_shared_path_edges"] == 1
    assert review == []


@pytest.mark.parametrize("reverse,offset", [(False, 0), (True, 100000)])
def test_source_walk_returns_through_junction_without_reconnecting_root(reverse, offset):
    def point(x, y):
        return Point(x + offset, y - offset)

    root = _feature("SITE", "R", point(0, -10),
                    {"CODE": "CABINET", "TYPE": "FDT", "TOPOLOGY_TREE_ROOT": "T"})
    boxes = [_feature("BOITE", f"B{i}", point(x, y), {
        "CODE": f"DEVICE-{i}", "TOPOLOGY_TREE_ROOT": "T",
        "TOPOLOGY_BRANCH": "Z", "TOPOLOGY_BRANCH_INDEX": i,
        "CONNECTED_CABLE_HANDLE": "WALK",
    }) for i, (x, y) in enumerate([(0, 20), (-20, 0)], 1)]
    coordinates = [(0, -10), (0, 0), (0, 20), (-1, 20), (-1, 0), (-20, 0)]
    if reverse:
        coordinates.reverse()
    original = LineString([point(x, y) for x, y in coordinates])
    routes = [_feature("CABLE", "WALK", LineString([point(*a), point(*b)]), {
        "CAPACITE": 24, "ORIGINAL_ROUTE_WKT": original.wkt,
    }) for a, b in [((0, -10), (0, 0)), ((0, 0), (0, 20)), ((0, 0), (-20, 0))]]
    # A crossing from another HANDLE is never a shortcut for this walk.
    other = _feature("CABLE", "OTHER", LineString([point(-5, -5), point(5, 5)]),
                     {"TOPOLOGY_ROLE": "NON_OPTICAL_SUPPORT"})
    features = [root, *boxes, *routes, other]
    report = assemble_optical_device_links(features, contact_tolerance=.01,
                                           use_ordered_branch_evidence=True)
    cables = [f for f in features if f.fixed_props.get("ASSEMBLY_RULE_ID") == "SOURCE_WALK_DEVICE_PATH_V3"]
    assert len(cables) == 2
    returning = next(f for f in cables if f.fixed_props["ENDPOINT_B_HANDLE"] == "B2")
    assert returning.fixed_props["ENDPOINT_A_HANDLE"] == "B1"
    assert returning.geometry.equals_exact(LineString([
        point(0, 20), point(-1, 20), point(-1, 0), point(-20, 0),
    ]), 1e-8)
    assert returning.geometry.distance(point(0, 0)) == 1
    assert returning.geometry.distance(root.geometry) > 10
    outward = next(f for f in cables if f is not returning)
    assert outward.geometry.intersection(returning.geometry).length == 0
    assert json.loads(returning.fixed_props["SOURCE_CABLE_HANDLES"]) == ["WALK"]
    assert other in features
    assert report["source_walk_groups"] == 1
    carrier = _feature("INFRASTRUCTURE", "OLD", LineString([point(0,-10), point(0,0)]), {
        "SEMANTIC_STATUS": "DERIVED_FROM_CABLE", "SOURCE_CABLE_HANDLE": "WALK",
    })
    explicit = _feature("INFRASTRUCTURE", "SLING", LineString([point(0,-10), point(0,0)]), {
        "SEMANTIC_STATUS": "SOURCE", "SOURCE_CABLE_HANDLE": "WALK",
    })
    unrelated = _feature("INFRASTRUCTURE", "NEIGHBOR", LineString([point(0,-10), point(0,0)]), {
        "SEMANTIC_STATUS": "DERIVED_FROM_CABLE", "SOURCE_CABLE_HANDLE": "ELSEWHERE",
    })
    assert restore_source_walk_carriers(features)["preserved_source_walk_carriers"] == 0
    features.extend([carrier, explicit, unrelated])
    offset_pole = _feature("PTECH", "POLE", point(-.5, 10), {
        "CONNECTED_INFRASTRUCTURE": "OLD", "TOPOLOGY_STATUS": "ON_INFRASTRUCTURE",
        "TOPOLOGY_REPAIR": "PROJECTED_TO_INFRASTRUCTURE",
        "ORIGINAL_X": point(-.4, 10).x, "ORIGINAL_Y": point(-.4, 10).y,
    })
    features.append(offset_pole)
    assert restore_source_walk_carriers(features) == {
        "replaced_collapsed_carriers": 1, "preserved_source_walk_carriers": 1,
        "ptech_source_offset_review": 1,
    }
    assert offset_pole.geometry.equals_exact(point(-.4, 10), 1e-8)
    assert offset_pole.fixed_props["TOPOLOGY_STATUS"] == "REVIEW_SOURCE_WALK_OFFSET"
    assert "CONNECTED_INFRASTRUCTURE" not in offset_pole.fixed_props
    rebuilt = next(f for f in features if f.handle == "INF-WALK-WALK")
    assert rebuilt.geometry.equals_exact(original, 1e-8)
    assert explicit in features and unrelated in features and carrier not in features
    finalized = finalize_multi_root_cable_fields(features, {
        "strategy": "multi_root_downstream_code", "project_code": "TEST",
        "root_bindings": {"T": "CABINET"},
        "role_prefixes": {"DISTRIBUTION": "CDI"},
    })
    assert finalized["assigned_assets"] == 2
    assert returning.fixed_props["ORIGINE"] == "DEVICE-1"
    assert returning.fixed_props["REF_PM"] == "CABINET"
    assert returning.fixed_props["CODE"] == "CDI-TEST-DEVICE-2"


@pytest.mark.parametrize("original", [
    "LINESTRING (0 0, 10 0, 20 0)",  # conflicts with device order
    "LINESTRING (0 0, 20 0, 20 0, 10 0)",  # repeated exact device contact
    "LINESTRING (0 0, 20 1, 10 1)",  # proximity alone is not source evidence
    "LINESTRING (0 0, 20 0, 10 0, 0 0)",  # closed source walk
    "POLYGON ((0 0, 20 0, 10 1, 0 0))",
    "not a WKT",
])
def test_conflicting_model_walk_does_not_fall_back_to_root_fanout(original):
    root = _feature("SITE", "R", Point(0, 0),
                    {"CODE": "CABINET", "TYPE": "FDT", "TOPOLOGY_TREE_ROOT": "T"})
    boxes = [_feature("BOITE", f"B{i}", Point(x, 0), {
        "CODE": f"BOX-{i}", "TOPOLOGY_TREE_ROOT": "T",
        "TOPOLOGY_BRANCH": "A", "TOPOLOGY_BRANCH_INDEX": i,
        "CONNECTED_CABLE_HANDLE": "WALK",
    }) for i, x in [(1, 20), (2, 10)]]
    route = _feature("CABLE", "WALK", LineString([(0, 0), (10, 0), (20, 0)]), {
        "CAPACITE": 24, "ORIGINAL_ROUTE_WKT": original,
    })
    features, review = [root, *boxes, route], []
    report = assemble_optical_device_links(features, contact_tolerance=.01,
        use_ordered_branch_evidence=True, review_features=review)
    assert report["source_walk_conflicts"] == 1
    assert not any(f.standard_code == "4203011" for f in features)
    assert {f.fixed_props["REVIEW_REASON"] for f in review} == {"CONFLICTING_SOURCE_WALK_ORDER"}


def test_ordered_branch_evidence_rejects_one_handle_with_multiple_groups() -> None:
    root = _feature(
        "SITE", "ROOT", Point(0, 0),
        {"CODE": "FDT-01", "TYPE": "FDT", "TOPOLOGY_TREE_ROOT": "TREE-1"},
    )
    boxes = [
        _feature(
            "BOITE", f"B{index}", Point(index * 10, 0),
            {
                "CODE": f"BOX-{index}", "TYPE": "FAT",
                "TOPOLOGY_TREE_ROOT": "TREE-1",
                "TOPOLOGY_BRANCH": branch,
                "TOPOLOGY_BRANCH_INDEX": 1,
                "CONNECTED_CABLE_HANDLE": "ROUTE",
            },
        )
        for index, branch in ((1, "A"), (2, "B"))
    ]
    route = _feature(
        "CABLE", "ROUTE", LineString([(0, 0), (10, 0), (20, 0)]),
        {"CAPACITE": 24},
    )
    features = [root, *boxes, route]

    report = assemble_optical_device_links(
        features,
        contact_tolerance=0.01,
        review_features=[],
        use_ordered_branch_evidence=True,
    )

    assert report["ordered_branch_groups"] == 0
    assert report["ordered_branch_rejected"] == 2
    assert all(
        item.fixed_props.get("ASSEMBLY_RULE_ID")
        != "ORDERED_TOPOLOGY_BRANCH_PATH_V1"
        for item in features
    )


def test_ordered_branch_evidence_rejects_cyclic_physical_graph() -> None:
    root = _feature(
        "SITE", "ROOT", Point(0, 0),
        {"CODE": "FDT-01", "TYPE": "FDT", "TOPOLOGY_TREE_ROOT": "TREE-1"},
    )
    box = _feature(
        "BOITE", "B1", Point(10, 0),
        {
            "CODE": "BOX-01", "TYPE": "FAT", "TOPOLOGY_TREE_ROOT": "TREE-1",
            "TOPOLOGY_BRANCH": "A", "TOPOLOGY_BRANCH_INDEX": 1,
            "CONNECTED_CABLE_HANDLE": "ROUTE",
        },
    )
    route = _feature(
        "CABLE", "ROUTE",
        LineString([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]),
        {"CAPACITE": 24},
    )
    features = [root, box, route]

    report = assemble_optical_device_links(
        features,
        contact_tolerance=0.01,
        review_features=[],
        use_ordered_branch_evidence=True,
    )

    assert report["ordered_branch_groups"] == 0
    assert report["ordered_branch_rejected"] == 1
    assert all(
        item.fixed_props.get("ASSEMBLY_RULE_ID")
        != "ORDERED_TOPOLOGY_BRANCH_PATH_V1"
        for item in features
    )


def test_unresolved_bare_branch_is_quarantined_not_invented_as_device() -> None:
    root = _feature("SITE", "ROOT", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    fat_a = _feature("BOITE", "BA", Point(20, 10), {"CODE": "A", "TYPE": "FAT"})
    fat_b = _feature("BOITE", "BB", Point(20, -10), {"CODE": "B", "TYPE": "FAT"})
    cables = [
        _feature("CABLE", "TRUNK", LineString([(0, 0), (10, 0)]), {"CAPACITE": 24}),
        _feature("CABLE", "A", LineString([(10, 0), (20, 10)]), {"CAPACITE": 24}),
        _feature("CABLE", "B", LineString([(10, 0), (20, -10)]), {"CAPACITE": 24}),
    ]
    features = [root, fat_a, fat_b, *cables]
    review = []

    report = assemble_optical_device_links(
        features, contact_tolerance=0.01, review_features=review,
    )

    assert [item for item in features if item.standard_code == "4203011"] == []
    assert len(review) == 3
    assert {item.fixed_props["REVIEW_REASON"] for item in review} == {
        "UNRESOLVED_NON_DEVICE_BRANCH"
    }
    assert report["unresolved_paths"] == 3


def test_non_optical_cable_is_not_consumed_by_assembler() -> None:
    sling = _feature(
        "CABLE", "SLING", LineString([(0, 0), (10, 0)]),
        {"TYPE_CABLE": "SLING_WIRE", "TOPOLOGY_ROLE": "NON_OPTICAL_SUPPORT"},
    )
    features = [sling]

    report = assemble_optical_device_links(features, contact_tolerance=0.01)

    assert features == [sling]
    assert report["source_optical_features"] == 0
    assert report["assembled_assets"] == 0


def test_conflicting_capacity_is_preserved_in_review_evidence() -> None:
    root = _feature("SITE", "ROOT", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    fat = _feature("BOITE", "FAT", Point(20, 0), {"CODE": "A", "TYPE": "FAT"})
    left = _feature("CABLE", "A", LineString([(0, 0), (10, 0)]), {"CAPACITE": 24})
    right = _feature("CABLE", "B", LineString([(10, 0), (20, 0)]), {"CAPACITE": 48})
    features = [root, fat, left, right]
    review = []

    report = assemble_optical_device_links(
        features, contact_tolerance=0.01, review_features=review,
    )

    assert [item for item in features if item.standard_code == "4203011"] == []
    assert len(review) == 1
    assert review[0].fixed_props["REVIEW_REASON"] == "CONFLICTING_SOURCE_CAPACITY"
    assert json.loads(review[0].fixed_props["SOURCE_CAPACITIES"]) == [24, 48]
    assert report["capacity_conflicts"] == 1


def test_assembly_preserves_one_explicit_source_code_and_independent_name() -> None:
    root = _feature("SITE", "ROOT", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    fat = _feature("BOITE", "FAT", Point(10, 0), {"CODE": "A", "TYPE": "FAT"})
    source = _feature(
        "CABLE", "SRC", LineString([(0, 0), (10, 0)]),
        {
            "CODE": "CAD-CABLE-77",
            "CODE_SOURCE": "SOURCE",
            "CODE_STATUS": "CONFIRMED",
            "NOM": "Terrain cable",
        },
    )
    features = [root, fat, source]

    assemble_optical_device_links(features, contact_tolerance=0.01)

    cable = next(item for item in features if item.standard_code == "4203011")
    assert cable.fixed_props["SOURCE_EXPLICIT_CABLE_CODE"] == "CAD-CABLE-77"
    assert cable.fixed_props["NOM"] == "Terrain cable"


def _assembled(
    handle: str,
    start_handle: str,
    end_handle: str,
    coordinates,
    props=None,
) -> GISFeature:
    values = {
        "ENDPOINT_A_HANDLE": start_handle,
        "ENDPOINT_B_HANDLE": end_handle,
        "ASSEMBLY_RULE_ID": "DEVICE_TO_DEVICE_PATH_V1",
    }
    values.update(props or {})
    return _feature("CABLE", handle, LineString(coordinates), values)


DELIVERY_CONFIG = {
    "strategy": "multi_root_downstream_code",
    "project_code": "IDN-GOR",
    "root_bindings": {
        "DMPH-1.010": "FDT-01",
        "DMPH-2.011": "FDT-02",
    },
    "role_prefixes": {
        "TRANSPORT": "CTR",
        "DISTRIBUTION": "CDI",
        "RACCORDEMENT": "CDR",
    },
}


def test_finalizer_orients_two_roots_and_derives_downstream_codes() -> None:
    root1 = _feature("SITE", "R1", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    root2 = _feature("SITE", "R2", Point(100, 0), {"CODE": "FDT-02", "TYPE": "FDT"})
    fat1 = _feature("BOITE", "B1", Point(10, 0), {"CODE": "DMPH-1.010.A01", "TYPE": "FAT"})
    fat2 = _feature("BOITE", "B2", Point(110, 0), {"CODE": "DMPH-2.011.B01", "TYPE": "FAT"})
    # Both source geometries are reversed; the finalizer must orient root→leaf.
    cable1 = _assembled("C1", "B1", "R1", [(10, 0), (0, 0)])
    cable2 = _assembled("C2", "B2", "R2", [(110, 0), (100, 0)])
    features = [root1, root2, fat1, fat2, cable1, cable2]

    report = finalize_multi_root_cable_fields(features, DELIVERY_CONFIG)

    assert cable1.fixed_props["ORIGINE"] == "FDT-01"
    assert cable1.fixed_props["EXTREMITE"] == "DMPH-1.010.A01"
    assert cable1.fixed_props["TYPE_CABLE"] == "DISTRIBUTION"
    assert cable1.fixed_props["CODE"] == "CDI-IDN-GOR-DMPH-1.010.A01"
    assert cable1.fixed_props["NOM"] == cable1.fixed_props["CODE"]
    assert cable1.fixed_props["REF_PM"] == "FDT-01"
    assert list(cable1.geometry.coords)[0] == (0.0, 0.0)
    assert cable2.fixed_props["CODE"] == "CDI-IDN-GOR-DMPH-2.011.B01"
    assert cable2.fixed_props["REF_PM"] == "FDT-02"
    for field_name in ("CODE", "ORIGINE", "EXTREMITE", "TYPE_CABLE"):
        assert evidence_for(cable1, field_name).evidence_level == "TOPOLOGY_STRICT"
    assert report["root_asset_counts"] == {"DMPH-1.010": 1, "DMPH-2.011": 1}


def test_finalizer_classifies_real_boite_to_imb_drop_as_raccordement() -> None:
    root = _feature("SITE", "R1", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    fat = _feature("BOITE", "B1", Point(10, 0), {"CODE": "DMPH-1.010.A01", "TYPE": "FAT"})
    home = _feature("IMB", "I1", Point(20, 0), {"CODE": "BAT-000000417"})
    distribution = _assembled("C1", "R1", "B1", [(0, 0), (10, 0)])
    drop = _assembled("C2", "B1", "I1", [(10, 0), (20, 0)])

    finalize_multi_root_cable_fields(
        [root, fat, home, distribution, drop],
        {**DELIVERY_CONFIG, "root_bindings": {"DMPH-1.010": "FDT-01"}},
    )

    assert drop.fixed_props["TYPE_CABLE"] == "RACCORDEMENT"
    assert drop.fixed_props["CODE"] == "CDR-IDN-GOR-BAT-000000417"
    assert drop.fixed_props["ORIGINE"] == "DMPH-1.010.A01"
    assert drop.fixed_props["EXTREMITE"] == "BAT-000000417"


def test_finalizer_preserves_explicit_source_code_and_independent_nom() -> None:
    root = _feature("SITE", "R1", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    fat = _feature("BOITE", "B1", Point(10, 0), {"CODE": "DMPH-1.010.A01", "TYPE": "FAT"})
    cable = _assembled(
        "C1", "R1", "B1", [(0, 0), (10, 0)],
        {"SOURCE_EXPLICIT_CABLE_CODE": "CAD-CABLE-77", "NOM": "Terrain cable"},
    )

    finalize_multi_root_cable_fields(
        [root, fat, cable],
        {**DELIVERY_CONFIG, "root_bindings": {"DMPH-1.010": "FDT-01"}},
    )

    assert cable.fixed_props["CODE"] == "CAD-CABLE-77"
    assert cable.fixed_props["CODE_SOURCE"] == "SOURCE_EXPLICIT_CABLE_CODE"
    assert cable.fixed_props["NOM"] == "Terrain cable"


def test_finalizer_applies_reviewed_module_and_preserves_tube_conflict() -> None:
    root = _feature("SITE", "R1", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    fat = _feature("BOITE", "B1", Point(10, 0), {"CODE": "DMPH-1.010.A01", "TYPE": "FAT"})
    cable = _assembled(
        "C1", "R1", "B1", [(0, 0), (10, 0)],
        {
            "CAPACITE": 48,
            "TUBE_COUNT": 2,
            "CABLE_SPEC": "FO Cable 48C_2T",
        },
    )

    finalize_multi_root_cable_fields(
        [root, fat, cable],
        {
            **DELIVERY_CONFIG,
            "root_bindings": {"DMPH-1.010": "FDT-01"},
            "fibre_module_size": 12,
            "fibre_module_decision_source": "HUMAN_REVIEW_20260902",
            "reviewed_tube_conflicts": {
                "48": {
                    "legend_cable_spec": "FIBER 48C/4T",
                    "legend_tube_count": 4,
                },
            },
        },
    )

    assert cable.fixed_props["MODULO"] == 12
    assert cable.fixed_props["TUBE_COUNT"] == 4
    assert cable.fixed_props["MODULO_SOURCE"] == "HUMAN_REVIEW_20260902"
    assert cable.fixed_props["TUBE_COUNT_SOURCE"] == "PROFILE_REVIEWED_FIBRE_MODULE"
    assert cable.fixed_props["TUBE_COUNT_CONFLICT"] is True
    evidence = json.loads(cable.fixed_props["TUBE_COUNT_EVIDENCE_JSON"])
    assert evidence == {
        "decision_source": "HUMAN_REVIEW_20260902",
        "derived_tube_count": 4,
        "fibre_module_size": 12,
        "legend_cable_spec": "FIBER 48C/4T",
        "legend_tube_count": 4,
        "source_cable_spec": "FO Cable 48C_2T",
        "source_tube_count": 2,
    }


def test_finalizer_quarantines_parallel_assets_to_same_downstream_device() -> None:
    root = _feature("SITE", "R1", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    fat = _feature("BOITE", "B1", Point(10, 0), {"CODE": "DMPH-1.010.A01", "TYPE": "FAT"})
    first = _assembled("C1", "R1", "B1", [(0, 0), (10, 0)])
    second = _assembled("C2", "R1", "B1", [(0, 1), (10, 1)])

    report = finalize_multi_root_cable_fields(
        [root, fat, first, second],
        {**DELIVERY_CONFIG, "root_bindings": {"DMPH-1.010": "FDT-01"}},
    )

    assert "CODE" not in first.fixed_props
    assert "CODE" not in second.fixed_props
    assert first.fixed_props["DELIVERY_STATUS"] == "REVIEW_PARALLEL_PATH"
    assert second.fixed_props["DELIVERY_STATUS"] == "REVIEW_PARALLEL_PATH"
    assert report["parallel_path_assets"] == 2


def test_finalizer_moves_unreachable_asset_to_review_when_queue_is_supplied() -> None:
    root = _feature("SITE", "R1", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    fat_a = _feature("BOITE", "BA", Point(20, 0), {"CODE": "DMPH-1.010.A02", "TYPE": "FAT"})
    fat_b = _feature("BOITE", "BB", Point(30, 0), {"CODE": "DMPH-1.010.A03", "TYPE": "FAT"})
    disconnected = _assembled("C1", "BA", "BB", [(20, 0), (30, 0)])
    features = [root, fat_a, fat_b, disconnected]
    review = []

    report = finalize_multi_root_cable_fields(
        features,
        {**DELIVERY_CONFIG, "root_bindings": {"DMPH-1.010": "FDT-01"}},
        review_features=review,
    )

    assert disconnected not in features
    assert review == [disconnected]
    assert disconnected.layer == "CABLE_DELIVERY_REVIEW"
    assert disconnected.fixed_props["DATA_ROLE"] == "REVIEW"
    assert disconnected.fixed_props["DELIVERY_STATUS"] == "REVIEW_UNREACHABLE_FROM_CONFIGURED_ROOT"
    assert report["quarantined_assets"] == 1
