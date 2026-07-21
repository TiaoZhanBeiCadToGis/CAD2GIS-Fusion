# -*- coding: utf-8 -*-
"""
semantic_mapper.py — 双引擎融合 + 置信度计算（层3c）

参照标准：
  [STD-14] 置信度框架 N₁∧N₂∧R⇒W
  [STD-15] 仅对低置信度样本触发 LLM
  [STD-13] 映射类型 1:1 / 1:n / n:1 / n:m
  [STD-30] 三引擎融合 + BFR 冲突消解

输入：List[CADPrimitive] + List[annotation]
输出：List[SemanticResult]

融合策略（规则优先 + LLM 补充）：
  1. 对每个图元调 RuleEngine.match → RuleMatch
  2. 用 ConfidenceFramework.compute(prim, rule_match) 算 (n1, n2, conf)
  3. 若 conf < confidence_threshold 且 enable_llm → 调 LLMEngine.enhance
  4. fuse_results：规则优先，LLM 仅在规则未命中或低置信度时补充
  5. review_required = (final_conf < threshold)
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from .models import (
    CADPrimitive,
    ConfidenceFramework,
    ExtCode,
    FinalSemanticResult,
    RuleMatch,
    SemanticResult,
)
from .rule_engine import RuleEngine
from .llm_engine import LLMEngine

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# 单图元语义映射
# ──────────────────────────────────────────────────────────────

def apply_rule_engine(
    prim: CADPrimitive,
    rule_engine: RuleEngine,
) -> Tuple[RuleMatch, float, float, float]:
    """调用 rule_engine.match() 得到 RuleMatch + 置信度三元组 [STD-14]

    Returns:
        (rule_match, n1, n2, final_confidence)
    """
    rm = rule_engine.match(prim)
    n1, n2, conf = ConfidenceFramework.compute(prim, rm)
    return rm, n1, n2, conf


def apply_llm_if_needed(
    prim: CADPrimitive,
    rule_confidence: float,
    rule_match: RuleMatch,
    llm_engine: Optional[LLMEngine],
    threshold: float,
    enable_llm: bool,
) -> Optional[SemanticResult]:
    """置信度 < threshold 时触发 LLM [STD-15]

    触发条件：enable_llm 且 rule_confidence < threshold
    （规则已高置信时不调 LLM，控制成本）

    Returns:
        LLM 的 SemanticResult 或 None（未触发 / LLM 不可用降级为低置信度）
    """
    if not enable_llm or llm_engine is None:
        return None
    if rule_confidence >= threshold:
        return None
    if rule_match.matched and rule_confidence > 0:
        # 规则命中但置信度中等，LLM 仍可补充（不强制）
        pass
    try:
        return llm_engine.enhance(prim, rule_match=rule_match)
    except Exception as ex:
        logger.debug("LLM 增强失败 handle=%s: %s", prim.handle, ex)
        return None


def fuse_results(
    prim: CADPrimitive,
    rule_match: RuleMatch,
    n1: float,
    n2: float,
    rule_conf: float,
    llm_result: Optional[SemanticResult],
    threshold: float,
    code_to_name: Optional[Dict[str, str]] = None,
) -> SemanticResult:
    """规则优先 + LLM 补充的融合策略 [STD-14][STD-30]

    融合规则：
      - 规则命中且 conf >= threshold：采用规则结果
      - 规则未命中 / 低置信度 且 LLM 可用且 LLM 置信度更高：采用 LLM 结果
      - 否则：采用规则结果（含低置信度），标 review_required
    """
    # 构建 rule 侧 SemanticResult
    ext_code = rule_match.ext_code
    if not ext_code:
        ext_code = ExtCode.from_geometry_type(
            prim.geometry_type_name,
            has_orientation=prim.orientation is not None,
        )

    rule_result = SemanticResult(
        handle=prim.handle,
        feature_type=_resolve_feature_name(rule_match, prim, code_to_name),
        standard_code=rule_match.target_code,
        confidence_geo=n1,
        confidence_sem=n2,
        confidence=rule_conf,
        source="RULE",
        mapping_type=rule_match.mapping_type,
        ext_code=ext_code,
        review_required=rule_conf < threshold,
    )

    # LLM 融合
    if llm_result is not None:
        llm_conf = llm_result.confidence
        # 规则未命中 或 LLM 置信度更高 → 采用 LLM
        if (not rule_match.matched) or (llm_conf > rule_conf and llm_conf > 0):
            llm_result.confidence_geo = n1
            llm_result.confidence_sem = max(n2, llm_conf)
            llm_result.confidence = max(llm_conf, rule_conf)
            llm_result.review_required = llm_result.confidence < threshold
            # 记录 BFR 冲突消解 [STD-30]
            if rule_match.matched and rule_match.target_code and \
                    llm_result.standard_code and \
                    rule_match.target_code != llm_result.standard_code:
                llm_result.conflict_hint = (
                    f"规则={rule_match.target_code}/{rule_match.target_name or ''}"
                    f" vs LLM={llm_result.standard_code}/{llm_result.feature_type}，"
                    f"取置信度高者"
                )
            return llm_result
        else:
            # 规则胜出，LLM 结果作为 hint 保留
            rule_result.llm_hint = llm_result.llm_hint
            if llm_result.conflict_hint:
                rule_result.conflict_hint = llm_result.conflict_hint

    return rule_result


def _resolve_feature_name(
    rule_match: RuleMatch,
    prim: CADPrimitive,
    code_to_name: Optional[Dict[str, str]] = None,
) -> str:
    """从 RuleMatch 解析特征类型名

    优先级：encoding_mapping.target_name > standard_categories[code] >
            layer_mapping.target_name > 图层名兜底
    （注意：gis_field 是字段名不是类型名，不采用）
    """
    # encoding_mapping_row 带有 target_name
    if rule_match.encoding_mapping_row is not None:
        nm = rule_match.encoding_mapping_row.target_name
        if nm:
            return nm
    # 从标准分类体系查 target_code → name
    if code_to_name and rule_match.target_code:
        nm = code_to_name.get(str(rule_match.target_code))
        if nm:
            return nm
    if rule_match.target_name:
        return rule_match.target_name
    return prim.layer or "未分类"


# ──────────────────────────────────────────────────────────────
# 跨图层组合映射（n:m）[STD-13]
# ──────────────────────────────────────────────────────────────

def handle_cross_layer_combination(
    prims: List[CADPrimitive],
    config,
) -> List[SemanticResult]:
    """n:m 跨图层组合映射 [STD-13]

    占位实现：当前规则表无 n:m 行，返回空列表。
    后续补全：点图层取位置 + 线图层取方向 → 组合要素。
    """
    # 检查是否有 n:m 映射规则
    mappings = getattr(config, "layer_mappings", []) or []
    has_nm = any(r.mapping_type == "n:m" for r in mappings)
    if has_nm:
        logger.info("检测到 n:m 映射规则，但当前为占位实现，跳过组合")
    return []


# ──────────────────────────────────────────────────────────────
# 主入口
# ──────────────────────────────────────────────────────────────

class SemanticMapper:
    """双引擎融合映射器

    遍历所有图元，返回带置信度的 SemanticResult 列表。
    """

    def __init__(
        self,
        config,
        rule_engine: Optional[RuleEngine] = None,
        llm_engine: Optional[LLMEngine] = None,
        enable_llm: bool = False,
    ):
        self.config = config
        self.rule_engine = rule_engine or RuleEngine(config)
        self.threshold = float(getattr(config, "confidence_threshold", 0.6))
        # 标准分类体系 code → name（供规则结果填 feature_type）
        self._code_to_name: Dict[str, str] = {}
        for c in (config.get("standard_categories") or []):
            if isinstance(c, dict) and c.get("code") and c.get("name"):
                self._code_to_name[str(c["code"])] = c["name"]
        # LLM 惰性初始化：enable_llm 且未注入时才创建
        self.enable_llm = enable_llm
        if enable_llm and llm_engine is None:
            try:
                llm_engine = LLMEngine(config)
            except Exception as ex:
                logger.warning("LLM 引擎初始化失败，降级为纯规则: %s", ex)
                self.enable_llm = False
        self.llm_engine = llm_engine

    def map_one(self, prim: CADPrimitive) -> SemanticResult:
        """单图元映射：规则→置信度→(LLM)→融合"""
        rm, n1, n2, conf = apply_rule_engine(prim, self.rule_engine)
        llm_result = apply_llm_if_needed(
            prim, conf, rm, self.llm_engine,
            self.threshold, self.enable_llm,
        )
        return fuse_results(
            prim, rm, n1, n2, conf, llm_result, self.threshold,
            code_to_name=self._code_to_name,
        )

    def map_all(
        self,
        primitives: List[CADPrimitive],
        annotations: Optional[List[CADPrimitive]] = None,
        on_progress=None,
    ) -> List[SemanticResult]:
        """主入口：遍历所有图元，返回 List[SemanticResult] [STD-14]"""
        results: List[SemanticResult] = []
        n_llm_triggered = 0
        n_review = 0

        for i, prim in enumerate(primitives):
            res = self.map_one(prim)
            if res.source == "LLM":
                n_llm_triggered += 1
            if res.review_required:
                n_review += 1
            results.append(res)

            if on_progress and (i + 1) % 500 == 0:
                try:
                    on_progress(f"[map] 已映射 {i + 1}/{len(primitives)}")
                except Exception:
                    pass

        # n:m 跨图层组合（占位）
        cross_results = handle_cross_layer_combination(primitives, self.config)
        results.extend(cross_results)

        logger.info(
            "语义映射完成: %d 图元, LLM触发 %d, 需人工复核 %d",
            len(primitives), n_llm_triggered, n_review,
        )
        if on_progress:
            try:
                on_progress(
                    f"[map] 完成: {len(results)} 结果, LLM触发 {n_llm_triggered}, 复核 {n_review}"
                )
            except Exception:
                pass
        return results


def map_all(
    primitives: List[CADPrimitive],
    config,
    annotations: Optional[List[CADPrimitive]] = None,
    enable_llm: bool = False,
    on_progress=None,
) -> List[SemanticResult]:
    """模块级便捷入口"""
    mapper = SemanticMapper(config, enable_llm=enable_llm)
    return mapper.map_all(primitives, annotations=annotations, on_progress=on_progress)
