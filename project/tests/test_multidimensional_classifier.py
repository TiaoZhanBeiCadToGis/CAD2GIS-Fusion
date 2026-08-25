import json
from pathlib import Path

from shapely.geometry import Point

from cad2gis.models import GISFeature
from cad2gis.multidimensional_classifier import (
    classify_boites,
    classify_multidimensional,
    load_classification_contract,
)


CONTRACT = Path(__file__).parents[1] / "config" / "multidimensional_classification.yaml"


def _feature(layer, code, props):
    standard = {
        "SITE": "4102011", "BOITE": "4103011", "PTECH": "4104011",
        "IMB": "4101011", "CABLE": "4203011", "INFRASTRUCTURE": "4204011",
        "ZPM": "4304011", "ZNRO": "4303011",
    }[layer]
    values = {"CODE": code, **props}
    return GISFeature(
        handle=code, feature_type=layer, standard_code=standard, ext_code=1,
        geometry=Point(1, 2), layer=layer, source_file="test.dxf",
        confidence=1.0, category_type="thing", instance_id=code,
        source_crs=26192, fixed_props=values,
    )


def test_contract_splits_explicit_mixed_type_without_inventing_status():
    boite = _feature("BOITE", "PBO-X-1", {"TYPE": "PBO_IMMEUBLE"})
    report = classify_boites([boite], load_classification_contract(CONTRACT))
    assert boite.fixed_props["RAW_TYPE"] == "PBO_IMMEUBLE"
    assert boite.fixed_props["TYPE"] == "PBO"
    assert boite.fixed_props["MODE_POSE"] == "IMMEUBLE"
    assert "STATUT" not in boite.fixed_props
    assert report["normalized_mixed_values"] == 1
    evidence = json.loads(boite.fixed_props["CLASSIFICATION_EVIDENCE"])
    assert evidence[0]["evidence_type"] == "EXPLICIT_SOURCE_VALUE"


def test_pbo_en_att_keeps_waiting_text_but_does_not_guess_project_status():
    boite = _feature("BOITE", "PBO-X-2", {"TYPE": "PBO EN ATT"})
    classify_boites([boite], load_classification_contract(CONTRACT))
    assert boite.fixed_props["TYPE"] == "PBO"
    assert boite.fixed_props["RAW_TYPE"] == "PBO EN ATT"
    assert "STATUT" not in boite.fixed_props
    assert boite.fixed_props["STATUS_NULL_REASON"] == "WAITING_TEXT_BUSINESS_MEANING_UNCONFIRMED"


def test_plain_type_is_preserved_and_invalid_formal_value_stays_unresolved():
    pbo = _feature("BOITE", "PBO-X-3", {"TYPE": "PBO"})
    unknown = _feature("BOITE", "BOX-X-4", {"TYPE": "MYSTERY_BOX"})
    report = classify_boites([pbo, unknown], load_classification_contract(CONTRACT))
    assert pbo.fixed_props["TYPE"] == "PBO"
    assert "RAW_TYPE" not in pbo.fixed_props
    assert unknown.fixed_props["TYPE"] == "MYSTERY_BOX"
    assert unknown.fixed_props["TYPE_DOMAIN_STATUS"] == "UNRESOLVED_NONSTANDARD_VALUE"
    assert report["invalid_domain_values"] == 1


def test_verified_imb_service_relation_sets_building_access_role():
    boite = _feature("BOITE", "PBO-X-241", {"TYPE": "PBO"})
    imb = _feature("IMB", "X-BAT-0008", {
        "BPE_CODE": "PBO-X-241",
        "SEMANTIC_STATUS": "HUMAN_VERIFIED",
        "ACCESS_EVIDENCE": "BUILDING_FACE_LAST_BOITE",
    })
    classify_boites([boite, imb], load_classification_contract(CONTRACT))
    assert boite.fixed_props["FUNCTION_ROLE"] == "BUILDING_ACCESS_BOX"
    assert boite.fixed_props["MODE_POSE"] == "IMMEUBLE"
    assert boite.fixed_props["FUNCTION_ROLE_STATUS"] == "VERIFIED"


def test_automatic_imb_relation_only_creates_candidates():
    boite = _feature("BOITE", "PBO-X-242", {"TYPE": "PBO"})
    imb = _feature("IMB", "X-BAT-0009", {
        "BPE_CODE": "PBO-X-242",
        "SEMANTIC_STATUS": "DERIVED_CANDIDATE",
        "ACCESS_EVIDENCE": "BUILDING_FACE_LAST_BOITE",
    })
    classify_boites([boite, imb], load_classification_contract(CONTRACT))
    assert "FUNCTION_ROLE" not in boite.fixed_props
    assert "MODE_POSE" not in boite.fixed_props
    assert boite.fixed_props["FUNCTION_ROLE_CANDIDATE"] == "BUILDING_ACCESS_BOX"
    assert boite.fixed_props["MODE_POSE_CANDIDATE"] == "IMMEUBLE"


def test_missing_service_code_does_not_classify_an_arbitrary_boite():
    boite = _feature("BOITE", "PBO-X-243", {"TYPE": "PBO"})
    imb = _feature("IMB", "X-BAT-0010", {
        "BPE_CODE": "PBO-DOES-NOT-EXIST",
        "SEMANTIC_STATUS": "HUMAN_VERIFIED",
    })
    report = classify_boites([boite, imb], load_classification_contract(CONTRACT))
    assert "FUNCTION_ROLE" not in boite.fixed_props
    assert report["unresolved_service_references"] == 1


def test_contract_defines_all_eight_business_layers():
    contract = load_classification_contract(CONTRACT)
    assert contract["version"] == "TELECOM-MULTIDIM-2.0.0"
    assert set(contract["layers"]) == {
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    }


def test_site_root_role_uses_source_footprint_ports_without_guessing_formal_type():
    site = _feature("SITE", "AGA-ALB-TR2", {
        "EQUIPMENT_TYPE": "FDT",
        "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
        "TOPOLOGY_EVIDENCE": "SOURCE_CABLE_PORTS_TOUCH_FDT_FOOTPRINT",
        "SITE_SOURCE_PORT_COUNT": 7,
        "SITE_SOURCE_FOOTPRINT_WKT": "POLYGON ((0 0,1 0,1 1,0 1,0 0))",
    })
    report = classify_multidimensional([site], load_classification_contract(CONTRACT))
    assert site.fixed_props["SITE_ROLE"] == "ROOT"
    assert site.fixed_props["SITE_ROLE_STATUS"] == "DERIVED"
    assert site.fixed_props["PORT_SOURCE_COUNT"] == 7
    assert "TYPE" not in site.fixed_props
    assert report["layers"]["SITE"]["classified_root_sites"] == 1


def test_imb_source_label_standardizes_building_identity_but_not_customer_or_access():
    imb = _feature("IMB", "AGA-ALB-TR2-BAT-0001", {
        "ORIGINAL_ID": "IMM-01",
        "LABEL_SOURCE": "SOURCE_TEXT_IMM",
        "BUILDING_FACE_EVIDENCE": "POLYGONIZED_SOURCE_BOUNDARY",
        "BUILDING_FOOTPRINT_WKT": "POLYGON ((0 0,1 0,1 1,0 1,0 0))",
    })
    classify_multidimensional([imb], load_classification_contract(CONTRACT))
    assert imb.fixed_props["TYPE_BATIMENT"] == "IMMEUBLE"
    assert imb.fixed_props["BUILDING_TYPE_STATUS"] == "STANDARDIZED"
    assert "TYPE_CLIENT" not in imb.fixed_props
    assert "RACCORDEMENT" not in imb.fixed_props
    assert "NB_LOC_TOTAL" not in imb.fixed_props


def test_cable_keeps_topology_role_and_source_capacity_as_separate_dimensions():
    cable = _feature("CABLE", "CTR-AGA-ALB-TR2-0001", {
        "TYPE_CABLE": "TRANSPORT", "CAPACITE": 144,
        "CAPACITY_SOURCE": "CAD_LAYER",
        "ORIGINE": "AGA-ALB-TR2", "EXTREMITE": "BPE-AGA-ALB-TR2-01",
        "DIRECTION_EVIDENCE": "BFS_FROM_UNIQUE_SITE_ROOT",
    })
    classify_multidimensional([cable], load_classification_contract(CONTRACT))
    assert cable.fixed_props["CABLE_ROLE_STATUS"] == "DERIVED"
    assert cable.fixed_props["CAPACITY_STATUS"] == "SOURCE"
    assert "MODE_POSE" not in cable.fixed_props


def test_confirmed_aga_carrier_does_not_become_underground_or_a_facility_type():
    infra = _feature("INFRASTRUCTURE", "INF-AGA-ALB-TR2-0001", {
        "ENCLOSURE_EVIDENCE": "AGA_CONFIRMED_ENCASEMENT_20260822",
        "SEMANTIC_STATUS": "DERIVED_CONFIRMED_ENCASEMENT",
        "DERIVATION_RULE_VERSION": "AGA-INF-CARRIER-v2",
        "SOURCE_CABLE_HANDLES": '["C1"]',
    })
    classify_multidimensional([infra], load_classification_contract(CONTRACT))
    assert infra.fixed_props["FACILITY_ROLE"] == "CARRIER"
    assert infra.fixed_props["DERIVATION_TYPE"] == "CABLE_CENTERLINE_CARRIER"
    assert infra.fixed_props["FACILITY_ROLE_STATUS"] == "DERIVED"
    assert "TYPE" not in infra.fixed_props
    assert "TYPE_LOG" not in infra.fixed_props
    assert "INSTALL_ENV" not in infra.fixed_props


def test_confirmed_aga_zpm_records_boundary_review_and_expected_handles():
    zpm = _feature("ZPM", "AGA-ALB-TR2", {
        "TYPE": "ZPM", "REF_SRO": "AGA-ALB-TR2",
        "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
        "LABEL_SOURCE": "PHYSICAL_BOUNDARY_QUADRILATERAL",
        "SOURCE_HANDLE": "10071200,10071201,100711FF,100711FE",
    })
    classify_multidimensional([zpm], load_classification_contract(CONTRACT))
    assert zpm.fixed_props["BOUNDARY_STATUS"] == "GIS_VERIFIED"
    assert zpm.fixed_props["BOUNDARY_SOURCE_HANDLE_STATUS"] == "COMPLETE"
    assert "NB_PRISES" not in zpm.fixed_props
    assert "REF_NRO" not in zpm.fixed_props


def test_empty_ptech_and_znro_remain_empty_and_identity_geometry_are_unchanged():
    cable = _feature("CABLE", "CDI-AGA-ALB-TR2-0001", {
        "TYPE_CABLE": "DISTRIBUTION", "CAPACITE": 48,
        "CAPACITY_SOURCE": "CAD_LAYER", "ORIGINE": "BPE-X", "EXTREMITE": "PBO-X",
        "DIRECTION_EVIDENCE": "BFS_FROM_UNIQUE_SITE_ROOT",
    })
    before = (cable.fixed_props["CODE"], cable.geometry.wkb_hex)
    report = classify_multidimensional([cable], load_classification_contract(CONTRACT))
    assert report["layers"]["PTECH"]["objects"] == 0
    assert report["layers"]["ZNRO"]["objects"] == 0
    assert (cable.fixed_props["CODE"], cable.geometry.wkb_hex) == before
