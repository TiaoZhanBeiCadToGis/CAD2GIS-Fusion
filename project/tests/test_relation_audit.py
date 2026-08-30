from shapely.geometry import LineString

from cad2gis.relation_audit import audit_network_relations
from fusion_test_helpers import feature


def test_relation_audit_groups_sheath_and_reports_many_to_many_carriers():
    cable_a = feature(
        "CABLE",
        "C1",
        LineString([(0, 0), (10, 0)]),
        {"PHYSICAL_CABLE_ID": "TRUNK-1", "CODE": "CAB-1"},
    )
    cable_b = feature(
        "CABLE",
        "C2",
        LineString([(10, 0), (20, 0)]),
        {"PHYSICAL_CABLE_ID": "TRUNK-1", "CODE": "CAB-1"},
    )
    infra_a = feature(
        "INFRASTRUCTURE",
        "I1",
        LineString([(0, 0), (20, 0)]),
        {"CODE": "INF-1"},
    )
    infra_b = feature(
        "INFRASTRUCTURE",
        "I2",
        LineString([(0, 0), (20, 0)]),
        {"CODE": "INF-2"},
    )

    result = audit_network_relations(
        [cable_a, cable_b, infra_a, infra_b], [], tolerance=1e-8
    )

    assert [item.physical_cable_id for item in result.physical_cables] == [
        "CABLE:TRUNK-1"
    ]
    assert {
        (item.cable_id, item.infrastructure_id) for item in result.carriers
    } == {
        ("CABLE:TRUNK-1", "INFRASTRUCTURE:I1"),
        ("CABLE:TRUNK-1", "INFRASTRUCTURE:I2"),
    }


def test_relation_audit_is_read_only_and_classifies_coincident_cables():
    first = feature(
        "CABLE",
        "C1",
        LineString([(0, 0), (10, 0)]),
        {"CODE": "CAB-1"},
    )
    second = feature(
        "CABLE",
        "C2",
        LineString([(0, 0), (10, 0)]),
        {"CODE": "CAB-2"},
    )
    before = [
        (item.geometry.wkb_hex, dict(item.fixed_props))
        for item in (first, second)
    ]

    result = audit_network_relations([first, second], [], tolerance=1e-8)

    assert result.coincidences[0].status == "COINCIDENT_BUT_DISTINCT"
    assert [
        (item.geometry.wkb_hex, dict(item.fixed_props))
        for item in (first, second)
    ] == before


def test_relation_audit_marks_unidentified_and_duplicate_source_handles():
    missing = feature("CABLE", "", LineString([(0, 0), (1, 0)]))
    duplicate_a = feature("CABLE", "DUP", LineString([(2, 0), (3, 0)]))
    duplicate_b = feature("CABLE", "DUP", LineString([(3, 0), (4, 0)]))

    result = audit_network_relations(
        [missing, duplicate_a, duplicate_b], [], tolerance=1e-8
    )

    assert result.physical_cables == ()
    assert {item["issue_type"] for item in result.issues} == {
        "MISSING_STABLE_OBJECT_ID",
        "DUPLICATE_STABLE_OBJECT_ID",
    }


def test_relation_audit_rejects_negative_tolerance():
    try:
        audit_network_relations([], [], tolerance=-0.1)
    except ValueError as exc:
        assert str(exc) == "tolerance must be non-negative"
    else:
        raise AssertionError("negative tolerance must fail")
