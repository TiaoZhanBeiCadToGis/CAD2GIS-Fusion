import json

from shapely.geometry import LineString, Point

from cad2gis.building_service_resolver import derive_building_service_imbs
from cad2gis.models import CADPrimitive, GISFeature


def _feature(code, geometry, feature_type, props=None, handle=None):
    return GISFeature(
        handle=handle or feature_type,
        feature_type=feature_type,
        standard_code=code,
        ext_code=1,
        geometry=geometry,
        layer=feature_type,
        source_file="generic.dxf",
        confidence=1.0,
        category_type="thing",
        instance_id=None,
        source_crs=26192,
        fixed_props=props or {},
    )


def _two_face_fixture(shared_labels):
    boundary = [
        CADPrimitive(f"B-{i}", "LINE", "outline", geometry)
        for i, geometry in enumerate([
            LineString([(0, 0), (20, 0)]),
            LineString([(20, 0), (20, 10)]),
            LineString([(20, 10), (0, 10)]),
            LineString([(0, 10), (0, 0)]),
            LineString([(10, 0), (10, 10)]),
        ])
    ]
    annotations = [
        CADPrimitive(
            handle, "TEXT", "TEXT", point, text_content=label,
            source_file="generic.dxf",
        )
        for handle, point, label in shared_labels
    ]
    left_pbo = _feature(
        "4103011", Point(8, 4), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "LEFT-PBO"}, "LEFT-PBO",
    )
    right_pbo = _feature(
        "4103011", Point(15, 4), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "RIGHT-PBO"}, "RIGHT-PBO",
    )
    left_cable = _feature(
        "4203011", LineString([(-2, 4), (8, 4)]), "CABLE", handle="LEFT-ROUTE",
    )
    right_cable = _feature(
        "4203011", LineString([(22, 4), (15, 4)]), "CABLE", handle="RIGHT-ROUTE",
    )
    return boundary, annotations, [left_pbo, right_pbo, left_cable, right_cable]


def test_unique_complete_face_matching_resolves_shared_wall_without_drawing_ids():
    boundary, annotations, features = _two_face_fixture([
        ("T-LEFT", Point(5, 8), "Imm 09"),
        ("T-SHARED", Point(9.98, 5), "Imm 08"),
    ])
    review = []

    stats = derive_building_service_imbs(
        features, annotations, boundary, "generic.dxf", 26192,
        review_features=review, boundary_layers=["outline"],
        boundary_precision_grid=0.0, boite_route_tolerance=0.01,
        terminal_margin=0.5, label_boundary_tolerance=0.05,
    )

    imbs = {
        item.fixed_props["NOM_BATIMENT"]: item
        for item in features if item.standard_code == "4101011"
    }
    assert stats["added"] == 2
    assert stats["review"] == 0
    assert stats["global_unique_assignments"] == 1
    assert not review
    assert imbs["Imm 08"].geometry.equals(Point(15, 4))
    assert imbs["Imm 08"].fixed_props["SERVICE_BOITE_SOURCE_HANDLE"] == "RIGHT-PBO"
    assert imbs["Imm 08"].fixed_props["BUILDING_ASSIGNMENT_EVIDENCE"] == (
        "GLOBAL_UNIQUE_LABEL_FACE_MATCHING"
    )
    assert json.loads(imbs["Imm 08"].fixed_props["CANDIDATE_FACE_INDICES"]) == [0, 1]


def test_multiple_complete_face_matchings_remain_unresolved():
    boundary, annotations, features = _two_face_fixture([
        ("T-08", Point(10, 5), "Imm 08"),
        ("T-09", Point(10, 5), "Imm 09"),
    ])
    review = []

    stats = derive_building_service_imbs(
        features, annotations, boundary, "generic.dxf", 26192,
        review_features=review, boundary_layers=["outline"],
        boundary_precision_grid=0.0, boite_route_tolerance=0.01,
        terminal_margin=0.5, label_boundary_tolerance=0.05,
    )

    imbs = [item for item in features if item.standard_code == "4101011"]
    assert stats["added"] == 2
    assert stats["review"] == 2
    assert stats["global_unique_assignments"] == 0
    assert len(review) == 2
    assert all(not (item.fixed_props or {}).get("SERVICE_BOITE_SOURCE_HANDLE") for item in imbs)
    assert all(
        (item.fixed_props or {}).get("SEMANTIC_STATUS")
        == "SOURCE_LABEL_RELATION_UNRESOLVED"
        for item in imbs
    )
