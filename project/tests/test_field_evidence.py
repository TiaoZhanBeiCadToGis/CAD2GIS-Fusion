from __future__ import annotations

import json

from shapely.geometry import LineString

from cad2gis.field_evidence import (
    FieldEvidence,
    attach_field_evidence,
    evidence_for,
    field_evidence_history,
    validate_field_evidence,
)
from fusion_test_helpers import feature


POLICY = {
    "enforce_all_formal_nonempty": False,
    "field_rules": {
        "CABLE": {
            "CAPACITE": {
                "allowed_levels": [
                    "SOURCE_STRICT", "TOPOLOGY_STRICT", "HUMAN_CONFIRMED",
                ],
            },
            "MODULO": {
                "allowed_levels": [
                    "SOURCE_STRICT", "TOPOLOGY_STRICT", "HUMAN_CONFIRMED",
                    "RULE_INFERRED", "PROFILE_DEFAULT",
                ],
            },
        },
    },
}


def _cable(props: dict) -> object:
    return feature(
        "CABLE", "C1", LineString([(0, 0), (1, 0)]), props,
    )


def test_strict_cable_field_rejects_profile_default() -> None:
    cable = _cable({"CAPACITE": 48})
    attach_field_evidence(cable, FieldEvidence(
        field="CAPACITE",
        value=48,
        evidence_level="PROFILE_DEFAULT",
        source_type="PROJECT",
        rule_id="BAD_CAPACITY_DEFAULT",
        source_refs=("C1",),
        confidence=1.0,
        scope="DRAWING_PROFILE",
    ))

    report = validate_field_evidence([cable], POLICY)

    assert report["invalid"] == [{
        "layer": "CABLE",
        "handle": "C1",
        "field": "CAPACITE",
        "reason": "LEVEL_NOT_ALLOWED",
        "evidence_level": "PROFILE_DEFAULT",
    }]


def test_inferred_field_passes_with_complete_trace() -> None:
    cable = _cable({"MODULO": 12})
    attach_field_evidence(cable, FieldEvidence(
        field="MODULO",
        value=12,
        evidence_level="HUMAN_CONFIRMED",
        source_type="MANUAL",
        rule_id="GORONTALO_MODULO_12",
        source_refs=("48C_2T", "FIBER_48C_4T"),
        confidence=1.0,
        scope="DRAWING_PROFILE",
    ))

    report = validate_field_evidence([cable], POLICY)

    assert report["invalid"] == []
    assert report["accepted_by_level"] == {"HUMAN_CONFIRMED": 1}


def test_missing_trace_member_is_rejected() -> None:
    cable = _cable({"MODULO": 12})
    cable.fixed_props["FIELD_EVIDENCE_JSON"] = json.dumps([{
        "field": "MODULO",
        "value": 12,
        "evidence_level": "RULE_INFERRED",
        "source_type": "TOPOLOGY",
        "rule_id": "",
        "source_refs": ["C1"],
        "confidence": 0.9,
        "scope": "DRAWING_PROFILE",
        "decision_status": "ACCEPTED",
    }])

    report = validate_field_evidence([cable], POLICY)

    assert report["invalid"][0]["reason"] == "INCOMPLETE_TRACE"


def test_unresolved_evidence_cannot_support_formal_value() -> None:
    cable = _cable({"MODULO": 12})
    attach_field_evidence(cable, FieldEvidence(
        field="MODULO",
        value=12,
        evidence_level="UNRESOLVED",
        source_type="UNAVAILABLE",
        rule_id="CONFLICTING_TUBE_COUNT",
        source_refs=("48C_2T", "FIBER_48C_4T"),
        confidence=0.0,
        scope="DRAWING_PROFILE",
        decision_status="UNRESOLVED",
    ))

    report = validate_field_evidence([cable], POLICY)

    assert report["invalid"][0]["reason"] == "NO_ACCEPTED_EVIDENCE"


def test_new_evidence_supersedes_old_record_but_preserves_history() -> None:
    cable = _cable({"MODULO": 12})
    attach_field_evidence(cable, FieldEvidence(
        field="MODULO", value=6, evidence_level="SOURCE_STRICT",
        source_type="SOURCE", rule_id="LAYER_48C_8T",
        source_refs=("C1",), confidence=0.9, scope="OBJECT",
    ))
    attach_field_evidence(cable, FieldEvidence(
        field="MODULO", value=12, evidence_level="HUMAN_CONFIRMED",
        source_type="MANUAL", rule_id="GORONTALO_MODULO_12",
        source_refs=("C1", "LEGEND_48C_4T"), confidence=1.0,
        scope="DRAWING_PROFILE",
    ))

    history = field_evidence_history(cable)

    assert [item.decision_status for item in history] == [
        "SUPERSEDED", "ACCEPTED",
    ]
    assert evidence_for(cable, "MODULO").value == 12
