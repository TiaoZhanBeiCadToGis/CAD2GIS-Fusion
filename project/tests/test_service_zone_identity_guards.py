from copy import deepcopy

from shapely.geometry import Point, box

from cad2gis.field_evidence import backfill_audited_strict_field_evidence, evidence_for
from cad2gis.project_profile import (
    CodeRule, ConstantRule, ManifestRecord, OverrideRule, ProjectProfile,
    apply_project_profile, stable_feature_key,
)
from fusion_test_helpers import feature


def service_zone(layer="ZPM", **props):
    return feature(layer, "RANGE", box(0, 0, 10, 10), {
        "ZONE_GENERATION_RULE": "SOURCE_SERVICE_ZONE_DELIVERY_V1",
        "BOUNDARY_ROLE": "FAT_SERVICE_AREA" if layer == "ZPM" else "DERIVED_SERVICE_AGGREGATION",
        "GEOMETRY_ROLE": "SOURCE_BOUNDARY" if layer == "ZPM" else "DERIVED_SERVICE_ENVELOPE",
        "SOURCE_HANDLE": "RAW-AREA", **props,
    })


def profile():
    return ProjectProfile(source_path="rules.xlsx", code_rules=[
        CodeRule("ZONE-SEQ", "ZPM", "", "", "PM", "TEST", 3, 1, "{PREFIX}-{PROJECT_SEGMENT}-{SEQ}"),
    ], constants=[ConstantRule("NRO", "ZPM", "REF_NRO", "NRO-TEST"),
                  ConstantRule("PM", "ZPM", "REF_PM", "PM-TEST"),
                  ConstantRule("PLATE", "ZPM", "REF_PLAQUE", "PLATE-TEST")])


def test_service_ranges_do_not_receive_profile_identity_or_stale_manifest_code():
    zone = service_zone()
    key = stable_feature_key(zone)
    old = ManifestRecord(key, "", "ZPM", "RAW-AREA", "PM-FROZEN", "OLD", 3)
    manifest, report = apply_project_profile([zone], profile(), {key: old}, None)
    assert manifest == []
    assert not zone.fixed_props.get("CODE")
    assert not any(zone.fixed_props.get(x) for x in ("REF_PM", "REF_SRO", "REF_NRO", "REF_PLAQUE"))
    assert zone.fixed_props["CODE_CANDIDATE"].startswith("ZPM-CAND-")


def test_explicit_object_manual_identity_is_preserved_without_extra_identity_defaults():
    zone = service_zone()
    p = profile()
    p.overrides = [OverrideRule("RAW-AREA", "ZPM", "CODE", "FAT-RANGE-12")]
    manifest, _ = apply_project_profile([zone], p, {}, None)
    assert manifest[0].code == "FAT-RANGE-12"
    assert zone.fixed_props["CODE"] == "FAT-RANGE-12"
    assert not zone.fixed_props.get("REF_NRO")


def test_real_pm_zone_profile_assignment_is_unchanged():
    zone = feature("ZPM", "REAL", box(0, 0, 10, 10), {"SEMANTIC_STATUS": "SOURCE_CONFIRMED"})
    manifest, _ = apply_project_profile([zone], profile(), {}, None)
    assert manifest[0].code == "PM-TEST-001"
    assert zone.fixed_props["REF_NRO"] == "NRO-TEST"


def test_matching_service_range_code_cannot_become_pm_nro_evidence():
    from cad2gis.evidence_inference_enrichment import enrich_evidence_inferred_fields
    from cad2gis.zone_relationship_enrichment import enrich_zone_relationships
    zone = service_zone(CODE="FDT-01")
    site = feature("SITE", "ROOT", Point(1, 1), {"CODE": "FDT-01", "TYPE": "FDT"})
    box1 = feature("BOITE", "B", Point(2, 2), {"CODE": "B1", "REF_PM": "FDT-01"})
    items = [zone, site, box1]
    enrich_evidence_inferred_fields(items, {"decision_source": "APPROVED_PROFILE", "zones": {"identity": {
        "plate_code": "TEST", "nro_code_template": "NRO-{plate_code}", "match_pm_site_by_code": True,
    }}})
    assert not any(zone.fixed_props.get(x) for x in ("REF_PM", "REF_SRO", "REF_NRO", "REF_PLAQUE"))
    # Even stale values on a marked range cannot be used as PM identity evidence.
    zone.fixed_props.update(REF_PM="FDT-01", REF_NRO="STALE-NRO", REF_PLAQUE="STALE-PLATE")
    original = deepcopy(zone.fixed_props)
    enrich_zone_relationships(items, {"enabled": True, "decision_source": "APPROVED_PROFILE",
                                     "single_nro_fallback": True, "single_pm_fallback": True})
    assert not site.fixed_props.get("REF_NRO")
    assert not box1.fixed_props.get("REF_NRO")
    assert zone.fixed_props == original


def test_rooted_finalizer_does_not_standardize_service_ranges_to_project_pm():
    from cad2gis.rooted_network_delivery import _standardize_device_codes, _fill_references
    zone = service_zone()
    _standardize_device_codes([zone], "PROJECT-A")
    _fill_references([zone], {}, "PROJECT-A", .05)
    assert not zone.fixed_props.get("CODE")
    assert not zone.fixed_props.get("REF_SRO")


def test_source_marker_alone_cannot_launder_range_stable_key_as_source_strict_code():
    zone = service_zone(CODE="PM-INVENTED", CODE_SOURCE="HANDLE_BOUND_STABLE_SEQUENCE")
    backfill_audited_strict_field_evidence([zone])
    assert evidence_for(zone, "CODE") is None


def test_legacy_whole_drawing_service_count_is_not_copied_into_every_fat_range():
    from cad2gis.evidence_inference_enrichment import enrich_evidence_inferred_fields
    zone = service_zone()
    home = feature("IMB", "I", Point(1, 1), {"CODE": "I1", "BPE_CODE": "B1",
        "SERVICE_RELATION_STATUS": "UNIQUE_CANDIDATE", "NB_LOC_RES": 1})
    boite = feature("BOITE", "B", Point(1, 1), {"CODE": "B1"})
    enrich_evidence_inferred_fields([zone, home, boite], {"decision_source": "APPROVED_PROFILE",
        "zones": {"count_service_points": True, "count_scope": "DRAWING_SERVICE_SET"}})
    assert not zone.fixed_props.get("NB_PRISES")
