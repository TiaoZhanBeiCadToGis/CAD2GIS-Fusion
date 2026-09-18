import json

import pytest
from shapely.geometry import LineString, Point, Polygon

from cad2gis.field_evidence import FieldEvidence, attach_field_evidence, evidence_for
from cad2gis.rooted_network_delivery import finalize_rooted_network_delivery
from fusion_test_helpers import feature


def _source(obj, field, value, level="SOURCE_STRICT"):
    obj.fixed_props[field] = value
    attach_field_evidence(obj, FieldEvidence(field, value, level, "SOURCE", "BLOCK_ATTRIBUTE",
                                           (obj.handle,), 1., "OBJECT"))
    return evidence_for(obj, field)


@pytest.mark.parametrize("layer", ["INFRASTRUCTURE", "SITE", "ZPM", "BOITE", "IMB"])
@pytest.mark.parametrize("level", ["SOURCE_STRICT", "HUMAN_CONFIRMED"])
def test_project_identity_keeps_source_code_and_ledger(layer, level):
    geometry = LineString([(0, 0), (1, 0)]) if layer == "INFRASTRUCTURE" else Point(0, 0)
    obj = feature(layer, "one", geometry)
    old = _source(obj, "CODE", "SOURCE-ASSET-432", level)
    report = finalize_rooted_network_delivery([obj], "PROJECT")
    assert obj.fixed_props["CODE"] == "SOURCE-ASSET-432"
    assert evidence_for(obj, "CODE") == old
    assert any(r["field"] == "CODE" for r in report["source_conflicts"])


@pytest.mark.parametrize("layer,field", [("SITE", "REF_NRO"), ("ZPM", "REF_SRO"),
    ("ZPM", "REF_PM"), ("BOITE", "REF_PM"), ("CABLE", "REF_NRO"), ("CABLE", "CODE_INFRA")])
def test_reference_cleanup_keeps_evidenced_values(layer, field):
    geometry = LineString([(0, 0), (1, 0)]) if layer == "CABLE" else Point(0, 0)
    obj = feature(layer, "one", geometry)
    old = _source(obj, field, "SOURCE-REFERENCE")
    finalize_rooted_network_delivery([obj], "PROJECT")
    assert obj.fixed_props[field] == "SOURCE-REFERENCE"
    assert evidence_for(obj, field) == old


def test_topology_conflict_does_not_reverse_geometry_or_write_other_endpoints():
    root = feature("SITE", "root", Point(0, 0), {"TYPE": "PM"})
    box = feature("BOITE", "box", Point(10, 0), {"CODE": "PB242", "TYPE": "PBO"})
    cable = feature("CABLE", "cable", LineString([(10, 0), (0, 0)]))
    old = _source(cable, "ORIGINE", "OTHER-SOURCE-ROOT")
    original = cable.geometry.wkb
    report = finalize_rooted_network_delivery([root, box, cable], "PROJECT")
    assert cable.fixed_props["ORIGINE"] == "OTHER-SOURCE-ROOT"
    assert "EXTREMITE" not in cable.fixed_props
    assert "CODE" not in cable.fixed_props
    assert cable.geometry.wkb == original
    assert evidence_for(cable, "ORIGINE") == old
    assert "cable" in report["unresolved_cables"]


def test_unresolved_direction_retains_source_cable_code_and_type():
    cable = feature("CABLE", "isolated", LineString([(0, 0), (1, 0)]))
    code = _source(cable, "CODE", "SOURCE-CABLE")
    kind = _source(cable, "TYPE_CABLE", "TRANSPORT")
    finalize_rooted_network_delivery([cable], "PROJECT")
    assert cable.fixed_props["CODE"] == "SOURCE-CABLE"
    assert cable.fixed_props["TYPE_CABLE"] == "TRANSPORT"
    assert evidence_for(cable, "CODE") == code
    assert evidence_for(cable, "TYPE_CABLE") == kind


def test_project_profile_middle_topology_pass_preserves_source_endpoint():
    from cad2gis.project_profile import apply_project_profile

    root = feature("SITE", "root", Point(0, 0), {
        "CODE": "FDT-SOURCE", "TYPE": "FDT", "ROOT_PROMOTION_RULE_ID": "FDT_IS_SITE",
    })
    box = feature("BOITE", "box", Point(10, 0), {"CODE": "PB242", "TYPE": "PBO"})
    cable = feature("CABLE", "cable", LineString([(0, 0), (10, 0)]))
    old = _source(cable, "ORIGINE", "OTHER-SOURCE-ROOT")
    original = cable.geometry.wkb
    apply_project_profile([root, box, cable], None, {}, None,
                          rooted_delivery_config={"project_code": "PROJECT"})
    assert cable.fixed_props["ORIGINE"] == "OTHER-SOURCE-ROOT"
    assert evidence_for(cable, "ORIGINE") == old
    assert cable.geometry.wkb == original


@pytest.mark.parametrize("layer,field", [
    ("CABLE", "ORIGINE"), ("CABLE", "EXTREMITE"), ("CABLE", "CODE_INFRA"),
    ("INFRASTRUCTURE", "ORIGINE"), ("INFRASTRUCTURE", "EXTREMITE"),
    ("BOITE", "CODE_PTC"), ("BOITE", "CABLE_AMONT"), ("IMB", "BPE_CODE"),
    ("PTECH", "NB_BOITIERS"),
])
def test_topology_reconciliation_keeps_strong_source_references(layer, field):
    from cad2gis.project_profile import _fill_topology

    line = LineString([(0, 0), (10, 0)])
    obj = feature(layer, "subject", line if layer in {"CABLE", "INFRASTRUCTURE"} else Point(0, 0),
                  {"CODE": "SOURCE-SUBJECT"})
    value = 7 if field == "NB_BOITIERS" else "UNRESOLVED-SOURCE-REFERENCE"
    old = _source(obj, field, value)
    carrier = feature("INFRASTRUCTURE", "carrier", line, {"CODE": "DERIVED-CARRIER"})
    _fill_topology([obj, carrier], [])
    assert obj.fixed_props[field] == value
    assert evidence_for(obj, field) == old
