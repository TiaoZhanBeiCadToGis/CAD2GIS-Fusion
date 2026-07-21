# -*- coding: utf-8 -*-
"""test_pipeline_e2e.py — 端到端集成

样例输入：conftest.small_dxf（5 实体：2 POINT + 2 LWPOLYLINE + 1 TEXT）
期望输出：Pipeline.run → PipelineContext
  - gis_features 非空，映射率 > 0
  - target_epsg=4326 时坐标转 WGS84（~114,27 而非 50万,300万）（决策#15 回归）
  - 输出文件存在
  - 不启用 LLM 也能跑通（纯规则路径）
"""

import os

import pytest
from shapely.geometry import Point

from cad2gis.config import AppConfig
from cad2gis.pipeline import Pipeline


class TestPipelineE2E:
    def test_run_produces_features_and_output(self, small_dxf, tmp_path):
        config = AppConfig().load()
        config._raw["target_epsg"] = 4326
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))

        assert len(ctx.gis_features) >= 1
        assert os.path.exists(ctx.output_path)
        assert ctx.health_report is not None
        assert ctx.health_report.mapping_rate > 0

    def test_coordinates_reprojected_to_wgs84(self, small_dxf, tmp_path):
        """决策#15 回归：gis_features 坐标确实转到 WGS84，非源投影大数"""
        config = AppConfig().load()
        config._raw["target_epsg"] = 4326
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))

        pts = [f for f in ctx.gis_features if f.geometry.geom_type == "Point"]
        assert pts, "应有 Point 要素"
        # 源坐标 500100,3000000 → WGS84 ~114,27；不再是 50万量级
        assert any(113 < f.geometry.x < 115 for f in pts)
        assert any(26 < f.geometry.y < 28 for f in pts)

    def test_no_target_epsg_keeps_source_coords(self, small_dxf, tmp_path):
        """target_epsg=None → 不转换，坐标保持源投影"""
        config = AppConfig().load()
        assert config.target_epsg is None
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))
        pts = [f for f in ctx.gis_features if f.geometry.geom_type == "Point"]
        assert any(f.geometry.x > 400000 for f in pts)  # 仍是大数

    def test_annotations_not_in_gis_features(self, small_dxf, tmp_path):
        """TEXT 标注不进入 gis_features（4 几何图元 → 4 要素）"""
        config = AppConfig().load()
        config._raw["target_epsg"] = 4326
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))
        # small_dxf 有 4 几何图元（2 POINT + 2 LWPOLYLINE），1 TEXT 不计
        assert len(ctx.gis_features) == 4

    def test_output_geojson_readback(self, small_dxf, tmp_path):
        import json
        config = AppConfig().load()
        config._raw["target_epsg"] = 4326
        pipe = Pipeline(config, enable_llm=False)
        ctx = pipe.run(small_dxf, str(tmp_path / "out.geojson"))
        data = json.loads(open(ctx.output_path, encoding="utf-8").read())
        assert data["type"] == "FeatureCollection"
        assert len(data["features"]) == len(ctx.gis_features)
        # 每个要素有 STANDARD_CODE 字段
        for feat in data["features"]:
            assert "STANDARD_CODE" in feat["properties"]
