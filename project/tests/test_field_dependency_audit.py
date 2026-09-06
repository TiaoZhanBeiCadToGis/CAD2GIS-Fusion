from shapely.geometry import LineString, Point

from cad2gis.field_dependency_audit import (
    audit_code_dependencies,
    audit_field_decisions,
    audit_field_evidence,
    snapshot_formal_fields,
)
from cad2gis.field_evidence import FieldEvidence, attach_field_evidence
from cad2gis.project_profile import stable_feature_key
from fusion_test_helpers import feature


def test_code_dependency_audit_reports_duplicates_and_dangling_refs():
    site = feature("SITE", "S1", Point(0, 0), {"CODE": "NODE-1"})
    boite = feature("BOITE", "B1", Point(1, 0), {"CODE": "NODE-1"})
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "CODE": "CAB-1",
        "ORIGINE": "NODE-1",
        "EXTREMITE": "MISSING-1",
        "CODE_INFRA": "INF-MISSING",
    })

    result = audit_code_dependencies([site, boite, cable])

    assert result["duplicate_codes"][0]["code"] == "NODE-1"
    assert {item["field"] for item in result["dangling_references"]} == {
        "EXTREMITE", "CODE_INFRA",
    }
    assert result["ambiguous_references"][0]["field"] == "ORIGINE"


def test_field_decision_audit_uses_project_profile_events():
    cable = feature(
        "CABLE", "C1", LineString([(0, 0), (1, 0)]), {"CODE": None},
    )
    before = snapshot_formal_fields([cable])
    cable.fixed_props["CODE"] = "CAB-1"
    key = stable_feature_key(cable)
    events = [{
        "stable_key": key,
        "field": "CODE",
        "source": "PROJECT",
        "rule_id": "CODE_RULE_1",
        "old_value": None,
        "new_value": "CAB-1",
    }]

    decisions = audit_field_decisions(before, [cable], events)

    assert decisions == [{
        "stable_key": key,
        "field": "CODE",
        "source": "PROJECT",
        "rule_id": "CODE_RULE_1",
        "old_value": None,
        "new_value": "CAB-1",
        "actual_old_value": None,
        "actual_new_value": "CAB-1",
        "status": "RECORDED_CHANGE",
    }]


def test_field_decision_audit_reports_change_without_event():
    cable = feature(
        "CABLE", "C1", LineString([(0, 0), (1, 0)]), {"CAPACITE": None},
    )
    before = snapshot_formal_fields([cable])
    cable.fixed_props["CAPACITE"] = 24

    decisions = audit_field_decisions(before, [cable], [])

    assert decisions[0]["field"] == "CAPACITE"
    assert decisions[0]["status"] == "UNRECORDED_CHANGE"


def test_field_decision_audit_accepts_a_traceable_multi_event_chain():
    cable = feature(
        "CABLE", "C1", LineString([(0, 0), (1, 0)]),
        {"TYPE_CABLE": "RAW"},
    )
    before = snapshot_formal_fields([cable])
    cable.fixed_props["TYPE_CABLE"] = "DISTRIBUTION"
    key = stable_feature_key(cable)
    events = [
        {
            "stable_key": key, "field": "TYPE_CABLE", "source": "SOURCE",
            "rule_id": "VALUE_MAP", "old_value": "RAW", "new_value": "OPTICAL",
        },
        {
            "stable_key": key, "field": "TYPE_CABLE", "source": "MANUAL",
            "rule_id": "MANUAL_OVERRIDE", "old_value": "OPTICAL",
            "new_value": "DISTRIBUTION",
        },
    ]

    decisions = audit_field_decisions(before, [cable], events)

    assert [item["status"] for item in decisions] == [
        "RECORDED_CHANGE", "RECORDED_CHANGE",
    ]


def test_field_evidence_audit_delegates_to_acceptance_gate():
    cable = feature(
        "CABLE", "C1", LineString([(0, 0), (1, 0)]), {"CAPACITE": 48},
    )
    attach_field_evidence(cable, FieldEvidence(
        field="CAPACITE", value=48, evidence_level="PROFILE_DEFAULT",
        source_type="PROJECT", rule_id="BAD_DEFAULT", source_refs=("C1",),
        confidence=1.0, scope="DRAWING_PROFILE",
    ))
    policy = {
        "enforce_all_formal_nonempty": False,
        "field_rules": {"CABLE": {"CAPACITE": {
            "allowed_levels": ["SOURCE_STRICT"],
        }}},
    }

    report = audit_field_evidence([cable], policy)

    assert report["invalid"][0]["reason"] == "LEVEL_NOT_ALLOWED"
