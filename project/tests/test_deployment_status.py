from __future__ import annotations

from pathlib import Path

import yaml
from shapely.geometry import LineString, Point

from cad2gis.deployment_status import apply_deployment_status
from cad2gis.field_evidence import evidence_for
from cad2gis.project_profile import _ensure_field_source
from fusion_test_helpers import feature


GORONTALO_STATUS = {
    "enabled": True,
    "drawing_context": "PLANNING_DESIGN",
    "design_default": "EN PROJET",
    "default_layers": [
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    ],
    "source_fields": [
        "SOURCE_STATUS", "STATUS_LABEL", "SOURCE_LAYER", "LAYER",
    ],
    "source_terms": {
        "DEPLOYE": ["EXISTING", "EXIST", "EKSISTING"],
        "EN PROJET": ["NEW", "PROPOSED", "PLANNED"],
        "EN COURS DE DEPLOIEMENT": [
            "UNDER CONSTRUCTION", "CONSTRUCTION IN PROGRESS",
        ],
    },
}


def _ptech(handle: str, source_layer: str):
    return feature(
        "PTECH", handle, Point(0, 0), {"SOURCE_LAYER": source_layer},
    )


def test_source_existing_and_new_override_design_default() -> None:
    existing = _ptech("E1", "GRT.100.EXISTING POLE")
    new = _ptech("N1", "GRT.100.NEW POLE")

    report = apply_deployment_status([existing, new], GORONTALO_STATUS)

    assert existing.fixed_props["STATUT"] == "DEPLOYE"
    assert new.fixed_props["STATUT"] == "EN PROJET"
    assert evidence_for(existing, "STATUT").evidence_level == "SOURCE_STRICT"
    assert evidence_for(new, "STATUT").evidence_level == "SOURCE_STRICT"
    assert report.by_status == {"DEPLOYE": 1, "EN PROJET": 1}


def test_design_default_does_not_leak_without_profile_authorization() -> None:
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {})

    report = apply_deployment_status([cable], {})

    assert cable.fixed_props.get("STATUT") is None
    assert report.assigned == 0


def test_design_default_is_audited_for_unlabelled_authorized_layer() -> None:
    imb = feature("IMB", "H1", Point(0, 0), {"SOURCE_LAYER": "HOME NUMBER"})

    apply_deployment_status([imb], GORONTALO_STATUS)

    assert imb.fixed_props["STATUT"] == "EN PROJET"
    evidence = evidence_for(imb, "STATUT")
    assert evidence.evidence_level == "PROFILE_DEFAULT"
    assert evidence.rule_id == "PLANNING_DRAWING_DEFAULT"


def test_explicit_construction_status_beats_design_default() -> None:
    infra = feature(
        "INFRASTRUCTURE", "I1", LineString([(0, 0), (1, 0)]),
        {"STATUS_LABEL": "UNDER CONSTRUCTION"},
    )

    apply_deployment_status([infra], GORONTALO_STATUS)

    assert infra.fixed_props["STATUT"] == "EN COURS DE DEPLOIEMENT"
    assert evidence_for(infra, "STATUT").evidence_level == "SOURCE_STRICT"


def test_conflicting_source_terms_are_not_replaced_by_default() -> None:
    pole = _ptech("P1", "EXISTING NEW POLE")

    report = apply_deployment_status([pole], GORONTALO_STATUS)

    assert pole.fixed_props.get("STATUT") is None
    assert report.conflicts == [{
        "layer": "PTECH",
        "handle": "P1",
        "statuses": ["DEPLOYE", "EN PROJET"],
        "source_refs": ["SOURCE_LAYER:EXISTING NEW POLE"],
    }]


def test_registry_allows_profile_status_and_infrastructure_topology_role() -> None:
    for layer in (
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    ):
        _ensure_field_source(layer, "STATUT", "PROJECT")
    _ensure_field_source("INFRASTRUCTURE", "TYPE_LOG", "TOPOLOGY")


def test_multidimensional_contract_gates_status_by_profile() -> None:
    contract = yaml.safe_load(
        Path("project/config/multidimensional_classification.yaml").read_text(
            encoding="utf-8",
        ),
    )
    for layer in (
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    ):
        rules = contract["layers"][layer]
        assert "STATUT" not in rules.get("forbidden_inferences", [])
        assert "STATUT" in rules.get("profile_gated_inferences", [])
