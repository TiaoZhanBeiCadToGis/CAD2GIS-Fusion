from shapely.geometry import Point, Polygon

import cad2gis.pipeline as pipeline_module
from cad2gis.config import AppConfig
from cad2gis.context import PipelineContext
from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.pipeline import Pipeline


def test_network_finalize_records_homepass_service_strategy_result():
    config = AppConfig().load()
    settings = dict(config.get("telecom_delivery", {}) or {})
    settings.update({
        "service_resolution_strategy": "homepass_fat_area",
        "homepass_annotation_layers": ["Home Number"],
        "homepass_area_layers": ["FAT AREA FDT 1"],
        "homepass_service_boite_types": ["FAT"],
        "homepass_area_boite_tolerance": 0.5,
        "homepass_code_prefix": "IDN-TST-BAT",
        "promote_validated_service_zones": False,
        "complete_zone_pair": False,
        "assign_internal_zone_region_codes": False,
    })
    config._raw["telecom_delivery"] = settings
    pipeline = Pipeline(config)
    area = CADPrimitive(
        handle="AREA-1",
        entity_type="HATCH",
        layer="FAT AREA FDT 1",
        geometry=Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]),
        is_closed=True,
        source_file="sample.dxf",
    )
    home = CADPrimitive(
        handle="HOME-1",
        entity_type="TEXT",
        layer="Home Number",
        geometry=Point(2, 2),
        text_content="1",
        source_file="sample.dxf",
    )
    fat = GISFeature(
        handle="FAT-1",
        feature_type="BOITE",
        standard_code="4103011",
        geometry=Point(5, 5),
        layer="BOITE",
        source_file="sample.dxf",
        confidence=1.0,
        category_type="thing",
        source_crs=3857,
        fixed_props={
            "CODE": "FAT-1",
            "CODE_SOURCE": "SOURCE",
            "CODE_STATUS": "CONFIRMED",
            "TYPE": "FAT",
            "SOURCE_HANDLE": "FAT-1",
        },
    )
    ctx = PipelineContext(
        input_path="sample.dxf",
        primitives=[area],
        cleaned_primitives=[area],
        annotations=[home],
        gis_features=[fat],
        source_epsg=3857,
    )
    ctx.stats["drawing_profile"] = "generic"

    pipeline._stage3f_network_finalize(ctx)

    result = ctx.stats["telecom_delivery"]["service_relationships"]
    imbs = [item for item in ctx.gis_features if item.standard_code == "4101011"]
    assert result["selected"] == "homepass_fat_area"
    assert result["added"] == 1
    assert len(imbs) == 1
    assert imbs[0].fixed_props.get("BPE_CODE") == "FAT-1", {
        "service_result": result,
        "imb_props": imbs[0].fixed_props,
        "fat_props": fat.fixed_props,
        "fat_wkt": fat.geometry.wkt,
    }
    assert ctx.stats["drawing_profile"] == "generic"
    assert ctx.stats["capabilities"]["delivery"]
    assert ctx.stats["capabilities"]["merged"]
    assert ctx.stats["strategy_plan"]["service_strategy"] == "conservative"
    assert ctx.stats["strategy_shadow_comparison"] == {
        "actual": "homepass_fat_area",
        "planned": "conservative",
        "match": False,
        "enforced": False,
        "legacy_requested": "homepass_fat_area",
        "post_execution_plan": "conservative",
    }


def test_service_resolution_runs_after_boite_support_colocation(monkeypatch):
    config = AppConfig().load()
    config._raw["capability_planning"]["execute_plan"] = True
    pipeline = Pipeline(config)
    ctx = PipelineContext(
        input_path="sample.dxf",
        primitives=[],
        cleaned_primitives=[],
        annotations=[],
        gis_features=[],
        source_epsg=3857,
    )
    ctx.stats["drawing_profile"] = "generic"
    calls = []

    def fake_support(*args, **kwargs):
        calls.append("support_colocation")
        return {"linked": 0}

    def fake_service(*args, **kwargs):
        calls.append("service_resolution")
        assert kwargs["strategy_plan"].service_strategy == "conservative"
        return {
            "selected": "conservative",
            "strategy": {
                "legacy_selected": "homepass_fat_area",
                "executed_selected": "conservative",
            },
            "homepass": {"matched_homepasses": 0},
            "building": {"matched_labels": 0},
            "added": 0,
            "review": 0,
            "deduplicated_imbs": 0,
        }

    monkeypatch.setattr(
        pipeline_module, "link_boites_to_pole_supports", fake_support,
    )
    monkeypatch.setattr(
        pipeline_module, "resolve_service_relationships", fake_service,
    )

    pipeline._stage3f_network_finalize(ctx)

    assert calls == ["support_colocation", "service_resolution"]
    assert ctx.stats["strategy_shadow_comparison"] == {
        "actual": "conservative",
        "planned": "conservative",
        "match": True,
        "enforced": False,
        "legacy_requested": "homepass_fat_area",
        "post_execution_plan": "conservative",
    }


def test_network_finalize_routes_cleaned_primitives_to_building_resolver(monkeypatch):
    config = AppConfig().load()
    pipeline = Pipeline(config)
    raw = CADPrimitive(
        handle="RAW-OUTLINE",
        entity_type="LINE",
        layer="outline",
        geometry=Point(0, 0),
        source_file="sample.dxf",
    )
    cleaned = CADPrimitive(
        handle="CLEANED-OUTLINE",
        entity_type="LINE",
        layer="outline",
        geometry=Point(1, 1),
        source_file="sample.dxf",
    )
    ctx = PipelineContext(
        input_path="sample.dxf",
        primitives=[raw],
        cleaned_primitives=[cleaned],
        annotations=[],
        gis_features=[],
        source_epsg=26192,
    )
    captured = {}

    def fake_service(*args, **kwargs):
        captured["raw"] = args[2]
        captured["building"] = kwargs.get("building_primitives")
        return {
            "selected": "conservative",
            "homepass": {"matched_homepasses": 0},
            "building": {"matched_labels": 0},
            "added": 0,
            "review": 0,
            "deduplicated_imbs": 0,
        }

    monkeypatch.setattr(
        pipeline_module, "resolve_service_relationships", fake_service,
    )

    pipeline._stage3f_network_finalize(ctx)

    assert captured["raw"] == [raw]
    assert captured["building"] == [cleaned]
