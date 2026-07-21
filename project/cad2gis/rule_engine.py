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
    geometry_patterns = rules.get("geometry_patterns", []) or []

    return {
        "layer_index": layer_index,
        "encoding_index": encoding_index,
        "text_patterns": text_patterns,
        "geometry_patterns": geometry_patterns,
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
    text = prim.text_content or ""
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
    "xdata_pattern": 0.80,
    "geometry_pattern": 0.70,
    "text_pattern": 0.65,
    "none": 0.0,
}


class RuleEngine:
    """规则引擎：持有映射表索引，对单个图元做4路匹配取最佳"""

    def __init__(self, config=None):
        self.tables = load_mapping_tables(config) if config is not None else {
            "layer_index": {}, "encoding_index": {},
            "text_patterns": [], "geometry_patterns": [],
        }

    def match(self, prim: CADPrimitive) -> RuleMatch:
        """按工程优先级依次匹配，首个命中即返回 [STD-05][STD-14]

        优先级（几何类型为粗粒度推断，作为兜底放最后）：
          exact_layer(0.95) > xdata_pattern(0.80) > text_pattern(0.65) > geometry_pattern(0.70)

        说明：R 值不在本处用于"取最高"，而是留给 semantic_mapper 在置信度综合阶段
        按 (N₁×0.5 + N₂×0.3)×R 计算。此处短路返回首个命中，避免几何 fallback
        （如"未分类点"）压过精确的文字/图层匹配。
        """
        m = match_by_layer(prim, self.tables["layer_index"])
        if m.matched:
            return m
        m = match_by_xdata(prim, self.tables["encoding_index"])
        if m.matched:
            return m
        m = match_by_text(prim, self.tables["text_patterns"])
        if m.matched:
            return m
        # 几何作为最后兜底（命中或 none）
        return match_by_geometry(prim, self.tables["geometry_patterns"])


def match(prim: CADPrimitive, config) -> RuleMatch:
    """模块级便捷入口：用临时 RuleEngine 匹配单个图元"""
    return RuleEngine(config).match(prim)
