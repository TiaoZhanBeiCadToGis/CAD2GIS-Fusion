from __future__ import annotations

from shapely.geometry import LineString, Point

from cad2gis.field_evidence import evidence_for
from cad2gis.infrastructure_delivery import prepare_infrastructure_delivery
from cad2gis.project_profile import stable_feature_key
from fusion_test_helpers import feature


CONFIG = {
    "enabled": True,
    "project_code": "IDN-GOR",
    "code_prefix": "INF",
    "code_template": "{PREFIX}-{PROJECT_CODE}-{SEQ}",
    "sequence_width": 6,
    "endpoint_tolerance": 0.01,
}


def _infra(handle: str, y: float = 0.0, props: dict | None = None):
    values = {"SOURCE_HANDLE": handle, "TYPE": "AERIEN"}
    values.update(props or {})
    return feature(
        "INFRASTRUCTURE", handle, LineString([(0, y), (10, y)]), values,
    )


def test_sling_and_derived_infrastructure_receive_stable_codes_and_names() -> None:
    first_features = [_infra("SLING-B", 1), _infra("SLING-A", 0)]
    first = prepare_infrastructure_delivery(first_features, CONFIG, {}, [])

    assert {item.fixed_props["CODE"] for item in first_features} == {
        "INF-IDN-GOR-000001", "INF-IDN-GOR-000002",
    }
    assert all(item.fixed_props["NOM"] == item.fixed_props["CODE"] for item in first_features)
    frozen = {row.stable_key: row for row in first.manifest}

    reordered = [_infra("SLING-A", 0), _infra("SLING-B", 1)]
    prepare_infrastructure_delivery(reordered, CONFIG, frozen, [])
    assert {
        item.fixed_props["SOURCE_HANDLE"]: item.fixed_props["CODE"]
        for item in reordered
    } == {
        item.fixed_props["SOURCE_HANDLE"]: item.fixed_props["CODE"]
        for item in first_features
    }


def test_unique_ptech_and_cable_relation_fill_strict_endpoints_and_role() -> None:
    start = feature("PTECH", "P1", Point(0, 0), {"CODE": "P001"})
    end = feature("PTECH", "P2", Point(10, 0), {"CODE": "P002"})
    cable = feature(
        "CABLE", "C1", LineString([(0, 0), (10, 0)]),
        {"TYPE_CABLE": "DISTRIBUTION", "SOURCE_HANDLE": "C1"},
    )
    infra = _infra("I1", props={"SOURCE_CABLE_HANDLES": '["C1"]'})

    prepare_infrastructure_delivery([start, end, cable, infra], CONFIG, {}, [])

    assert (infra.fixed_props["ORIGINE"], infra.fixed_props["EXTREMITE"]) == (
        "P001", "P002",
    )
    assert infra.fixed_props["TYPE_LOG"] == "DISTRIBUTION"
    assert evidence_for(infra, "ORIGINE").evidence_level == "TOPOLOGY_STRICT"
    assert evidence_for(infra, "TYPE_LOG").evidence_level == "RULE_INFERRED"


def test_ambiguous_endpoint_is_reported_without_inventing_ptech() -> None:
    reviews: list = []
    p1 = feature("PTECH", "P1", Point(0, 0), {"CODE": "P001"})
    p2 = feature("PTECH", "P2", Point(0.005, 0), {"CODE": "P002"})
    infra = _infra("I1")

    report = prepare_infrastructure_delivery([p1, p2, infra], CONFIG, {}, reviews)

    assert "ORIGINE" not in infra.fixed_props
    assert report.reviews[0]["reason"] == "AMBIGUOUS_PTECH_ENDPOINT"
    assert report.reviews[0]["stable_key"] == stable_feature_key(infra)


def test_profile_disabled_does_not_create_infrastructure_identity() -> None:
    infra = _infra("I1")
    report = prepare_infrastructure_delivery([infra], {}, {}, [])
    assert "CODE" not in infra.fixed_props
    assert report.manifest == []


def test_infrastructure_subsegment_inherits_unique_covering_cable_role() -> None:
    cable = feature(
        "CABLE", "C1", LineString([(0, 0), (20, 0)]),
        {"TYPE_CABLE": "DISTRIBUTION", "SOURCE_HANDLE": "C1"},
    )
    infra = feature(
        "INFRASTRUCTURE", "I1", LineString([(5, 0), (10, 0)]),
        {"TYPE": "SOUTERRAIN", "SOURCE_HANDLE": "I1"},
    )

    report = prepare_infrastructure_delivery([cable, infra], CONFIG, {}, [])

    assert infra.fixed_props["TYPE_LOG"] == "DISTRIBUTION"
    assert report.assigned_roles == 1


def test_untyped_source_handle_match_falls_back_to_typed_spatial_cable() -> None:
    raw = feature(
        "CABLE", "RAW", LineString([(0, 0), (20, 0)]),
        {"SOURCE_HANDLE": "RAW"},
    )
    formal = feature(
        "CABLE", "FORMAL", LineString([(0, 0), (20, 0)]),
        {"TYPE_CABLE": "DISTRIBUTION", "SOURCE_HANDLE": "FORMAL"},
    )
    infra = feature(
        "INFRASTRUCTURE", "I1", LineString([(5, 0), (10, 0)]),
        {
            "TYPE": "SOUTERRAIN", "SOURCE_HANDLE": "I1",
            "SOURCE_CABLE_HANDLES": '["RAW"]',
        },
    )

    prepare_infrastructure_delivery([raw, formal, infra], CONFIG, {}, [])

    assert infra.fixed_props["TYPE_LOG"] == "DISTRIBUTION"


def test_profile_may_apply_one_evidenced_drawing_role_to_network_infrastructure() -> None:
    cable = feature(
        "CABLE", "C1", LineString([(0, 0), (1, 0)]),
        {"TYPE_CABLE": "DISTRIBUTION"},
    )
    remote_infra = _infra("REMOTE", 20)

    prepare_infrastructure_delivery(
        [cable, remote_infra],
        {**CONFIG, "allow_single_drawing_role_fallback": True}, {}, [],
    )

    assert remote_infra.fixed_props["TYPE_LOG"] == "DISTRIBUTION"
    assert evidence_for(remote_infra, "TYPE_LOG").rule_id == (
        "SINGLE_EVIDENCED_DRAWING_CABLE_ROLE"
    )
