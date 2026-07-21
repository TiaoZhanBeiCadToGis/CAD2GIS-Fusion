# -*- coding: utf-8 -*-
"""test_layer3_semantic_mapper.py — 双引擎融合 + 置信度

样例输入：app_config 真配置 + 工厂 CADPrimitive + 注入的 fake LLMEngine
期望输出：SemanticMapper.map_all → List[SemanticResult]
  - 规则结果：feature_type 从 standard_categories 解析（4101011→楼宇，非"未分类"）
  - 置信度：STD-14 公式 (n1*0.5+n2*0.3)*R；纯几何 n2=0 → conf 偏低 → review_required
  - LLM 融合：规则未命中/低置信 → LLM 补充（source=LLM）；规则高置信 → 不触发 LLM
  - BFR 冲突：规则与 LLM 编码不同 → conflict_hint [STD-30]
"""

import pytest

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

    def test_conflict_hint_when_rule_and_llm_disagree(self, app_config, make_point):
        """规则低置信命中(IMB 4101011) + LLM 高置信不同码(4102011) → 采用 LLM + conflict_hint [STD-30]"""
        fake = _FakeLLM(SemanticResult(
            handle="h1", feature_type="基站", standard_code="4102011",
            confidence=0.9, source="LLM"))
        mapper = SemanticMapper(app_config, llm_engine=fake, enable_llm=True)
        # IMB 纯几何 conf=0.356<0.6 → 触发 LLM；LLM 0.9>0.356 → 采用 LLM
        results = mapper.map_all([make_point("h1", "IMB", 1, 2)])
        assert results[0].source == "LLM"
        assert results[0].standard_code == "4102011"
        assert results[0].conflict_hint is not None


# ── fuse_results 单元 ────────────────────────────────

class TestFuseResults:
    def test_no_llm_returns_rule_result(self, app_config, make_point):
        from cad2gis.models import CADPrimitive, RuleMatch
        from cad2gis.models import ConfidenceFramework
        prim = make_point("h1", "IMB", 1, 2)
        rm = RuleMatch(matched=True, match_type="exact_layer", target_code="4101011")
        n1, n2, conf = ConfidenceFramework.compute(prim, rm)
        result = fuse_results(prim, rm, n1, n2, conf, None, threshold=0.6,
                              code_to_name={"4101011": "楼宇"})
        assert result.source == "RULE"
        assert result.standard_code == "4101011"
        assert result.feature_type == "楼宇"
