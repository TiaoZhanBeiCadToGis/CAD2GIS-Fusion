# -*- coding: utf-8 -*-
"""
legend_recognizer.py — 图例感知层（层2.5）[STD-31]

参照标准：
  [STD-31] 图例感知：自动识别图例区 + 图层↔设计师TEXT 映射 + 视觉特征
  来源：图框图例过滤与视觉指纹方案 + AICV 论文分析（线基表示、不依赖先验）

功能：
  - detect_legend_regions()  自动识别图例区（替代硬编码 bbox，适配未知图纸）
  - build_legend_dictionary() 在区内把「符号 → 最近TEXT标注」建成字典（设计师意图）
  - legend_contains()        判断某图元是否落在任一图例区（供过滤/规则用）

设计要点（取证结论）：
  - 图例符号多为每个业务图层各 1 个 LWPOLYLINE（闭合小符号）/INSERT（点符号），聚簇在一起。
  - 图例区天然拥有「图层多样性高」+ 常伴 "LEGENDS" 标题 TEXT —— 这是自动识别的指纹。
  - 视觉指纹（color/linetype）跨类型重叠严重，不作独立分类，仅作为 LLM 补充证据。
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from .drawing_semantics import (
    CableSpecification,
    map_legend_text,
    parse_cable_specification,
)
from .models import CADPrimitive, LegendDictionary, LegendEntry, LegendRegion

logger = logging.getLogger(__name__)

# 图例符号判定阈值
_DEFAULT_CELL = 15.0          # 网格单元大小（米），用于聚类图例符号
_DEFAULT_MIN_LAYERS = 5       # 图例区最少业务图层数（图层多样性下界）
_DEFAULT_MIN_SYMBOLS = 5      # 图例区最少符号数
_DEFAULT_TEXT_RADIUS = 3.0    # 符号关联最近 TEXT 的搜索半径（米）
_LEGEND_TITLE_RE = (
    "LEGEND", "LEGENDE", "图例", "SYMBOL", "LEGENDES",
    "CABLE TYPE", "KETERANGAN",
)


def _symbol_point(prim: CADPrimitive) -> Optional[Tuple[float, float]]:
    """提取图例候选符号的代表点。

    图例符号 = 小足迹封闭图元(LWPOLYLINE) 或 点符号(INSERT/POINT)。
    返回 (x, y) 或 None（非符号候选）。
    """
    g = prim.geometry
    if g is None or g.is_empty:
        return None
    if g.geom_type == "Point":
        return (float(g.x), float(g.y))
    if g.geom_type == "Polygon":
        # 小足迹多边形（闭合符号）；跳过超大面（真实地物）
        try:
            if g.area <= 400.0:  # 阈值：图例符号面积小，真实面更大
                return (float(g.centroid.x), float(g.centroid.y))
        except Exception:
            return None
    if g.geom_type == "LineString":
        # 短线均可作符号（图例线样本多为直线段，含 GC/管道/CABLE 图例线）
        try:
            if g.length <= 5.0:
                return (float(g.centroid.x), float(g.centroid.y))
        except Exception:
            return None
    return None


def _is_layout_layer(layer: str) -> bool:
    """版面/制图骨架图层（BOM/BOEDER 等），不参与业务图层多样性统计"""
    up = (layer or "").upper()
    if up in ("BOM", "BOEDER", "COMPASS", "OUTLINE", "NORTH", "0"):
        return True
    return any(k in up for k in ("TITLE", "FRAME", "BORDER", "REVISION", "SIGNATURE"))


def _enclosing_symbol_table(cluster, primitives):
    """Resolve an embedded heading to a bounded, divided model-space table.

    A paper-space heading has no model-space location. It may therefore only
    anchor a dense symbol cluster when an independent closed rectangular grid
    encloses it. The frame, rather than arbitrary padding, supplies the extent.
    A route crossing that extent vetoes the partition.
    """
    from shapely.geometry import Polygon, box

    candidates = []
    for primitive in primitives:
        geometry = primitive.geometry
        attrs = primitive.block_attrs or {}
        if geometry is None or geometry.is_empty or not geometry.is_valid or attrs.get("layout_role"):
            continue
        if str(attrs.get("layout_name", "Model")).casefold() not in ("model", "modelspace", ""):
            continue
        if geometry.geom_type == "Polygon":
            polygon = geometry
        elif geometry.geom_type == "LineString" and (geometry.is_ring or primitive.is_closed):
            polygon = Polygon(geometry)
        else:
            continue
        if not polygon.is_valid or polygon.area <= 0:
            continue
        xmin, ymin, xmax, ymax = polygon.bounds
        width, height = xmax-xmin, ymax-ymin
        tolerance = max(width, height) * 1e-8
        rectangle = box(xmin, ymin, xmax, ymax)
        if polygon.symmetric_difference(rectangle).area > tolerance*tolerance:
            continue
        if not all(rectangle.covers(p.geometry.centroid) for p in cluster):
            continue
        rows, columns = set(), set()
        crossing = False
        for item in primitives:
            line = item.geometry
            if line is None or line.geom_type != "LineString" or line.is_ring:
                continue
            if not _is_layout_layer(item.layer) and line.crosses(rectangle):
                crossing = True
                break
            if not rectangle.buffer(tolerance).covers(line):
                continue
            x0, y0, x1, y1 = line.bounds
            if y1-y0 <= tolerance and x1-x0 >= width*.25 and ymin+tolerance < y0 < ymax-tolerance:
                rows.add(round((y0-ymin)/height, 8))
            if x1-x0 <= tolerance and y1-y0 >= height*.25 and xmin+tolerance < x0 < xmax-tolerance:
                columns.add(round((x0-xmin)/width, 8))
        if crossing or len(rows) < 4 or len(columns) < 3:
            continue
        candidates.append((polygon.area, primitive.handle, rectangle.bounds))
    if not candidates:
        return None
    _, handle, bounds = min(candidates)
    return LegendRegion(*bounds, symbol_count=len(cluster),
                        layer_diversity=len({p.layer for p in cluster}),
                        anchor_text=f"EMBEDDED_LEGEND_GRID:{handle}")


def detect_legend_regions(
    primitives: List[CADPrimitive],
    annotations: List[CADPrimitive],
    cell: float = _DEFAULT_CELL,
    min_layers: int = _DEFAULT_MIN_LAYERS,
    min_symbols: int = _DEFAULT_MIN_SYMBOLS,
    allow_long_line_samples: bool = False,
    title_texts: Optional[List[str]] = None,
) -> List[LegendRegion]:
    """自动识别图例区（网格聚类 + 图层多样性校验）[STD-31]

    方法：
      1) 收集所有图例候选符号的代表点。
      2) 按 cell 网格聚类；对相邻稠密网格合并成候选区。
      3) 校验：区内心业务图层数 >= min_layers 且符号数 >= min_symbols。
      4) 用 "LEGENDS" 标题 TEXT 锚点增强可靠性（可选）。

    Returns:
        识别出的图例区列表（每个为 LegendRegion bbox）
    """
    embedded_title_anchor = any(
        any(token in str(text).upper() for token in _LEGEND_TITLE_RE)
        for text in (title_texts or [])
    )

    # 1) 候选符号→网格
    cells: Dict[Tuple[int, int], List[CADPrimitive]] = defaultdict(list)
    for prim in primitives:
        if _is_layout_layer(prim.layer):
            continue
        pt = _symbol_point(prim)
        if pt is None:
            continue
        cells[(int(pt[0] // cell), int(pt[1] // cell))].append(prim)

    # 2) 合并相邻稠密网格（4-邻接）成候选区
    dense = {k: v for k, v in cells.items() if len(v) >= 1}
    visited = set()
    regions: List[List[CADPrimitive]] = []
    for key in dense:
        if key in visited:
            continue
        stack = [key]
        visited.add(key)
        cluster: List[CADPrimitive] = []
        while stack:
            cur = stack.pop()
            cluster.extend(dense[cur])
            cx, cy = cur
            for nb in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                if nb in dense and nb not in visited:
                    visited.add(nb)
                    stack.append(nb)
        regions.append(cluster)

    # 3) 校验图层多样性 + 符号数
    out: List[LegendRegion] = []
    for cluster in regions:
        business = [p for p in cluster if not _is_layout_layer(p.layer)]
        layers = {p.layer for p in business}
        if len(layers) < min_layers or len(business) < min_symbols:
            continue
        xs = [float(p.geometry.centroid.x) for p in business]
        ys = [float(p.geometry.centroid.y) for p in business]
        anchor = _find_anchor(annotations, xs, ys, max_distance=max(50.0, 2.0 * cell))
        if not anchor:
            if embedded_title_anchor and allow_long_line_samples:
                table = _enclosing_symbol_table(business, primitives)
                if table is not None:
                    out.append(table)
            # Dense multicolour drafting is common in standard details and
            # physical plans. Without independent legend-title evidence it
            # cannot quarantine a region or teach semantics to its whole layer.
            continue
        out.append(LegendRegion(
            xmin=min(xs), ymin=min(ys), xmax=max(xs), ymax=max(ys),
            symbol_count=len(business),
            layer_diversity=len(layers),
            anchor_text=anchor,
        ))
        logger.info("识别图例区: %d 符号 / %d 图层, 锚点=%r",
                    out[-1].symbol_count, out[-1].layer_diversity, out[-1].anchor_text)

    # Some telecom legends use 25 m sample strokes, so the symbols are too
    # long for the generic <=5 m candidate rule.  A vertical run of explicit
    # semantic labels is stronger evidence than length: match one nearby
    # same-row symbol per label, require the same diversity contract, and add
    # only that bounded column.  This heuristic is opt-in because a physical
    # plan can contain the same labels near real assets; applying it globally
    # would let one drawing family expand another family's legend boundary.
    # The caller must enable it from a detected drawing profile.  This contains
    # no drawing coordinates/handles.
    if not allow_long_line_samples:
        return out

    from .legend_swatch_layout import swatch_panel_regions
    out.extend(swatch_panel_regions(primitives, annotations))

    semantic_labels: List[CADPrimitive] = []
    for annotation in annotations:
        if annotation.geometry is None or annotation.geometry.is_empty:
            continue
        mapping = map_legend_text(annotation.text_content or "")
        if mapping.confidence >= 0.9 and (
            mapping.target_layer
            or mapping.attributes.get("DELIVERY_ROLE") == "EVIDENCE_ONLY"
        ):
            semantic_labels.append(annotation)

    labels_by_x: Dict[int, List[CADPrimitive]] = defaultdict(list)
    for annotation in semantic_labels:
        labels_by_x[int(float(annotation.geometry.x) // cell)].append(annotation)

    row_tolerance = max(float(cell) * 0.2, 1e-6)
    horizontal_radius = max(float(cell) * 4.0, row_tolerance)
    for column in labels_by_x.values():
        ordered = sorted(column, key=lambda item: float(item.geometry.y))
        continuity_limit = float(cell) * 1.5
        runs: List[List[CADPrimitive]] = []
        for annotation in ordered:
            if (
                not runs
                or float(annotation.geometry.y) - float(runs[-1][-1].geometry.y)
                > continuity_limit
            ):
                runs.append([annotation])
            else:
                runs[-1].append(annotation)
        for run in runs:
            if len(run) < min_symbols:
                continue
            matched_by_side: Dict[int, List[CADPrimitive]] = defaultdict(list)
            matched_ids_by_side: Dict[int, set[int]] = defaultdict(set)
            for annotation in run:
                ax, ay = float(annotation.geometry.x), float(annotation.geometry.y)
                candidates = []
                for primitive in primitives:
                    if _is_layout_layer(primitive.layer):
                        continue
                    geometry = primitive.geometry
                    if geometry is None or geometry.is_empty:
                        continue
                    # This fallback exists only for long horizontal legend
                    # strokes.  Points, polygons and short/winding business
                    # objects remain governed by the generic symbol detector.
                    if geometry.geom_type != "LineString" or geometry.length <= 5.0:
                        continue
                    gx0, gy0, gx1, gy1 = geometry.bounds
                    if (gx1 - gx0) <= 5.0 or (gy1 - gy0) > row_tolerance * 2.0:
                        continue
                    cx = float(geometry.centroid.x)
                    cy = float(geometry.centroid.y)
                    if abs(cy - ay) > row_tolerance or abs(cx - ax) > horizontal_radius:
                        continue
                    same_layer = int(primitive.layer == annotation.layer)
                    candidates.append((
                        -same_layer, abs(cx - ax), abs(cy - ay),
                        str(primitive.handle or ""), primitive,
                    ))
                if not candidates:
                    continue
                candidate = min(candidates, key=lambda item: item[:4])[-1]
                side = -1 if float(candidate.geometry.centroid.x) < ax else 1
                if id(candidate) not in matched_ids_by_side[side]:
                    matched_by_side[side].append(candidate)
                    matched_ids_by_side[side].add(id(candidate))
            if not matched_by_side:
                continue
            ranked_sides = sorted(
                matched_by_side.values(),
                key=lambda items: (len(items), len({item.layer for item in items})),
                reverse=True,
            )
            matched = ranked_sides[0]
            layers = {item.layer for item in matched}
            # A searchable title-block heading is independent DWG evidence.
            # It allows a three-row fragment from one side of a two-column
            # legend when the converter dropped other sample strokes.  With
            # no heading, retain the normal five-symbol/five-layer gate.
            effective_min = min(min_symbols, 3) if embedded_title_anchor else min_symbols
            effective_layers = min(min_layers, 3) if embedded_title_anchor else min_layers
            if len(matched) < effective_min or len(layers) < effective_layers:
                continue
            minx = min(item.geometry.bounds[0] for item in matched)
            miny = min(item.geometry.bounds[1] for item in matched)
            maxx = max(item.geometry.bounds[2] for item in matched)
            maxy = max(item.geometry.bounds[3] for item in matched)
            has_title_anchor = embedded_title_anchor or any(
                any(token in _text.upper() for token in _LEGEND_TITLE_RE)
                and annotation.geometry is not None
                and not annotation.geometry.is_empty
                and minx - horizontal_radius <= float(annotation.geometry.x) <= maxx + horizontal_radius
                and miny - float(cell) <= float(annotation.geometry.y) <= maxy + float(cell)
                for annotation in annotations
                for _text in [annotation.text_content or ""]
            )
            if not has_title_anchor:
                continue
            candidate_region = LegendRegion(
                xmin=float(minx), ymin=float(miny),
                xmax=float(maxx), ymax=float(maxy),
                symbol_count=len(matched), layer_diversity=len(layers),
                anchor_text="SEMANTIC_LABEL_COLUMN",
            )
            if any(
                existing.xmin <= (candidate_region.xmin + candidate_region.xmax) / 2 <= existing.xmax
                and existing.ymin <= (candidate_region.ymin + candidate_region.ymax) / 2 <= existing.ymax
                for existing in out
            ):
                continue
            out.append(candidate_region)
            logger.info(
                "识别长线图例列: %d 符号 / %d 图层",
                len(matched), len(layers),
            )

    return out


def _find_anchor(annotations: List[CADPrimitive],
                 xs: List[float], ys: List[float], max_distance: float = 50.0) -> str:
    """在图例区 bbox 附近找 "LEGENDS" 等标题 TEXT 作为锚点"""
    if not annotations or not xs:
        return ""
    cx = sum(xs) / len(xs)
    cy = sum(ys) / len(ys)
    best = ("", 1e18)
    for ann in annotations:
        t = (ann.text_content or "").strip()
        if not t:
            continue
        if not any(k in t.upper() for k in _LEGEND_TITLE_RE):
            continue
        g = ann.geometry
        if g is None:
            continue
        d = ((g.x - cx) ** 2 + (g.y - cy) ** 2) ** 0.5
        if d < best[1]:
            best = (t, d)
    if best[0] and best[1] <= max_distance:
        return best[0]
    return ""


def build_legend_dictionary(
    primitives: List[CADPrimitive],
    annotations: List[CADPrimitive],
    regions: List[LegendRegion],
    text_radius: float = _DEFAULT_TEXT_RADIUS,
) -> LegendDictionary:
    """在识别出的图例区内构建「图层 ↔ 设计师TEXT」字典 [STD-31]

    对每个落在图例区的业务符号，找其最近 TEXT 标注（距离 < text_radius），
    形成 LegendEntry（含有效视觉特征，颜色/线型 ByLayer 已回退）。

    Returns:
        LegendDictionary（regions + entries + layer_hints / designer_labels）
    """
    legend = LegendDictionary(regions=list(regions))
    if not regions:
        return legend

    # 为每个图例区建立候选符号与标注
    for region in regions:
        # 区内业务符号（代表点落在图例 bbox 内）
        symbol_prims = []
        for prim in primitives:
            if _is_layout_layer(prim.layer):
                continue
            pt = _symbol_point(prim)
            if pt is None:
                continue
            if (region.xmin <= pt[0] <= region.xmax
                    and region.ymin <= pt[1] <= region.ymax):
                symbol_prims.append(prim)
        _merge_entries(legend, symbol_prims, annotations, text_radius)

    logger.info("图例字典构建完成: %d 条目 / %d 图例区",
                len(legend.entries), len(regions))
    return legend


def _merge_entries(legend: LegendDictionary,
                   symbol_prims: List[CADPrimitive],
                   annotations: List[CADPrimitive],
                   text_radius: float) -> None:
    """为每个符号找最近 TEXT 标注，生成 LegendEntry"""
    from shapely import STRtree
    from shapely.geometry import box
    indexed_annotations = [ann for ann in annotations if ann.geometry is not None and not ann.geometry.is_empty]
    annotation_tree = STRtree([ann.geometry for ann in indexed_annotations])
    for prim in symbol_prims:
        g = prim.geometry
        if g is None:
            continue
        sx, sy = float(g.centroid.x), float(g.centroid.y)
        # 最近 TEXT
        best_text, best_dist = "", 1e18
        # Only text inside the allowed radius can affect the result. Preserve
        # input order for equal-distance ties, as in the original full scan.
        candidates = sorted(annotation_tree.query(box(
            sx - text_radius, sy - text_radius, sx + text_radius, sy + text_radius)))
        for index in candidates:
            ann = indexed_annotations[int(index)]
            ag = ann.geometry
            if ag is None:
                continue
            d = ((ag.x - sx) ** 2 + (ag.y - sy) ** 2) ** 0.5
            if d < best_dist:
                best_dist = d
                best_text = (ann.text_content or "").strip()
        if not best_text or best_dist > text_radius:
            best_text = ""  # 无相邻标注则留空
        mapping = map_legend_text(best_text)
        legend.entries.append(LegendEntry(
            layer=prim.layer,
            entity_type=prim.entity_type,
            near_text=best_text,
            color=prim.color,
            linetype=prim.linetype,
            geometry_type=prim.geometry_type_name,
            handle=prim.handle,
            target_layer=mapping.target_layer,
            subtype=mapping.subtype,
            mapping_confidence=mapping.confidence,
            technical_attributes=dict(mapping.attributes),
            mapping_rule=mapping.evidence_rule,
        ))


def legend_contains(prim: CADPrimitive, regions: List[LegendRegion]) -> bool:
    """判断图元是否落在任一图例区内 [STD-31]（供过滤/规则用）"""
    g = prim.geometry
    if not regions or g is None or g.is_empty:
        return False
    for region in regions:
        if (region.xmin <= g.centroid.x <= region.xmax
                and region.ymin <= g.centroid.y <= region.ymax):
            return True
    return False


def apply_legend_technical_hints(
    primitives: List[CADPrimitive],
    legend: LegendDictionary,
) -> int:
    """Attach technical semantics only when one legend symbol uniquely matches.

    Matching requires the physical primitive and legend sample to share CAD
    layer, colour, line type and geometry type.  A non-unique visual mapping is
    deliberately ignored; the material/legend text remains evidence but does
    not become a feature attribute.
    """
    cable_candidates: Dict[
        Tuple[str, Optional[int], Optional[str], str],
        List[Tuple[CableSpecification, str]],
    ] = defaultdict(list)
    semantic_candidates: Dict[
        Tuple[str, Optional[int], Optional[str], str],
        List[LegendEntry],
    ] = defaultdict(list)
    for entry in legend.entries:
        key = (
            str(entry.layer or "").upper(), entry.color,
            str(entry.linetype or "").upper(), entry.geometry_type,
        )
        if entry.target_layer:
            semantic_candidates[key].append(entry)
        spec = parse_cable_specification(entry.near_text or "")
        if spec and entry.target_layer == "CABLE":
            cable_candidates[key].append((spec, entry.handle))

    applied = 0
    for primitive in primitives:
        if primitive.geometry is None or primitive.geometry.is_empty:
            continue
        key = (
            str(primitive.layer or "").upper(), primitive.color,
            str(primitive.linetype or "").upper(), primitive.geometry_type_name,
        )
        attrs = primitive.attributes if isinstance(primitive.attributes, dict) else {}
        matched_technical_hint = False

        # A drawing-local legend may classify an otherwise unknown CAD layer.
        # Apply this only when every exact visual match agrees on one target;
        # ambiguous colours/line types remain evidence, never a classification.
        semantic_values = semantic_candidates.get(key, [])
        unique_semantics = {
            (
                entry.target_layer,
                entry.subtype,
                entry.mapping_rule,
                json.dumps(
                    entry.technical_attributes,
                    ensure_ascii=True,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ),
            )
            for entry in semantic_values
        }
        if len(unique_semantics) == 1:
            target_layer, subtype, mapping_rule, _ = next(iter(unique_semantics))
            attrs["_legend_target_layer"] = target_layer
            if subtype:
                attrs["_legend_subtype"] = subtype
            attrs["_legend_mapping_rule"] = mapping_rule
            attrs["_legend_mapping_confidence"] = min(
                entry.mapping_confidence for entry in semantic_values
            )
            attrs["_legend_semantic_source_handles"] = sorted(
                {entry.handle for entry in semantic_values}
            )
            for entry in semantic_values:
                for field_name, field_value in entry.technical_attributes.items():
                    attrs.setdefault(f"_legend_{field_name.lower()}", field_value)
            matched_technical_hint = True

        values = cable_candidates.get(key, [])
        unique = {
            (spec.capacity, spec.tube_count, spec.raw_text)
            for spec, _ in values
        }
        if len(unique) == 1:
            capacity, tube_count, raw_text = unique.pop()
            attrs["_legend_capacity"] = capacity
            if tube_count is not None:
                attrs["_legend_tube_count"] = tube_count
            attrs["_legend_cable_spec"] = raw_text
            attrs["_legend_target_layer"] = "CABLE"
            attrs["_legend_mapping_rule"] = "LEGEND_EXPLICIT_CABLE_SPEC"
            attrs["_legend_capacity_source_handles"] = sorted(
                {handle for _, handle in values}
            )
            matched_technical_hint = True
        primitive.attributes = attrs
        if matched_technical_hint:
            applied += 1
    return applied
