from shapely.geometry import LineString, Point, Polygon

from cad2gis.homepass_service_resolver import (
    backfill_service_relation_codes,
    derive_homepass_service_imbs,
)
from cad2gis.models import CADPrimitive, GISFeature


def _fat(handle, code, point):
    return GISFeature(
        handle=handle,
        feature_type="BOITE",
        standard_code="4103011",
        ext_code=1,
        geometry=point,
        layer="BOITE",
        source_file="sample.dxf",
        confidence=1.0,
        category_type="thing",
        instance_id=code,
        source_crs=3857,
        fixed_props={
            "CODE": code,
            "TYPE": "FAT",
            "SOURCE_HANDLE": handle,
        },
    )


def _home(handle, text, point):
    return CADPrimitive(
        handle=handle,
        entity_type="TEXT",
        layer="Home Number",
        geometry=point,
        text_content=text,
        source_file="sample.dxf",
    )


def _area(handle, polygon):
    return CADPrimitive(
        handle=handle,
        entity_type="HATCH",
        layer="FAT AREA FDT 1",
        geometry=polygon,
        is_closed=True,
        source_file="sample.dxf",
    )


def _open_area(handle, coordinates):
    return CADPrimitive(
        handle=handle,
        entity_type="LWPOLYLINE",
        layer="FAT AREA FDT 1",
        geometry=LineString(coordinates),
        is_closed=False,
        source_file="sample.dxf",
    )


def test_closed_fat_areas_create_source_anchored_imbs():
    source_points = {
        "H-1": Point(2, 2),
        "H-2": Point(3, 3),
        "H-3": Point(12, 2),
        "H-4": Point(13, 3),
    }
    annotations = [
        _home(handle, handle.split("-")[1], point)
        for handle, point in source_points.items()
    ]
    areas = [
        _area("AREA-A", Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])),
        _area("AREA-B", Polygon([(10, 0), (20, 0), (20, 10), (10, 10)])),
    ]
    features = [
        _fat("FAT-H-A", "FAT-A", Point(5, 5)),
        _fat("FAT-H-B", "FAT-B", Point(15, 5)),
    ]
    reviews = []

    stats = derive_homepass_service_imbs(
        features,
        annotations,
        areas,
        "sample.dxf",
        3857,
        review_features=reviews,
        area_boite_tolerance=0.5,
        code_prefix="IDN-TST-BAT",
    )

    imbs = {
        item.fixed_props["ORIGINAL_ID"]: item
        for item in features
        if item.standard_code == "4101011"
    }
    assert stats["matched_homepasses"] == 4
    assert stats["service_areas"] == 2
    assert stats["unique_area_boite_assignments"] == 2
    assert stats["added"] == 4
    assert stats["review"] == 0
    assert reviews == []
    assert {key: item.fixed_props["CODE"] for key, item in imbs.items()} == {
        "1": "IDN-TST-BAT-000000001",
        "2": "IDN-TST-BAT-000000002",
        "3": "IDN-TST-BAT-000000003",
        "4": "IDN-TST-BAT-000000004",
    }
    assert {item.fixed_props["BPE_CODE"] for item in imbs.values()} == {
        "FAT-A",
        "FAT-B",
    }
    assert all(
        item.geometry.equals(source_points[item.fixed_props["SOURCE_HANDLE"]])
        for item in imbs.values()
    )
    assert all(
        item.fixed_props["NOM_BATIMENT"] == item.fixed_props["CODE"]
        for item in imbs.values()
    )
    assert {item.fixed_props["DISPLAY_LABEL"] for item in imbs.values()} == {
        "1", "2", "3", "4"
    }


def test_open_area_requires_drawing_scoped_authorization():
    open_area = _open_area(
        "AREA-OPEN", [(0, 0), (10, 0), (10, 10), (0, 10)],
    )
    annotations = [_home("H-1", "1", Point(2, 2))]

    disabled_features = [_fat("FAT-H-A", "FAT-A", Point(5, 5))]
    disabled_reviews = []
    disabled = derive_homepass_service_imbs(
        disabled_features,
        annotations,
        [open_area],
        "sample.dxf",
        3857,
        review_features=disabled_reviews,
        code_prefix="IDN-TST-BAT",
    )
    disabled_imb = next(
        item for item in disabled_features if item.standard_code == "4101011"
    )
    assert disabled["service_areas"] == 0
    assert "BPE_CODE" not in disabled_imb.fixed_props
    assert {
        item.fixed_props["REVIEW_REASON"] for item in disabled_reviews
    } == {"OPEN_AREA_CLOSURE_NOT_AUTHORIZED"}

    enabled_features = [_fat("FAT-H-A", "FAT-A", Point(5, 5))]
    enabled_reviews = []
    enabled = derive_homepass_service_imbs(
        enabled_features,
        annotations,
        [open_area],
        "sample.dxf",
        3857,
        review_features=enabled_reviews,
        code_prefix="IDN-TST-BAT",
        allow_ordered_open_area_closure=True,
    )
    enabled_imb = next(
        item for item in enabled_features if item.standard_code == "4101011"
    )
    assert enabled["service_areas"] == 1
    assert enabled_reviews == []
    assert enabled_imb.fixed_props["BPE_CODE"] == "FAT-A"
    assert enabled_imb.fixed_props["AREA_CLOSURE_EVIDENCE"] == (
        "ORDERED_SOURCE_POLYLINE_PROFILE_CONFIRMED"
    )


def test_ambiguous_area_boite_relation_leaves_bpe_code_for_review():
    areas = [
        _area("AREA-A", Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])),
        _area("AREA-B", Polygon([(10, 0), (20, 0), (20, 10), (10, 10)])),
    ]
    annotations = [
        _home("H-1", "1", Point(2, 2)),
        _home("H-2", "2", Point(12, 2)),
    ]
    features = [
        _fat("FAT-H-A", "FAT-A", Point(10, 4)),
        _fat("FAT-H-B", "FAT-B", Point(10, 6)),
    ]
    reviews = []

    stats = derive_homepass_service_imbs(
        features,
        annotations,
        areas,
        "sample.dxf",
        3857,
        review_features=reviews,
        area_boite_tolerance=0.1,
        code_prefix="IDN-TST-BAT",
    )

    imbs = [item for item in features if item.standard_code == "4101011"]
    assert stats["unique_area_boite_assignments"] == 0
    assert all("BPE_CODE" not in item.fixed_props for item in imbs)
    assert {
        item.fixed_props["REVIEW_REASON"] for item in reviews
    } == {"AMBIGUOUS_AREA_BOITE_RELATION"}


def test_duplicate_numeric_labels_do_not_receive_invented_codes():
    annotations = [
        _home("H-1A", "1", Point(2, 2)),
        _home("H-1B", "1", Point(3, 3)),
    ]
    features = [_fat("FAT-H-A", "FAT-A", Point(5, 5))]
    reviews = []

    derive_homepass_service_imbs(
        features,
        annotations,
        [_area("AREA-A", Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]))],
        "sample.dxf",
        3857,
        review_features=reviews,
        code_prefix="IDN-TST-BAT",
    )

    imbs = [item for item in features if item.standard_code == "4101011"]
    assert len(imbs) == 2
    assert all("CODE" not in item.fixed_props for item in imbs)
    assert all(
        item.fixed_props["CODE_STATUS"] == "UNCONFIRMED_CANDIDATE"
        for item in imbs
    )
    assert {
        item.fixed_props["REVIEW_REASON"] for item in reviews
    } == {"DUPLICATE_HOME_LABEL"}


def test_named_premise_preserves_source_name_without_inventing_code():
    source_name = "SDN 9 LIMBOTO BARAT"
    features = [_fat("FAT-H-A", "FAT-A", Point(5, 5))]
    reviews = []

    derive_homepass_service_imbs(
        features,
        [_home("H-SCHOOL", source_name, Point(2, 2))],
        [_area("AREA-A", Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]))],
        "sample.dxf",
        3857,
        review_features=reviews,
        code_prefix="IDN-TST-BAT",
    )

    imb = next(item for item in features if item.standard_code == "4101011")
    assert "CODE" not in imb.fixed_props
    assert imb.fixed_props["NOM_BATIMENT"] == source_name
    assert imb.fixed_props["ORIGINAL_ID"] == source_name
    assert imb.fixed_props["BPE_CODE"] == "FAT-A"
    assert reviews == []


def test_backfills_service_code_after_formal_boite_code_assignment():
    boite = _fat("FAT-LATE", None, Point(5, 5))
    imb = GISFeature(
        handle="IMB-1",
        feature_type="IMB",
        standard_code="4101011",
        geometry=Point(2, 2),
        layer="IMB",
        fixed_props={"SERVICE_BOITE_SOURCE_HANDLE": "FAT-LATE"},
    )
    boite.fixed_props.update({
        "CODE": "DMPH-1.010.A05",
        "CODE_SOURCE": "SOURCE",
        "CODE_STATUS": "CONFIRMED",
    })

    stats = backfill_service_relation_codes([boite, imb])

    assert stats == {"linked": 1, "unchanged": 0, "conflicts": 0, "unresolved": 0}
    assert imb.fixed_props["BPE_CODE"] == "DMPH-1.010.A05"
    assert imb.fixed_props["BPE_CODE_SOURCE"] == (
        "SERVICE_BOITE_SOURCE_HANDLE_AFTER_FORMAL_CODE_ASSIGNMENT"
    )


def test_does_not_backfill_when_boite_source_handle_is_not_unique():
    first = _fat("DUPLICATE-HANDLE", "FAT-A", Point(5, 5))
    second = _fat("DUPLICATE-HANDLE", "FAT-B", Point(6, 5))
    imb = GISFeature(
        handle="IMB-1",
        feature_type="IMB",
        standard_code="4101011",
        geometry=Point(2, 2),
        layer="IMB",
        fixed_props={"SERVICE_BOITE_SOURCE_HANDLE": "DUPLICATE-HANDLE"},
    )

    stats = backfill_service_relation_codes([first, second, imb])

    assert "BPE_CODE" not in imb.fixed_props
    assert stats["unresolved"] == 1
