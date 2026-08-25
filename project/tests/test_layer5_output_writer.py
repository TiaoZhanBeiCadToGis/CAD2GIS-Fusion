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
import sqlite3
from pathlib import Path

import pytest
import geopandas as gpd
from shapely.geometry import LineString, Point, Polygon

from cad2gis.exceptions import OutputError
from cad2gis.models import GISFeature, SemanticResult
from cad2gis.output_writer import (
    build_gis_feature,
    write_geojson,
    write_gpkg,
    write_gpkg_by_layer,
    write_output,
    write_output_by_layer,
    write_shapefile_by_layer,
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


# ── 按标准 8 层分文件(贴近赛方 golden)────────────────

def _two_layer_feats():
    """IMB Point + CABLE Line,两层各一要素"""
    f1 = GISFeature(handle="h1", feature_type="楼宇", standard_code="4101011",
                    layer="IMB", geometry=Point(1, 1))
    f2 = GISFeature(handle="h2", feature_type="光缆", standard_code="4203011",
                    layer="CABLE", geometry=LineString([(0, 0), (1, 1)]))
    return [f1, f2]


class TestWriteShapefileByLayer:
    def test_writes_one_shp_per_layer(self, tmp_path):
        """两层要素 → out_dir 下 IMB.shp + CABLE.shp 各一组(.shp/.shx/.dbf/.cpg 必有;
        .prj 仅声明 CRS 时有,透传 crs=None 不生成)"""
        shp_dir = str(tmp_path / "shapefile")
        write_shapefile_by_layer(_two_layer_feats(), shp_dir)
        for layer in ("IMB", "CABLE"):
            for ext in (".shp", ".shx", ".dbf", ".cpg"):
                assert os.path.exists(os.path.join(shp_dir, layer + ext)), \
                    f"缺 {layer}{ext}"

    def test_readback_feature_count(self, tmp_path):
        """读回 IMB.shp 要素数 = 1"""
        shp_dir = str(tmp_path / "shapefile")
        write_shapefile_by_layer(_two_layer_feats(), shp_dir)
        g = gpd.read_file(os.path.join(shp_dir, "IMB.shp"))
        assert len(g) == 1

    def test_prj_written_when_crs_declared(self, tmp_path):
        """声明 CRS(4326)时生成 .prj;透传 crs=None 不生成"""
        shp_dir = str(tmp_path / "shapefile")
        write_shapefile_by_layer(_two_layer_feats(), shp_dir, crs=4326)
        assert os.path.exists(os.path.join(shp_dir, "IMB.prj"))

    def test_layer_map_renames_layer(self, tmp_path):
        """standard_code 4103011 经 layer_map→BOITE,产出 BOITE.shp 非 BOM.shp
        (layer_map 现为 code→layer,与规则引擎同源;feat.layer 原始层名不再作 key)"""
        f1 = GISFeature(handle="h1", feature_type="箱体", standard_code="4103011",
                        layer="BOM", geometry=Point(1, 1))
        shp_dir = str(tmp_path / "shapefile")
        write_shapefile_by_layer([f1], shp_dir, layer_map={"4103011": "BOITE"})
        assert os.path.exists(os.path.join(shp_dir, "BOITE.shp"))
        assert not os.path.exists(os.path.join(shp_dir, "BOM.shp"))

    def test_mixed_boite_is_normalised_to_template_point_layer(self, tmp_path):
        """模板 BOITE 固定为点层；面状 FDT 用面内代表点，不产生拆分文件。"""
        f1 = GISFeature(handle="h1", feature_type="箱体", standard_code="4103011",
                        layer="BOITE", geometry=Point(1, 1))
        f2 = GISFeature(handle="h2", feature_type="箱体", standard_code="4103011",
                        layer="BOITE", geometry=Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]))
        shp_dir = str(tmp_path / "shapefile")
        write_shapefile_by_layer([f1, f2], shp_dir, crs=4326)
        assert os.path.exists(os.path.join(shp_dir, "BOITE.shp"))
        assert not os.path.exists(os.path.join(shp_dir, "BOITE_point.shp"))
        assert not os.path.exists(os.path.join(shp_dir, "BOITE_polygon.shp"))
        result = gpd.read_file(os.path.join(shp_dir, "BOITE.shp"))
        assert len(result) == 2
        assert set(result.geom_type) == {"Point"}

    def test_fdt_delivery_keeps_footprint_and_distinct_source_ports(self, tmp_path):
        """Shape FDT 位于面中心，QGIS 可从 COMMENT 复原原始机架面。"""
        footprint = Polygon([(0, 0), (4, 0), (4, 2), (0, 2)])
        fdt = GISFeature(
            handle="rack-1", feature_type="箱体", standard_code="4103011",
            layer="BOITE", geometry=footprint,
            fixed_props={"TYPE": "FDT", "CODE": "FDT-TEST-0001"},
        )
        cable_a = GISFeature(
            handle="cable-1", feature_type="光缆", standard_code="4203011",
            layer="CABLE", geometry=LineString([(0, 0.5), (-5, 0.5)]),
            fixed_props={"ORIGINE": "FDT-TEST-0001", "EXTREMITE": "PBO-TEST-0001"},
        )
        cable_b = GISFeature(
            handle="cable-2", feature_type="光缆", standard_code="4203011",
            layer="CABLE", geometry=LineString([(4, 1.5), (9, 1.5)]),
            fixed_props={"ORIGINE": "FDT-TEST-0001", "EXTREMITE": "PBO-TEST-0002"},
        )
        shp_dir = str(tmp_path / "Shape")
        write_shapefile_by_layer([fdt, cable_a, cable_b], shp_dir, crs=4326)

        boite_out = gpd.read_file(os.path.join(shp_dir, "BOITE.shp"))
        cable_out = gpd.read_file(os.path.join(shp_dir, "CABLE.shp"))
        assert boite_out.geometry.iloc[0].geom_type == "Point"
        assert boite_out.geometry.iloc[0].equals(footprint.centroid)
        assert boite_out.iloc[0]["COMMENT"].startswith("FDT_WKT=POLYGON")
        first_vertices = [tuple(geometry.coords[0]) for geometry in cable_out.geometry]
        assert set(first_vertices) == {(0.0, 0.5), (4.0, 1.5)}
        assert len(set(first_vertices)) == 2
        assert fdt.geometry.equals(footprint)

    def test_site_reclassified_from_fdt_keeps_rack_footprint_in_comment(self, tmp_path):
        footprint = Polygon([(0, 0), (4, 0), (4, 2), (0, 2)])
        site = GISFeature(
            handle="rack-site", feature_type="SITE", standard_code="4102011",
            layer="SITE", geometry=footprint,
            fixed_props={
                "TYPE": None,
                "ORIGINAL_TYPE": "FDT",
                "CODE": "AGA-ALB-TR2",
            },
        )
        shp_dir = str(tmp_path / "Shape")
        write_shapefile_by_layer([site], shp_dir, crs=4326)

        result = gpd.read_file(os.path.join(shp_dir, "SITE.shp"))
        assert result.geometry.iloc[0].geom_type == "Point"
        assert result.iloc[0]["COMMENT"].startswith("FDT_WKT=POLYGON")

    def test_imb_point_keeps_building_footprint_in_comment(self, tmp_path):
        footprint = Polygon([(0, 0), (10, 0), (10, 8), (0, 8)])
        imb = GISFeature(
            handle="imb-1", feature_type="IMB", standard_code="4101011",
            layer="IMB", geometry=footprint.representative_point(),
            fixed_props={
                "CODE": "AGA-ALB-TR2-BAT-0001",
                "BUILDING_FOOTPRINT_WKT": footprint.wkt,
            },
        )
        shp_dir = str(tmp_path / "Shape")
        write_shapefile_by_layer([imb], shp_dir, crs=4326)

        result = gpd.read_file(os.path.join(shp_dir, "IMB.shp"))
        assert result.geometry.iloc[0].geom_type == "Point"
        assert result.iloc[0]["COMMENT"].startswith("IMB_WKT=POLYGON")
        assert len(result.iloc[0]["COMMENT"]) <= 254

    def test_single_geom_type_no_split(self, tmp_path):
        """单一几何类型不触发拆分"""
        f1 = GISFeature(handle="h1", feature_type="箱体", standard_code="4103011",
                        layer="BOITE", geometry=Point(1, 1))
        f2 = GISFeature(handle="h2", feature_type="箱体", standard_code="4103011",
                        layer="BOITE", geometry=Point(2, 2))
        shp_dir = str(tmp_path / "shapefile")
        write_shapefile_by_layer([f1, f2], shp_dir)
        assert os.path.exists(os.path.join(shp_dir, "BOITE.shp"))
        assert not os.path.exists(os.path.join(shp_dir, "BOITE_point.shp"))

    def test_always_emits_all_eight_typed_layers(self, tmp_path):
        shp_dir = str(tmp_path / "Shape")
        write_shapefile_by_layer(_two_layer_feats(), shp_dir, crs=4326)
        expected = {"SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"}
        assert {path.stem for path in Path(shp_dir).glob("*.shp")} == expected
        for layer in expected:
            for extension in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
                assert Path(shp_dir, layer + extension).exists()


class TestWriteGpkgByLayerMap:
    def test_empty_standard_layers_keep_declared_gpkg_geometry_types(self, tmp_path):
        features = _two_layer_feats()
        layer_map = {
            "4102011": "SITE",
            "4103011": "BOITE",
            "4104011": "PTECH",
            "4101011": "IMB",
            "4203011": "CABLE",
            "4202011": "INFRASTRUCTURE",
            "4304011": "ZPM",
            "4303011": "ZNRO",
        }
        path = str(tmp_path / "typed-empty.gpkg")

        write_gpkg_by_layer(features, path, crs=4326, layer_map=layer_map)

        with sqlite3.connect(path) as connection:
            geometry_types = dict(connection.execute(
                "SELECT table_name, geometry_type_name FROM gpkg_geometry_columns"
            ))
            content_types = dict(connection.execute(
                "SELECT table_name, data_type FROM gpkg_contents"
            ))
        assert geometry_types == {
            "SITE": "POINT",
            "BOITE": "POINT",
            "PTECH": "POINT",
            "IMB": "POINT",
            "CABLE": "LINESTRING",
            "INFRASTRUCTURE": "LINESTRING",
            "ZPM": "POLYGON",
            "ZNRO": "POLYGON",
        }
        assert set(content_types) == set(geometry_types)
        assert set(content_types.values()) == {"features"}
        assert len(gpd.read_file(path, layer="PTECH")) == 0
        assert len(gpd.read_file(path, layer="ZNRO")) == 0

    def test_standard_layer_uses_morocco_template_fields(self, tmp_path):
        feature = GISFeature(
            handle="c1", feature_type="光缆", standard_code="4203011",
            layer="CABLE", geometry=LineString([(0, 0), (1, 1)]),
        )
        feature.fixed_props = {
            "DISPLAY_LABEL": "48 FO · DISTRIBUTION",
            "ORIGINE": "BPE-AGA-ALB-0001",
            "EXTREMITE": "PBO-AGA-ALB-0001",
            "CAPACITE": 48,
            "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
        }
        path = str(tmp_path / "template.gpkg")
        write_gpkg_by_layer([feature], path)
        result = gpd.read_file(path, layer="CABLE")
        for field in ("CODE", "NOM", "REF_NRO", "CODE_INFRA", "LONGUEUR", "COMMENT"):
            assert field in result.columns
        assert result.iloc[0]["CODE"] is None or str(result.iloc[0]["CODE"]) == "nan"
        assert result.iloc[0]["NOM"] is None or str(result.iloc[0]["NOM"]) == "nan"
        assert result.iloc[0]["LONGUEUR"] != result.iloc[0]["LONGUEUR"]

    def test_indonesia_cable_without_profile_keeps_code_null(self, tmp_path):
        feature = GISFeature(
            handle="idn-cable", feature_type="光缆", standard_code="4203011",
            layer="CABLE", geometry=LineString([(0, 0), (1, 1)]),
            source_file="APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg",
            fixed_props={"DISPLAY_LABEL": "DISTRIBUTION"},
        )
        path = str(tmp_path / "indonesia.gpkg")
        write_gpkg_by_layer([feature], path)
        result = gpd.read_file(path, layer="CABLE")
        assert result.iloc[0]["CODE"] is None or str(result.iloc[0]["CODE"]) == "nan"

    def test_layer_map_renames_gpkg_layer(self, tmp_path):
        """write_gpkg_by_layer 传 layer_map,图层名按标准层而非原始层
        (layer_map 现为 code→layer,用 standard_code 查)"""
        f1 = GISFeature(handle="h1", feature_type="箱体", standard_code="4103011",
                        layer="BOM", geometry=Point(1, 1))
        path = str(tmp_path / "out.gpkg")
        write_gpkg_by_layer([f1], path, layer_map={"4103011": "BOITE"})
        layers = gpd.list_layers(path)
        layer_names = set(layers["name"].astype(str))
        assert "BOITE" in layer_names
        assert "BOM" not in layer_names

    def test_no_layer_map_uses_original_layer(self, tmp_path):
        """layer_map=None 时按 feat.layer 原始层(向后兼容)"""
        f1 = GISFeature(handle="h1", feature_type="箱体", standard_code="4103011",
                        layer="BOM", geometry=Point(1, 1))
        path = str(tmp_path / "out.gpkg")
        write_gpkg_by_layer([f1], path)  # layer_map=None
        layers = gpd.list_layers(path)
        assert "BOM" in set(layers["name"].astype(str))

    def test_bom_split_by_code_to_gis_layer(self, tmp_path):
        """BOM 1:n 三路分流:同 layer=BOM 的 3 要素按 standard_code 分到 BOITE/CABLE/机房
        三表,不再被塌缩成单 BOITE 表(回归 _layer_to_gis setdefault bug)。"""
        # BOM 短线→箱体(4103011)、BOM 长线→光缆(4203011)、BOM 面→机房(4303013)
        f_short = GISFeature(handle="h1", feature_type="箱体", standard_code="4103011",
                             layer="BOM", geometry=Point(1, 1))
        f_long = GISFeature(handle="h2", feature_type="光缆", standard_code="4203011",
                            layer="BOM", geometry=LineString([(0, 0), (100, 0)]))
        f_poly = GISFeature(handle="h3", feature_type="机房", standard_code="4303013",
                            layer="BOM",
                            geometry=LineString([(0, 0), (10, 0), (10, 10), (0, 10)]).buffer(0))
        # code→layer 映射(等价 pipeline._code_to_gis_layer 对 BOM 三行的构建结果)
        code_map = {"4103011": "BOITE", "4203011": "CABLE", "4303013": "机房"}
        path = str(tmp_path / "bom.gpkg")
        write_gpkg_by_layer([f_short, f_long, f_poly], path, layer_map=code_map)
        layers = gpd.list_layers(path)
        names = set(layers["name"].astype(str))
        assert "BOITE" in names, f"BOM 短线应分到 BOITE 表,实际图层: {names}"
        assert "CABLE" in names, f"BOM 长线应分到 CABLE 表,实际图层: {names}"
        assert "机房" in names, f"BOM 面应分到 机房 表,实际图层: {names}"
        # 每表各 1 要素(未被塌缩)
        for lname, expect in (("BOITE", 1), ("CABLE", 1), ("机房", 1)):
            g = gpd.read_file(path, layer=lname)
            assert len(g) == expect, f"图层 {lname} 应有 {expect} 要素,实际 {len(g)}"


class TestWriteOutputByLayer:
    def test_produces_both_subdirs(self, tmp_path):
        """write_output_by_layer → out_dir/Shape/ + out_dir/gpkg/ 都在"""
        out_dir = str(tmp_path / "AGA")
        write_output_by_layer(_two_layer_feats(), out_dir, base_name="AGA")
        assert os.path.isdir(os.path.join(out_dir, "Shape"))
        assert os.path.isdir(os.path.join(out_dir, "gpkg"))
        # shapefile 有 IMB.shp + CABLE.shp
        assert os.path.exists(os.path.join(out_dir, "Shape", "IMB.shp"))
        assert os.path.exists(os.path.join(out_dir, "Shape", "CABLE.shp"))
        # gpkg 有 AGA.gpkg 多图层
        gpkg_path = os.path.join(out_dir, "gpkg", "AGA.gpkg")
        assert os.path.exists(gpkg_path)
        layers = gpd.list_layers(gpkg_path)
        assert len(layers) >= 2

    def test_separates_strict_official_delivery_from_internal_audit(self, tmp_path):
        feature = GISFeature(
            handle="c1",
            feature_type="光缆",
            standard_code="4203011",
            layer="CABLE",
            geometry=LineString([(0, 0), (1, 1)]),
        )
        feature.fixed_props = {
            "CODE": "CDI-AGA-ALB-TR2-0001",
            "ORIGINE": "AGA-ALB-TR2",
            "EXTREMITE": "PBO-AGA-ALB-TR2-111",
            "TYPE_CABLE": "DISTRIBUTION",
            "CAPACITE": 48,
            "NB_FIBRES_UTILISEES": 24,
            "NB_FIBRES_DISPONIBLES": 24,
            "TYPE_PROPRIETE": "CONSTRUCTION",
            "FIELD_PROVENANCE": '{"TYPE_CABLE":"TOPOLOGY"}',
            "CLASSIFICATION_EVIDENCE": "topology",
        }
        out_dir = str(tmp_path / "AGA")

        write_output_by_layer(
            [feature],
            out_dir,
            layer_map={"4203011": "CABLE"},
            base_name="AGA",
        )

        delivery = Path(out_dir, "gpkg", "AGA.gpkg")
        audit = Path(out_dir, "audit", "AGA-audit.gpkg")
        assert delivery.exists()
        assert audit.exists()

        official = gpd.read_file(delivery, layer="CABLE")
        assert list(official.columns) == [
            "CODE", "NOM", "REF_PLAQUE", "REF_NRO", "REF_PM", "CODE_INFRA",
            "ORIGINE", "EXTREMITE", "TYPE_CABLE", "DIAMETRE", "MODE_POSE",
            "CAPACITE", "MODULO", "FABRIQUANT", "REF_PRODUIT", "TYPE_FIBRE",
            "NB_FIBRE_UTIL", "NB_FIBRE_DISP", "STATUT", "PROPRIETAIRE",
            "GESTIONNAIRE", "TYPE_PROP", "LONGUEUR", "COMMENT", "geometry",
        ]
        assert official.iloc[0]["NB_FIBRE_UTIL"] == 24
        assert official.iloc[0]["NB_FIBRE_DISP"] == 24
        assert official.iloc[0]["TYPE_PROP"] == "CONSTRUCTION"
        assert "FIELD_PROVENANCE" not in official.columns
        assert "CLASSIFICATION_EVIDENCE" not in official.columns

        internal = gpd.read_file(audit, layer="CABLE")
        assert internal.iloc[0]["FIELD_PROVENANCE"] == '{"TYPE_CABLE":"TOPOLOGY"}'
        assert internal.iloc[0]["CLASSIFICATION_EVIDENCE"] == "topology"
