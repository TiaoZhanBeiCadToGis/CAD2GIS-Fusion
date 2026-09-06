from __future__ import annotations

import json

from shapely.geometry import LineString, Point

from cad2gis.field_evidence import (
    FieldEvidence,
    attach_field_evidence,
    evidence_for,
    field_evidence_history,
    validate_field_evidence,
    backfill_audited_strict_field_evidence,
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


def test_backfills_strict_cable_ledger_only_from_existing_source_and_topology_audit():
    cable = _cable({
        "CODE": "CDI-PROJECT-0001",
        "CODE_SOURCE": "HANDLE_BOUND_STABLE_SEQUENCE",
        "CODE_STATUS": "CONFIRMED",
        "ORIGINE": "FDT-01",
        "EXTREMITE": "PBO-01",
        "TOPOLOGY_STATUS": "ROOT_ORIENTED",
        "DIRECTION_EVIDENCE": "BFS_FROM_UNIQUE_SITE_ROOT",
        "TYPE_CABLE": "DISTRIBUTION",
        "CLASSIFICATION_EVIDENCE": json.dumps([{
            "field": "TYPE_CABLE",
            "value": "DISTRIBUTION",
            "evidence_type": "ROOTED_NETWORK_ENDPOINTS",
            "evidence_ref": "FDT-01->PBO-01",
        }]),
        "CAPACITE": 144,
        "CAPACITY_STATUS": "SOURCE",
        "CAPACITY_SOURCE": "CAD_LAYER",
        "SOURCE_LAYER": "MICRO CABLE 144FO",
    })

    result = backfill_audited_strict_field_evidence([cable])

    assert result["attached"] == 5
    assert evidence_for(cable, "CODE").evidence_level == "SOURCE_STRICT"
    assert evidence_for(cable, "CAPACITE").evidence_level == "SOURCE_STRICT"
    assert evidence_for(cable, "ORIGINE").evidence_level == "TOPOLOGY_STRICT"
    assert evidence_for(cable, "EXTREMITE").evidence_level == "TOPOLOGY_STRICT"
    assert evidence_for(cable, "TYPE_CABLE").evidence_level == "TOPOLOGY_STRICT"
    assert validate_field_evidence([cable])["invalid"] == []


def test_backfills_derived_infrastructure_code_from_stable_source_identity():
    infra = feature(
        "INFRASTRUCTURE", "INF-NODED-1",
        LineString([(0, 0), (1, 0)]),
        {
            "CODE": "INF-PROJECT-0001",
            "CODE_SOURCE": "HANDLE_BOUND_STABLE_SEQUENCE",
            "SOURCE_CABLE_HANDLE": "CABLE-HANDLE-1",
        },
    )

    result = backfill_audited_strict_field_evidence([infra])

    assert result["attached"] == 1
    evidence = evidence_for(infra, "CODE")
    assert evidence.evidence_level == "SOURCE_STRICT"
    assert "SOURCE_CABLE_HANDLE:CABLE-HANDLE-1" in evidence.source_refs


def test_does_not_backfill_strict_evidence_from_value_without_audit_markers():
    cable = _cable({"CODE": "PLAUSIBLE", "CAPACITE": 48})

    result = backfill_audited_strict_field_evidence([cable])

    assert result["attached"] == 0
    assert evidence_for(cable, "CODE") is None
    assert evidence_for(cable, "CAPACITE") is None


def test_formal_registry_governs_the_canonical_imb_total_field():
    imb = feature("IMB", "I1", Point(0, 0), {"NB_LOC_TOT": 1})

    report = validate_field_evidence([imb], {
        "enforce_all_formal_nonempty": True,
        "field_rules": {},
    })

    assert report["invalid"] == [{
        "layer": "IMB",
        "handle": "I1",
        "field": "NB_LOC_TOT",
        "reason": "MISSING_EVIDENCE",
        "evidence_level": "",
    }]


def test_formal_registry_governs_all_canonical_imb_address_and_building_fields():
    values = {
        "COMPLEMENT_NUM": "BIS",
        "CODE_VOIE": "R01",
        "NUM_GESTIONNAIRE": "0600000000",
        "NB_ETAGE": 2,
        "COL_MONTANTE": "OUI",
        "SOUS_SOL_COMMUN": "NON",
    }
    imb = feature("IMB", "I2", Point(0, 0), values)

    report = validate_field_evidence([imb], {
        "enforce_all_formal_nonempty": True,
        "field_rules": {},
    })

    assert {item["field"] for item in report["invalid"]} == set(values)
    assert {item["reason"] for item in report["invalid"]} == {"MISSING_EVIDENCE"}


def test_default_policy_rejects_an_unresolved_formal_zone_reference():
    zpm = feature("ZPM", "Z1", Point(0, 0), {"REF_NRO": "NRO-PLAQUE"})
    attach_field_evidence(zpm, FieldEvidence(
        field="REF_NRO",
        value="NRO-PLAQUE",
        evidence_level="UNRESOLVED",
        source_type="UNAVAILABLE",
        rule_id="AMBIGUOUS_CODE_GRAMMAR",
        source_refs=("ZONE_CODE:PLAQUE-PM01",),
        confidence=0.0,
        scope="PROJECT_CODE_FAMILY",
        decision_status="UNRESOLVED",
    ))

    report = validate_field_evidence([zpm])

    assert report["invalid"] == [{
        "layer": "ZPM",
        "handle": "Z1",
        "field": "REF_NRO",
        "reason": "NO_ACCEPTED_EVIDENCE",
        "evidence_level": "",
    }]


def test_default_policy_audits_a_topology_propagated_site_reference():
    site = feature("SITE", "S1", Point(0, 0), {"REF_PLAQUE": "P"})
    attach_field_evidence(site, FieldEvidence(
        field="REF_PLAQUE",
        value="P",
        evidence_level="TOPOLOGY_STRICT",
        source_type="PROJECT",
        rule_id="FINAL_ZONE_RELATION_PLAQUE_FROM_SERVICE_TREE",
        source_refs=("SITE:S1", "SERVICE_ROOT:FDT-01", "ZPM:Z1"),
        confidence=0.95,
        scope="SERVICE_TREE",
    ))

    report = validate_field_evidence([site])

    assert report["invalid"] == []
    assert report["accepted_by_level"] == {"TOPOLOGY_STRICT": 1}
