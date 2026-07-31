# -*- coding: utf-8 -*-
"""test_layer3b_annotation.py — 标注空间关联

样例输入：make_text 造的标注 CADPrimitive + 手构 GISFeature
期望输出：
  - classify_annotation 6 类正则（顺序敏感：capacity/floor/structure/id_number/specification/feature_name）
  - process → {handle: [(category, parsed, raw)]}
  - apply_to_features：结构化值写 fixed_props 且不覆盖语义已有值；CODE 仅当无值时写
  - 距离>max_distance → 不关联
"""

import json

import pytest
from shapely.geometry import Point, LineString, Polygon

from cad2gis.annotation_processor import (
    AnnotationProcessor,
    classify_annotation,
    link_codes_to_primitives,
    _match_code_prefix,
    _CODE_PREFIX_GEOM_TARGET,
)
from cad2gis.models import CADPrimitive, GISFeature


# ── classify_annotation 6 类 ─────────────────────────

class TestClassify:
    def test_capacity(self):
        cat, parsed = classify_annotation("24芯")
        assert cat == "capacity"
        assert parsed == {"CAPACITE": "24"}

    def test_floor(self):
        cat, parsed = classify_annotation("3层")
        assert cat == "floor"
        assert parsed == {"NB_ETAGES": "3"}

    def test_structure(self):
        cat, parsed = classify_annotation("砖混")
        assert cat == "structure"
        assert parsed == {"MATERIAL": "砖混"}

    def test_id_number(self):
        """PM-001 有 3 位数字 → id_number（在 specification 之前匹配）"""
        cat, parsed = classify_annotation("PM-001")
        assert cat == "id_number"
        assert parsed == {"CODE": "PM-001"}

    def test_specification(self):
        """GYTA-48B1 数字不足 3 位 → 落到 specification"""
        cat, parsed = classify_annotation("GYTA-48B1")
        assert cat == "specification"
        assert parsed == {"SPECIFICATION": "GYTA-48B1"}

    def test_feature_name(self):
        cat, parsed = classify_annotation("基站设备")
        assert cat == "feature_name"
        assert parsed == {"ANNO_NAME": "基站"}

    def test_empty_text(self):
        assert classify_annotation("") == ("unknown", {})
        assert classify_annotation("   ") == ("unknown", {})

    def test_unknown_text_keeps_raw(self):
        cat, parsed = classify_annotation("无意义文字")
        assert cat == "unknown"
        assert parsed == {"raw_text": "无意义文字"}


# ── process 空间关联 ─────────────────────────────────

class TestProcess:
    def test_links_annotation_to_nearest_feature(self, app_config, make_text):
        anno = make_text("a1", "BOITE", "24芯", 1, 1)
        feat = GISFeature(handle="f1", feature_type="箱体",
                          standard_code="4103011", geometry=Point(1, 1))
        proc = AnnotationProcessor(app_config)
        anno_map = proc.process([anno], [feat])
        assert "f1" in anno_map
        cat, parsed, raw = anno_map["f1"][0]
        assert cat == "capacity"
        assert parsed == {"CAPACITE": "24"}
        assert raw == "24芯"
        # 属性写入 fixed_props
        assert feat.fixed_props.get("CAPACITE") == "24"

    def test_empty_inputs_return_empty(self, app_config):
        proc = AnnotationProcessor(app_config)
        assert proc.process([], []) == {}

    def test_distance_filter_no_link(self, app_config, make_text):
        """标注距要素 > max_distance(5.0) → 不关联"""
        anno = make_text("a1", "X", "24芯", 100, 100)
        feat = GISFeature(handle="f1", feature_type="x", standard_code="1",
                          geometry=Point(1, 1))
        proc = AnnotationProcessor(app_config)
        anno_map = proc.process([anno], [feat])
        assert anno_map == {}


# ── apply_to_features 写入规则 ───────────────────────

class TestApplyRules:
    def test_does_not_overwrite_existing_value(self, app_config, make_text):
        """要素已有 CAPACITE → 标注不覆盖（语义映射优先于标注推断）"""
        anno = make_text("a1", "X", "24芯", 1, 1)
        feat = GISFeature(handle="f1", feature_type="x", standard_code="1",
                          geometry=Point(1, 1), fixed_props={"CAPACITE": "48"})
        proc = AnnotationProcessor(app_config)
        proc.process([anno], [feat])
        assert feat.fixed_props["CAPACITE"] == "48"  # 未被覆盖

    def test_code_only_written_when_empty(self, app_config, make_text):
        """CODE 仅当要素无 CODE 时写入"""
        # 无 CODE → 写入
        anno = make_text("a1", "X", "PM-001", 1, 1)
        feat = GISFeature(handle="f1", feature_type="x", standard_code="1",
                          geometry=Point(1, 1))
        AnnotationProcessor(app_config).process([anno], [feat])
        assert feat.fixed_props.get("CODE") == "PM-001"

        # 已有 CODE → 不覆盖
        anno2 = make_text("a2", "X", "PM-002", 1, 1)
        feat2 = GISFeature(handle="f2", feature_type="x", standard_code="1",
                           geometry=Point(1, 1), fixed_props={"CODE": "EXIST"})
        AnnotationProcessor(app_config).process([anno2], [feat2])
        assert feat2.fixed_props["CODE"] == "EXIST"

    def test_text_labels_written(self, app_config, make_text):
        """标注原文写入 text_labels_json 兜底字段"""
        anno = make_text("a1", "X", "24芯", 1, 1)
        feat = GISFeature(handle="f1", feature_type="x", standard_code="1",
                          geometry=Point(1, 1))
        AnnotationProcessor(app_config).process([anno], [feat])
        labels = json.loads(feat.text_labels_json)
        assert "24芯" in labels


# ── TEXT CODE 预关联(stage2b)──────────────────

class TestLinkCodes:
    def test_links_code_to_prim(self, app_config):
        """TEXT CODE 预关联到邻近 prim.instance_code"""
        prim = CADPrimitive(handle="p1", entity_type="LWPOLYLINE", layer="0",
                            geometry=Polygon([(0, 0), (2, 0), (2, 2), (0, 2)]),
                            is_closed=True)
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(1.2, 1.2), text_content="JAD-MAR-BAT-0001")
        n = link_codes_to_primitives([anno], [prim], max_distance=5.0)
        assert n == 1
        assert prim.instance_code == "JAD-MAR-BAT-0001"

    def test_no_override_insert_path(self, app_config):
        """prim 已有 instance_code(INSERT 路径)则不覆盖"""
        prim = CADPrimitive(handle="p1", entity_type="INSERT", layer="0",
                            geometry=Point(1, 1), instance_code="INSERT-CODE")
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(1.2, 1.2), text_content="JAD-MAR-BAT-0001")
        n = link_codes_to_primitives([anno], [prim], max_distance=5.0)
        assert n == 0  # 已有值不覆盖
        assert prim.instance_code == "INSERT-CODE"

    def test_no_code_no_link(self, app_config):
        """TEXT 无 CODE 不关联"""
        prim = CADPrimitive(handle="p1", entity_type="POINT", layer="0",
                            geometry=Point(1, 1))
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(1.2, 1.2), text_content="24芯")
        n = link_codes_to_primitives([anno], [prim], max_distance=5.0)
        assert n == 0
        assert prim.instance_code is None

    def test_too_far_no_link(self, app_config):
        """距离超 max_distance 不关联"""
        prim = CADPrimitive(handle="p1", entity_type="POINT", layer="0",
                            geometry=Point(0, 0))
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(100, 100), text_content="JAD-MAR-BAT-0001")
        n = link_codes_to_primitives([anno], [prim], max_distance=5.0)
        assert n == 0
        assert prim.instance_code is None

    def test_pbo112_no_hyphen(self, app_config):
        """PBO112 无连字符 CODE 也提取(#34 泛化正则)"""
        prim = CADPrimitive(handle="p1", entity_type="POINT", layer="0",
                            geometry=Point(1, 1))
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(1.2, 1.2), text_content="PBO112")
        n = link_codes_to_primitives([anno], [prim], max_distance=5.0)
        assert n == 1
        assert prim.instance_code == "PBO112"

    # ── CODE 前缀 → 几何类型过滤(#62) ──

    def test_pbo_prefers_point_over_line(self, app_config):
        """PBO CODE → 优先关联 Point(箱体),即使 LineString(缆)更近"""
        prim_point = CADPrimitive(handle="p1", entity_type="INSERT", layer="0",
                                  geometry=Point(3, 3))
        prim_line = CADPrimitive(handle="p2", entity_type="LINE", layer="0",
                                 geometry=LineString([(1, 1), (2, 2)]))
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(1.5, 1.5), text_content="PBO242")
        # LINE 距离 0.7 < Point 距离 2.1,旧逻辑会错关联到 LINE
        n = link_codes_to_primitives([anno], [prim_line, prim_point], max_distance=5.0)
        assert n == 1
        assert prim_point.instance_code == "PBO242"
        assert prim_line.instance_code is None

    def test_cdi_prefers_linestring_over_point(self, app_config):
        """CDI CODE → 优先关联 LineString(光缆),即使 Point 更近"""
        prim_line = CADPrimitive(handle="p1", entity_type="LINE", layer="0",
                                 geometry=LineString([(3, 3), (4, 4)]))
        prim_point = CADPrimitive(handle="p2", entity_type="INSERT", layer="0",
                                  geometry=Point(1.5, 1.5))
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(1.2, 1.2), text_content="CDI-005")
        # Point 距离 0.4 < Line 距离 2.5,旧逻辑会关联到 Point
        n = link_codes_to_primitives([anno], [prim_point, prim_line], max_distance=5.0)
        assert n == 1
        assert prim_line.instance_code == "CDI-005"
        assert prim_point.instance_code is None

    def test_pbo_fallback_when_no_point_in_range(self, app_config):
        """PBO CODE 但范围内无 Point → 不退化为全类型,保持不关联"""
        prim_line = CADPrimitive(handle="p1", entity_type="LINE", layer="0",
                                 geometry=LineString([(1, 1), (2, 2)]))
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(1.2, 1.2), text_content="PBO242")
        n = link_codes_to_primitives([anno], [prim_line], max_distance=5.0)
        assert n == 0  # 范围内只有 LINE,前缀过滤后无候选
        assert prim_line.instance_code is None

    def test_bat_prefers_polygon(self, app_config):
        """BAT CODE → 优先关联 Polygon(建筑)"""
        prim_poly = CADPrimitive(handle="p1", entity_type="LWPOLYLINE", layer="0",
                                 geometry=Polygon([(3, 3), (7, 3), (7, 7), (3, 7)]),
                                 is_closed=True)
        prim_point = CADPrimitive(handle="p2", entity_type="INSERT", layer="0",
                                  geometry=Point(1.5, 1.5))
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(1.2, 1.2), text_content="BAT-001")
        # Point 距离 0.4 < Polygon 距离 ~3.6,旧逻辑会关联到 Point
        n = link_codes_to_primitives([anno], [prim_point, prim_poly], max_distance=10.0)
        assert n == 1
        assert prim_poly.instance_code == "BAT-001"
        assert prim_point.instance_code is None

    def test_unknown_prefix_no_filtering(self, app_config):
        """无映射前缀 → 退化为全类型最近邻(兜底)"""
        prim_point = CADPrimitive(handle="p1", entity_type="INSERT", layer="0",
                                  geometry=Point(1.5, 1.5))
        prim_line = CADPrimitive(handle="p2", entity_type="LINE", layer="0",
                                 geometry=LineString([(3, 3), (4, 4)]))
        anno = CADPrimitive(handle="a1", entity_type="TEXT", layer="0",
                           geometry=Point(1.2, 1.2), text_content="ABC123")
        # ABC 不在 _CODE_PREFIX_GEOM_TARGET,全类型最近邻(CODE值模式兜底提取)
        n = link_codes_to_primitives([anno], [prim_point, prim_line], max_distance=5.0)
        assert n == 1
        assert prim_point.instance_code == "ABC123"  # 最近的是 Point


# ── _match_code_prefix ──

class TestMatchCodePrefix:
    def test_pbo_matches(self):
        assert _match_code_prefix("PBO242") == "PBO"

    def test_pb0_matches(self):
        assert _match_code_prefix("PB01-1") == "PB0"

    def test_cdi_matches(self):
        assert _match_code_prefix("CDI-005") == "CDI"

    def test_bat_matches_full_code(self):
        assert _match_code_prefix("JAD-MAR-BAT-0001") == "BAT"

    def test_unknown_returns_none(self):
        assert _match_code_prefix("XYZ-001") is None

    def test_empty_returns_none(self):
        assert _match_code_prefix("") is None

    def test_case_insensitive(self):
        assert _match_code_prefix("pbo112") == "PBO"
