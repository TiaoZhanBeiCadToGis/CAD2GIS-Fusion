"""Evidence, geometry and permission boundaries of L1/L2/L3 proposals."""

import importlib.util

import pytest

from cad2gis.scene.models import (
    CarrierRelation,
    EngineeringObject,
    EvidenceRecord,
    Geometry,
    fingerprint,
)
from cad2gis.scene.service import SceneError
from tests.topology.test_assembly import package, uid


def api():
    assert importlib.util.find_spec("cad2gis.topology.planning_candidates"), (
        "G2 proposal domain missing"
    )
    from cad2gis.topology.planning_candidates import PlanningPolicy, propose_network

    return PlanningPolicy, propose_network


def inputs():
    value = package()
    value.topology = []
    value.evidence = []
    value.objects = [
        EngineeringObject(
            fw_uuid=uid(i),
            object_type="PTECH",
            state="FACT",
            geometry=Geometry(type="Point", coordinates=xy),
        )
        for i, xy in [(1, [0, 0]), (2, [1, 0]), (3, [0, 1]), (4, [1, 1]), (5, [0.1, 0])]
    ]
    value.manifest.project_crs = "EPSG:3857"
    value.manifest.crs_confirmed = True
    return value


def evidence(value, object_id, field, normalized, key, confirmed=True):
    item = EvidenceRecord(
        fw_uuid=uid(key),
        object_uuid=uid(object_id),
        source_uuid=uid(10),
        source_entity_id="observed",
        field_name=field,
        normalized_value=normalized,
        grade="SOURCE_STRUCTURED",
        confirmed=confirmed,
        rule_id="SOURCE_JOIN",
        rule_version="test",
    )
    value.evidence.append(item)
    return item


def facility(value, key, start, end, *, allowed=True, confirmed=True):
    points = {
        x.fw_uuid: x.geometry.coordinates
        for x in value.objects
        if x.geometry and x.geometry.type == "Point"
    }
    value.objects.append(
        EngineeringObject(
            fw_uuid=uid(key),
            object_type="INFRASTRUCTURE",
            state="FACT",
            geometry=Geometry(
                type="LineString", coordinates=[points[uid(start)], points[uid(end)]]
            ),
            properties={
                "from_uuid": str(uid(start)),
                "to_uuid": str(uid(end)),
                "legal_use": allowed,
            },
        )
    )
    evidence(
        value,
        key,
        "facility_endpoints",
        {"from_uuid": str(uid(start)), "to_uuid": str(uid(end))},
        key + 1000,
        confirmed,
    )
    evidence(value, key, "legal_use", allowed, key + 2000, confirmed)


def policy(value, **updates):
    model, _ = api()
    fields = {
        "policy_ref": "reviewed-project",
        "version": "test/1",
        "provenance_ref": "project:expert-confirmed",
        "confirmed": True,
    }
    fields.update(updates)
    return model(**fields)


def test_geometric_overlap_does_not_merge_distinct_cables_or_create_carrier_facts():
    value = inputs()
    for key in [21, 22]:
        value.objects.append(
            EngineeringObject(
                fw_uuid=uid(key),
                object_type="CABLE",
                state="FACT",
                geometry=Geometry(type="LineString", coordinates=[[0, 0], [1, 0]]),
            )
        )
    before = fingerprint(value)
    _, propose = api()
    result = propose(value, policy(value), {})
    assert result.shared_carriers == []
    assert len(result.overlap_pending) == 1
    assert set(result.overlap_pending[0]) == {uid(21), uid(22)}
    assert fingerprint(value) == before


def test_shared_carrier_requires_matching_confirmed_relation_evidence():
    value = inputs()
    facility(value, 31, 1, 2)
    for key in [21, 22]:
        value.objects.append(
            EngineeringObject(fw_uuid=uid(key), object_type="CABLE", state="FACT")
        )
        relation = CarrierRelation(
            fw_uuid=uid(key + 100),
            cable_uuid=uid(key),
            route_segment_uuid=uid(31),
            corridor_uuid=uid(31),
            evidence_uuids=[uid(key + 200)],
        )
        value.carriers.append(relation)
        evidence(
            value,
            key + 100,
            "carrier_use",
            {
                "cable_uuid": str(uid(key)),
                "route_segment_uuid": str(uid(31)),
                "corridor_uuid": str(uid(31)),
            },
            key + 200,
        )
    _, propose = api()
    result = propose(value, policy(value), {})
    assert len(result.shared_carriers) == 1 and set(
        result.shared_carriers[0].cable_uuids
    ) == {uid(21), uid(22)}
    value.evidence[-1].confirmed = False
    assert propose(value, policy(value), {}).shared_carriers == []


def test_l1_uses_explicit_metric_tolerance_and_never_moves_source():
    value = inputs()
    evidence(value, 1, "tolerance_m", 0.2, 500)
    p = policy(value, tolerance_m=0.2, tolerance_evidence_uuid=uid(500))
    before = fingerprint(value)
    _, propose = api()
    result = propose(
        value, p, {"from_uuid": str(uid(5)), "to_uuid": str(uid(1)), "levels": ["L1"]}
    )
    assert len(result.candidates) == 1
    row = result.candidates[0]
    assert (
        row.level == "L1"
        and row.status == "REVIEW_REQUIRED"
        and row.length_m == pytest.approx(0.1)
    )
    assert row.geometry.coordinates == [0, 0] and row.before_geometry.coordinates == [
        0.1,
        0,
    ]
    assert fingerprint(value) == before
    assert (
        propose(
            value,
            policy(value),
            {"from_uuid": str(uid(5)), "to_uuid": str(uid(1)), "levels": ["L1"]},
        ).candidates
        == []
    )


@pytest.mark.parametrize("bad", ["degrees", "unconfirmed", "exceeds"])
def test_l1_refuses_unsupported_crs_unconfirmed_or_excess_distance(bad):
    value = inputs()
    evidence(value, 1, "tolerance_m", 0.2, 500, confirmed=bad != "unconfirmed")
    if bad == "degrees":
        value.manifest.project_crs = "EPSG:4326"
    _, propose = api()
    result = propose(
        value,
        policy(value, tolerance_m=0.2, tolerance_evidence_uuid=uid(500)),
        {
            "from_uuid": str(uid(2 if bad == "exceeds" else 5)),
            "to_uuid": str(uid(1)),
            "levels": ["L1"],
        },
    )
    assert result.candidates == [] and result.missing_items


def test_l2_returns_distinct_legal_facility_paths_and_rejects_unproven_shortcut():
    value = inputs()
    for key, start, end in [(31, 1, 2), (32, 2, 4), (33, 1, 3), (34, 3, 4)]:
        facility(value, key, start, end)
    facility(value, 35, 1, 4, allowed=False)
    facility(value, 36, 1, 4, confirmed=False)
    before = fingerprint(value)
    _, propose = api()
    params = {"from_uuid": str(uid(1)), "to_uuid": str(uid(4)), "levels": ["L2"]}
    result = propose(value, policy(value), params)
    assert len(result.candidates) == 2
    assert {tuple(x.route_segment_uuids) for x in result.candidates} == {
        (uid(31), uid(32)),
        (uid(33), uid(34)),
    }
    assert all(
        x.status == "REVIEW_REQUIRED" and x.length_m == pytest.approx(2)
        for x in result.candidates
    )
    assert propose(value, policy(value), params) == result
    assert fingerprint(value) == before


def test_l3_reports_missing_design_evidence_instead_of_promoting_geometry():
    value = inputs()
    _, propose = api()
    result = propose(
        value,
        policy(value),
        {"from_uuid": str(uid(1)), "to_uuid": str(uid(4)), "levels": ["L3"]},
    )
    assert result.candidates == []
    assert "L3_CAPACITY_AND_SERVICE_EVIDENCE_REQUIRED" in result.missing_items
    assert result.construction_grade is False


def test_unconfirmed_policy_is_rejected_before_generating_any_candidate():
    value = inputs()
    _, propose = api()
    with pytest.raises(SceneError):
        propose(value, policy(value, confirmed=False), {})


def test_invalid_crs_is_a_typed_missing_evidence_result():
    value = inputs()
    value.manifest.project_crs = "not-a-real-crs"
    _, propose = api()
    result = propose(
        value,
        policy(value),
        {"from_uuid": str(uid(1)), "to_uuid": str(uid(4)), "levels": ["L2"]},
    )
    assert (
        result.candidates == []
        and "PROJECT_METRIC_CRS_REQUIRED" in result.missing_items
    )


def test_numeric_one_does_not_prove_legal_permission():
    value = inputs()
    facility(value, 31, 1, 2)
    value.evidence[-1].normalized_value = 1
    _, propose = api()
    result = propose(
        value,
        policy(value),
        {"from_uuid": str(uid(1)), "to_uuid": str(uid(2)), "levels": ["L2"]},
    )
    assert result.candidates == []


def test_unapproved_cable_proposal_cannot_be_reported_as_shared_existing_resource():
    value = inputs()
    facility(value, 31, 1, 2)
    for key in [21, 22]:
        value.objects.append(
            EngineeringObject(fw_uuid=uid(key), object_type="CABLE", state="CANDIDATE")
        )
        value.carriers.append(
            CarrierRelation(
                fw_uuid=uid(key + 100),
                cable_uuid=uid(key),
                route_segment_uuid=uid(31),
                corridor_uuid=uid(31),
                evidence_uuids=[uid(key + 200)],
            )
        )
        evidence(
            value,
            key + 100,
            "carrier_use",
            {
                "cable_uuid": str(uid(key)),
                "route_segment_uuid": str(uid(31)),
                "corridor_uuid": str(uid(31)),
            },
            key + 200,
        )
    _, propose = api()
    assert propose(value, policy(value), {}).shared_carriers == []


@pytest.mark.parametrize("budget", [{"max_frontier": 1}, {"max_hops": 1}])
def test_l2_resource_budget_reports_truncation_without_inventing_a_path(budget):
    value = inputs()
    for key, start, end in [(31, 1, 2), (32, 2, 4), (33, 1, 3), (34, 3, 4)]:
        facility(value, key, start, end)
    _, propose = api()
    result = propose(
        value,
        policy(value, **budget),
        {"from_uuid": str(uid(1)), "to_uuid": str(uid(4)), "levels": ["L2"]},
    )
    assert result.search_truncated is True
    assert "PLANNING_SEARCH_LIMIT_REACHED" in result.missing_items
    assert all(x.status == "REVIEW_REQUIRED" for x in result.candidates)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("legal_use", False),
        ("facility_endpoints", {"from_uuid": str(uid(1)), "to_uuid": str(uid(4))}),
    ],
)
def test_confirmed_conflicting_facility_evidence_cannot_prove_a_legal_path(field, bad):
    value = inputs()
    facility(value, 31, 1, 2)
    evidence(value, 31, field, bad, 9999)
    _, propose = api()
    result = propose(
        value,
        policy(value),
        {
            "levels": ["L2"],
            "from_uuid": str(uid(1)),
            "to_uuid": str(uid(2)),
        },
    )
    assert result.candidates == []
    assert "PLANNING_EVIDENCE_CONFLICT" in result.missing_items


def test_boolean_is_not_metric_tolerance_evidence():
    value = inputs()
    evidence(value, 1, "tolerance_m", True, 500)
    _, propose = api()
    result = propose(
        value,
        policy(value, tolerance_m=1, tolerance_evidence_uuid=uid(500)),
        {
            "levels": ["L1"],
            "from_uuid": str(uid(1)),
            "to_uuid": str(uid(5)),
        },
    )
    assert result.candidates == []
    assert "PROJECT_TOLERANCE_EVIDENCE_REQUIRED" in result.missing_items
