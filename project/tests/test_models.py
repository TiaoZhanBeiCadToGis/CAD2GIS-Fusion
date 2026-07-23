# -*- coding: utf-8 -*-
"""test_models.py — 数据契约验证

断言 ExtCode 枚举、ConfidenceFramework 置信度公式、GISFeature 双层结构导出。
这些是模块间通信的"数据契约"，任何 models.py 重构后此文件必先红，再修下游。
"""

from shapely.geometry import LineString, Point, Polygon

from cad2gis.models import (
    CADPrimitive,
    CategoryType,
    ConfidenceFramework,
    ExtCode,
    GISFeature,
    RuleMatch,
)


# ── ExtCode [STD-02] ─────────────────────────────────

class TestExtCode:
    def test_point_no_orientation_is_simple_point(self):
        assert ExtCode.from_geometry_type("Point") == ExtCode.SIMPLE_POINT

    def test_point_with_orientation_is_oriented_point(self):
        assert ExtCode.from_geometry_type("Point", has_orientation=True) == ExtCode.ORIENTED_POINT

    def test_linestring_with_orientation_is_oriented_line(self):
        assert ExtCode.from_geometry_type("LineString", has_orientation=True) == ExtCode.ORIENTED_LINE

    def test_linestring_no_orientation_is_simple_line(self):
        assert ExtCode.from_geometry_type("LineString") == ExtCode.SIMPLE_LINE

    def test_polygon_is_polygon_code(self):
        assert ExtCode.from_geometry_type("Polygon") == ExtCode.POLYGON

    def test_unknown_is_no_detail(self):
        assert ExtCode.from_geometry_type("Unknown") == ExtCode.NO_DETAIL

    def test_ext_code_values(self):
        """8 类编码值固定（第7位标识），不可漂移"""
        assert ExtCode.NO_DETAIL == 0
        assert ExtCode.SIMPLE_POINT == 1
        assert ExtCode.POLYGON == 7
        assert ExtCode.ANNOTATION == 9


# ── ConfidenceFramework [STD-14] ────────────────────

class TestConfidenceFramework:
    def _prim(self, layer="IMB", geometry=None, xdata=None, text=None):
        return CADPrimitive(
            handle="h1", entity_type="POINT", layer=layer,
            geometry=geometry or Point(1, 2),
            xdata=xdata or {}, text_content=text,
        )

    def test_unmatched_rule_gives_zero_r(self):
        """规则未命中 → R=0 → final_conf=0"""
        prim = self._prim()
        rm = RuleMatch(matched=False, match_type="none")
        n1, n2, conf = ConfidenceFramework.compute(prim, rm)
        assert conf == 0.0

    def test_exact_layer_r_is_0_95(self):
        prim = self._prim()
        rm = RuleMatch(matched=True, match_type="exact_layer")
        _, _, conf = ConfidenceFramework.compute(prim, rm)
        # conf = (n1*0.5 + n2*0.3) * 0.95；n1 至少 0.3(layer)+0.25(geom)+0.2(entity)=0.75
        assert conf > 0
        assert conf <= 1.0

    def test_formula_order_n1_n2_conf(self):
        """compute 返回 (n1, n2, conf) 三元组，顺序不可错"""
        prim = self._prim(xdata={"south": "131100"})
        rm = RuleMatch(matched=True, match_type="xdata_pattern")
        result = ConfidenceFramework.compute(prim, rm)
        assert len(result) == 3
        n1, n2, conf = result
        assert 0 <= n1 <= 1.0
        assert 0 <= n2 <= 1.0
        # xdata 让 n2 拿到 0.4
        assert n2 >= 0.4

    def test_low_n1n2_zero_conf(self):
        """n1+n2 < 0.3 → conf 强制 0（信息不足不下结论）

        构造几何为空 + entity_type 不在加分列表 + layer=0 + 无 xdata/text，
        使 n1=0、n2=0，n1+n2=0 < 0.3 触发短路。
        """
        prim = CADPrimitive(handle="h", entity_type="UNKNOWN", layer="0",
                            geometry=None)
        rm = RuleMatch(matched=True, match_type="exact_layer")
        n1, n2, conf = ConfidenceFramework.compute(prim, rm)
        assert n1 + n2 < 0.3
        assert conf == 0.0

    def test_r_values_by_match_type(self):
        """R 值：exact_layer=0.95 > xdata=0.80 > geometry=0.70 > text=0.65"""
        assert ConfidenceFramework.compute_r(RuleMatch(matched=True, match_type="exact_layer")) == 0.95
        assert ConfidenceFramework.compute_r(RuleMatch(matched=True, match_type="xdata_pattern")) == 0.80
        assert ConfidenceFramework.compute_r(RuleMatch(matched=True, match_type="geometry_pattern")) == 0.70
        assert ConfidenceFramework.compute_r(RuleMatch(matched=True, match_type="text_pattern")) == 0.65


# ── GISFeature 双层结构 [STD-18] ─────────────────────

class TestGISFeature:
    def test_to_geojson_properties_has_fixed_fields(self):
        feat = GISFeature(
            handle="h1", feature_type="楼宇", standard_code="4101011",
            ext_code=1, layer="IMB", source_file="a.dxf",
            confidence=0.8, orientation=45.0,
            category_type=CategoryType.THING, instance_id="IMB_001",
            source_crs=4547,
        )
        props = feat.to_geojson_properties()
        assert props["FEATURE_TYPE"] == "楼宇"
        assert props["STANDARD_CODE"] == "4101011"
        assert props["EXT_CODE"] == 1
        assert props["HANDLE"] == "h1"
        assert props["SOURCE_FILE"] == "a.dxf"
        assert props["ORIENTATION"] == 45.0
        assert props["INSTANCE_ID"] == "IMB_001"
        assert props["SOURCE_CRS"] == 4547

    def test_json_fallback_fields_present(self):
        """JSON 兜底字段（CAD_XDATA/BLOCK_ATTRS/TEXT_LABELS）必须存在且可解析"""
        feat = GISFeature(handle="h", feature_type="x", standard_code="1")
        props = feat.to_geojson_properties()
        assert "CAD_XDATA" in props
        assert "BLOCK_ATTRS" in props
        assert "TEXT_LABELS" in props
        # 默认值是合法 JSON
        import json
        assert json.loads(props["CAD_XDATA"]) == {}
        assert json.loads(props["TEXT_LABELS"]) == []

    def test_fixed_props_merge_into_properties(self):
        feat = GISFeature(handle="h", feature_type="x", standard_code="1",
                          fixed_props={"CAPACITE": "24", "CODE": "PM-001"})
        props = feat.to_geojson_properties()
        assert props["CAPACITE"] == "24"
        assert props["CODE"] == "PM-001"
