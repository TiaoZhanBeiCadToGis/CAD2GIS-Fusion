from types import SimpleNamespace

from shapely.geometry import box

from cad2gis.models import CADPrimitive


def apply(ctx, settings, relationships=None):
    import cad2gis.service_zone_delivery as module
    assert hasattr(module, "apply_service_zone_delivery_policy"), "Pipeline adapter is not implemented"
    return module.apply_service_zone_delivery_policy(ctx, settings, relationships or resolved())


def resolved():
    return {"selected": "homepass_fat_area", "strategy": {"evidence": {
        "homepass_annotations": 2, "fat_area_primitives": 2, "fat_boites": 2}},
        "homepass": {"matched_homepasses": 2, "service_areas": 2, "service_boites": 2, "status": "resolved"}}


def context(detection=None):
    sources = [CADPrimitive(handle="A", entity_type="LWPOLYLINE", layer="FAT AREA",
        geometry=box(0, 0, 10, 10)), CADPrimitive(handle="B", entity_type="LWPOLYLINE", layer="FAT AREA",
        geometry=box(14, 0, 24, 10))]
    return SimpleNamespace(primitives=sources, cleaned_primitives=[], gis_features=[],
        source_epsg=3857, input_path="original.dwg", stats={"source_evidence_sha256": "a" * 64,
        "crs_detection": detection or {}})


def settings(**policy):
    return {"homepass_area_layers": ["FAT AREA"],
            "service_zone_delivery_policy": {"enabled": True, **policy}}


def test_policy_default_off_preserves_legacy_pipeline_and_golden_meaning():
    ctx = context({"insunits": 6})
    report = apply(ctx, {"homepass_area_layers": ["FAT AREA"]})
    assert report["status"] == "POLICY_DISABLED"
    assert ctx.gis_features == []


def test_geodata_unit_wins_and_conflicting_profile_header_units_are_recorded():
    ctx = context({"insunits": 4, "embedded_geodata": {"present": True, "horizontal_unit_scale": 1.0}})
    report = apply(ctx, settings(native_unit_evidence={"scale_to_metre": .3048,
        "source_refs": ["SOURCE_UNIT_NOTE:U1"], "decision_status": "HUMAN_CONFIRMED"}))
    assert report["native_unit_to_metre"] == 1.0
    assert report["unit_resolution"]["selected_source"] == "DXF_GEODATA:horizontal_unit_scale"
    assert len(report["unit_resolution"]["conflicts"]) == 2
    assert report["source_zpm_added"] == 2 and report["derived_znro_added"] == 1
    assert ctx.stats["service_zone_delivery"] is report


def test_evidenced_profile_scale_precedes_insunits_but_bare_number_does_not():
    ctx = context({"insunits": 4})
    report = apply(ctx, settings(native_unit_evidence={"scale_to_metre": 1.0,
        "source_refs": ["BLOCK_ATTRIBUTE:UNITS"], "decision_status": "SOURCE_CONFIRMED"}))
    assert report["native_unit_to_metre"] == 1.0
    assert report["unit_resolution"]["selected_source"] == "PROFILE_NATIVE_UNIT_EVIDENCE"
    bare = apply(context({"insunits": 4}), settings(native_unit_evidence={"scale_to_metre": 1.0}))
    assert bare["native_unit_to_metre"] == .001


def test_missing_unit_evidence_does_not_infer_scale_from_provisional_project_crs():
    report = apply(context(), settings())
    assert report["metric_gap_status"] == "UNVERIFIABLE_NATIVE_UNIT"
    assert report["derived_znro_added"] == 2


def test_partial_or_explicitly_forced_contract_cannot_enable_zone_generation():
    missing = resolved()
    missing["strategy"]["evidence"]["fat_boites"] = 0
    ctx = context({"insunits": 6})
    report = apply(ctx, settings(), missing)
    assert report["status"] == "SOURCE_SERVICE_CONTRACT_NOT_CONFIRMED"
    assert ctx.gis_features == []


def test_other_source_bound_unit_profile_cannot_supply_scale():
    report = apply(context({"insunits": 4}), settings(native_unit_evidence={
        "scale_to_metre": 1.0, "source_refs": ["PROFILE:UNITS"], "decision_status": "REVIEWED",
        "source_sha256": "b" * 64}))
    assert report["native_unit_to_metre"] == .001
    assert any(x["reason"] == "SOURCE_DIGEST_MISMATCH" for x in report["unit_resolution"]["rejected"])


def test_source_order_and_physical_witness_override_only_legacy_layer_flag():
    from copy import deepcopy
    ctx = context({'insunits': 6})
    for p in ctx.primitives:
        p.block_attrs = {'layout_role': 'DETAIL_LAYOUT', 'layout_detector': 'profile_layout_layer'}
    ctx.cleaned_primitives = [deepcopy(ctx.primitives[0]), deepcopy(ctx.primitives[0])]
    relation = resolved()
    relation['homepass']['accepted_assignments'] = [{'service_area_source_handle': 'A'}]
    report = apply(ctx, settings(), relation)
    assert report['source_zpm_added'] == 1
    assert report['withheld'][0]['handle'] == 'B'
    assert ctx.primitives[0].block_attrs['layout_role'] == 'DETAIL_LAYOUT'
    assert next(f for f in ctx.gis_features if f.feature_type == 'ZPM').fixed_props['SOURCE_HANDLE'] == 'A'


def test_real_paper_detail_and_legend_veto_survives_relationship_witness():
    ctx = context({'insunits': 6})
    ctx.primitives[0].block_attrs = {'layout_role': 'DETAIL_LAYOUT', 'layout_detector': 'paper_layout_viewport'}
    ctx.primitives[1].block_attrs = {'layout_role': 'LEGEND', 'layout_detector': 'profile_layout_layer'}
    relation = resolved()
    relation['homepass']['accepted_assignments'] = [{'service_area_source_handle': h} for h in ['A', 'B']]
    report = apply(ctx, settings(), relation)
    assert report['source_zpm_added'] == 0 and ctx.gis_features == []


def test_small_gap_range_with_source_premise_and_one_offset_fat_can_be_delivered():
    from shapely.geometry import LineString, Point
    from fusion_test_helpers import feature
    ctx = context({'insunits': 6})
    ctx.primitives = [CADPrimitive(handle='G', entity_type='LWPOLYLINE', layer='FAT AREA',
        geometry=LineString([(0, 0), (100, 0), (100, 100), (0, 100), (.07, .01)]),
        block_attrs={'layout_role': 'DETAIL_LAYOUT', 'layout_detector': 'profile_layout_layer'})]
    ctx.gis_features = [feature('IMB', 'HOME', Point(20, 20)), feature('BOITE', 'FAT', Point(-4.9, 50), {'TYPE': 'FAT'})]
    report = apply(ctx, settings(closure_gap_m=.25))
    assert report['source_zpm_added'] == 1
    assert 4.9 < report['physical_range_witnesses'][0]['unique_fat_distance_native'] < 5.0
    assert report['physical_range_witnesses'][0]['ownership_assigned'] is False
    assert not ctx.gis_features[0].fixed_props.get('BPE_CODE')
