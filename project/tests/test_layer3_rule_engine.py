# -*- coding: utf-8 -*-
"""test_layer3_rule_engine.py — 规则引擎 4 路匹配

样例输入：app_config 真配置（layer_mapping.csv 20 条 + default_rules.json 10 条）
         + 工厂造的 CADPrimitive（精确控制 layer/geometry/text/xdata）
期望输出：RuleEngine.match → RuleMatch
  - 短路优先级：exact_layer > xdata_pattern > text_pattern > geometry_pattern（决策#9）
  - 1:n：Layer1 按 area<=50 / area>50 分流到 BOITE/ZPM
  - evaluate_filter：area/length 比较 + 空条件恒 True
"""

import pytest
from shapely.geometry import LineString, Point, Polygon

from cad2gis.models import CADPrimitive
from cad2gis.rule_engine import RuleEngine, evaluate_filter, load_mapping_tables


@pytest.fixture
def engine(app_config):
    return RuleEngine(app_config)


# ── load_mapping_tables 结构 ─────────────────────────

class TestLoadMappingTables:
    def test_returns_four_keys(self, app_config):
        tables = load_mapping_tables(app_config)
        assert set(tables.keys()) == {"layer_index", "encoding_index",
                                      "text_patterns", "geometry_patterns"}

    def test_layer_index_has_imb(self, app_config):
        tables = load_mapping_tables(app_config)
        assert "IMB" in tables["layer_index"]

    def test_layer1_has_two_rows_for_one_to_many(self, app_config):
        """Layer1 有 2 行（Point/area<=50 + Polygon/area>50）"""
        tables = load_mapping_tables(app_config)
        assert len(tables["layer_index"]["Layer1"]) == 2


# ── exact_layer 匹配 ─────────────────────────────────

class TestMatchByLayer:
    def test_imb_point_to_4101011(self, engine, make_point):
        rm = engine.match(make_point("h1", "IMB", 1, 2))
        assert rm.matched and rm.match_type == "exact_layer"
        assert rm.target_code == "4101011"

    def test_jizhan_point_n_to_1(self, engine, make_point):
        """中文图层'基站' n:1 → 4102011"""
        rm = engine.match(make_point("h1", "基站", 1, 2))
        assert rm.matched and rm.target_code == "4102011"

    def test_cable_linestring(self, engine, make_line):
        rm = engine.match(make_line("h1", "CABLE", [(0, 0), (10, 0)]))
        assert rm.matched and rm.target_code == "4203011"

    def test_znro_polygon(self, engine, make_polygon):
        rm = engine.match(make_polygon("h1", "ZNRO",
                                       [(0, 0), (10, 0), (10, 10), (0, 10)]))
        assert rm.matched and rm.target_code == "4305011"

    def test_layer_geometry_mismatch_falls_through(self, engine, make_line):
        """IMB 行要求 Point，造 IMB LineString → layer 不命中，走 geometry fallback"""
        rm = engine.match(make_line("h1", "IMB", [(0, 0), (10, 0)]))
        # IMB/LineString 不匹配 IMB/Point 行 → 几何兜底 → 未分类线 4202012
        assert rm.matched and rm.target_code == "4202012"


# ── 1:n 过滤 ────────────────────────────────────────

class TestOneToMany:
    def test_layer1_point_small_area_to_boite(self, engine, make_point):
        """Layer1 Point area<=50 → 4103011 (BOITE)"""
        rm = engine.match(make_point("h1", "Layer1", 1, 2))
        assert rm.matched and rm.target_code == "4103011"

    def test_layer1_polygon_large_area_to_zpm(self, engine, make_polygon):
        """Layer1 Polygon area>50 → 4304011 (ZPM)"""
        rm = engine.match(make_polygon("h1", "Layer1",
                                       [(0, 0), (10, 0), (10, 10), (0, 10)]))
        assert rm.matched and rm.target_code == "4304011"


# ── text / xdata / geometry 匹配 ────────────────────

class TestMatchByText:
    def test_text_pattern_base_station(self, engine, make_point):
        """layer='0' 不命中 + text='基站设备' → text_pattern 4102011"""
        prim = make_point("h1", "0", 1, 2)
        prim.text_content = "基站设备"
        rm = engine.match(prim)
        assert rm.matched and rm.match_type == "text_pattern"
        assert rm.target_code == "4102011"


class TestMatchByXdata:
    def test_xdata_cass_code_fallback(self, engine, make_point):
        """xdata cass_code='131100' → 1101021 (三角点) [STD-09]"""
        prim = make_point("h1", "0", 1, 2)
        prim.xdata = {"cass_code": "131100"}
        rm = engine.match(prim)
        assert rm.matched and rm.match_type == "xdata_pattern"
        assert rm.target_code == "1101021"


class TestMatchByGeometry:
    def test_unknown_point_falls_to_4101000(self, engine, make_point):
        """未知层 Point → geometry fallback → 4101000 未分类点"""
        rm = engine.match(make_point("h1", "未知层XYZ", 1, 2))
        assert rm.matched and rm.match_type == "geometry_pattern"
        assert rm.target_code == "4101000"

    def test_unknown_open_linestring_to_4202012(self, engine, make_line):
        rm = engine.match(make_line("h1", "未知层XYZ", [(0, 0), (10, 0)]))
        assert rm.matched and rm.target_code == "4202012"

    def test_unknown_large_polygon_to_4303013(self, engine, make_polygon):
        rm = engine.match(make_polygon("h1", "未知层XYZ",
                                       [(0, 0), (10, 0), (10, 10), (0, 10)]))
        assert rm.matched and rm.target_code == "4303013"


# ── 短路优先级（决策#9）──────────────────────────────

class TestShortCircuit:
    def test_text_beats_geometry(self, engine, make_point):
        """text 命中(R=0.65)短路，不让 geometry(R=0.70) 压过

        layer='0' + text='基站设备' + Point：layer 不命中、xdata 空，
        text 命中 4102011 即返回，不查 geometry(4101000)。
        """
        prim = make_point("h1", "0", 1, 2)
        prim.text_content = "基站设备"
        rm = engine.match(prim)
        assert rm.target_code == "4102011"  # text 的，不是 geometry 的 4101000

    def test_layer_beats_text(self, engine, make_point):
        """layer 命中短路，不查 text

        IMB Point + text='基站设备'：layer IMB/Point→4101011 即返回，
        不走 text(本应 4102011)。
        """
        prim = make_point("h1", "IMB", 1, 2)
        prim.text_content = "基站设备"
        rm = engine.match(prim)
        assert rm.target_code == "4101011"  # layer 的，不是 text 的 4102011
        assert rm.match_type == "exact_layer"

    def test_unmatched_returns_not_matched(self, engine):
        """未知层 + 空几何 + 无 text/xdata → matched=False"""
        prim = CADPrimitive(handle="h1", entity_type="POINT", layer="未知层XYZ",
                            geometry=None)
        rm = engine.match(prim)
        assert rm.matched is False


# ── evaluate_filter ──────────────────────────────────

class TestEvaluateFilter:
    def _big_poly(self, make_polygon):
        return make_polygon("h", "X", [(0, 0), (10, 0), (10, 10), (0, 10)])  # 100

    def _small_poly(self, make_polygon):
        return make_polygon("h", "X", [(0, 0), (3, 0), (3, 3), (0, 3)])  # 9

    def test_area_gt_big_true(self, make_polygon):
        assert evaluate_filter(self._big_poly(make_polygon), "area>50") is True

    def test_area_gt_small_false(self, make_polygon):
        assert evaluate_filter(self._small_poly(make_polygon), "area>50") is False

    def test_area_le_point_true(self, make_point):
        """Point area=0，area<=50 → True"""
        assert evaluate_filter(make_point("h", "X", 1, 2), "area<=50") is True

    def test_empty_condition_true(self, make_point):
        assert evaluate_filter(make_point("h", "X", 1, 2), "") is True

    def test_length_gt(self, make_line):
        assert evaluate_filter(make_line("h", "X", [(0, 0), (10, 0)]), "length>5") is True
        assert evaluate_filter(make_line("h", "X", [(0, 0), (1, 0)]), "length>5") is False

    def test_unparseable_condition_true(self, make_point):
        """无法解析的条件不阻断（恒 True）"""
        assert evaluate_filter(make_point("h", "X", 1, 2), "!!!garbage") is True
