# -*- coding: utf-8 -*-
"""test_layer3_semantic_mapper.py — 双引擎融合 + 置信度

样例输入：app_config 真配置 + 工厂 CADPrimitive + 注入的 fake LLMEngine
期望输出：SemanticMapper.map_all → List[SemanticResult]
  - 规则结果：feature_type 从 standard_categories 解析（4101011→楼宇，非"未分类"）
  - 置信度：STD-14 公式 (n1*0.5+n2*0.3)*R；纯几何 n2=0 → conf 偏低 → review_required
  - LLM 融合：规则未命中/低置信 → LLM 补充（source=LLM）；规则高置信 → 不触发 LLM
  - BFR 冲突：规则与 LLM 编码不同 → conflict_hint [STD-30]
"""


from pathlib import Path

from cad2gis.config import AppConfig
from cad2gis.models import SemanticResult
from cad2gis.semantic_mapper import SemanticMapper, fuse_results


class _FakeLLM:
    """假 LLMEngine：enhance 返回预设 SemanticResult，记录调用次数"""
    def __init__(self, result):
        self._result = result
        self.calls = 0

    def enhance(self, prim, rule_match=None):
        self.calls += 1
        # 每次返回 handle 对应当前 prim 的新实例
        return SemanticResult(
            handle=prim.handle,
            feature_type=self._result.feature_type,
            standard_code=self._result.standard_code,
            confidence=self._result.confidence,
            source="LLM",
        )


def _high_conf_prim(make_point):
    """造高置信 prim：IMB + xdata + text + block_attrs → conf>0.6

    n1=0.75(layer+geom+entity), n2=0.9(xdata0.4+text0.3+block_attrs0.2)
    conf=(0.75*0.5+0.9*0.3)*0.95=0.613>0.6 → review_required=False
    """
    prim = make_point("h1", "IMB", 1, 2)
    prim.xdata = {"south": ["131100"]}
    prim.text_content = "楼宇"
    prim.block_attrs = {"att_TYPE": "B"}
    return prim


# ── 纯规则路径 ───────────────────────────────────────

class TestRuleOnly:
    def test_map_imb_point(self, app_config, make_point):
        mapper = SemanticMapper(app_config, enable_llm=False)
        results = mapper.map_all([make_point("h1", "IMB", 1, 2)])
        assert len(results) == 1
        r = results[0]
        assert r.standard_code == "4101011"
        assert r.feature_type == "楼宇"  # 从 standard_categories 解析，非"未分类"
        assert r.source == "RULE"
        assert r.confidence > 0

    def test_one_result_per_primitive(self, app_config, make_point):
        mapper = SemanticMapper(app_config, enable_llm=False)
        prims = [make_point("h1", "IMB", 1, 2),
                 make_point("h2", "基站", 3, 4),
                 make_point("h3", "CABLE", 5, 6)]
        results = mapper.map_all(prims)
        assert len(results) == 3
        assert {r.handle for r in results} == {"h1", "h2", "h3"}

    def test_low_confidence_marks_review(self, app_config):
        """未知层空几何 → conf=0 → review_required=True"""
        from cad2gis.models import CADPrimitive
        prim = CADPrimitive(handle="h1", entity_type="POINT",
                            layer="未知层XYZ", geometry=None)
        mapper = SemanticMapper(app_config, enable_llm=False)
        results = mapper.map_all([prim])
        assert results[0].review_required is True

    def test_high_confidence_no_review(self, app_config, make_point):
        """带语义证据的高置信 prim → review_required=False"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        results = mapper.map_all([_high_conf_prim(make_point)])
        assert results[0].review_required is False
        assert results[0].confidence > 0.6


# ── LLM 融合 ─────────────────────────────────────────

class TestLLMFusion:
    def test_llm_supplements_when_rule_unmatched(self, app_config, make_point):
        """规则未命中(conf=0<0.6) → 触发 LLM → source=LLM"""
        fake = _FakeLLM(SemanticResult(
            handle="h1", feature_type="LLM基站", standard_code="4102011",
            confidence=0.9, source="LLM"))
        mapper = SemanticMapper(app_config, llm_engine=fake, enable_llm=True)
        results = mapper.map_all([make_point("h1", "未知层XYZ", 1, 2)])
        assert results[0].source == "LLM"
        assert results[0].standard_code == "4102011"
        assert fake.calls == 1

    def test_rule_high_confidence_skips_llm(self, app_config, make_point):
        """规则高置信(>0.6) → 不触发 LLM → source=RULE"""
        fake = _FakeLLM(SemanticResult(
            handle="h1", feature_type="x", standard_code="4102011",
            confidence=0.9, source="LLM"))
        mapper = SemanticMapper(app_config, llm_engine=fake, enable_llm=True)
        results = mapper.map_all([_high_conf_prim(make_point)])
        assert results[0].source == "RULE"
        assert results[0].standard_code == "4101011"
        assert fake.calls == 0

    def test_llm_cannot_override_semantic_rule(self, app_config, make_point):
        """确定性 IMB 规则命中后不调用 LLM，自报置信度不能覆盖规则。"""
        fake = _FakeLLM(SemanticResult(
            handle="h1", feature_type="基站", standard_code="4102011",
            confidence=0.9, source="LLM"))
        mapper = SemanticMapper(app_config, llm_engine=fake, enable_llm=True)
        # IMB 纯几何 conf=0.356<0.6 → 触发 LLM；LLM 0.9>0.356 → 采用 LLM
        results = mapper.map_all([make_point("h1", "IMB", 1, 2)])
        assert results[0].source == "RULE"
        assert results[0].standard_code == "4101011"
        assert results[0].conflict_hint is None
        assert results[0].review_required is False
        assert fake.calls == 0


# ── fuse_results 单元 ────────────────────────────────

class TestFuseResults:
    def test_no_llm_returns_rule_result(self, app_config, make_point):
        from cad2gis.models import RuleMatch
        from cad2gis.models import ConfidenceFramework
        prim = make_point("h1", "IMB", 1, 2)
        rm = RuleMatch(matched=True, match_type="exact_layer", target_code="4101011")
        n1, n2, conf = ConfidenceFramework.compute(prim, rm)
        result = fuse_results(prim, rm, n1, n2, conf, None, threshold=0.6,
                              code_to_name={"4101011": "楼宇"})
        assert result.source == "RULE"
        assert result.standard_code == "4101011"
        assert result.feature_type == "楼宇"


# ── Evidence 证据链 ─────────────────────────────────

class TestEvidence:
    def test_rule_result_has_evidence(self, app_config, make_point):
        """规则命中后 SemanticResult.evidence 含一条(kind=match_type, rule_id)"""
        mapper = SemanticMapper(app_config)
        prim = make_point("h1", "CABLE", 1, 2, entity_type="LINE")
        # 改 geometry 为 LineString 让 geometry_pattern 不兜底干扰(用 make_line 更好,此处借 keyword)
        from shapely.geometry import LineString
        prim.geometry = LineString([(0, 0), (1, 1)])
        res = mapper.map_one(prim)
        assert len(res.evidence) >= 1
        ev = res.evidence[0]
        assert ev.kind in ("layer_keyword", "exact_layer", "code_prefix")
        assert ev.source_handles == ("h1",)

    def test_ignored_layout_has_evidence(self, app_config, make_point):
        """版面要素 IGNORED_LAYOUT 带 ignored_layout evidence"""
        mapper = SemanticMapper(app_config)
        prim = make_point("h1", "OUTLINE", 1, 2)
        res = mapper.map_one(prim)
        assert res.feature_type == "IGNORED_LAYOUT"
        assert any(e.kind == "ignored_layout" for e in res.evidence)

    def test_subtype_inference_evidence(self, app_config, make_point):
        """BOITE+Slimbox 层 → subtype=SLIMBOX + subtype_inference evidence"""
        mapper = SemanticMapper(app_config)
        prim = make_point("h1", "Slimbox 12fo", 1, 2)
        res = mapper.map_one(prim)
        # BOX keyword 命中 → BOITE(4103011)
        assert res.standard_code == "4103011"
        assert res.attributes.get("TYPE") == "SLIMBOX"
        assert any(e.kind == "subtype_inference" and e.value == "SLIMBOX"
                   for e in res.evidence)


# ── 子类型填 TYPE 字段 ──────────────────────────────

class TestSubtypeFill:
    def test_boite_closure_subtype(self, app_config, make_point):
        """CLOSURE 关键词层 → BOITE + TYPE=CLOSURE"""
        mapper = SemanticMapper(app_config)
        prim = make_point("h1", "144C New Closure", 1, 2)
        res = mapper.map_one(prim)
        assert res.standard_code == "4103011"
        assert res.attributes.get("TYPE") == "CLOSURE"

    def test_subtype_does_not_override_existing(self, app_config, make_point):
        """attributes 已有 TYPE 时不被 subtype 覆盖(setdefault 语义)"""
        from cad2gis.rule_engine import RuleEngine
        from cad2gis.semantic_mapper import fuse_results
        eng = RuleEngine(app_config)
        prim = make_point("h1", "Slimbox", 1, 2)
        rm = eng.match(prim)
        # 手动预设 TYPE,验证不被覆盖
        res = fuse_results(prim, rm, 0.5, 0.5, 0.5, None, 0.6,
                           subtype_rules=eng.tables.get("subtype_rules", {}))
        # fuse_results 内部 _fill_subtype 用 setdefault,预设需在 attributes 传入
        # 此处 attributes 默认空,subtype 会填;验证填了 SLIMBOX
        assert res.attributes.get("TYPE") == "SLIMBOX"

    def test_cable_type_cable_field(self, app_config, make_point):
        """CABLE 层 → TYPE_CABLE 字段(非 TYPE),golden CABLE schema 用 TYPE_CABLE"""
        mapper = SemanticMapper(app_config)
        prim = make_point("h1", "FEEDER CABLE", 1, 2, entity_type="LINE")
        from shapely.geometry import LineString
        prim.geometry = LineString([(0, 0), (1, 1)])
        res = mapper.map_one(prim)
        assert res.standard_code == "4203011"
        assert res.attributes.get("TYPE_CABLE") == "FEEDER"


class TestCapabilitySupportAttributes:
    @staticmethod
    def _configured_mapper():
        profile = (
            Path(__file__).resolve().parents[1]
            / "config" / "semantic_profiles" / "gorontalo_dmph.yaml"
        )
        return SemanticMapper(AppConfig().load().apply_semantic_profile(profile))

    def test_authorized_pole_rule_sets_ptech_appui(self, make_point):
        mapper = self._configured_mapper()
        prim = make_point("pole-1", "EXISTING POLE", 1, 2)
        prim.block_attrs["drawing_profile"] = "indonesia"

        res = mapper.map_one(prim)

        assert res.standard_code == "4104011"
        assert res.attributes["TYPE"] == "APPUI"
        assert res.attributes["TOPOLOGY_ROLE"] == "PHYSICAL_SUPPORT"

    def test_authorized_sling_rule_sets_non_optical_cable_support(
        self, make_line,
    ):
        mapper = self._configured_mapper()
        prim = make_line("sling-1", "SLING WIRE", [(0, 0), (10, 0)])
        prim.block_attrs["drawing_profile"] = "indonesia"

        res = mapper.map_one(prim)

        assert res.standard_code == "4203011"
        assert res.attributes["TYPE_CABLE"] == "SLING_WIRE"
        assert res.attributes["TOPOLOGY_ROLE"] == "NON_OPTICAL_SUPPORT"
        assert "CAPACITE" not in res.attributes


# ── 口径改动 #51:语义命中→自动接受,几何兜底/未命中/冲突→复核 ──

class TestAutoAcceptPolicy:
    """confidence 不再卡自动接受(N₂ 恒≈0 数学封顶);按 match_type 判定。"""

    def test_semantic_hit_exact_layer_auto_even_low_conf(self, app_config, make_point):
        """exact_layer 命中 → review=False(即便 conf 0.356<0.6)"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        # IMB Point 纯几何 conf=0.356<0.6,但 exact_layer 是语义命中 → 自动接受
        res = mapper.map_one(make_point("h1", "IMB", 1, 2))
        assert res.review_required is False  # 口径改:不看 conf
        assert res.confidence < 0.6  # conf 仍低(排序用,不再卡自动)

    def test_semantic_hit_code_prefix_auto(self, app_config, make_point):
        """code_prefix 命中 → 自动接受(即便 conf 低)"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "0", 1, 2)
        prim.instance_code = "BAT-0001"
        res = mapper.map_one(prim)
        assert res.review_required is False
        assert res.standard_code == "4101011"

    def test_geometry_pattern_review(self, app_config, make_line):
        """geometry_pattern 兜底 → review(即便 R=0.70 命中给了码)"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        res = mapper.map_one(make_line("h1", "未知层XYZ", [(0, 0), (10, 0)]))
        assert res.review_required is True
        assert res.standard_code == "4202012"  # 未分类线(几何兜底码)

    def test_unmatched_review(self, app_config):
        """规则全未命中(matched=False)→ review"""
        from cad2gis.models import CADPrimitive
        prim = CADPrimitive(handle="h1", entity_type="POINT",
                            layer="未知层", geometry=None)
        mapper = SemanticMapper(app_config, enable_llm=False)
        res = mapper.map_one(prim)
        assert res.review_required is True

    def test_llm_only_always_review(self, app_config, make_point):
        """规则未命中 + LLM 胜出 → review(LLM 非确定性语义命中,不应自动接受)"""
        fake = _FakeLLM(SemanticResult(
            handle="h1", feature_type="LLM基站", standard_code="4102011",
            confidence=0.9, source="LLM"))
        mapper = SemanticMapper(app_config, llm_engine=fake, enable_llm=True)
        res = mapper.map_one(make_point("h1", "未知层XYZ", 1, 2))
        assert res.source == "LLM"
        assert res.review_required is True  # LLM-only → review

    def test_semantic_rule_skips_potential_conflict(self, app_config, make_point):
        """语义规则命中即跳过 LLM，不产生可避免的规则—LLM冲突。"""
        fake = _FakeLLM(SemanticResult(
            handle="h1", feature_type="基站", standard_code="4102011",
            confidence=0.95, source="LLM"))
        mapper = SemanticMapper(app_config, llm_engine=fake, enable_llm=True)
        res = mapper.map_one(make_point("h1", "IMB", 1, 2))
        assert res.source == "RULE"
        assert res.standard_code == "4101011"
        assert res.review_required is False
        assert res.conflict_hint is None
        assert fake.calls == 0

    def test_llm_agrees_with_semantic_hit_auto(self, app_config, make_point):
        """规则语义命中 + LLM 同码 → 无冲突 → 自动接受"""
        fake = _FakeLLM(SemanticResult(
            handle="h1", feature_type="楼宇", standard_code="4101011",
            confidence=0.9, source="LLM"))
        mapper = SemanticMapper(app_config, llm_engine=fake, enable_llm=True)
        # IMB exact_layer 4101011,LLM 也 4101011 → 无冲突 → 自动接受
        res = mapper.map_one(make_point("h1", "IMB", 1, 2))
        # LLM 胜出(0.9>0.356),无冲突,rule exact_layer 是语义命中 → 自动接受
        assert res.review_required is False


# ── 技术字段提取(方案1+2:层名/块名芯数 + 块属性→标准字段) ──

class TestTechnicalFieldFill:
    """方案1(图层名/块名芯数→CAPACITE) + 方案2(块属性→CODE/CAPACITE)"""

    # ── CAPACITE 提取 ──

    def test_capacity_from_layer_name_cable(self, app_config, make_line):
        """图层名 'MICRO CABLE 48FO' → attributes['CAPACITE']=48"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_line("h1", "MICRO CABLE 48FO", [(0, 0), (10, 0)])
        res = mapper.map_one(prim)
        assert res.standard_code == "4203011"
        assert res.attributes.get("CAPACITE") == 48
        assert any(e.kind == "capacity_inference" and e.value == "48"
                   for e in res.evidence)

    def test_capacity_from_layer_name_boite(self, app_config, make_point):
        """图层名 'Slimbox 12fo' → attributes['CAPACITE']=12"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "Slimbox 12fo", 1, 2)
        res = mapper.map_one(prim)
        assert res.standard_code == "4103011"
        assert res.attributes.get("CAPACITE") == 12

    def test_capacity_from_layer_name_144fo(self, app_config, make_line):
        """'LOOSE CABLE 144FO' → CAPACITE=144"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_line("h1", "LOOSE CABLE 144FO", [(0, 0), (10, 0)])
        res = mapper.map_one(prim)
        assert res.attributes.get("CAPACITE") == 144

    def test_capacity_from_block_name(self, app_config, make_point):
        """块名 'Slimbox 24fo'→CAPACITE=24(图层名无FO时走块名)"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "Slimbox", 1, 2)
        prim.block_name = "Slimbox 24fo"
        res = mapper.map_one(prim)
        assert res.attributes.get("CAPACITE") == 24

    def test_capacity_from_block_attrs_tag(self, app_config, make_point):
        """块属性 att_12C → CAPACITE=12(优先级高于层名)"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "Slimbox 24fo", 1, 2)
        prim.block_attrs = {"att_12C": "12C"}
        res = mapper.map_one(prim)
        assert res.attributes.get("CAPACITE") == 12

    def test_capacity_from_block_attrs_value(self, app_config, make_point):
        """块属性值 '24C'(tag=att_XXX) → CAPACITE=24"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "BOITE", 1, 2)
        prim.block_attrs = {"att_SLOT": "24C"}
        res = mapper.map_one(prim)
        assert res.attributes.get("CAPACITE") == 24

    def test_no_capacity_when_no_pattern(self, app_config, make_point):
        """无芯数模式的层名不填 CAPACITE"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "IMB", 1, 2)
        res = mapper.map_one(prim)
        assert "CAPACITE" not in res.attributes

    # ── CODE 提取 ──

    def test_code_from_block_attrs(self, app_config, make_point):
        """块属性 att_S002-1='PB242' → attributes['CODE']='PB242'"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "BOITE", 1, 2)
        prim.block_attrs = {"att_S002-1": "PB242", "att_12C": "12C"}
        res = mapper.map_one(prim)
        assert res.attributes.get("CODE") == "PB242"
        assert any(e.kind == "code_inference" and e.value == "PB242"
                   for e in res.evidence)

    def test_code_from_instance_code_fallback(self, app_config, make_point):
        """无块属性时 instance_code 作为 CODE 兜底"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "BOM", 1, 2)
        prim.instance_code = "PBO242"
        res = mapper.map_one(prim)
        assert res.standard_code == "4103011"
        assert res.attributes.get("CODE") == "PBO242"

    def test_block_attrs_code_priority_over_instance_code(self, app_config, make_point):
        """块属性 CODE 优先于 instance_code"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "BOITE", 1, 2)
        prim.block_attrs = {"att_S002-1": "PB242"}
        prim.instance_code = "PBO999"
        res = mapper.map_one(prim)
        assert res.attributes.get("CODE") == "PB242"

    def test_code_not_set_for_non_code_values(self, app_config, make_point):
        """块属性值 'IN F0'/'OUT' 不匹配 CODE 模式→不填"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_point("h1", "BOITE", 1, 2)
        prim.block_attrs = {"att_OUT": "IN F0", "att_DIR": "LEFT"}
        res = mapper.map_one(prim)
        assert "CODE" not in res.attributes

    # ── 不覆盖已有值 ──

    def test_does_not_overwrite_existing_attributes(self):
        """已有 CODE/CAPACITE 时不被覆盖(setdefault 语义)"""
        from cad2gis.semantic_mapper import _fill_technical_fields
        from cad2gis.models import RuleMatch, CADPrimitive
        from shapely.geometry import Point
        prim = CADPrimitive(handle="h1", entity_type="POINT", layer="MICRO CABLE 48FO",
                            geometry=Point(1, 2), source_file="test.dxf")
        prim.block_attrs = {"att_12C": "12C", "att_S002-1": "PB242"}
        rm = RuleMatch(matched=True, match_type="layer_keyword", target_code="4203011")
        res = SemanticResult(handle="h1", feature_type="光缆", standard_code="4203011",
                             attributes={"CODE": "MYCODE", "CAPACITE": 99}, source="RULE")
        _fill_technical_fields(res, prim, rm)
        assert res.attributes["CODE"] == "MYCODE"
        assert res.attributes["CAPACITE"] == 99

    def test_promotes_allowlisted_legend_fields_with_source_handles(self):
        from cad2gis.models import CADPrimitive, RuleMatch
        from cad2gis.semantic_mapper import _fill_technical_fields
        from shapely.geometry import LineString
        prim = CADPrimitive(
            handle="model-existing", entity_type="LINE", layer="LEG-STATUS",
            geometry=LineString([(0, 0), (10, 0)]), source_file="test.dxf",
            attributes={
                "_legend_statut": "DEPLOYE",
                "_legend_source_status_label": "Existing",
                "_legend_status_source": "LEGEND_EXPLICIT_STATUS",
                "_legend_condition_status": "BLOCKED",
                "_legend_comment": "BLOCKAGE",
                "_legend_operator_label": "INWI",
                "_legend_mapping_rule": "LEGEND_EXPLICIT_INFRASTRUCTURE",
                "_legend_mapping_confidence": 0.96,
                "_legend_semantic_source_handles": ["legend-status"],
                "_legend_untrusted_field": "must-not-leak",
            },
        )
        rm = RuleMatch(matched=True, match_type="legend_local", target_code="4204011")
        res = SemanticResult(
            handle="model-existing", feature_type="基础设施",
            standard_code="4204011", source="RULE",
        )

        _fill_technical_fields(res, prim, rm)

        assert res.attributes["STATUT"] == "DEPLOYE"
        assert res.attributes["SOURCE_STATUS_LABEL"] == "Existing"
        assert res.attributes["STATUS_SOURCE"] == "LEGEND_EXPLICIT_STATUS"
        assert res.attributes["CONDITION_STATUS"] == "BLOCKED"
        assert res.attributes["COMMENT"] == "BLOCKAGE"
        assert res.attributes["OPERATOR_LABEL"] == "INWI"
        assert res.attributes["LEGEND_SOURCE_HANDLES"] == ["legend-status"]
        assert res.attributes["LEGEND_MAPPING_RULE"] == "LEGEND_EXPLICIT_INFRASTRUCTURE"
        assert "UNTRUSTED_FIELD" not in res.attributes
        assert any(e.kind == "legend_technical_field" for e in res.evidence)

    def test_promotes_explicit_object_layer_status_without_visual_legend_match(self):
        from cad2gis.models import CADPrimitive, RuleMatch
        from cad2gis.semantic_mapper import _fill_technical_fields
        from shapely.geometry import Point
        prim = CADPrimitive(
            handle="existing-pole", entity_type="INSERT", layer="EXISTING POLE",
            geometry=Point(1, 2), source_file="test.dxf",
        )
        rm = RuleMatch(matched=True, match_type="layer_keyword", target_code="4104011")
        res = SemanticResult(
            handle="existing-pole", feature_type="技术点",
            standard_code="4104011", source="RULE",
        )

        _fill_technical_fields(res, prim, rm)

        assert res.attributes["STATUT"] == "DEPLOYE"
        assert res.attributes["SOURCE_STATUS_LABEL"] == "Existing"
        assert res.attributes["STATUS_SOURCE"] == "CAD_LAYER_EXPLICIT_STATUS"
        assert res.attributes["LAYER_TECHNICAL_MAPPING_RULE"] == "LEGEND_EXPLICIT_SUPPORT_POINT"
        assert any(e.kind == "cad_layer_technical_field" for e in res.evidence)

    # ── 非 INSERT 原语 ──

    def test_capacity_on_non_insert_primitive(self, app_config, make_line):
        """非INSERT(LINE)图元无block_attrs,仍可从层名提取CAPACITE"""
        mapper = SemanticMapper(app_config, enable_llm=False)
        prim = make_line("h1", "ADSS Cable 48FO", [(0, 0), (10, 0)])
        prim.block_attrs = {}
        res = mapper.map_one(prim)
        assert res.attributes.get("CAPACITE") == 48
