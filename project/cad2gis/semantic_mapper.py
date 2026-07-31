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
import re
from typing import Any, Dict, List, Optional, Tuple

from .models import (
    CADPrimitive,
    ConfidenceFramework,
    Evidence,
    ExtCode,
    FinalSemanticResult,
    RuleMatch,
    SemanticResult,
)
from .rule_engine import RuleEngine, extract_subtype
from .llm_engine import LLMEngine
from .utils import _CODE_VALUE_RE

logger = logging.getLogger(__name__)


# 语义命中 match_type 集合(口径改动 #51):
# 这些命中走"自动接受"——规则已确定语义,无需人工复核。
# 不在集合内(→ review):geometry_pattern(几何兜底,无语义)/ none(未命中)/ ignored_layout。
# confidence 不再卡自动接受,降级为复核队列排序用(N₂ 恒≈0 致数学封顶,见 docs/progress/CHANGELOG #51)。
SEMANTIC_HIT_MATCH_TYPES = frozenset({
    "exact_layer",      # R=0.95 图层名精确匹配
    "code_prefix",      # R=0.85 INSTANCE_CODE 前缀
    "layer_keyword",    # R=0.80 图层名关键词
    "xdata_pattern",    # R=0.80 XData 应用名
    "text_pattern",     # R=0.65 文字模式
})


def _should_review(rule_match: RuleMatch, has_conflict: bool = False) -> bool:
    """口径改动 #51:按 match_type 判定 review_required,不再用 confidence < threshold。

    - 冲突(规则 vs LLM target_code 不一致)→ review
    - 规则未命中(matched=False / match_type="none")→ review
    - 几何兜底(geometry_pattern)→ review
    - 语义命中集合 + 无冲突 → 自动接受 (review=False)
    """
    if has_conflict or not rule_match.matched:
        return True
    return rule_match.match_type not in SEMANTIC_HIT_MATCH_TYPES


# ── 技术字段提取(方案1+2:层名/块名芯数 + 块属性→标准字段) ──

# 从图层名/块名提取芯数: "MICRO CABLE 48FO" → 48, "Slimbox 12fo" → 12
_FIBER_COUNT_RE = re.compile(r'(\d+)\s*(?:FO|fo)\b')

# 从块属性 tag/value 提取容量: att_12C / "12C"
_CAPACITY_TAG_RE = re.compile(r'^(\d+)C$')


def _fill_technical_fields(
    result: SemanticResult,
    prim: CADPrimitive,
    rule_match: RuleMatch,
) -> None:
    """从图层名/块名/块属性提取技术字段(CODE/CAPACITE),不覆盖已有值。

    优先级:块属性(att_12C/att_S002-1) > 图层名 > 块名 > instance_code。
    覆盖 CAD 制图图纸实际自带的业务数据:箱体编码(PB242)、芯数(12C/48FO)。
    """
    block_attrs: Dict[str, Any] = getattr(prim, "block_attrs", {}) or {}
    layer_name: str = prim.layer or ""
    block_name: str = getattr(prim, "block_name", "") or ""

    # ── CAPACITE: 芯数/容量 ──
    capacity: Optional[int] = None

    # 1) 块属性: att_12C → 12, att_24C → 24
    for key, val in block_attrs.items():
        if not isinstance(key, str) or not key.startswith("att_"):
            continue
        tag_suffix = key[4:]
        m = _CAPACITY_TAG_RE.match(tag_suffix)
        if m:
            capacity = int(m.group(1))
            break
        if isinstance(val, str):
            m = _CAPACITY_TAG_RE.match(val.strip())
            if m:
                capacity = int(m.group(1))
                break

    # 2) 图层名: "MICRO CABLE 48FO" → 48
    if capacity is None:
        m = _FIBER_COUNT_RE.search(layer_name)
        if m:
            capacity = int(m.group(1))

    # 3) 块名: "Slimbox 24fo" → 24
    if capacity is None and block_name:
        m = _FIBER_COUNT_RE.search(block_name)
        if m:
            capacity = int(m.group(1))

    if capacity is not None and "CAPACITE" not in result.attributes:
        result.attributes["CAPACITE"] = capacity
        result.evidence.append(
            Evidence("capacity_inference", str(capacity), "capacity_rule", (prim.handle,))
        )

    # ── CODE: 编码 ──
    code: Optional[str] = None

    # 1) 块属性 value: att_S002-1="PB242" → "PB242"
    for key, val in block_attrs.items():
        if not isinstance(key, str) or not key.startswith("att_"):
            continue
        if isinstance(val, str) and val.strip():
            v = val.strip()
            if _CODE_VALUE_RE.match(v):
                code = v
                break

    # 2) instance_code(已由 input_parser/_stage2b_link_codes 填好)
    if code is None:
        ic = getattr(prim, "instance_code", None)
        if ic:
            code = ic

    if code is not None and "CODE" not in result.attributes:
        result.attributes["CODE"] = code
        result.evidence.append(
            Evidence("code_inference", code, "code_rule", (prim.handle,))
        )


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
    subtype_rules: Optional[Dict] = None,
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
        review_required=_should_review(rule_match),
    )
    # 决策证据链:从 rule_match.match_type + 命中行构造一条 Evidence [移植队友]
    _append_rule_evidence(rule_result, prim, rule_match)
    # 子类型提取:填 TYPE/TYPE_CABLE 属性(不覆盖已有值)
    _fill_subtype(rule_result, prim, rule_match, subtype_rules)
    # 技术字段提取:填 CODE/CAPACITE(不覆盖已有值,方案1+2)
    _fill_technical_fields(rule_result, prim, rule_match)

    # LLM 融合
    if llm_result is not None:
        llm_conf = llm_result.confidence
        # 规则未命中 或 LLM 置信度更高 → 采用 LLM
        if (not rule_match.matched) or (llm_conf > rule_conf and llm_conf > 0):
            llm_result.confidence_geo = n1
            llm_result.confidence_sem = max(n2, llm_conf)
            llm_result.confidence = max(llm_conf, rule_conf)
            # 冲突判定 [STD-30]:规则与 LLM target_code 都非空且不一致
            has_conflict = bool(
                rule_match.matched and rule_match.target_code
                and llm_result.standard_code
                and rule_match.target_code != llm_result.standard_code
            )
            if has_conflict:
                llm_result.conflict_hint = (
                    f"规则={rule_match.target_code}/{rule_match.target_name or ''}"
                    f" vs LLM={llm_result.standard_code}/{llm_result.feature_type}，"
                    f"取置信度高者"
                )
            # 口径改动 #51:按 match_type + 冲突 判定 review,不再用 confidence < threshold。
            # LLM 胜出时:rule 未命中→review;rule 语义命中+LLM 同码→auto;冲突→review。
            llm_result.review_required = _should_review(rule_match, has_conflict=has_conflict)
            # LLM 胜出:把规则侧 evidence 作为补充证据 append
            for ev in rule_result.evidence:
                llm_result.evidence.append(ev)
            # LLM 胜出:也填技术字段(不覆盖 LLM 已有值)
            _fill_technical_fields(llm_result, prim, rule_match)
            return llm_result
        else:
            # 规则胜出，LLM 结果作为 hint 保留
            rule_result.llm_hint = llm_result.llm_hint
            if llm_result.conflict_hint:
                rule_result.conflict_hint = llm_result.conflict_hint
            # LLM evidence 作为补充证据 append
            for ev in llm_result.evidence:
                rule_result.evidence.append(ev)

    return rule_result


def _append_rule_evidence(
    result: SemanticResult, prim: CADPrimitive, rule_match: RuleMatch,
) -> None:
    """从 rule_match.match_type + 命中行构造一条 Evidence 挂到 result.evidence。"""
    mt = rule_match.match_type or "none"
    value = None
    rule_id = None
    if mt == "exact_layer":
        value = prim.layer
        rule_id = (rule_match.layer_mapping_row.source_layer
                   if rule_match.layer_mapping_row else prim.layer)
    elif mt == "code_prefix":
        value = prim.instance_code or prim.text_content
        rule_id = "code_prefix"
    elif mt == "layer_keyword":
        value = prim.layer
        rule_id = "layer_keyword"
    elif mt == "xdata_pattern":
        value = (rule_match.encoding_mapping_row.source_code
                 if rule_match.encoding_mapping_row else None)
        rule_id = "xdata_pattern"
    elif mt == "text_pattern":
        value = prim.text_content
        rule_id = "text_pattern"
    elif mt == "geometry_pattern":
        value = prim.geometry_type_name
        rule_id = "geometry_pattern"
    elif mt == "ignored_layout":
        value = prim.layer
        rule_id = "ignored_name_pattern"
    result.evidence.append(Evidence(mt, value, rule_id, (prim.handle,)))


def _fill_subtype(
    result: SemanticResult, prim: CADPrimitive, rule_match: RuleMatch,
    subtype_rules: Optional[Dict],
) -> None:
    """从图层名/块名/文字提取子类型,填 TYPE(BOITE/PTECH/SITE)或 TYPE_CABLE(CABLE)。

    不覆盖已有值(setdefault 语义);子类型不影响 target_code 分类,只细化属性。
    无 subtype_rules 配置时跳过。
    """
    if not subtype_rules or not rule_match.target_code:
        return
    subtype = extract_subtype(
        rule_match.target_code,
        prim.layer or "",
        getattr(prim, "block_name", "") or "",
        prim.text_content or "",
        subtype_rules,
    )
    if not subtype:
        return
    # CABLE 用 TYPE_CABLE 字段(golden CABLE schema 有 TYPE_CABLE),其余用 TYPE
    field = "TYPE_CABLE" if rule_match.target_code == "4203011" else "TYPE"
    if field not in result.attributes:
        result.attributes[field] = subtype
        result.evidence.append(
            Evidence("subtype_inference", subtype, "subtype_rule", (prim.handle,))
        )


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
        # 版面要素(ignored_layout):不建业务要素,返回占位结果供 pipeline 跳过+计数
        if rm.match_type == "ignored_layout":
            res = SemanticResult(
                handle=prim.handle,
                feature_type="IGNORED_LAYOUT",
                standard_code="",
                confidence=1.0,
                source="RULE",
                review_required=False,
            )
            _append_rule_evidence(res, prim, rm)
            return res
        llm_result = apply_llm_if_needed(
            prim, conf, rm, self.llm_engine,
            self.threshold, self.enable_llm,
        )
        subtype_rules = self.rule_engine.tables.get("subtype_rules", {}) or {}
        return fuse_results(
            prim, rm, n1, n2, conf, llm_result, self.threshold,
            code_to_name=self._code_to_name,
            subtype_rules=subtype_rules,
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
