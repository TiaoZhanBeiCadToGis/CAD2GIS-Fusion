# -*- coding: utf-8 -*-
"""test_layer5_output_writer.py — GIS 输出层

样例输入：make_point 造 prim + 手构 SemanticResult → build_gis_feature
期望输出：
  - build_gis_feature：双层结构（固定字段 + JSON 兜底 CAD_XDATA/BLOCK_ATTRS/TEXT_LABELS）
  - write_geojson/gpkg/gpkg_by_layer/shapefile：写 tmp_path 返回路径，读回字段一致
  - write_output：按 format 分发；不支持格式抛 OutputError
"""

import json
import os

import pytest
import geopandas as gpd
from shapely.geometry import LineString, Point

from cad2gis.exceptions import OutputError
from cad2gis.models import GISFeature, SemanticResult
from cad2gis.output_writer import (
    build_gis_feature,
    write_geojson,
    write_gpkg,
    write_gpkg_by_layer,
    write_output,
    _write_shapefile,
)


def _feat(make_point):
    prim = make_point("h1", "IMB", 1, 2)
    prim.xdata = {"south": ["131100"]}
    prim.block_attrs = {"att_TYPE": "B"}
    sem = SemanticResult(
        handle="h1", feature_type="楼宇", standard_code="4101011",
        ext_code=1, confidence=0.8, attributes={"CAPACITE": "24"},
    )
    return build_gis_feature(prim, sem)


# ── build_gis_feature ───────────────────────────────

class TestBuildGisFeature:
    def test_fixed_fields_from_sem(self, make_point):
        feat = _feat(make_point)
        assert feat.feature_type == "楼宇"
        assert feat.standard_code == "4101011"
        assert feat.ext_code == 1
        assert feat.confidence == 0.8
        assert feat.handle == "h1"
        assert feat.layer == "IMB"

    def test_attributes_to_fixed_props(self, make_point):
        feat = _feat(make_point)
        assert feat.fixed_props["CAPACITE"] == "24"

    def test_json_fallback_fields(self, make_point):
        feat = _feat(make_point)
        assert json.loads(feat.cad_xdata_json) == {"south": ["131100"]}
        assert json.loads(feat.block_attrs_json) == {"att_TYPE": "B"}

    def test_no_sem_result_uses_fallback(self, make_point):
        prim = make_point("h1", "X", 1, 2)
        feat = build_gis_feature(prim, None)
        assert feat.feature_type == "未分类"
        assert feat.confidence == 0.0
        assert feat.standard_code == ""

    def test_empty_xdata_empty_json(self, make_point):
        prim = make_point("h1", "X", 1, 2)
        feat = build_gis_feature(prim, None)
        assert feat.cad_xdata_json == "{}"


# ── GeoJSON ──────────────────────────────────────────

class TestWriteGeoJSON:
    def test_returns_path_and_file_exists(self, make_point, tmp_path):
        feat = _feat(make_point)
        path = write_geojson([feat], str(tmp_path / "out.geojson"))
        assert path.endswith("out.geojson")
        assert os.path.exists(path)

    def test_readback_fields(self, make_point, tmp_path):
        feat = _feat(make_point)
        path = write_geojson([feat], str(tmp_path / "out.geojson"))
        data = json.loads(open(path, encoding="utf-8").read())
        assert data["type"] == "FeatureCollection"
        assert len(data["features"]) == 1
        props = data["features"][0]["properties"]
        assert props["FEATURE_TYPE"] == "楼宇"
        assert props["STANDARD_CODE"] == "4101011"
        assert props["CAPACITE"] == "24"


# ── GeoPackage ───────────────────────────────────────

class TestWriteGpkg:
    def test_single_layer_readback(self, make_point, tmp_path):
        feat = _feat(make_point)
        path = write_gpkg([feat], str(tmp_path / "out.gpkg"))
        assert os.path.exists(path)
        gdf = gpd.read_file(path)
        assert len(gdf) == 1
        assert gdf.iloc[0]["FEATURE_TYPE"] == "楼宇"

    def test_multi_layer_by_layer_name(self, tmp_path):
        """两个不同 layer 的要素 → 写成 2 个图层"""
        f1 = GISFeature(handle="h1", feature_type="楼宇", standard_code="4101011",
                        layer="IMB", geometry=Point(1, 1))
        f2 = GISFeature(handle="h2", feature_type="光缆", standard_code="4203011",
                        layer="CABLE", geometry=LineString([(0, 0), (1, 1)]))
        path = write_gpkg_by_layer([f1, f2], str(tmp_path / "multi.gpkg"))
        layers = gpd.list_layers(path)
        assert len(layers) >= 2


# ── Shapefile ────────────────────────────────────────

class TestWriteShapefile:
    def test_writes_shp(self, make_point, tmp_path):
        feat = _feat(make_point)
        path = _write_shapefile([feat], str(tmp_path / "out.shp"))
        assert os.path.exists(path)


# ── write_output 分发 ────────────────────────────────

class TestWriteOutput:
    def test_dispatch_geojson(self, make_point, tmp_path):
        feat = _feat(make_point)
        path = write_output([feat], str(tmp_path / "o.geojson"), "geojson")
        assert os.path.exists(path)

    def test_dispatch_gpkg(self, make_point, tmp_path):
        feat = _feat(make_point)
        path = write_output([feat], str(tmp_path / "o.gpkg"), "gpkg")
        assert os.path.exists(path)

    def test_unsupported_format_raises(self, make_point, tmp_path):
        feat = _feat(make_point)
        with pytest.raises(OutputError):
            write_output([feat], str(tmp_path / "o.xxx"), "xxx")
