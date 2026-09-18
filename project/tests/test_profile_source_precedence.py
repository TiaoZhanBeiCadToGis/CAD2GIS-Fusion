"""Configuration must not displace accepted object-level source evidence."""
import json

import pytest
from shapely.geometry import LineString, Point

from cad2gis.delivery_overrides import apply_delivery_class_overrides
from cad2gis.field_evidence import FieldEvidence, attach_field_evidence, evidence_for
from cad2gis.models import GISFeature
from cad2gis.project_profile import OverrideRule, ProjectProfile, ValueMap, apply_project_profile


def _feature(layer="BOITE"):
    return GISFeature(handle="A1", layer=layer, feature_type=layer,
                      standard_code="4103011" if layer == "BOITE" else "4203011",
                      source_file="source.dxf", geometry=Point(0, 0) if layer == "BOITE"
                      else LineString([(0, 0), (1, 0)]), fixed_props={"SOURCE_HANDLE": "A1"})


def _evidence(feature, field, value, level="SOURCE_STRICT"):
    feature.fixed_props[field] = value
    attach_field_evidence(feature, FieldEvidence(field, value, level, "BLOCK_ATTRIBUTE",
                          "owned_attribute", ("DWG_ENTITY:A1",), 1.0, "OBJECT"))


@pytest.mark.parametrize("mode", ["override", "value_map"])
@pytest.mark.parametrize("level", ["SOURCE_STRICT", "HUMAN_CONFIRMED"])
def test_workbook_conflicts_preserve_accepted_source(mode, level):
    feature = _feature()
    _evidence(feature, "FABRIQUANT", "SourceVendor", level)
    profile = ProjectProfile("rules.xlsx")
    if mode == "override":
        profile.overrides = [OverrideRule("A1", "BOITE", "FABRIQUANT", "OtherVendor")]
    else:
        profile.value_maps = [ValueMap("BOITE", "FABRIQUANT", "SourceVendor", "OtherVendor")]
    _, report = apply_project_profile([feature], profile, {}, None)
    assert feature.fixed_props["FABRIQUANT"] == "SourceVendor"
    assert evidence_for(feature, "FABRIQUANT").value == "SourceVendor"
    assert any(event.get("decision_status") == "CONFLICT" and
               event.get("proposed_value") == "OtherVendor" for event in report["events"])


SLING = {"SLING_WIRE": {"from_layer": "CABLE", "target_layer": "INFRASTRUCTURE",
         "target_standard_code": "4204011", "target_type": "AERIEN",
         "topology_role": "PHYSICAL_SUPPORT"}}


def test_class_override_preserves_explicit_optical_capacity_and_records_conflict():
    feature = _feature("CABLE")
    feature.fixed_props["TYPE_CABLE"] = "SLING_WIRE"
    _evidence(feature, "CAPACITE", 48)
    report = apply_delivery_class_overrides([feature], SLING)
    assert feature.standard_code == "4203011"
    assert feature.fixed_props["CAPACITE"] == 48
    assert report["matched"] == 0
    assert report["conflicts"][0]["field"] == "CAPACITE"
    assert json.loads(feature.fixed_props["PROFILE_CONFLICTS_JSON"])[0]["retained_value"] == 48


def test_class_override_can_correct_inferred_legend_optical_fields():
    feature = _feature("CABLE")
    feature.fixed_props["TYPE_CABLE"] = "SLING_WIRE"
    _evidence(feature, "CAPACITE", 48, "RULE_INFERRED")
    report = apply_delivery_class_overrides([feature], SLING)
    assert feature.standard_code == "4204011"
    assert "CAPACITE" not in feature.fixed_props
    assert report["matched"] == 1


@pytest.mark.parametrize("source_kind", ["raw_attribute", "classification_marker"])
def test_class_override_preserves_structured_class_before_ledger_migration(source_kind):
    feature = _feature("CABLE")
    feature.fixed_props["TYPE_CABLE"] = "SLING_WIRE"
    if source_kind == "raw_attribute":
        feature.block_attrs_json = json.dumps({"STANDARD_CODE": "4203011"})
    else:
        feature.fixed_props["CLASSIFICATION_SOURCE"] = "BLOCK_ATTRIBUTE"
    report = apply_delivery_class_overrides([feature], SLING)
    assert feature.standard_code == "4203011"
    assert report["conflicts"][0]["field"] == "STANDARD_CODE"


def test_raw_block_field_protects_value_without_prior_ledger_record():
    feature = _feature()
    feature.fixed_props["FABRIQUANT"] = "SourceVendor"
    feature.block_attrs_json = json.dumps({"FABRIQUANT": "SourceVendor"})
    profile = ProjectProfile("rules.xlsx", overrides=[OverrideRule("A1", "BOITE", "FABRIQUANT", "OtherVendor")])
    apply_project_profile([feature], profile, {}, None)
    assert feature.fixed_props["FABRIQUANT"] == "SourceVendor"


def test_legacy_object_owned_source_marker_protects_manual_override():
    feature = _feature()
    feature.fixed_props.update(FABRIQUANT="SourceVendor", FABRIQUANT_SOURCE="OBJECT_OWNED_TEXT")
    profile = ProjectProfile("rules.xlsx", overrides=[OverrideRule("A1", "BOITE", "FABRIQUANT", "OtherVendor")])
    apply_project_profile([feature], profile, {}, None)
    assert feature.fixed_props["FABRIQUANT"] == "SourceVendor"


def test_unprotected_manual_override_still_fills_and_corrects_inferred_values():
    feature = _feature()
    _evidence(feature, "FABRIQUANT", "Guess", "RULE_INFERRED")
    profile = ProjectProfile("rules.xlsx", overrides=[OverrideRule("A1", "BOITE", "FABRIQUANT", "Reviewed")])
    apply_project_profile([feature], profile, {}, None)
    assert feature.fixed_props["FABRIQUANT"] == "Reviewed"
