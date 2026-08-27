# -*- coding: utf-8 -*-
"""test_pipeline_e2e.py — 端到端集成

样例输入：conftest.small_dxf（5 实体：2 POINT + 2 LWPOLYLINE + 1 TEXT）
期望输出：Pipeline.run → PipelineContext
  - gis_features 非空，映射率 > 0
  - 默认透传(无 reproject)：坐标保持输入原值(50万量级)；显式 target_epsg=4326 才转 WGS84
  - 输出文件存在
  - 不启用 LLM 也能跑通（纯规则路径）
"""

import os

from shapely.geometry import Point

from cad2gis.config import AppConfig
from cad2gis.context import PipelineContext
from cad2gis.models import GISFeature
from cad2gis.pipeline import Pipeline


def test_multidimensional_stage_is_morocco_only_and_preserves_identity_geometry():
    config = AppConfig().load()
    pipe = Pipeline(config, enable_llm=False)
    boite = GISFeature(
        handle="H-1", feature_type="BOITE", standard_code="4103011", ext_code=1,
        geometry=Point(1, 2), layer="BOITE", source_file="x.dxf",
        confidence=1.0, category_type="thing", instance_id="PBO-X-1",
        fixed_props={"CODE": "PBO-X-1", "TYPE": "PBO_IMMEUBLE"},
    )
    before_wkb = boite.geometry.wkb
    site = GISFeature(
        handle="S-1", feature_type="SITE", standard_code="4102011", ext_code=1,
        geometry=Point(0, 0), layer="SITE", source_file="x.dxf",
        confidence=1.0, category_type="thing", instance_id="AGA-ALB-TR2",
        fixed_props={
            "CODE": "AGA-ALB-TR2", "EQUIPMENT_TYPE": "FDT",
            "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
            "TOPOLOGY_EVIDENCE": "SOURCE_CABLE_PORTS_TOUCH_FDT_FOOTPRINT",
            "SITE_SOURCE_PORT_COUNT": 7,
            "SITE_SOURCE_FOOTPRINT_WKT": "POLYGON ((0 0,1 0,1 1,0 1,0 0))",
        },
    )
    ctx = PipelineContext(gis_features=[boite, site], stats={"drawing_profile": "morocco"})
    pipe._stage4c_multidimensional_classification(ctx)
    report = ctx.stats["multidimensional_classification"]
    assert report["rule_version"] == "TELECOM-MULTIDIM-2.0.0"
    assert report["layers"]["BOITE"]["normalized_mixed_values"] == 1
    assert report["layers"]["SITE"]["classified_root_sites"] == 1
    assert site.fixed_props["SITE_ROLE"] == "ROOT"
    assert boite.handle == "H-1" and boite.fixed_props["CODE"] == "PBO-X-1"
    assert boite.geometry.wkb == before_wkb

    indonesia = GISFeature(
        handle="ID-1", feature_type="BOITE", standard_code="4103011", ext_code=1,
        geometry=Point(3, 4), layer="BOITE", source_file="id.dxf",
        confidence=1.0, category_type="thing", instance_id="FAT-1",
        fixed_props={"CODE": "FAT-1", "TYPE": "PBO_IMMEUBLE"},
    )
    id_ctx = PipelineContext(gis_features=[indonesia], stats={"drawing_profile": "indonesia"})
    pipe._stage4c_multidimensional_classification(id_ctx)
    assert indonesia.fixed_props["TYPE"] == "PBO_IMMEUBLE"
    assert id_ctx.stats["multidimensional_classification"]["status"] == "DISABLED_NON_MOROCCO"


def test_layered_delivery_uses_resolved_project_basename(monkeypatch, tmp_path):
    config = AppConfig().load()
    pipe = Pipeline(config, enable_llm=False)
    ctx = PipelineContext(
        input_path="D:/drawings/AGA-Al Baraka TR2-含坐标系.dwg",
        output_format="gpkg",
        gis_features=[],
        stats={"delivery_basename": "AGA-ALB-TR2"},
    )
    captured = {}

    monkeypatch.setattr(
        "cad2gis.pipeline.write_output_by_layer",
        lambda *args, **kwargs: captured.update(kwargs),
    )
    monkeypatch.setattr(
        "cad2gis.pipeline.write_profile_artifacts",
        lambda *args, **kwargs: {},
    )

    pipe._stage5b_write(ctx, str(tmp_path))

    assert captured["base_name"] == "AGA-ALB-TR2"


class TestPipelineE2E:
    def test_run_produces_features_and_output(self, small_dxf, tmp_path):
        config = AppConfig().load()
        config._raw["source_epsg"] = 4547
        config._raw["target_epsg"] = 4326
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))

        assert len(ctx.gis_features) >= 1
        assert os.path.exists(ctx.output_path)
        assert ctx.health_report is not None
        assert ctx.health_report.mapping_rate > 0

    def test_reproject_when_explicitly_enabled(self, small_dxf, tmp_path):
        """显式指定 source+target 时坐标转 WGS84（reproject 为可选能力，默认透传不转）"""
        config = AppConfig().load()
        config._raw["source_epsg"] = 4547
        config._raw["target_epsg"] = 4326
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))

        pts = [f for f in ctx.gis_features if f.geometry.geom_type == "Point"]
        assert pts, "应有 Point 要素"
        # 源坐标 500100,3000000 → WGS84 ~114,27
        assert any(113 < f.geometry.x < 115 for f in pts)
        assert any(26 < f.geometry.y < 28 for f in pts)

    def test_no_target_epsg_keeps_source_coords(self, small_dxf, tmp_path):
        """target_epsg=None → 不转换，坐标保持源投影（透传）"""
        config = AppConfig().load()
        assert config.target_epsg is None
        assert config.source_epsg is None  # 默认透传，不声明 CRS
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))
        pts = [f for f in ctx.gis_features if f.geometry.geom_type == "Point"]
        assert any(f.geometry.x > 400000 for f in pts)  # 仍是大数

    def test_passthrough_no_crs_declared(self, small_dxf, tmp_path):
        """默认配置(source/target 均 None)透传：输出坐标=输入坐标，SOURCE_CRS 未声明"""
        config = AppConfig().load()
        assert config.source_epsg is None and config.target_epsg is None
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))
        # 坐标保持输入原值(50万量级)，未转换
        pts = [f for f in ctx.gis_features if f.geometry.geom_type == "Point"]
        assert any(f.geometry.x > 400000 for f in pts)
        # SOURCE_CRS 元字段为 None(透传未声明)
        assert all(f.source_crs is None for f in ctx.gis_features)
        # 坐标系检测入 ctx.stats(small_dxf 50万/300万量级 → 投影米)
        assert "crs_detection" in ctx.stats
        assert ctx.stats["crs_detection"]["coord_type"] == "projected_meters"
        # 透传下 SOURCE_CRS 仍不写推断 EPSG(检测只入报告,不写要素字段)
        assert all(f.source_crs is None for f in ctx.gis_features)

    def test_source_crs_propagated_when_declared(self, small_dxf, tmp_path):
        """显式声明 source_epsg 时,SOURCE_CRS 元字段写入要素(透传不转换坐标)"""
        config = AppConfig().load()
        config._raw["source_epsg"] = 4326  # 声明摩洛哥坐标系
        config._raw["target_epsg"] = None  # 不转换
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))
        # 坐标仍是大数(透传不转换)
        pts = [f for f in ctx.gis_features if f.geometry.geom_type == "Point"]
        assert any(f.geometry.x > 400000 for f in pts)
        # 但 SOURCE_CRS 声明为 4326
        assert all(f.source_crs == 4326 for f in ctx.gis_features)

    def test_annotations_not_in_gis_features(self, small_dxf, tmp_path):
        """TEXT 标注不进入业务要素；普通图纸不得机械复制光缆生成设施。"""
        config = AppConfig().load()
        config._raw["source_epsg"] = 4547
        config._raw["target_epsg"] = 4326
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))
        annotation_handles = {annotation.handle for annotation in ctx.annotations}
        assert not annotation_handles.intersection(
            feature.handle for feature in ctx.gis_features
        )
        assert sum(f.standard_code == "4204011" for f in ctx.gis_features) == 0

    def test_output_geojson_readback(self, small_dxf, tmp_path):
        import json
        config = AppConfig().load()
        config._raw["source_epsg"] = 4547
        config._raw["target_epsg"] = 4326
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))
        data = json.loads(open(ctx.output_path, encoding="utf-8").read())
        assert data["type"] == "FeatureCollection"
        # Clean delivery contains only the eight business layers.
        assert len(data["features"]) == len(ctx.gis_features)
        assert not ctx.auxiliary_features
        # 每个要素有 STANDARD_CODE 字段
        for feat in data["features"]:
            assert "STANDARD_CODE" in feat["properties"]
