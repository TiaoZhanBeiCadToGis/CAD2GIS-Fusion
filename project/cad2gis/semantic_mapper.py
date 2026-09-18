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
  3. 仅 none/geometry_pattern 且 enable_llm → 调 LLMEngine.enhance
  4. fuse_results：确定性语义规则不可被 LLM 覆盖，LLM 只补充未识别候选
  5. review_required = (final_conf < threshold)
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .drawing_semantics import (
    TARGET_CODE_BY_LAYER,
    map_legend_text,
    parse_cable_specification,
)
from .llm_engine import LLMEngine
from .models import (
    CADPrimitive,
    ConfidenceFramework,
    Evidence,
    ExtCode,
    RuleMatch,
    SemanticResult,
)
from .rule_engine import RuleEngine, extract_subtype
from .utils import _CODE_VALUE_RE, extract_instance_code

logger = logging.getLogger(__name__)


# 语义命中 match_type 集合(口径改动 #51):
# 这些命中走"自动接受"——规则已确定语义,无需人工复核。
# 不在集合内(→ review):geometry_pattern(几何兜底,无语义)/ none(未命中)/ ignored_layout。
# confidence 不再卡自动接受,降级为复核队列排序用(N₂ 恒≈0 致数学封顶,见 docs/progress/CHANGELOG #51)。
SEMANTIC_HIT_MATCH_TYPES = frozenset({
    "exact_layer",      # R=0.95 图层名精确匹配
    "code_prefix",      # R=0.85 INSTANCE_CODE 前缀
    "block_keyword",    # R=0.85 INSERT 块名关键词
    "layer_keyword",    # R=0.80 图层名关键词
    "xdata_pattern",    # R=0.80 XData 应用名
    "text_pattern",     # R=0.65 文字模式
    "legend_local",     # drawing-local legend exact visual match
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

# 从块属性 tag/value 提取容量: att_12C / "12C"
_CAPACITY_TAG_RE = re.compile(r'^(\d+)C$')

# Only drawing-legend fields with an explicit, reviewed meaning may cross the
# primitive/result boundary.  Keeping this allowlist narrow prevents arbitrary
# legend text or future parser metadata from leaking into delivery attributes.
_LEGEND_TECHNICAL_FIELD_MAP = {
    "_legend_statut": "STATUT",
    "_legend_source_status_label": "SOURCE_STATUS_LABEL",
    "_legend_status_source": "STATUS_SOURCE",
    "_legend_condition_status": "CONDITION_STATUS",
    "_legend_comment": "COMMENT",
    "_legend_operator_label": "OPERATOR_LABEL",
}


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
    primitive_attrs: Dict[str, Any] = getattr(prim, "attributes", {}) or {}
    layer_name: str = prim.layer or ""
    block_name: str = getattr(prim, "block_name", "") or ""
    linked_text = (getattr(prim, "attributes", {}) or {}).get(
        "_semantic_text", []
    )
    if not isinstance(linked_text, list):
        linked_text = [str(linked_text)] if linked_text else []
    semantic_text = " ".join(str(value) for value in linked_text if value)
    text_corpus = " ".join(
        value for value in (layer_name, block_name, prim.text_content or "", semantic_text)
        if value
    )

    promoted_legend_fields: List[str] = []
    for source_field, target_field in _LEGEND_TECHNICAL_FIELD_MAP.items():
        value = primitive_attrs.get(source_field)
        if value in (None, "") or target_field in result.attributes:
            continue
        result.attributes[target_field] = value
        promoted_legend_fields.append(target_field)
    if promoted_legend_fields:
        handles = primitive_attrs.get("_legend_semantic_source_handles") or []
        if not isinstance(handles, list):
            handles = [handles]
        result.attributes.setdefault("LEGEND_SOURCE_HANDLES", handles)
        result.attributes.setdefault(
            "LEGEND_MAPPING_RULE", primitive_attrs.get("_legend_mapping_rule") or ""
        )
        confidence = primitive_attrs.get("_legend_mapping_confidence")
        if confidence not in (None, ""):
            result.attributes.setdefault("LEGEND_MAPPING_CONFIDENCE", confidence)
        result.evidence.append(Evidence(
            "legend_technical_field",
            ",".join(promoted_legend_fields),
            primitive_attrs.get("_legend_mapping_rule") or "legend_exact_visual_match",
            tuple(str(handle) for handle in handles if handle),
        ))

    # An object's own CAD layer is stronger evidence than a visual legend
    # association.  Promote only the same reviewed technical allowlist, and
    # only when the layer text maps to the already-selected business class.
    # This handles drawings where a legend sample is BYLAYER-coloured while
    # physical instances override the colour (for example EXISTING POLE).
    layer_mapping = map_legend_text(layer_name)
    expected_code = TARGET_CODE_BY_LAYER.get(layer_mapping.target_layer)
    if expected_code and expected_code == result.standard_code:
        layer_attrs = dict(layer_mapping.attributes)
        if layer_attrs.get("STATUS_SOURCE") == "LEGEND_EXPLICIT_STATUS":
            layer_attrs["STATUS_SOURCE"] = "CAD_LAYER_EXPLICIT_STATUS"
        promoted_layer_fields: List[str] = []
        for target_field in _LEGEND_TECHNICAL_FIELD_MAP.values():
            value = layer_attrs.get(target_field)
            if value in (None, "") or target_field in result.attributes:
                continue
            result.attributes[target_field] = value
            promoted_layer_fields.append(target_field)
        if promoted_layer_fields:
            result.attributes.setdefault(
                "LAYER_TECHNICAL_MAPPING_RULE", layer_mapping.evidence_rule
            )
            result.evidence.append(Evidence(
                "cad_layer_technical_field",
                ",".join(promoted_layer_fields),
                layer_mapping.evidence_rule,
                (prim.handle,),
            ))

    # ── CAPACITE: 芯数/容量 ──
    capacity: Optional[int] = None
    capacity_source = ""

    # Canonical numeric ATTRIBs are stronger than a layer/block-name guess.
    # Conflicting or malformed explicit values must not fall through to a guess.
    explicit_capacity = {
        key: val for key, val in block_attrs.items()
        if isinstance(key, str) and key.lower().startswith("att_")
        and key[4:].upper() in {"CAPACITE", "CAPACITY"}
    }
    capacity_conflict = False
    if explicit_capacity:
        values = {int(str(value).strip()) for value in explicit_capacity.values()
                  if re.fullmatch(r"[1-9]\d*", str(value).strip())}
        valid = all(re.fullmatch(r"[1-9]\d*", str(value).strip()) for value in explicit_capacity.values())
        capacity_conflict = not valid or len(values) != 1
        if capacity_conflict:
            result.attributes.pop("CAPACITE", None)
            result.attributes["CAPACITY_STATUS"] = "SOURCE_ATTRIBUTE_CONFLICT"
            result.attributes["CAPACITY_SOURCE"] = "BLOCK_ATTRIBUTE_CONFLICT"
            result.review_required = True
            result.evidence.append(Evidence("source_attribute_conflict", explicit_capacity,
                                            "CANONICAL_CAPACITY_ATTRIBUTE", (prim.handle,)))
        else:
            capacity = next(iter(values))
            capacity_source = "BLOCK_ATTRIBUTE_TAG"

    # 1) 块属性: att_12C → 12, att_24C → 24
    for key, val in block_attrs.items():
        if explicit_capacity:
            break
        if not isinstance(key, str) or not key.startswith("att_"):
            continue
        tag_suffix = key[4:]
        m = _CAPACITY_TAG_RE.match(tag_suffix)
        if m:
            capacity = int(m.group(1))
            capacity_source = "BLOCK_ATTRIBUTE_TAG"
            break
        if isinstance(val, str):
            m = _CAPACITY_TAG_RE.match(val.strip())
            if m:
                capacity = int(m.group(1))
                capacity_source = "BLOCK_ATTRIBUTE_VALUE"
                break

    # 2) 图层名: "MICRO CABLE 48FO" → 48
    tube_count: Optional[int] = None
    cable_spec = ""
    if capacity is None and not capacity_conflict:
        spec = parse_cable_specification(layer_name)
        if spec:
            capacity = spec.capacity
            tube_count = spec.tube_count
            cable_spec = spec.raw_text
            capacity_source = "CAD_LAYER"

    # 3) 块名: "Slimbox 24fo" → 24
    if capacity is None and not capacity_conflict and block_name:
        spec = parse_cable_specification(block_name)
        if spec:
            capacity = spec.capacity
            tube_count = spec.tube_count
            cable_spec = spec.raw_text
            capacity_source = "CAD_BLOCK_NAME"

    if capacity is None and not capacity_conflict and semantic_text:
        spec = parse_cable_specification(semantic_text)
        if spec:
            capacity = spec.capacity
            tube_count = spec.tube_count
            cable_spec = spec.raw_text
            capacity_source = "OBJECT_LINKED_TEXT"

    if capacity is None and not capacity_conflict:
        legend_capacity = (getattr(prim, "attributes", {}) or {}).get("_legend_capacity")
        try:
            if legend_capacity not in (None, ""):
                capacity = int(legend_capacity)
                capacity_source = "LEGEND_SYMBOL_UNIQUE_MATCH"
                tube_value = (getattr(prim, "attributes", {}) or {}).get(
                    "_legend_tube_count"
                )
                tube_count = int(tube_value) if tube_value not in (None, "") else None
                cable_spec = str(
                    (getattr(prim, "attributes", {}) or {}).get("_legend_cable_spec") or ""
                )
        except (TypeError, ValueError):
            pass

    if capacity is not None and ("CAPACITE" not in result.attributes or capacity_source.startswith("BLOCK_ATTRIBUTE")):
        result.attributes["CAPACITE"] = capacity
        result.attributes["CAPACITY_SOURCE"] = capacity_source
        if tube_count is not None:
            result.attributes.setdefault("TUBE_COUNT", tube_count)
        if cable_spec:
            result.attributes.setdefault("CABLE_SPEC", cable_spec)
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

    # 3) 独立 TEXT 语义证据（例如 ODF01）
    if code is None and semantic_text:
        code = extract_instance_code(semantic_text)
    if code is None and block_name:
        code = extract_instance_code(block_name)

    if code is not None and "CODE" not in result.attributes:
        result.attributes["CODE"] = code
        result.evidence.append(
            Evidence("code_inference", code, "code_rule", (prim.handle,))
        )

    odf = re.search(r"(?i)\bODF\s*0*(\d+)\b", text_corpus)
    if odf:
        result.attributes.setdefault("ODF_ID", f"ODF{int(odf.group(1)):02d}")
        result.attributes.setdefault("EQUIPMENT_TYPE", "ODF")
        result.evidence.append(
            Evidence("odf_annotation", result.attributes["ODF_ID"],
                     "odf_text_context", (prim.handle,))
        )

    # Capacity is not a scientific proxy for network role.  The four Morocco
    # references establish fibre-count symbology, but do not establish a
    # universal 144=FEEDER / 48=DISTRIBUTION rule.  Populate role only when an
    # object-owned CAD layer/block/text explicitly states it.
    cable_corpus = text_corpus.upper()
    if result.standard_code == "4203011":
        if re.search(r"\bFEEDER\b", cable_corpus):
            result.attributes.setdefault("TYPE_CABLE", "FEEDER")
            result.attributes.setdefault("CABLE_DIRECTION", "UPSTREAM")
            result.attributes.setdefault("NETWORK_ROLE", "FEEDER")
            result.attributes.setdefault("ROLE_SOURCE", "EXPLICIT_LAYER_BLOCK_OR_TEXT")
        elif re.search(r"\bDISTRIBUTION\b", cable_corpus):
            result.attributes.setdefault("TYPE_CABLE", "DISTRIBUTION")
            result.attributes.setdefault("CABLE_DIRECTION", "DOWNSTREAM")
            result.attributes.setdefault("NETWORK_ROLE", "DISTRIBUTION")
            result.attributes.setdefault("ROLE_SOURCE", "EXPLICIT_LAYER_BLOCK_OR_TEXT")
        elif re.search(r"\bTRANSPORT\b", cable_corpus):
            result.attributes.setdefault("TYPE_CABLE", "TRANSPORT")
            result.attributes.setdefault("CABLE_DIRECTION", "UPSTREAM")
            result.attributes.setdefault("NETWORK_ROLE", "TRANSPORT")
            result.attributes.setdefault("ROLE_SOURCE", "EXPLICIT_LAYER_BLOCK_OR_TEXT")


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
    """仅对规则未识别或几何兜底结果触发 LLM [STD-15]

    自报置信度不能作为覆盖确定性规则的依据。exact_layer、code_prefix、
    layer_keyword、xdata_pattern、text_pattern 命中后均不调用 LLM。

    Returns:
        LLM 的 SemanticResult 或 None（未触发 / LLM 不可用降级为低置信度）
    """
    if not enable_llm or llm_engine is None:
        return None
    if rule_match.match_type in SEMANTIC_HIT_MATCH_TYPES:
        return None
    if rule_match.match_type not in ("", "none", "geometry_pattern"):
        return None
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
      - 确定性语义规则命中：始终采用规则结果，LLM 只能作为审计提示
      - none/geometry_pattern 且 LLM 给出业务类别：采用 LLM 候选但强制复核
      - LLM 返回未知/未分类：视为 abstain，保留规则兜底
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
        llm_abstained = (
            not llm_result.standard_code
            or llm_result.standard_code in {"4101000", "4202012"}
            or llm_result.feature_type in {"未知", "未分类点", "未分类线"}
        )
        llm_may_supplement = rule_match.match_type not in SEMANTIC_HIT_MATCH_TYPES
        if llm_may_supplement and not llm_abstained and llm_conf > 0:
            llm_result.confidence_geo = n1
            llm_result.confidence_sem = max(n2, llm_conf)
            llm_result.confidence = max(llm_conf, rule_conf)
            # LLM 在线输出永不直接晋级自动集。
            llm_result.review_required = True
            # LLM 胜出:把规则侧 evidence 作为补充证据 append
            for ev in rule_result.evidence:
                llm_result.evidence.append(ev)
            # LLM 胜出:也填技术字段(不覆盖 LLM 已有值)
            _fill_technical_fields(llm_result, prim, rule_match)
            return llm_result
        else:
            # 规则胜出或 LLM abstain：只保留解释性提示和证据。
            rule_result.llm_hint = llm_result.llm_hint or (
                "LLM abstain：未提供可用业务类别" if llm_abstained else None
            )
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
    elif mt == "block_keyword":
        value = getattr(prim, "block_name", "") or ""
        rule_id = "block_keyword"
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
    elif mt == "legend_local":
        value = prim.layer
        rule_id = "legend_dict"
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


def _matches_support_rule(
    prim: CADPrimitive,
    rule: Dict,
) -> bool:
    if not bool(rule.get("authorized", False)):
        return False
    layer = str(prim.layer or "").strip().upper()
    layers = {
        str(value).strip().upper()
        for value in (rule.get("source_layers") or ())
    }
    patterns = rule.get("source_layer_patterns") or ()
    return layer in layers or any(
        re.search(str(pattern), layer, re.I) for pattern in patterns
    )


def _fill_capability_support_attributes(
    result: SemanticResult,
    prim: CADPrimitive,
    support_rules: Sequence[Dict],
) -> None:
    """Apply an authorized source-semantic rule without country dispatch."""
    for rule in support_rules:
        if not _matches_support_rule(prim, rule):
            continue
        if result.standard_code != str(rule.get("standard_code") or ""):
            continue
        for field_name, value in dict(rule.get("attributes") or {}).items():
            result.attributes.setdefault(str(field_name), value)
        result.evidence.append(Evidence(
            "capability_support_semantics",
            str(prim.layer or ""),
            str(rule.get("rule_id") or "configured_support_rule"),
            (prim.handle,),
        ))
        return


def _fill_topology_layout_attributes(
    result: SemanticResult, prim: CADPrimitive,
) -> None:
    """Expose topology-layout evidence as auditable GIS attributes."""
    attrs = prim.attributes if isinstance(prim.attributes, dict) else {}
    layouts = attrs.get("_topology_layouts") or []
    frameworks = attrs.get("_topology_framework_ids") or []
    source_handles = attrs.get("_topology_framework_source_handles") or []
    if layouts:
        result.attributes.setdefault("TOPOLOGY_LAYOUTS", "|".join(map(str, layouts)))
        result.attributes.setdefault(
            "TOPOLOGY_LAYOUT_SOURCE",
            str(attrs.get("_topology_layout_source") or "PAPER_LAYOUT_VIEWPORT"),
        )
    if frameworks:
        result.attributes.setdefault(
            "TOPOLOGY_FRAMEWORK_IDS", "|".join(map(str, frameworks))
        )
        result.attributes.setdefault(
            "TOPOLOGY_FRAMEWORK_CONFIDENCE",
            float(attrs.get("_topology_framework_confidence") or 0.0),
        )
        if source_handles:
            result.attributes.setdefault(
                "TOPOLOGY_FRAMEWORK_SOURCE_HANDLES",
                "|".join(map(str, source_handles)),
            )
        result.evidence.append(Evidence(
            "topology_layout_framework",
            result.attributes["TOPOLOGY_FRAMEWORK_IDS"],
            str(attrs.get("_topology_framework_rule") or "named_topology_layout"),
            (prim.handle,),
        ))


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
        legend_layer_hints: Optional[Dict[str, str]] = None,
    ):
        self.config = config
        self.rule_engine = rule_engine or RuleEngine(config, legend_layer_hints=legend_layer_hints)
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
        self._support_semantic_rules: List[Dict] = []
        capability_config = config.get("capabilities") or {}
        for capability_name in ("support_colocation", "carrier_network"):
            capability = capability_config.get(capability_name) or {}
            if not bool(capability.get("authorized", False)):
                continue
            for configured_rule in capability.get("semantic_rules") or ():
                rule = dict(configured_rule)
                rule["authorized"] = True
                self._support_semantic_rules.append(rule)

    def map_one(self, prim: CADPrimitive) -> SemanticResult:
        """单图元映射：规则→置信度→(LLM)→融合"""
        role = (getattr(prim, "block_attrs", {}) or {}).get("layout_role")
        if role == "INTERNAL_SCHEMATIC":
            # 这类线不是物理 CABLE，但明确表达 FDT→ODF 的功能连接；
            # 保留为辅助关系层，不能再作为普通版面元素丢弃。
            attrs = {
                "DATA_ROLE": "RELATION",
                "OUTPUT_LAYER": "SCHEMATIC_LINK",
                "RELATION_TYPE": "FDT_ODF",
                "FROM_TYPE": "FDT",
                "TO_TYPE": "ODF",
            }
            prim_attrs = getattr(prim, "block_attrs", {}) or {}
            if prim_attrs.get("relation_target_handle"):
                attrs["TARGET_HANDLE"] = prim_attrs["relation_target_handle"]
            res = SemanticResult(
                handle=prim.handle,
                feature_type="功能连接",
                standard_code="AUX_FDT_ODF",
                ext_code=3,
                confidence_geo=1.0,
                confidence_sem=1.0,
                confidence=1.0,
                attributes=attrs,
                source="RULE",
                review_required=False,
            )
            res.evidence.append(Evidence(
                "relation_inference", "FDT→ODF", "odf_schematic_topology",
                (prim.handle,),
            ))
            return res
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
        result = fuse_results(
            prim, rm, n1, n2, conf, llm_result, self.threshold,
            code_to_name=self._code_to_name,
            subtype_rules=subtype_rules,
        )
        _fill_capability_support_attributes(
            result, prim, self._support_semantic_rules
        )
        _fill_topology_layout_attributes(result, prim)
        return result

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
