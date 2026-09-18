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

from cad2gis.models import CADPrimitive
from cad2gis.rule_engine import RuleEngine, evaluate_filter, load_mapping_tables
from profile_test_helpers import resolved_builtin_profile


@pytest.fixture
def engine(app_config):
    return RuleEngine(app_config)


# ── load_mapping_tables 结构 ─────────────────────────

class TestLoadMappingTables:
    def test_returns_mapping_table_keys(self, app_config):
        tables = load_mapping_tables(app_config)
        assert set(tables.keys()) == {"layer_index", "encoding_index",
                                      "text_patterns", "semantic_annotation_patterns",
                                      "geometry_patterns",
                                      "code_prefix_rules", "layer_keyword_rules",
                                      "block_keyword_rules",
                                      "ignored_name_patterns", "subtype_rules"}

    def test_code_prefix_rules_loaded(self, app_config):
        """code_prefix_rules 从 default_rules.json 加载(BAT-/CDI-/IAM- 等)"""
        tables = load_mapping_tables(app_config)
        prefixes = {r["prefix"] for r in tables["code_prefix_rules"]}
        assert "BAT-" in prefixes
        assert "CDI-" in prefixes

    def test_layer_keyword_rules_loaded(self, app_config):
        """layer_keyword_rules 从 default_rules.json 加载(CABLE/PIPE；POLE 已移出业务层)"""
        tables = load_mapping_tables(app_config)
        kws = {r["keyword"] for r in tables["layer_keyword_rules"]}
        assert "CABLE" in kws and "PIPE" in kws
        assert "POLE" not in kws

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


class TestLayoutFiltering:
    @pytest.mark.parametrize("role", [
        "TABLE", "LEGEND", "FRAME", "REFERENCE_LEADER", "INTERNAL_SCHEMATIC",
        "DETAIL_LAYOUT",
    ])
    def test_preprocessed_layout_roles_are_ignored(self, engine, make_line, role):
        """制图辅助线不能因几何兜底再次进入业务图层。"""
        prim = make_line("layout-1", "0", [(0, 0), (10, 0)])
        prim.block_attrs["layout_role"] = role
        rm = engine.match(prim)
        assert rm.matched is False
        assert rm.match_type == "ignored_layout"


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


# ── CODE 前缀匹配(决策:CODE 双字段)──────────────────

class TestMatchByCodePrefix:
    def test_bat_prefix_in_middle_to_imb(self, engine, make_point):
        """IMB 的 CODE 格式 JAD-MAR-BAT-0001(BAT- 在工程代号后),子串匹配命中"""
        prim = make_point("h1", "0", 1, 2)
        prim.instance_code = "JAD-MAR-BAT-0001"
        rm = engine.match(prim)
        assert rm.matched and rm.match_type == "code_prefix"
        assert rm.target_code == "4101011"

    def test_bpe_prefix_at_start_to_boite(self, engine, make_point):
        """BOITE 的 CODE 格式 BPE-JAD-MAR-1021(前缀在开头)"""
        prim = make_point("h1", "0", 1, 2)
        prim.instance_code = "BPE-JAD-MAR-1021"
        rm = engine.match(prim)
        assert rm.matched and rm.target_code == "4103011"

    def test_cdi_prefix_to_cable(self, engine, make_line):
        prim = make_line("h1", "0", [(0, 0), (10, 0)])
        prim.instance_code = "CDI-UNF-BRD02-HCA02-08-004-16F-0525"
        rm = engine.match(prim)
        assert rm.matched and rm.target_code == "4203011"

    def test_iam_prefix_via_block_attrs(self, engine, make_point):
        """INSERT 路径:CODE 在 block_attrs 值里(match_by_text 不读 block_attrs)"""
        prim = make_point("h1", "0", 1, 2)
        prim.block_attrs = {"att_CODE": "IAM-CHA-001"}
        rm = engine.match(prim)
        assert rm.matched and rm.match_type == "code_prefix"
        assert rm.target_code == "4104011"

    def test_code_prefix_beats_geometry(self, engine, make_point):
        """layer='0' + code='BAT-0001' + Point:code_prefix 短路,不让 geometry(4101000) 压过"""
        prim = make_point("h1", "0", 1, 2)
        prim.instance_code = "BAT-0001"
        rm = engine.match(prim)
        assert rm.target_code == "4101011"  # code_prefix 的,不是 geometry 的 4101000
        assert rm.match_type == "code_prefix"

    def test_layer_still_beats_code_prefix(self, engine, make_point):
        """layer='IMB' + code='BAT-0001':exact_layer 短路,code_prefix 不跑"""
        prim = make_point("h1", "IMB", 1, 2)
        prim.instance_code = "BAT-0001"
        rm = engine.match(prim)
        assert rm.match_type == "exact_layer" and rm.target_code == "4101011"

    def test_no_code_falls_to_geometry(self, engine, make_point):
        """无 instance_code + 无 block_attrs CODE:code_prefix 不命中,落 geometry"""
        prim = make_point("h1", "0", 1, 2)
        rm = engine.match(prim)
        assert rm.match_type == "geometry_pattern"  # 兜底 4101000

    def test_text_content_not_mistaken_as_code(self, engine, make_point):
        """text='基站设备' 不含 FTTH 前缀,code_prefix 不命中,落 text_pattern"""
        prim = make_point("h1", "0", 1, 2)
        prim.text_content = "基站设备"
        rm = engine.match(prim)
        assert rm.target_code == "4102011"  # text_pattern,不是 code_prefix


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


# ── 版面过滤 ignored_name_patterns ──────────────────

class TestIgnoredLayout:
    """版面要素(图框/图例/指北针/轮廓)预过滤,优先于所有匹配路"""

    def _prim(self, layer, make_point):
        return make_point("h1", layer, 1, 2)

    def test_outline_ignored(self, engine, make_point):
        rm = engine.match(self._prim("OUTLINE", make_point))
        assert rm.match_type == "ignored_layout"
        assert rm.matched is False

    def test_compass_ignored(self, engine, make_point):
        rm = engine.match(self._prim("COMPASS", make_point))
        assert rm.match_type == "ignored_layout"

    def test_boeder_ignored(self, engine, make_point):
        """摩洛哥 AGA 的 BORDER 拼写错 BOEDER"""
        rm = engine.match(self._prim("BOEDER", make_point))
        assert rm.match_type == "ignored_layout"

    def test_base_map_ignored(self, engine, make_point):
        """印尼 Base Map 制图底图(含 BASIC MAP/BOUNDARY CLUSTER 变体)→ ignored"""
        for layer in ("Base Map", "BASIC MAP", "BOUNDARY CLUSTER"):
            rm = engine.match(self._prim(layer, make_point))
            assert rm.match_type == "ignored_layout", f"{layer} 未被 ignored"

    def test_frame_ignored(self, engine, make_point):
        rm = engine.match(self._prim("FRAME", make_point))
        assert rm.match_type == "ignored_layout"

    def test_layer_zero_not_ignored(self, engine, make_point):
        """CAD 默认层 "0" 可能含真实数据,不进 ignored pattern"""
        rm = engine.match(self._prim("0", make_point))
        assert rm.match_type != "ignored_layout"

    def test_real_layer_not_ignored(self, engine, make_point):
        """真实业务层(CABLE)不被误过滤"""
        rm = engine.match(self._prim("CABLE", make_point))
        assert rm.match_type != "ignored_layout"


# ── 子类型提取 extract_subtype ──────────────────────

class TestExtractSubtype:
    def test_fdt_layer(self, app_config):
        from cad2gis.rule_engine import extract_subtype
        tables = load_mapping_tables(app_config)
        sub = extract_subtype("4103011", "FDT-72", "", "", tables["subtype_rules"])
        assert sub == "FDT"

    def test_slimbox_layer(self, app_config):
        from cad2gis.rule_engine import extract_subtype
        tables = load_mapping_tables(app_config)
        sub = extract_subtype("4103011", "Slimbox 12fo", "", "", tables["subtype_rules"])
        assert sub == "SLIMBOX"

    def test_closure_in_block_name(self, app_config):
        from cad2gis.rule_engine import extract_subtype
        tables = load_mapping_tables(app_config)
        sub = extract_subtype("4103011", "BOM", "144C New Closure", "", tables["subtype_rules"])
        assert sub == "CLOSURE"

    def test_no_match_returns_none(self, app_config):
        from cad2gis.rule_engine import extract_subtype
        tables = load_mapping_tables(app_config)
        sub = extract_subtype("4103011", "UNKNOWN_LAYER", "", "", tables["subtype_rules"])
        assert sub is None

    def test_cable_feeder(self, app_config):
        from cad2gis.rule_engine import extract_subtype
        tables = load_mapping_tables(app_config)
        sub = extract_subtype("4203011", "FEEDER CABLE", "", "", tables["subtype_rules"])
        assert sub == "FEEDER"


# ── IMB- 前缀(PTECH CODE 子类型前缀) ────────────────

class TestImbPrefix:
    def test_imb_prefix_maps_to_ptech(self, app_config):
        """IMB- 是 PTECH 层 CODE 子类型前缀(HCA 工程 TYPE=IMMEUBLE)"""
        tables = load_mapping_tables(app_config)
        prefixes = {r["prefix"]: r["target_code"] for r in tables["code_prefix_rules"]}
        assert prefixes.get("IMB-") == "4104011"

    def test_imb_prefix_matches(self, app_config, make_point):
        """instance_code 含 IMB- 前缀 → 命中 PTECH"""
        prim = make_point("h1", "UNKNOWN", 1, 2)
        prim.instance_code = "IMB-UNF-094"
        eng = RuleEngine(app_config)
        rm = eng.match(prim)
        assert rm.matched is True
        assert rm.match_type == "code_prefix"
        assert rm.target_code == "4104011"


# ── BOM 按长度分流(摩洛哥 AGA PBO 入户段体系)── #51 ──

class TestBomMapping:
    """BOM LineString 按长度分流:短线(<2m,箱体符号)→BOITE,长线(≥2m,入户缆段)→CABLE。"""

    def test_bom_long_line_to_cable(self, engine, make_line):
        """BOM 长线(length≥2)→ CABLE(4203011)exact_layer 命中"""
        rm = engine.match(make_line("h1", "BOM", [(0, 0), (10, 0)]))
        assert rm.matched is True
        assert rm.match_type == "exact_layer"
        assert rm.target_code == "4203011"

    def test_bom_short_line_to_boite(self, engine, make_line):
        """BOM 短线(length<2,箱体符号)→ BOITE(4103011)"""
        rm = engine.match(make_line("h1", "BOM", [(0, 0), (1, 0)]))  # length=1.0<2
        assert rm.matched is True
        assert rm.match_type == "exact_layer"
        assert rm.target_code == "4103011"

    def test_bom_point_falls_through(self, engine, make_point):
        """BOM Point 不匹配两行(geometry_type=LineString),落 geometry_pattern 兜底"""
        rm = engine.match(make_point("h1", "BOM", 1, 2))
        assert rm.match_type == "geometry_pattern"
        assert rm.target_code == "4101000"  # 未分类点


# ── PBO/BPE/BPI/PTO 无连字符前缀(修 #42 PBO242 漏匹配)── #51 ──

class TestCodePrefixNoHyphen:
    """CODE 无连字符(如 PBO242)的 FTTH 实例编号前缀匹配。"""

    def test_pbo_no_hyphen_matches(self, engine, make_point):
        prim = make_point("h1", "0", 1, 2)
        prim.instance_code = "PBO242"
        rm = engine.match(prim)
        assert rm.matched is True
        assert rm.match_type == "code_prefix"
        assert rm.target_code == "4103011"

    def test_bpe_no_hyphen_matches(self, engine, make_point):
        prim = make_point("h1", "0", 1, 2)
        prim.instance_code = "BPE1021"
        rm = engine.match(prim)
        assert rm.target_code == "4103011"

    def test_pto_no_hyphen_matches(self, engine, make_point):
        prim = make_point("h1", "0", 1, 2)
        prim.instance_code = "PTO0501"
        rm = engine.match(prim)
        assert rm.target_code == "4103011"

    def test_hyphen_variant_still_works(self, engine, make_point):
        """有连字符的 PBO- 仍匹配(兼容旧规则)"""
        prim = make_point("h1", "0", 1, 2)
        prim.instance_code = "PBO-JAD-MAR-1021"
        rm = engine.match(prim)
        assert rm.target_code == "4103011"


# ── 零碎层 keyword 补规则 ── #51 ──

class TestLayerKeywordMisc:
    """OLT/FTTS→SITE, CHAMBER→PTECH, GC EXISTING→INFRASTRUCTURE。"""

    def test_olt_to_site(self, engine, make_point):
        rm = engine.match(make_point("h1", "OLT", 1, 2))
        assert rm.matched is True
        assert rm.match_type == "layer_keyword"
        assert rm.target_code == "4102011"

    def test_new_duct_without_fdt_block_to_infrastructure(self, engine, make_point):
        rm = engine.match(make_point("h1", "New Duct", 1, 2))
        assert rm.match_type == "layer_keyword"
        assert rm.target_code == "4204011"

    def test_fdt_block_overrides_new_duct_layer(self, engine, make_point):
        prim = make_point("h1", "New Duct", 1, 2)
        prim.block_name = "FDT1111"
        rm = engine.match(prim)
        assert rm.match_type == "block_keyword"
        assert rm.target_code == "4103011"

    def test_ftts_to_site(self, engine, make_point):
        rm = engine.match(make_point("h1", "FTTS site", 1, 2))
        assert rm.target_code == "4102011"

    def test_gc_existing_to_infra(self, engine, make_line):
        rm = engine.match(make_line("h1", "GC EXISTING", [(0, 0), (10, 0)]))
        assert rm.match_type == "layer_keyword"
        assert rm.target_code == "4204011"


class TestIndonesiaProfileSupportSemantics:
    """印尼杆/非光学 CABLE 规则只在 Indonesia profile 内生效。"""

    def test_real_indonesia_pole_maps_to_ptech(self, make_point):
        engine = RuleEngine(resolved_builtin_profile("gorontalo_dmph.yaml"))
        prim = make_point("pole-1", "NEW POLE 7-3", 1, 2)
        prim.block_attrs["drawing_profile"] = "indonesia"

        rm = engine.match(prim)

        assert rm.match_type == "exact_layer"
        assert rm.target_code == "4104011"

    def test_indonesia_sling_wire_stays_in_drawing_cable_family(self, make_line):
        engine = RuleEngine(resolved_builtin_profile("gorontalo_dmph.yaml"))
        prim = make_line("sling-1", "SLING WIRE", [(0, 0), (10, 0)])
        prim.block_attrs["drawing_profile"] = "indonesia"

        rm = engine.match(prim)

        assert rm.match_type == "exact_layer"
        assert rm.target_code == "4203011"

    def test_pole_pattern_does_not_become_global_rule(self, engine, make_point):
        prim = make_point("pole-1", "NEW POLE 7-3", 1, 2)

        rm = engine.match(prim)

        assert rm.target_code == "4101000"
        assert rm.match_type == "geometry_pattern"
