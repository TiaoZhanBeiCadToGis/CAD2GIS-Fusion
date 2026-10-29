# -*- coding: utf-8 -*-
"""
rule_engine.py — 规则引擎（层3a，确定性语义识别）

参照标准：
  [STD-12] 两张外部映射表驱动（layer_mapping.csv + encoding_mapping.csv）
  [STD-13] 映射类型 1:1 / 1:n / n:1 / n:m
  [STD-09] XData 按应用类型和位置索引解析（CASS编码）
  [STD-05] 几何类型路由优先于图层路由

输入：CADPrimitive
输出：RuleMatch（传递给置信度框架 ConfidenceFramework.compute_r）

4种匹配（按 R 值降序，取最佳）：
  exact_layer     图层名精确匹配（含 n:1 聚合、1:n 过滤）   R=0.95
  xdata_pattern   XData CASS编码查表                        R=0.80
  geometry_pattern 几何类型+闭合+面积匹配                  R=0.70
  text_pattern    文字内容正则匹配                          R=0.65
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from .models import (
    CADPrimitive,
    EncodingMappingRow,
    LayerMappingRow,
    RuleMatch,
)
from .drawing_semantics import TARGET_CODE_BY_LAYER

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# 索引构建 [STD-12]
# ──────────────────────────────────────────────────────────────

def build_layer_index(
    mappings: List[LayerMappingRow],
) -> Dict[str, List[LayerMappingRow]]:
    """构建 source_layer → List[LayerMappingRow] 查找字典 [STD-12]"""
    idx: Dict[str, List[LayerMappingRow]] = {}
    for row in mappings:
        if not row.source_layer:
            continue
        idx.setdefault(row.source_layer, []).append(row)
    return idx


def build_encoding_index(
    mappings: List[EncodingMappingRow],
) -> Dict[str, EncodingMappingRow]:
    """构建 source_code → EncodingMappingRow 查找字典 [STD-12]"""
    idx: Dict[str, EncodingMappingRow] = {}
    for row in mappings:
        if row.source_code:
            idx[str(row.source_code)] = row
    return idx


def load_mapping_tables(config) -> Dict[str, Any]:
    """从 AppConfig 加载两张映射表到内存索引 [STD-12]

    Args:
        config: AppConfig 实例（需有 layer_mappings / encoding_mappings 属性）

    Returns:
        {"layer_index": {...}, "encoding_index": {...},
         "text_patterns": [...], "geometry_patterns": [...]}
    """
    layer_index = build_layer_index(getattr(config, "layer_mappings", []) or [])
    encoding_index = build_encoding_index(getattr(config, "encoding_mappings", []) or [])

    rules = getattr(config, "rules", {}) or {}
    text_patterns = rules.get("text_patterns", []) or []
    semantic_annotation_patterns = rules.get("semantic_annotation_patterns", []) or []
    geometry_patterns = rules.get("geometry_patterns", []) or []
    code_prefix_rules = rules.get("code_prefix_rules", []) or []
    block_keyword_rules = rules.get("block_keyword_rules", []) or []
    layer_keyword_rules = rules.get("layer_keyword_rules", []) or []
    ignored_name_patterns = rules.get("ignored_name_patterns", []) or []
    subtype_rules = rules.get("subtype_rules", {}) or {}

    return {
        "layer_index": layer_index,
        "encoding_index": encoding_index,
        "text_patterns": text_patterns,
        "semantic_annotation_patterns": semantic_annotation_patterns,
        "geometry_patterns": geometry_patterns,
        "code_prefix_rules": code_prefix_rules,
        "block_keyword_rules": block_keyword_rules,
        "layer_keyword_rules": layer_keyword_rules,
        "ignored_name_patterns": ignored_name_patterns,
        "subtype_rules": subtype_rules,
    }


# ──────────────────────────────────────────────────────────────
# 过滤条件解析 [STD-13]
# ──────────────────────────────────────────────────────────────

# 支持 area>50 / area>=50 / area<50 / area<=50 / area==50 / length>100
_FILTER_RE = re.compile(
    r"^\s*(?P<attr>[A-Za-z_]+)\s*(?P<op>>=|<=|==|!=|>|<)\s*(?P<val>[-+0-9.eE]+)\s*$"
)


def _geom_measure(prim: CADPrimitive, attr: str) -> Optional[float]:
    """从几何对象提取可比较数值：area / length / x / y"""
    g = prim.geometry
    if g is None or g.is_empty:
        return None
    attr = attr.lower()
    try:
        if attr == "area":
            if g.geom_type in ("Polygon", "MultiPolygon"):
                return float(g.area)
            return 0.0
        if attr == "length":
            if g.geom_type in ("LineString", "MultiLineString",
                                "Polygon", "MultiPolygon"):
                return float(g.length)
            return 0.0
        if attr == "x":
            return float(g.coords[0][0]) if hasattr(g, "coords") else None
        if attr == "y":
            return float(g.coords[0][1]) if hasattr(g, "coords") else None
    except Exception:
        return None
    return None


def evaluate_filter(prim: CADPrimitive, condition: str) -> bool:
    """解析 filter_condition 字符串（如 'area>50'）[STD-13]

    支持 area/length/x/y 与 >, <, >=, <=, ==, != 的组合。
    空条件恒为 True。
    """
    if not condition or not condition.strip():
        return True
    m = _FILTER_RE.match(condition)
    if not m:
        logger.debug("无法解析过滤条件: %s", condition)
        return True  # 无法解析时不阻断
    attr, op, val_s = m.group("attr"), m.group("op"), m.group("val")
    cur = _geom_measure(prim, attr)
    if cur is None:
        return False
    try:
        val = float(val_s)
    except ValueError:
        return False
    if op == ">":
        return cur > val
    if op == "<":
        return cur < val
    if op == ">=":
        return cur >= val
    if op == "<=":
        return cur <= val
    if op == "==":
        return abs(cur - val) < 1e-9
    if op == "!=":
        return abs(cur - val) >= 1e-9
    return False


# ──────────────────────────────────────────────────────────────
# 4种匹配
# ──────────────────────────────────────────────────────────────

def match_by_layer(
    prim: CADPrimitive,
    layer_index: Dict[str, List[LayerMappingRow]],
) -> RuleMatch:
    """图层名精确匹配 + n:1聚合 + 1:n过滤 [STD-13]

    匹配规则：
      - prim.layer 精确等于某 source_layer
      - 若该 source_layer 有多行（1:n），用 filter_condition 过滤选首条满足的
      - 多行取 priority 最小（最高优先级）的一条
    """
    rows = layer_index.get(prim.layer, [])
    if not rows:
        return RuleMatch(matched=False, match_type="none")

    # 1:n：按 priority 排序，逐条试 filter_condition
    sorted_rows = sorted(rows, key=lambda r: r.priority)
    chosen: Optional[LayerMappingRow] = None
    for row in sorted_rows:
        # 几何类型校验（若映射表指定了 geometry_type）
        if row.geometry_type and row.geometry_type != "ANY":
            if prim.geometry_type_name != row.geometry_type:
                continue
        if evaluate_filter(prim, row.filter_condition):
            chosen = row
            break

    if chosen is None:
        return RuleMatch(matched=False, match_type="none")

    return RuleMatch(
        matched=True,
        match_type="exact_layer",
        target_code=chosen.target_code,
        target_name="",  # 对照表无 target_name，由标准分类体系补
        ext_code=0,
        mapping_type=chosen.mapping_type,
        layer_mapping_row=chosen,
    )


def match_by_profile_layer(
    prim: CADPrimitive,
    profile_layer_rules: Dict[str, Any],
) -> RuleMatch:
    """Match an exact layer only after profile detection has succeeded.

    Some CAD vendors reuse names such as ``SLING WIRE`` or ``FO 24 CORE``
    inside detail sheets. Keeping these mappings in a drawing profile avoids
    turning a local convention into a global rule.
    """
    attrs = getattr(prim, "block_attrs", {}) or {}
    profile = str(attrs.get("drawing_profile") or "").strip().lower()
    if not profile:
        return RuleMatch(matched=False, match_type="none")
    profile_cfg = (
        profile_layer_rules.get(profile, {})
        if isinstance(profile_layer_rules, dict) else {}
    )
    rules = (
        profile_cfg.get("confirmed_layer_rules", [])
        if isinstance(profile_cfg, dict) else []
    )
    layer = (prim.layer or "").strip().upper()
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        if str(rule.get("layer") or "").strip().upper() != layer:
            continue
        geometry = str(rule.get("geometry_type") or "").strip()
        if geometry and geometry.upper() != "ANY" and prim.geometry_type_name.upper() != geometry.upper():
            continue
        target_code = str(rule.get("target_code") or "").strip()
        if not target_code:
            continue
        # Keep the established exact_layer match type so confidence, review
        # policy, evidence, and active-learning metrics remain unchanged.
        return RuleMatch(
            matched=True,
            match_type="exact_layer",
            target_code=target_code,
            target_name=str(rule.get("target_name") or ""),
            ext_code=int(rule.get("ext_code", 0) or 0),
            mapping_type="1:1",
        )

    pattern_rules = (
        profile_cfg.get("confirmed_layer_pattern_rules", [])
        if isinstance(profile_cfg, dict) else []
    )
    for rule in pattern_rules or []:
        if not isinstance(rule, dict):
            continue
        pattern = str(rule.get("pattern") or "").strip()
        if not pattern or re.fullmatch(pattern, layer, re.IGNORECASE) is None:
            continue
        geometry = str(rule.get("geometry_type") or "").strip()
        if geometry and geometry.upper() != "ANY" and prim.geometry_type_name.upper() != geometry.upper():
            continue
        target_code = str(rule.get("target_code") or "").strip()
        if not target_code:
            continue
        return RuleMatch(
            matched=True,
            match_type="exact_layer",
            target_code=target_code,
            target_name=str(rule.get("target_name") or ""),
            ext_code=int(rule.get("ext_code", 0) or 0),
            mapping_type="1:1",
        )
    return RuleMatch(matched=False, match_type="none")


def match_by_xdata(
    prim: CADPrimitive,
    encoding_index: Dict[str, EncodingMappingRow],
) -> RuleMatch:
    """从 XData 提取 CASS编码查表 [STD-09]

    优先用 encoding_mapping 的 xdata_appid + xdata_index 从 prim.xdata 取值，
    fallback 到 prim.xdata['cass_code']（south 扩展数据第1位）。
    """
    if not prim.xdata:
        return RuleMatch(matched=False, match_type="none")

    candidates: List[str] = []

    # 1) 按 encoding_mapping 的 appid/index 提取（先扫一遍表，收集所有 appid→index）
    # 这里简化：对每个 encoding row 尝试从对应 xdata 位置取值
    for src_code, row in encoding_index.items():
        val = _extract_xdata_value(prim, row)
        if val and str(val) == str(row.source_code):
            candidates.append(src_code)
            break

    # 2) fallback：cass_code 快捷字段
    if not candidates:
        cass = prim.xdata.get("cass_code")
        if cass and str(cass) in encoding_index:
            candidates.append(str(cass))

    if not candidates:
        return RuleMatch(matched=False, match_type="none")

    row = encoding_index[candidates[0]]
    return RuleMatch(
        matched=True,
        match_type="xdata_pattern",
        target_code=row.target_code,
        target_name=row.target_name,
        ext_code=row.ext_code,
        mapping_type="1:1",
        encoding_mapping_row=row,
    )


def _extract_xdata_value(prim: CADPrimitive, row: EncodingMappingRow):
    """按 row.xdata_appid + row.xdata_index 从 prim.xdata 取值 [STD-09]"""
    appid = row.xdata_appid
    if not appid or appid not in prim.xdata:
        return None
    values = prim.xdata[appid]
    if not isinstance(values, list) or not values:
        return None
    idx = row.xdata_index
    if not idx:
        return values[0] if values else None
    try:
        i = int(idx)
    except (ValueError, TypeError):
        return values[0] if values else None
    if 0 <= i < len(values):
        return values[i]
    return None


def match_by_text(
    prim: CADPrimitive,
    text_patterns: List[Dict[str, Any]],
) -> RuleMatch:
    """文字模式正则匹配 [STD-13]"""
    linked = (getattr(prim, "attributes", {}) or {}).get("_semantic_text", [])
    if not isinstance(linked, list):
        linked = [str(linked)] if linked else []
    text = " ".join(
        [str(value) for value in [prim.text_content, *linked] if value]
    )

    if not text:
        return RuleMatch(matched=False, match_type="none")
    for rule in text_patterns:
        pat = rule.get("pattern", "")
        if not pat:
            continue
        try:
            if re.search(pat, text):
                return RuleMatch(
                    matched=True,
                    match_type="text_pattern",
                    target_code=rule.get("target_code", ""),
                    target_name=rule.get("target_name", ""),
                    ext_code=int(rule.get("ext_code", 0) or 0),
                    mapping_type="1:1",
                )
        except re.error as ex:
            logger.warning("文字正则无效 %r: %s", pat, ex)
    return RuleMatch(matched=False, match_type="none")


def match_by_code_prefix(
    prim: CADPrimitive,
    code_prefix_rules: List[Dict[str, Any]],
) -> RuleMatch:
    """FTTH 实例编号前缀匹配 [STD-13]

    CODE 前缀(BAT-/BPE-/CDI-/IAM- 等)比图层名更直接的分类信号。
    检查三源(按优先级):prim.instance_code(INSERT 路径提取)→
    prim.text_content → prim.block_attrs 值,首匹配 prefix 规则即返回。

    优先级在 exact_layer 之后、xdata_pattern 之前:layer 仍是最强短路,
    code_prefix 只在 layer 未命中时跑;不命中则继续 xdata/text/geometry。
    """
    # 候选编号字符串:instance_code 优先,其次 text_content,再扫 block_attrs 值
    candidates: List[str] = []
    if prim.instance_code:
        candidates.append(prim.instance_code)
    if prim.text_content:
        candidates.append(prim.text_content)
    for v in (prim.block_attrs or {}).values():
        if isinstance(v, str) and v:
            candidates.append(v)
    if not candidates:
        return RuleMatch(matched=False, match_type="none")

    for rule in code_prefix_rules:
        prefix = rule.get("prefix", "")
        if not prefix:
            continue
        for cand in candidates:
            # 子串匹配(非 startswith):CODE 格式不一,类型前缀可能在中间
            # (如 IMB 的 JAD-MAR-BAT-0001,BAT- 在工程代号后);前缀均含 '-',误匹配风险低
            if prefix in cand:
                return RuleMatch(
                    matched=True,
                    match_type="code_prefix",
                    target_code=rule.get("target_code", ""),
                    target_name=rule.get("target_name", ""),
                    ext_code=int(rule.get("ext_code", 0) or 0),
                    mapping_type="1:1",
                )
    return RuleMatch(matched=False, match_type="none")


def match_by_block_keyword(
    prim: CADPrimitive,
    block_keyword_rules: List[Dict[str, Any]],
) -> RuleMatch:
    """按 INSERT 块名匹配业务类型。

    块名通常比承载它的图层更接近设计者的真实意图。例如同一个
    ``New Duct`` 图层可能同时承载真正的管道和名为 ``FDT1111`` 的
    FDT 符号；此时块名证据应优先于图层关键词。
    """
    block_name = (getattr(prim, "block_name", "") or "").upper()
    if not block_name:
        return RuleMatch(matched=False, match_type="none")
    for rule in block_keyword_rules:
        keyword = (rule.get("keyword") or "").upper()
        if keyword and keyword in block_name:
            return RuleMatch(
                matched=True,
                match_type="block_keyword",
                target_code=rule.get("target_code", ""),
                target_name=rule.get("target_name", ""),
                ext_code=int(rule.get("ext_code", 0) or 0),
                mapping_type="1:1",
            )
    return RuleMatch(matched=False, match_type="none")


def match_by_layer_keyword(
    prim: CADPrimitive,
    layer_keyword_rules: List[Dict[str, Any]],
) -> RuleMatch:
    """图层名关键词匹配(保守高置信语义)[STD-13]

    真实 DWG 图层名(FDT/FAT/POLE/MICRO CABLE 等)不等于项目预设 IMB/SITE,
    exact_layer 失配。此路用图层名含关键词(CABLE/POLE/PIPE)做语义分类,
    避免几何兜底。只收高置信明确 FTTH 语义(BOM/Slimbox/FDT 等模糊的不收,
    待配对数据验证)。
    """
    layer = (prim.layer or "").upper()
    if not layer:
        return RuleMatch(matched=False, match_type="none")
    for rule in layer_keyword_rules:
        kw = (rule.get("keyword") or "").upper()
        if kw and kw in layer:
            return RuleMatch(
                matched=True,
                match_type="layer_keyword",
                target_code=rule.get("target_code", ""),
                target_name=rule.get("target_name", ""),
                ext_code=int(rule.get("ext_code", 0) or 0),
                mapping_type="1:1",
            )
    return RuleMatch(matched=False, match_type="none")


def match_by_legend(
    prim: CADPrimitive,
    legend_layer_hints: Dict[str, str],
    layer_keyword_rules: List[Dict[str, Any]],
    text_patterns: List[Dict[str, Any]],
) -> RuleMatch:
    """图例字典回退匹配(legend_local, 低置信兜底)[STD-31]

    对全局映射表/关键词均未命中的图层,若它出现在图例字典里,则用其
    设计师 TEXT 标注作为分类证据——对"未知图纸"是零标注可获得的先验。

    策略:用设计师 TEXT 跑 layer_keyword_rules + text_patterns,命中则返回
    legend_local 匹配。R 值低(必须 review),绝不进自动集。
    """
    hint = legend_layer_hints.get(prim.layer, "")
    if not hint:
        return RuleMatch(matched=False, match_type="none")

    # 用设计师 TEXT 作为伪 prim.text_content 走文本/关键词匹配
    for rule in text_patterns:
        pat = rule.get("pattern", "")
        if not pat:
            continue
        try:
            if re.search(pat, hint):
                return RuleMatch(
                    matched=True,
                    match_type="legend_local",
                    target_code=rule.get("target_code", ""),
                    target_name=rule.get("target_name", ""),
                    ext_code=int(rule.get("ext_code", 0) or 0),
                    mapping_type="1:1",
                )
        except re.error:
            continue

    up = hint.upper()
    for rule in layer_keyword_rules:
        kw = (rule.get("keyword") or "").upper()
        if kw and kw in up:
            return RuleMatch(
                matched=True,
                match_type="legend_local",
                target_code=rule.get("target_code", ""),
                target_name=rule.get("target_name", ""),
                ext_code=int(rule.get("ext_code", 0) or 0),
                mapping_type="1:1",
            )
    return RuleMatch(matched=False, match_type="none")


def extract_subtype(
    target_code: str,
    layer: str,
    block_name: str,
    text_content: str,
    subtype_rules: Dict[str, List[Dict[str, Any]]],
) -> Optional[str]:
    """从图层名+块名+文字提取子类型(填 TYPE 字段用)[移植队友 subtype taxonomy]

    按 subtype_rules[target_code] 的 pattern 顺序正则匹配(IGNORECASE),
    返回首个命中的 subtype;无命中返回 None(调用方决定兜底)。

    子类型不影响 target_code 分类(BOITE 统一 4103011),只细化 TYPE 属性。
    """
    rules = subtype_rules.get(target_code) if subtype_rules else None
    if not rules:
        return None
    corpus = " ".join(p for p in (layer or "", block_name or "", text_content or "") if p)
    if not corpus:
        return None
    for rule in rules:
        pattern = rule.get("pattern") or ""
        subtype = rule.get("subtype") or ""
        if pattern and subtype and re.search(pattern, corpus, re.IGNORECASE):
            return subtype
    return None


def match_by_geometry(
    prim: CADPrimitive,
    geom_patterns: List[Dict[str, Any]],
) -> RuleMatch:
    """几何类型+闭合状态+面积匹配 [STD-13]"""
    g = prim.geometry
    if g is None or g.is_empty:
        return RuleMatch(matched=False, match_type="none")
    gtype = prim.geometry_type_name
    area = float(g.area) if g.geom_type in ("Polygon", "MultiPolygon") else 0.0

    for rule in geom_patterns:
        if rule.get("geometry_type") != gtype:
            continue
        # 闭合状态
        if "is_closed" in rule and bool(rule["is_closed"]) != bool(prim.is_closed):
            continue
        # 面积过滤
        if "area_min" in rule and area < float(rule["area_min"]):
            continue
        if "area_max" in rule and float(rule["area_max"]) > 0 \
                and area > float(rule["area_max"]):
            continue
        return RuleMatch(
            matched=True,
            match_type="geometry_pattern",
            target_code=rule.get("target_code", ""),
            target_name=rule.get("target_name", ""),
            ext_code=int(rule.get("ext_code", 0) or 0),
            mapping_type="1:1",
        )
    return RuleMatch(matched=False, match_type="none")


# ──────────────────────────────────────────────────────────────
# 1:n 解析（已内嵌于 match_by_layer 的 filter_condition 过滤）
# ──────────────────────────────────────────────────────────────

def resolve_one_to_many(
    prim: CADPrimitive,
    matched_rows: List[LayerMappingRow],
) -> Optional[LayerMappingRow]:
    """1:n 映射：按 filter_condition 过滤，返回首条满足的 [STD-13]"""
    for row in sorted(matched_rows, key=lambda r: r.priority):
        if evaluate_filter(prim, row.filter_condition):
            return row
    return None


# ──────────────────────────────────────────────────────────────
# 主入口
# ──────────────────────────────────────────────────────────────

# 匹配类型 → R 值（与 ConfidenceFramework.compute_r 一致）
_R_BY_TYPE = {
    "exact_layer": 0.95,
    "code_prefix": 0.85,
    "layer_keyword": 0.80,
    "xdata_pattern": 0.80,
    "geometry_pattern": 0.70,
    "text_pattern": 0.65,
    "legend_local": 0.78,
    "none": 0.0,
}


class RuleEngine:
    """规则引擎：持有映射表索引，对单个图元做4路匹配取最佳"""

    def __init__(self, config=None, legend_layer_hints: Optional[Dict[str, str]] = None):
        self.profile_layer_rules = (
            (config.get("drawing_profiles", {}) or {})
            if config is not None else {}
        )
        self.tables = load_mapping_tables(config) if config is not None else {
            "layer_index": {}, "encoding_index": {},
            "text_patterns": [], "semantic_annotation_patterns": [],
            "geometry_patterns": [],
            "code_prefix_rules": [], "layer_keyword_rules": [],
            "block_keyword_rules": [],
            "ignored_name_patterns": [], "subtype_rules": {},
        }
        # 图例字典提示：图层名 → 设计师 TEXT 标注 [STD-31]
        self.legend_layer_hints = dict(legend_layer_hints or {})

    def _is_ignored(self, prim: CADPrimitive) -> bool:
        """版面要素过滤:图层名/块名匹配 ignored_name_patterns 则丢弃。

        图框/图例/指北针/轮廓等版面对象非网络要素,过滤后不进 GISFeature。
        在 match() 最前置,优先于所有匹配路。"0" 层不进 pattern(CAD 默认层可能含真实数据)。

        检测策略:先单独匹配图层名(防 BlockReference 的 block_name 破坏精确匹配),
        再拼接图层名+块名做联合匹配(防嵌入式关键词如 TITLE_BLOCK 漏网)。
        """
        patterns = self.tables.get("ignored_name_patterns", []) or []
        attrs = getattr(prim, 'block_attrs', {}) or {}
        contract = attrs.get('sheet_source_contract') or {}
        if (attrs.get('layout_role') == 'PHYSICAL'
                and contract.get('rule') == 'sheet_legend_width_and_pole_witness_v1'
                and contract.get('source_sha256')):
            return False
        # 预处理器会把“看起来像业务线、实际属于制图辅助元素”的对象
        # 明确标为版面角色。这里必须与预处理器共享完整角色集合，否则
        # 标记虽然写入了 prim，仍会落入 geometry fallback 并进入 GPKG。
        if (getattr(prim, "block_attrs", {}) or {}).get("layout_role") in {
            "TABLE", "MATERIAL_TABLE", "LEGEND", "FRAME", "TITLE_BLOCK", "REFERENCE_LEADER",
            "INTERNAL_SCHEMATIC", "SCHEMATIC_ZONE", "DETAIL_LAYOUT",
        }:
            return True
        if not patterns:
            return False
        layer = prim.layer or ""
        if not layer:
            return False

        # 先单独检测图层名（修复 ^...$ 锚点被 block_name 破坏的 bug：
        #   BOEDER 图层 + block_name="*U103" → "BOEDER *U103" 无法匹配 ^BOEDER$）
        if any(re.search(pat, layer) for pat in patterns):
            return True

        # 再拼接块名做联合检测（防 TITLE_BLOCK 等嵌入式关键词）
        block_name = getattr(prim, "block_name", "") or ""
        if block_name:
            # Vendor block libraries can retain a "Title Block...$Anonymous"
            # namespace on genuine equipment. An evidence-bound exact layer
            # rule may override that name only; spatial roles and ignored layer
            # names above still win. Do not explode one symbol into its parts.
            if match_by_profile_layer(prim, self.profile_layer_rules).matched:
                return False
            name = f"{layer} {block_name}"
            if any(re.search(pat, name) for pat in patterns):
                return True

        return False

    def match(self, prim: CADPrimitive) -> RuleMatch:
        """按工程优先级依次匹配，首个命中即返回 [STD-05][STD-14]

        优先级（几何类型为粗粒度推断，作为兜底放最后）：
          exact_layer(0.95) > code_prefix(0.85) > layer_keyword(0.80) > xdata_pattern(0.80) > text_pattern(0.65) > geometry_pattern(0.70)

        说明：R 值不在本处用于"取最高"，而是留给 semantic_mapper 在置信度综合阶段
        按 (N₁×0.5 + N₂×0.3)×R 计算。此处短路返回首个命中，避免几何 fallback
        （如"未分类点"）压过精确的文字/图层匹配。code_prefix 用 FTTH 实例编号前缀
        (BAT-/BPE-/CDI- 等)做分类，比图层名更直接，放 layer 之后。
        """
        # 版面要素预过滤(图框/图例/指北针等),优先于所有匹配
        if self._is_ignored(prim):
            return RuleMatch(matched=False, match_type="ignored_layout")
        contract = (getattr(prim,'block_attrs',{}) or {}).get('sheet_source_contract') or {}
        if contract.get('rule') == 'sheet_legend_width_and_pole_witness_v1' and contract.get('source_sha256'):
            return RuleMatch(matched=True, match_type='exact_layer', target_code=contract['target_code'],
                             target_name=contract['target'], mapping_type='1:1')
        m = match_by_profile_layer(
            prim, self.profile_layer_rules
        )
        if m.matched:
            return m
        m = match_by_layer(prim, self.tables["layer_index"])
        if m.matched:
            return m
        m = match_by_block_keyword(prim, self.tables.get("block_keyword_rules", []))
        if m.matched:
            return m
        m = match_by_code_prefix(prim, self.tables.get("code_prefix_rules", []))
        if m.matched:
            return m
        m = match_by_layer_keyword(prim, self.tables.get("layer_keyword_rules", []))
        if m.matched:
            return m
        m = match_by_xdata(prim, self.tables["encoding_index"])
        if m.matched:
            return m
        m = match_by_text(prim, self.tables["text_patterns"])
        if m.matched:
            return m
        # 图例字典回退：全局映射表/关键词/文本均未命中时，用图例设计师标注兜底 [STD-31]
        if self.legend_layer_hints:
            m = match_by_legend(
                prim,
                self.legend_layer_hints,
                self.tables.get("layer_keyword_rules", []),
                self.tables.get("text_patterns", []),
            )
            if m.matched:
                return m
        # 几何作为最后兜底（命中或 none）
        return match_by_geometry(prim, self.tables["geometry_patterns"])


def match(prim: CADPrimitive, config) -> RuleMatch:
    """模块级便捷入口：用临时 RuleEngine 匹配单个图元"""
    return RuleEngine(config).match(prim)
