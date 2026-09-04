# -*- coding: utf-8 -*-
"""Drawing-local legend semantics must remain evidence based."""

from cad2gis.drawing_semantics import (
    CABLE_LEGEND_LABELS,
    TARGET_CODE_BY_LAYER,
    map_legend_text,
    parse_cable_specification,
)


def test_parses_indonesia_core_and_tube_notation():
    spec = parse_cable_specification("FIBER 48C/4T")
    assert spec is not None
    assert (spec.capacity, spec.tube_count, spec.notation) == (48, 4, "C/T")


def test_parses_indonesia_cad_layer_underscore_notation():
    main = parse_cable_specification(
        "GRT.100.0X01 - MAINFEEDER CABLE (FO 288C_24T) - AE"
    )
    branch = parse_cable_specification("Cable Line A (FO Cable 24C_2T) - AE")
    assert main is not None and (main.capacity, main.tube_count) == (288, 24)
    assert branch is not None and (branch.capacity, branch.tube_count) == (24, 2)


def test_parses_morocco_fo_notation_without_inventing_tubes():
    spec = parse_cable_specification("Micro Cable 144FO")
    assert spec is not None
    assert (spec.capacity, spec.tube_count, spec.notation) == (144, None, "FO")


def test_drawing_declared_non_optical_rows_stay_in_cable_family():
    sling = map_legend_text("SLING WIRE")
    route = map_legend_text("FEEDER CABLE ROUTE")
    drop = map_legend_text("DROP DUCT")
    assert sling.target_layer == "CABLE"
    assert sling.attributes["TOPOLOGY_ROLE"] == "NON_OPTICAL_SUPPORT"
    assert route.target_layer == drop.target_layer == "CABLE"
    assert route.attributes["TOPOLOGY_ROLE"] == "NON_OPTICAL_ROUTE"
    assert "CAPACITE" not in route.attributes


def test_sling_wire_legend_label_has_no_parenthetical_suffix():
    assert CABLE_LEGEND_LABELS["SLING_WIRE"] == "Sling Wire"
    assert "(" not in CABLE_LEGEND_LABELS["SLING_WIRE"]


def test_capacity_unknown_cable_rows_stay_cable_not_infrastructure():
    existing = map_legend_text("Cable Existing")
    loose = map_legend_text("Loose Cable")
    assert existing.target_layer == loose.target_layer == "CABLE"
    assert existing.attributes["CAPACITY_STATUS"] == "NOT_EXPLICIT_IN_LEGEND"
    assert "CAPACITE" not in loose.attributes


def test_existing_legend_labels_map_to_deployed_with_raw_status_evidence():
    cases = (
        ("Manhole Existing", "PTECH", "CHAMBER"),
        ("Cable Existing", "CABLE", "EXISTING_FIBER"),
        ("GC Existing", "INFRASTRUCTURE", "CARRIER"),
    )
    for label, target_layer, subtype in cases:
        mapping = map_legend_text(label)
        assert (mapping.target_layer, mapping.subtype) == (target_layer, subtype)
        assert mapping.attributes["STATUT"] == "DEPLOYE"
        assert mapping.attributes["SOURCE_STATUS_LABEL"] == "Existing"
        assert mapping.attributes["STATUS_SOURCE"] == "LEGEND_EXPLICIT_STATUS"


def test_blockage_is_condition_not_deployment_status():
    mapping = map_legend_text("Blockage")
    assert (mapping.target_layer, mapping.subtype) == ("INFRASTRUCTURE", "CARRIER")
    assert mapping.attributes["CONDITION_STATUS"] == "BLOCKED"
    assert mapping.attributes["COMMENT"] == "BLOCKAGE"
    assert "STATUT" not in mapping.attributes


def test_manhole_inwi_preserves_operator_label_without_inventing_ownership():
    mapping = map_legend_text("Manhole INWI")
    assert (mapping.target_layer, mapping.subtype) == ("PTECH", "CHAMBER")
    assert mapping.attributes["OPERATOR_LABEL"] == "INWI"
    assert "PROPRIETAIRE" not in mapping.attributes
    assert "GESTIONNAIRE" not in mapping.attributes
    assert "STATUT" not in mapping.attributes


def test_indonesia_support_and_reference_rows_are_not_optical_edges():
    guy = map_legend_text("SIDEWALK GUY / DOWN GUY")
    pipe = map_legend_text("Steel Pipe 3ml")
    coil = map_legend_text("FIGURE EIGHT / FIBER SPARE COIL")
    assert guy.target_layer == pipe.target_layer == "INFRASTRUCTURE"
    assert guy.attributes["TOPOLOGY_ROLE"] == "NON_ROUTING_SUPPORT"
    assert coil.target_layer == ""
    assert coil.attributes["DELIVERY_ROLE"] == "EVIDENCE_ONLY"


def test_legend_devices_map_to_clean_business_layers():
    assert map_legend_text("FIBER DISTRIBUTION TERMINAL (GROUND)").target_layer == "BOITE"
    assert map_legend_text("ONT-MDU (BUILDING) OPTICAL NETWORK TERMINAL").target_layer == "IMB"
    assert map_legend_text("NEW POLE 7m 4in").target_layer == "PTECH"
    assert map_legend_text("HUB / CENTRAL OFFICE").target_layer == "SITE"
    assert map_legend_text("RUMAH KABEL TELKOM").subtype == "CABLE_HOUSE"


def test_zone_codes_match_the_repository_eight_layer_contract():
    assert TARGET_CODE_BY_LAYER["ZPM"] == "4304011"
    assert TARGET_CODE_BY_LAYER["ZNRO"] == "4305011"
