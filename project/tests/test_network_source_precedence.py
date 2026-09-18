import json

import pytest
from shapely.geometry import LineString, Point

from cad2gis.field_evidence import FieldEvidence, attach_field_evidence, evidence_for
from cad2gis.network_postprocessor import link_boites_to_pole_supports, normalize_telecom_identifiers
from cad2gis.multi_root_cable_delivery import _apply_reviewed_fibre_module, finalize_multi_root_cable_fields
from fusion_test_helpers import feature


def _source(obj, field, value, level="SOURCE_STRICT"):
    obj.fixed_props[field] = value
    attach_field_evidence(obj, FieldEvidence(field, value, level, "SOURCE",
                          "BLOCK_ATTRIBUTE", (obj.handle,), 1., "OBJECT"))
    return evidence_for(obj, field)


def test_fat_colocation_alone_cannot_invent_capacity_or_mount():
    fat = feature("BOITE", "fat", Point(0, 0), {"TYPE": "FAT"})
    link_boites_to_pole_supports([fat], require_fat_pole_colocation=True)
    assert "CAPACITE" not in fat.fixed_props
    assert "MODE_POSE" not in fat.fixed_props


@pytest.mark.parametrize("ledger", [True, False])
@pytest.mark.parametrize("capacity_source", ["BLOCK_ATTRIBUTE", "BLOCK_ATTRIBUTE_TAG", "BLOCK_ATTRIBUTE_VALUE"])
def test_explicit_reviewed_fat_defaults_preserve_strong_source(ledger, capacity_source):
    fat = feature("BOITE", "fat", Point(0, 0), {"TYPE": "FAT", "CAPACITE": 32,
                  "CAPACITY_SOURCE": capacity_source, "MODE_POSE": "SOUTERRAIN",
                  "MODE_POSE_SOURCE": "OBJECT_OWNED_TEXT"})
    if ledger:
        old = _source(fat, "CAPACITE", 32)
    link_boites_to_pole_supports([fat], require_fat_pole_colocation=True,
        reviewed_fat_defaults={"CAPACITE": 16, "MODE_POSE": "APPUI", "decision_source": "REVIEW"})
    assert fat.fixed_props["CAPACITE"] == 32
    assert fat.fixed_props["MODE_POSE"] == "SOUTERRAIN"
    assert {r["field"] for r in json.loads(fat.fixed_props["PROFILE_CONFLICTS_JSON"])} == {"CAPACITE", "MODE_POSE"}
    if ledger:
        assert evidence_for(fat, "CAPACITE") == old


@pytest.mark.parametrize("kind", ["BPE", "FDT"])
def test_identifier_cleanup_keeps_non_pattern_source_codes(kind):
    obj = feature("BOITE", "box", Point(0, 0), {"TYPE": kind})
    old = _source(obj, "CODE", "SOURCE-BOX-003")
    normalize_telecom_identifiers([obj], [], "")
    assert obj.fixed_props["CODE"] == "SOURCE-BOX-003"
    assert evidence_for(obj, "CODE") == old


def test_generated_pattern_code_cannot_replace_source_code():
    obj = feature("BOITE", "box", Point(0, 0), {"TYPE": "PBO", "ORIGINAL_ID": "PB242"})
    old = _source(obj, "CODE", "SOURCE-BOX-003")
    normalize_telecom_identifiers([obj], [], "PROJECT")
    assert obj.fixed_props["CODE"] == "SOURCE-BOX-003"
    assert evidence_for(obj, "CODE") == old


def test_rooted_finalizer_keeps_human_code_and_source_capacity_ledger():
    cable = feature("CABLE", "cable", LineString([(0, 0), (10, 0)]),
        {"ASSEMBLY_RULE_ID": "DEVICE_TO_DEVICE_PATH_V1", "ENDPOINT_A_HANDLE": "root", "ENDPOINT_B_HANDLE": "box"})
    old_code = _source(cable, "CODE", "HUMAN-CABLE-7", "HUMAN_CONFIRMED")
    old_capacity = _source(cable, "CAPACITE", 48)
    root = feature("SITE", "root", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    box = feature("BOITE", "box", Point(10, 0), {"CODE": "FAT-02", "TYPE": "FAT"})
    finalize_multi_root_cable_fields([root, box, cable], {"strategy": "multi_root_downstream_code",
        "project_code": "PROJECT", "root_bindings": {"TREE": "FDT-01"}, "role_prefixes": {"DISTRIBUTION": "CDI"}})
    assert cable.fixed_props["CODE"] == "HUMAN-CABLE-7"
    assert evidence_for(cable, "CODE") == old_code
    assert evidence_for(cable, "CAPACITE") == old_capacity


def test_reviewed_module_keeps_source_materials_transaction_and_ledger():
    cable = feature("CABLE", "material", LineString([(0, 0), (1, 0)]), {"CAPACITE": 48})
    old_module = _source(cable, "MODULO", 6)
    old_tubes = _source(cable, "TUBE_COUNT", 8)
    _apply_reviewed_fibre_module(cable, {"fibre_module_size": 12, "fibre_module_decision_source": "PROJECT_REVIEW"})
    assert (cable.fixed_props["MODULO"], cable.fixed_props["TUBE_COUNT"]) == (6, 8)
    assert evidence_for(cable, "MODULO") == old_module
    assert evidence_for(cable, "TUBE_COUNT") == old_tubes


@pytest.mark.parametrize("root_code", ["FDT-01", "UNKNOWN"])
def test_root_binding_cannot_erase_source_code_or_replace_source_endpoint(root_code):
    cable = feature("CABLE", "cable", LineString([(0, 0), (10, 0)]),
        {"ASSEMBLY_RULE_ID": "DEVICE_TO_DEVICE_PATH_V1", "ENDPOINT_A_HANDLE": "root", "ENDPOINT_B_HANDLE": "box"})
    old_code = _source(cable, "CODE", "SOURCE-CABLE")
    old_endpoint = _source(cable, "ORIGINE", "SOURCE-ROOT")
    root = feature("SITE", "root", Point(0, 0), {"CODE": "FDT-01", "TYPE": "FDT"})
    box = feature("BOITE", "box", Point(10, 0), {"CODE": "FAT-02", "TYPE": "FAT"})
    result = finalize_multi_root_cable_fields([root, box, cable], {"strategy": "multi_root_downstream_code",
        "project_code": "PROJECT", "root_bindings": {"TREE": root_code}, "role_prefixes": {"DISTRIBUTION": "CDI"}})
    assert cable.fixed_props["CODE"] == "SOURCE-CABLE"
    assert cable.fixed_props["ORIGINE"] == "SOURCE-ROOT"
    assert evidence_for(cable, "CODE") == old_code
    assert evidence_for(cable, "ORIGINE") == old_endpoint
    assert result["assigned_assets"] == 0
