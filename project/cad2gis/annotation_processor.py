# -*- coding: utf-8 -*-
"""
annotation_processor.py — 标注空间关联（层3b）

把 TEXT/MTEXT 标注（如"24芯""砖结构""PM-001"）关联到邻近 GIS 要素，
解析为结构化属性写入 fixed_props，同时保留原始文本到 TEXT_LABELS 兜底字段。

四步法（刘江涛论文第2.1节 + 欧秉逸论文 SpatialRelator 等价实现）：
  1. classify_annotation  标注分类（6类正则）
  2. spatial_join         STRtree 近邻搜索（等价 FME SpatialRelator）
  3. apply_to_features    文本解析 → 属性赋值（写入 GISFeature）

参照标准：
  [STD-13] 映射类型 / [STD-10] JSON 兜底字段 / [STD-18] 双层结构

关联对象为 GISFeature（语义映射后），在 reproject 前执行——max_distance 按源投影
坐标系米，与面积阈值同理。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from shapely.strtree import STRtree

from .models import GISFeature
from .utils import extract_instance_code

logger = logging.getLogger(__name__)


def link_semantic_annotations_to_primitives(
    annotations: List[Any],
    primitives: List[Any],
    patterns: List[str],
    max_distance: float = 5.0,
) -> int:
    """将能提供语义的 CAD 文字预关联到图元，但不覆盖原始文字。

    DXF 的 TEXT/MTEXT 常常是独立实体，不能等到业务要素生成后才使用；
    否则默认层上的 ODF 面只能落入 Polygon 几何兜底。这里把命中的文字
    写入 ``prim.attributes['_semantic_text']``，原始内容仍由 CAD_TEXT 证据层
    完整输出。该机制可由配置正则扩展，不依赖任何样图坐标。
    """
    if not annotations or not primitives or not patterns:
        return 0
    try:
        compiled = [re.compile(p) for p in patterns if p]
    except re.error as ex:
        logger.warning("语义标注正则无效，跳过预关联: %s", ex)
        return 0
    valid_idx: List[int] = []
    geoms: List[Any] = []
    for i, prim in enumerate(primitives):
        geom = getattr(prim, "geometry", None)
        if geom is not None and not geom.is_empty:
            valid_idx.append(i)
            geoms.append(geom)
    if not geoms:
        return 0
    tree = STRtree(geoms)
    linked = 0
    for anno in annotations:
        text = (getattr(anno, "text_content", None) or "").strip()
        geom = getattr(anno, "geometry", None)
        if not text or geom is None or geom.is_empty:
            continue
        if not any(p.search(text) for p in compiled):
            continue
        pt = geom.centroid if geom.geom_type != "Point" else geom
        try:
            candidates = tree.query(pt.buffer(max_distance))
        except Exception:
            candidates = tree.query(pt)
        candidate_ids = [valid_idx[int(c)] for c in candidates]
        # ODF 标签必须优先关联到面，避免被附近的端口线抢走。
        is_odf_label = bool(
            re.search(r"(?i)\bODF\s*0*[1-9]\b|OPTICAL\s+DISTRIBUTION", text)
        )
        if is_odf_label:
            polygon_ids = [
                i for i in candidate_ids
                if getattr(primitives[i], "geometry_type_name", "") == "Polygon"
            ]
            if polygon_ids:
                candidate_ids = polygon_ids
        if not candidate_ids:
            continue
        # 文字可能落在图框/大面内，多个 Polygon 与标注的距离同为 0；
        # ODF 标签应优先选择最小的设备框，避免被外层版面面抢走。
        if is_odf_label:
            best = min(
                candidate_ids,
                key=lambda i: (
                    pt.distance(primitives[i].geometry),
                    getattr(primitives[i].geometry, "area", float("inf")),
                ),
            )
        else:
            best = min(candidate_ids, key=lambda i: pt.distance(primitives[i].geometry))
        prim = primitives[best]
        attrs = prim.attributes if isinstance(prim.attributes, dict) else {}
        labels = attrs.setdefault("_semantic_text", [])
        if text not in labels:
            labels.append(text)
            linked += 1
        handles = attrs.setdefault("_semantic_annotation_handles", [])
        if getattr(anno, "handle", None) not in handles:
            handles.append(getattr(anno, "handle", ""))
        code = extract_instance_code(text)
        if code and not getattr(prim, "instance_code", None):
            prim.instance_code = code
    logger.info("语义 TEXT 预关联: %d 条", linked)
    return linked


# ──────────────────────────────────────────────────────────────
# CODE 前缀 → 目标几何类型（关联策略，#62）
#
# FTTH 实例编号前缀含义固定，物理上不可混淆：
#   PBO/PM/BPE/BPI/PTO = 箱体编号 → INSERT/Point（箱体图块）
#   CDI = 光缆段编号 → LineString（缆段）
#   BAT = 建筑编号 → Polygon（建筑轮廓）
#
# 优化 link_codes_to_primitives 的空间最近邻：先按前缀过滤目标类型，
# 在过滤后的候选里找最近的，避免 PBO CODE 被关联到旁边的入户缆 LINE。
# ──────────────────────────────────────────────────────────────

_CODE_PREFIX_GEOM_TARGET: Dict[str, str] = {
    "PBO": "Point",
    "PB0": "Point",
    "PM":  "Point",
    "BPE": "Point",
    "BPI": "Point",
    "PTO": "Point",
    "CDI": "LineString",
    "BAT": "Polygon",
}


def _match_code_prefix(code: str) -> Optional[str]:
    """返回 CODE 匹配的前缀（前缀可在 CODE 任意位置，如 JAD-MAR-BAT-0001→BAT）。"""
    if not code:
        return None
    code_upper = code.upper()
    # 按长度降序，PB0 不会被 PBO 误吞
    for prefix in sorted(_CODE_PREFIX_GEOM_TARGET, key=len, reverse=True):
        if prefix in code_upper:
            return prefix
    return None


# ──────────────────────────────────────────────────────────────
# 分类规则（顺序敏感：先精确后宽泛，首类命中即返回）
# 每条：(category, 编译正则, 解析出的属性字段名)
# ──────────────────────────────────────────────────────────────

_CLASSIFICATION_RULES: List[Tuple[str, "re.Pattern", str]] = [
    ("capacity",      re.compile(r"(\d+)\s*芯"),                       "CAPACITE"),
    ("floor",         re.compile(r"(\d+)\s*层"),                       "NB_ETAGE"),
    ("structure",     re.compile(r"(钢结构|混凝土|砖混|钢混|砖|木)"),   "MATERIAL"),
    ("id_number",     re.compile(r"([A-Za-z]+-?\d{3,})"),              "CODE"),
    ("specification", re.compile(r"([A-Za-z]+-\d+[A-Za-z]?\d*)"),      "SPECIFICATION"),
    ("feature_name",  re.compile(r"(基站|机房|光交箱|配电站|分光箱|光缆|楼宇)"), "ANNO_NAME"),
]

# 标注分类 → 属性字段映射（id_number 写 CODE 仅当要素无 CODE 时，见 apply_to_features）


def classify_annotation(text: str) -> Tuple[str, Dict[str, str]]:
    """第一步：标注分类 [STD-13]

    按规则顺序匹配，首类命中即返回 (category, {字段: 值})。
    无匹配返回 ("unknown", {"raw_text": text})。

    Args:
        text: 标注原始文字

    Returns:
        (category, parsed) — category 为 6 类之一或 "unknown"
    """
    if not text or not text.strip():
        return "unknown", {}
    text = text.strip()
    for category, pattern, field in _CLASSIFICATION_RULES:
        matches = pattern.finditer(text)
        # Pipe diameter/material notation is not an asset identifier. A
        # generic alphanumeric regex otherwise promotes nearby DN400/PVC110
        # labels to repeated official CODEs on unrelated telecom routes.
        m = next((match for match in matches if category != 'id_number' or not re.fullmatch(
            r'(?:DN|DE|PVC|HDPE|PE|BD|D)\d+(?:\.\d+)?', match.group(1), re.I)), None)
        if m:
            return category, {field: m.group(1)}
    return "unknown", {"raw_text": text}


# ──────────────────────────────────────────────────────────────
# 空间连接（等价 FME SpatialRelator）
# ──────────────────────────────────────────────────────────────

def spatial_join(
    annotations: List[Any],
    features: List[GISFeature],
    max_distance: float = 5.0,
    on_progress=None,
) -> Dict[str, List[Tuple[str, Dict[str, str], str]]]:
    """第二步+第三步：标注 → 最近 GIS 要素的空间连接

    用 STRtree 建要素几何索引，对每个标注点取 max_distance 内候选，
    选距离最小者关联。在源投影坐标系（米）下执行。

    Args:
        annotations: List[CADPrimitive]（TEXT/MTEXT，geometry 为 Point）
        features: List[GISFeature]（语义映射后）
        max_distance: 最大关联距离（图层单位，米）
        on_progress: 进度回调

    Returns:
        {feature.handle: [(category, parsed, raw_text), ...]}
    """
    result: Dict[str, List[Tuple[str, Dict[str, str], str]]] = {}

    if not annotations or not features:
        return result

    # 仅对有几何的要素建索引（记录原始下标 → handle）
    valid_idx: List[int] = []
    geoms: List[Any] = []
    for i, feat in enumerate(features):
        if feat.geometry is not None and not feat.geometry.is_empty:
            valid_idx.append(i)
            geoms.append(feat.geometry)
    if not geoms:
        return result

    tree = STRtree(geoms)

    n_linked = 0
    for i, anno in enumerate(annotations):
        if not getattr(anno, "text_content", None):
            continue
        g = getattr(anno, "geometry", None)
        if g is None or g.is_empty:
            continue
        pt = g.centroid if g.geom_type != "Point" else g

        # STRtree.query 返回 geoms 内的局部下标数组（shapely≥2.0）
        try:
            candidates = tree.query(pt.buffer(max_distance))
        except Exception:
            candidates = tree.query(pt)

        best_idx = -1
        best_dist = max_distance
        for c in candidates:
            gi = valid_idx[int(c)]
            d = pt.distance(features[gi].geometry)
            if d < best_dist:
                best_dist = d
                best_idx = gi
        if best_idx < 0:
            continue

        category, parsed = classify_annotation(anno.text_content)
        result.setdefault(features[best_idx].handle, []).append(
            (category, parsed, anno.text_content.strip())
        )
        n_linked += 1

        if on_progress and (i + 1) % 500 == 0:
            try:
                on_progress(f"[anno] 已关联 {i + 1}/{len(annotations)} 标注")
            except Exception:
                pass

    logger.info("标注空间关联: %d 标注 → %d 要素", n_linked, len(result))
    return result


def link_codes_to_primitives(
    annotations: List[Any],
    primitives: List[Any],
    max_distance: float = 5.0,
    on_progress=None,
    code_prefixes: Optional[List[str]] = None,
) -> int:
    """TEXT 标注 CODE 预关联:把 TEXT 里的 CODE 挂到邻近 prim.instance_code(stage2b)

    在 semantic_map(stage3)前执行,让 match_by_code_prefix 能用 TEXT CODE 做分类
    (现 INSERT 路径只覆盖块属性,大部分 CODE 在 TEXT 标注)。
    INSERT 块属性路径已填的 instance_code 不覆盖(块属性更精确)。

    关联策略(#62):按 CODE 前缀选目标几何类型——
    PBO/PM/BPE/BPI/PTO→Point(箱体), CDI→LineString(光缆), BAT→Polygon(建筑)。
    先按前缀过滤候选,在过滤后的候选里找最近邻。前缀无映射时退化为全类型最近邻。

    code_prefixes:CODE 前缀白名单(见 utils.DEFAULT_CODE_PREFIXES),换数据时从 config 传。
    """
    if not annotations or not primitives:
        return 0

    # 仅对有几何的 prim 建索引
    valid_idx: List[int] = []
    geoms: List[Any] = []
    for i, prim in enumerate(primitives):
        g = getattr(prim, "geometry", None)
        if g is not None and not g.is_empty:
            valid_idx.append(i)
            geoms.append(g)
    if not geoms:
        return 0
    tree = STRtree(geoms)

    n_linked = 0
    for i, anno in enumerate(annotations):
        text = getattr(anno, "text_content", None)
        if not text:
            continue
        code = extract_instance_code(text, code_prefixes)
        if not code:
            continue
        g = getattr(anno, "geometry", None)
        if g is None or g.is_empty:
            continue
        pt = g.centroid if g.geom_type != "Point" else g
        try:
            candidates = tree.query(pt.buffer(max_distance))
        except Exception:
            candidates = tree.query(pt)

        # ── 按 CODE 前缀过滤候选几何类型(#62) ──
        target_geom = _CODE_PREFIX_GEOM_TARGET.get(
            _match_code_prefix(code) or ""
        )
        best_idx = -1
        best_dist = max_distance
        for c in candidates:
            pi = valid_idx[int(c)]
            prim_candidate = primitives[pi]
            # 前缀有映射时过滤几何类型;无映射时不过滤(全类型最近邻兜底)
            if target_geom is not None:
                if prim_candidate.geometry_type_name != target_geom:
                    continue
            d = pt.distance(prim_candidate.geometry)
            if d < best_dist:
                best_dist = d
                best_idx = pi

        if best_idx < 0:
            continue
        prim = primitives[best_idx]
        if not getattr(prim, "instance_code", None):  # 不覆盖 INSERT 路径
            prim.instance_code = code
            n_linked += 1

        if on_progress and (i + 1) % 500 == 0:
            try:
                on_progress(f"[link] 已处理 {i + 1}/{len(annotations)} 标注")
            except Exception:
                pass

    logger.info("TEXT CODE 预关联: %d 标注 → prim.instance_code", n_linked)
    return n_linked


# ──────────────────────────────────────────────────────────────
# 属性赋值
# ──────────────────────────────────────────────────────────────

def apply_to_features(
    features: List[GISFeature],
    annotation_map: Dict[str, List[Tuple[str, Dict[str, str], str]]],
) -> int:
    """第四步：把关联标注的解析值写入 GISFeature

    写入规则：
      - 结构化值 → feat.fixed_props（已有值不覆盖，语义映射结果优先于标注推断）
      - CODE 字段：仅当要素 fixed_props 无 CODE 时写入标注的 id_number
      - 原始文本 → feat.text_labels_json（JSON 数组，合并已有）

    Returns:
        被写入属性的要素数
    """
    n_written = 0
    for feat in features:
        items = annotation_map.get(feat.handle)
        if not items:
            continue

        labels: List[str] = []
        # 合并 build_gis_feature 已写入的 text_labels
        try:
            existing = json.loads(feat.text_labels_json) if feat.text_labels_json else []
            if isinstance(existing, list):
                labels = [str(x) for x in existing]
        except (ValueError, TypeError):
            labels = []

        wrote_field = False
        for category, parsed, raw in items:
            labels.append(raw)
            for key, value in parsed.items():
                if key == "raw_text":
                    continue
                # CODE 仅当无值时写
                if key == "CODE" and feat.fixed_props.get("CODE"):
                    continue
                # 已有值不覆盖
                if feat.fixed_props.get(key):
                    continue
                feat.fixed_props[key] = value
                wrote_field = True
            # 兜底写 INSTANCE_ID:若 build_gis_feature 未从 INSERT 路径填,
            # 用标注解析的 id_number CODE 写 instance_id(stage3b 在 stage5a 后,不覆盖)
            if not feat.instance_id and category == "id_number" and parsed.get("CODE"):
                feat.instance_id = parsed["CODE"]
                wrote_field = True

        if labels:
            feat.text_labels_json = json.dumps(labels, ensure_ascii=False)
        if wrote_field:
            n_written += 1

    return n_written


# ──────────────────────────────────────────────────────────────
# 主入口
# ──────────────────────────────────────────────────────────────

class AnnotationProcessor:
    """标注处理四步法串联器

    持有 max_distance，对 annotations + GISFeature 列表执行完整流程。
    """

    def __init__(self, config=None, max_distance: float = 5.0):
        if config is not None:
            md = getattr(config, "annotation_max_distance", None)
            if md is None and hasattr(config, "get"):
                md = config.get("annotation_max_distance", 5.0)
            if md is not None:
                max_distance = float(md)
        self.max_distance = float(max_distance)

    def process(
        self,
        annotations: List[Any],
        features: List[GISFeature],
        on_progress=None,
    ) -> Dict[str, List[Tuple[str, Dict[str, str], str]]]:
        """串联：空间连接 → 属性赋值

        Returns:
            annotation_map（handle → 标注项列表）
        """
        if not annotations or not features:
            logger.info("标注处理跳过: annotations=%d features=%d",
                        len(annotations) if annotations else 0,
                        len(features) if features else 0)
            return {}

        annotation_map = spatial_join(
            annotations, features, self.max_distance, on_progress,
        )
        n_written = apply_to_features(features, annotation_map)
        logger.info("标注属性写入: %d 要素", n_written)
        return annotation_map
