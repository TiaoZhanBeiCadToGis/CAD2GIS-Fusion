from __future__ import annotations

from shapely.geometry import LineString, Point

from cad2gis.field_dependencies import (
    apply_field_change,
    reconcile_cable_material_fields,
)
from cad2gis.field_evidence import (
    FieldEvidence,
    attach_field_evidence,
    evidence_for,
    field_evidence_history,
)
from cad2gis.project_profile import stable_feature_key
from fusion_test_helpers import feature


CONTRACT = {
    "planned_status": "EN PROJET",
    "default_module": {
        "value": 12,
        "rule_id": "DEFAULT_12_FIBRES_PER_TUBE",
        "confidence": 0.55,
    },
    "planned_property": {
        "field": "TYPE_PROP",
        "value": "CONSTRUCTION",
        "rule_id": "PLANNED_CONSTRUCTION_PROPERTY",
        "confidence": 0.55,
    },
    "material_fields": {
        "capacity": "CAPACITE",
        "module": "MODULO",
        "tube_count": "TUBE_COUNT",
        "used": "NB_FIBRE_UTIL",
        "available": "NB_FIBRE_DISP",
    },
    "code_references": {
        "CABLE": ["ORIGINE", "EXTREMITE"],
        "INFRASTRUCTURE": ["ORIGINE", "EXTREMITE"],
        "BOITE": ["CODE_PTC"],
        "IMB": ["BPE_CODE"],
    },
    "dependents": {
        "CABLE": {
            "ORIGINE": ["TYPE_CABLE", "CODE", "NOM", "REF_PM", "CODE_INFRA"],
            "EXTREMITE": ["TYPE_CABLE", "CODE", "NOM", "REF_PM", "CODE_INFRA"],
            "TYPE_CABLE": ["CODE", "NOM"],
        },
    },
}


def _evidence(
    field: str, value: object, level: str, rule_id: str,
) -> FieldEvidence:
    return FieldEvidence(
        field=field,
        value=value,
        evidence_level=level,
        source_type=("PROJECT" if level == "PROFILE_DEFAULT" else "SOURCE"),
        rule_id=rule_id,
        source_refs=("C1",),
        confidence=1.0,
        scope=("DRAWING_PROFILE" if level == "PROFILE_DEFAULT" else "OBJECT"),
    )


def _planned_cable(
    *, capacity: int = 48, used: int = 0, available: int = 48,
    fibre_level: str = "PROFILE_DEFAULT",
):
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "CODE": "CDI-IDN-GOR-B01",
        "CAPACITE": capacity,
        "MODULO": 12,
        "TUBE_COUNT": capacity // 12,
        "NB_FIBRE_UTIL": used,
        "NB_FIBRE_DISP": available,
        "STATUT": "EN PROJET",
    })
    for field_name, value, level, rule in (
        ("CODE", cable.fixed_props["CODE"], "TOPOLOGY_STRICT", "DOWNSTREAM_CODE"),
        ("CAPACITE", capacity, "SOURCE_STRICT", "CABLE_TABLE"),
        ("MODULO", 12, "HUMAN_CONFIRMED", "GORONTALO_MODULO_12"),
        ("TUBE_COUNT", capacity // 12, "RULE_INFERRED", "CAPACITY_DIV_MODULE"),
        ("NB_FIBRE_UTIL", used, fibre_level, "PLANNED_UNALLOCATED"),
        ("NB_FIBRE_DISP", available, fibre_level, "PLANNED_UNALLOCATED"),
        ("STATUT", "EN PROJET", "PROFILE_DEFAULT", "PLANNING_DRAWING_DEFAULT"),
    ):
        attach_field_evidence(cable, _evidence(field_name, value, level, rule))
    return cable


def test_capacity_change_recomputes_default_fibre_counts() -> None:
    cable = _planned_cable()

    report = apply_field_change(
        [cable], stable_feature_key(cable), "CAPACITE", 24,
        _evidence("CAPACITE", 24, "SOURCE_STRICT", "REVISED_CABLE_TABLE"),
        CONTRACT,
    )

    assert cable.fixed_props["TUBE_COUNT"] == 2
    assert cable.fixed_props["NB_FIBRE_UTIL"] == 0
    assert cable.fixed_props["NB_FIBRE_DISP"] == 24
    assert report.conflicts == []
    assert {item.field for item in report.mutations} >= {
        "CAPACITE", "TUBE_COUNT", "NB_FIBRE_DISP",
    }


def test_reconcile_applies_planned_defaults_without_synthetic_change() -> None:
    cable = _planned_cable()
    cable.fixed_props.pop("NB_FIBRE_UTIL")
    cable.fixed_props.pop("NB_FIBRE_DISP")

    report = reconcile_cable_material_fields([cable], CONTRACT)

    assert cable.fixed_props["NB_FIBRE_UTIL"] == 0
    assert cable.fixed_props["NB_FIBRE_DISP"] == 48
    assert evidence_for(cable, "NB_FIBRE_DISP").evidence_level == "PROFILE_DEFAULT"
    assert report.conflicts == []


def test_reconcile_defaults_optical_module_tubes_and_planned_property() -> None:
    cable = feature("CABLE", "C-MA", LineString([(0, 0), (1, 0)]), {
        "CODE": "CDI-MAR-AGA-000001",
        "CAPACITE": 48,
        "STATUT": "EN PROJET",
        "TYPE_CABLE": "DISTRIBUTION",
    })
    attach_field_evidence(cable, _evidence(
        "CAPACITE", 48, "SOURCE_STRICT", "CAD_LAYER_48FO",
    ))

    report = reconcile_cable_material_fields([cable], CONTRACT)

    assert cable.fixed_props["MODULO"] == 12
    assert cable.fixed_props["TUBE_COUNT"] == 4
    assert cable.fixed_props["TYPE_PROP"] == "CONSTRUCTION"
    assert evidence_for(cable, "MODULO").rule_id == "DEFAULT_12_FIBRES_PER_TUBE"
    assert evidence_for(cable, "MODULO").confidence == 0.55
    assert evidence_for(cable, "TUBE_COUNT").evidence_level == "RULE_INFERRED"
    assert evidence_for(cable, "TYPE_PROP").evidence_level == "PROFILE_DEFAULT"
    assert {item.field for item in report.mutations} >= {
        "MODULO", "TUBE_COUNT", "TYPE_PROP",
    }


def test_reconcile_preserves_reviewed_module_and_skips_non_optical_route() -> None:
    reviewed = _planned_cable(capacity=48)
    reviewed.fixed_props["MODULO"] = 6
    attach_field_evidence(reviewed, _evidence(
        "MODULO", 6, "HUMAN_CONFIRMED", "REVIEWED_SIX_FIBRE_MODULE",
    ))
    sling = feature("CABLE", "SW1", LineString([(0, 0), (1, 0)]), {
        "CAPACITE": 48,
        "STATUT": "EN PROJET",
        "SOURCE_SUBTYPE": "SLING_WIRE",
    })
    attach_field_evidence(sling, _evidence(
        "CAPACITE", 48, "SOURCE_STRICT", "LEGEND_SAMPLE",
    ))

    reconcile_cable_material_fields([reviewed, sling], CONTRACT)

    assert reviewed.fixed_props["MODULO"] == 6
    assert reviewed.fixed_props["TUBE_COUNT"] == 8
    assert evidence_for(reviewed, "MODULO").evidence_level == "HUMAN_CONFIRMED"
    for field_name in ("MODULO", "TUBE_COUNT", "TYPE_PROP"):
        assert sling.fixed_props.get(field_name) is None


def test_reconcile_leaves_non_divisible_capacity_without_module_default() -> None:
    cable = feature("CABLE", "C13", LineString([(0, 0), (1, 0)]), {
        "CAPACITE": 13,
        "STATUT": "EN PROJET",
    })
    attach_field_evidence(cable, _evidence(
        "CAPACITE", 13, "SOURCE_STRICT", "CAD_LAYER_13FO",
    ))

    reconcile_cable_material_fields([cable], CONTRACT)

    assert cable.fixed_props.get("MODULO") is None
    assert cable.fixed_props.get("TUBE_COUNT") is None
    assert cable.fixed_props["TYPE_PROP"] == "CONSTRUCTION"


def test_deployed_status_invalidates_planned_fibre_default() -> None:
    cable = _planned_cable()

    report = apply_field_change(
        [cable], stable_feature_key(cable), "STATUT", "DEPLOYE",
        _evidence("STATUT", "DEPLOYE", "SOURCE_STRICT", "CABLE_EXISTING"),
        CONTRACT,
    )

    assert cable.fixed_props.get("NB_FIBRE_UTIL") is None
    assert cable.fixed_props.get("NB_FIBRE_DISP") is None
    assert evidence_for(cable, "NB_FIBRE_UTIL") is None
    assert [item.decision_status for item in field_evidence_history(cable)][-2:] == [
        "STALE", "STALE",
    ]
    assert {item.field for item in report.invalidated} == {
        "NB_FIBRE_UTIL", "NB_FIBRE_DISP",
    }


def test_dependency_never_overwrites_human_confirmed_value() -> None:
    cable = _planned_cable(used=12, available=36, fibre_level="HUMAN_CONFIRMED")

    report = apply_field_change(
        [cable], stable_feature_key(cable), "CAPACITE", 24,
        _evidence("CAPACITE", 24, "SOURCE_STRICT", "REVISED_CABLE_TABLE"),
        CONTRACT,
    )

    assert cable.fixed_props["NB_FIBRE_UTIL"] == 12
    assert cable.fixed_props["NB_FIBRE_DISP"] == 36
    assert {item.field for item in report.conflicts} == {
        "NB_FIBRE_UTIL", "NB_FIBRE_DISP",
    }


def test_device_code_change_updates_stable_topology_references() -> None:
    pole = feature("PTECH", "P1", Point(0, 0), {"CODE": "P001"})
    infra = feature(
        "INFRASTRUCTURE", "I1", LineString([(0, 0), (1, 0)]),
        {"ORIGINE": "P001", "EXTREMITE": "P002"},
    )
    attach_field_evidence(pole, _evidence(
        "CODE", "P001", "SOURCE_STRICT", "POLE_LABEL",
    ))
    attach_field_evidence(infra, FieldEvidence(
        field="ORIGINE", value="P001", evidence_level="TOPOLOGY_STRICT",
        source_type="TOPOLOGY", rule_id="UNIQUE_PTECH_ENDPOINT",
        source_refs=(stable_feature_key(pole),), confidence=1.0, scope="OBJECT",
    ))

    report = apply_field_change(
        [pole, infra], stable_feature_key(pole), "CODE", "P001A",
        _evidence("CODE", "P001A", "HUMAN_CONFIRMED", "CODE_CORRECTION"),
        CONTRACT,
    )

    assert infra.fixed_props["ORIGINE"] == "P001A"
    assert evidence_for(infra, "ORIGINE").source_refs == (
        stable_feature_key(pole),
    )
    assert any(item.field == "ORIGINE" for item in report.mutations)


def test_endpoint_change_invalidates_topology_derived_identity_and_role() -> None:
    cable = _planned_cable()
    cable.fixed_props.update({
        "ORIGINE": "FDT-01", "EXTREMITE": "FAT-01",
        "TYPE_CABLE": "DISTRIBUTION", "NOM": cable.fixed_props["CODE"],
        "REF_PM": "FDT-01",
    })
    for field_name, value in (
        ("ORIGINE", "FDT-01"), ("EXTREMITE", "FAT-01"),
        ("TYPE_CABLE", "DISTRIBUTION"), ("NOM", cable.fixed_props["CODE"]),
        ("REF_PM", "FDT-01"),
    ):
        attach_field_evidence(cable, FieldEvidence(
            field=field_name, value=value, evidence_level="TOPOLOGY_STRICT",
            source_type="TOPOLOGY", rule_id="ROOTED_CABLE_FINALIZER",
            source_refs=("C1",), confidence=1.0, scope="OBJECT",
        ))

    report = apply_field_change(
        [cable], stable_feature_key(cable), "EXTREMITE", "FAT-02",
        _evidence("EXTREMITE", "FAT-02", "HUMAN_CONFIRMED", "ENDPOINT_REVIEW"),
        CONTRACT,
    )

    assert cable.fixed_props["EXTREMITE"] == "FAT-02"
    for field_name in ("CODE", "NOM", "TYPE_CABLE", "REF_PM"):
        assert cable.fixed_props.get(field_name) is None
    assert {item.field for item in report.invalidated} >= {
        "CODE", "NOM", "TYPE_CABLE", "REF_PM",
    }


def test_cable_role_change_updates_related_infrastructure_role() -> None:
    cable = _planned_cable()
    cable.fixed_props["TYPE_CABLE"] = "DISTRIBUTION"
    attach_field_evidence(cable, FieldEvidence(
        field="TYPE_CABLE", value="DISTRIBUTION",
        evidence_level="TOPOLOGY_STRICT", source_type="TOPOLOGY",
        rule_id="ROOTED_CABLE_ROLE", source_refs=("C1",),
        confidence=1.0, scope="OBJECT",
    ))
    cable_key = stable_feature_key(cable)
    infra = feature(
        "INFRASTRUCTURE", "I1", LineString([(0, 0), (1, 0)]),
        {"TYPE_LOG": "DISTRIBUTION"},
    )
    attach_field_evidence(infra, FieldEvidence(
        field="TYPE_LOG", value="DISTRIBUTION", evidence_level="RULE_INFERRED",
        source_type="TOPOLOGY", rule_id="UNIQUE_CARRIED_CABLE_ROLE",
        source_refs=(cable_key,), confidence=1.0, scope="OBJECT",
    ))

    report = apply_field_change(
        [cable, infra], cable_key, "TYPE_CABLE", "RACCORDEMENT",
        _evidence(
            "TYPE_CABLE", "RACCORDEMENT", "HUMAN_CONFIRMED", "ROLE_REVIEW",
        ), CONTRACT,
    )

    assert infra.fixed_props["TYPE_LOG"] == "RACCORDEMENT"
    assert evidence_for(infra, "TYPE_LOG").source_refs == (cable_key,)
    assert any(item.field == "TYPE_LOG" for item in report.mutations)
