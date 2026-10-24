# -*- coding: utf-8 -*-
"""
preprocessor.py — CAD2GIS 预处理层（层2）

参照标准：
  [STD-16] 源数据质量预检（修复前先出诊断报告）+ 几何修复
  [STD-07] 闭合多段线保守处理（解析层已标记 is_closed，本层决定是否转面）
  [STD-17] 带洞多边形：外轮廓.difference(内轮廓)
  [STD-04] source_file 全链路溯源（修复后保留）

主入口 preprocess() 串联：
  步骤0  precheck_quality   源数据质量预检（只诊断不改数据）
  步骤1  fix_geometries     执行可自动修复项
  步骤2  fix_closed_polyline 闭合线→面（依图层关键词/面积阈值，按源投影坐标系米²）
  步骤3  merge_broken_lines 断线连接
  步骤4  remove_duplicates  Handle 去重
  步骤5  reproject          坐标转换（→目标EPSG），可由 do_reproject 开关

注意 [面积阈值坐标系]：步骤2 的 area_threshold 与下游 rule_engine 的 area_min/area>50
均按"平方米"设计，只在源投影坐标系（如 EPSG:4547 米）下成立。故 reproject 必须推迟到
semantic_map 之后执行——pipeline 调用时传 do_reproject=False，由 pipeline._stage4_reproject
在语义映射完成后再转换。直接调用 preprocess() 默认 do_reproject=True（保持旧行为）。
"""

from __future__ import annotations

import logging
import math
import re
import statistics
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import shapely
from shapely.geometry import (
    LineString,
    Point,
    Polygon,
    box,
)
from shapely.ops import unary_union
from shapely.strtree import STRtree

from .exceptions import PreprocessError
from .models import CADPrimitive, PrecheckItem, PrecheckReport
from .spatial_zone import detect_spatial_zones
from .utils import group_by_layer

logger = logging.getLogger(__name__)

# 空几何/退化阈值
_DEGEN_TOL = 1e-9


# ──────────────────────────────────────────────────────────────
# 步骤0：源数据质量预检 [STD-16]
# ──────────────────────────────────────────────────────────────

def precheck_quality(
    primitives: List[CADPrimitive],
    source_file: str = "",
) -> PrecheckReport:
    """
    遍历所有图元，检测5类问题，返回 PrecheckReport [STD-16]

    检测类型：
      - not_closed          闭合标记但几何未闭合（应闭合未闭合）
      - self_intersecting   线自相交
      - empty               空几何/退化
      - duplicate           同 Handle 重复
      - dangling            悬挂点（线端点无邻接，仅标注，不强制修）
    """
    report = PrecheckReport(source_file=source_file, total_entities=len(primitives))

    handle_seen: Dict[str, int] = {}
    for prim in primitives:
        # empty
        if prim.geometry is None or prim.geometry.is_empty:
            report.issues.append(PrecheckItem(
                handle=prim.handle, layer=prim.layer, issue_type="empty",
                possible_causes=["图元无坐标", "解析失败", "DXF残缺"],
                recommended_action="丢弃或人工补录",
                auto_fixable=False,
            ))
            continue

        g = prim.geometry

        # not_closed：标记了 is_closed 但几何首尾不重合
        if prim.is_closed and g.geom_type == "LineString":
            coords = list(g.coords)
            if len(coords) >= 2:
                dx = coords[-1][0] - coords[0][0]
                dy = coords[-1][1] - coords[0][1]
                if math.sqrt(dx * dx + dy * dy) > _DEGEN_TOL:
                    report.issues.append(PrecheckItem(
                        handle=prim.handle, layer=prim.layer, issue_type="not_closed",
                        possible_causes=["多段线 closed 标志与几何不一致", "首尾点微差"],
                        recommended_action="补齐首尾点或置 is_closed=False",
                        auto_fixable=True,
                    ))

        # self_intersecting：线自相交
        if g.geom_type in ("LineString", "MultiLineString"):
            try:
                if not g.is_simple:
                    report.issues.append(PrecheckItem(
                        handle=prim.handle, layer=prim.layer,
                        issue_type="self_intersecting",
                        possible_causes=["多段线自交", "DXF 绘制错误"],
                        recommended_action="在交点处打断或重建",
                        auto_fixable=False,
                    ))
            except Exception:
                pass

        # duplicate：同 Handle 重复
        if prim.handle:
            handle_seen[prim.handle] = handle_seen.get(prim.handle, 0) + 1
            if handle_seen[prim.handle] > 1:
                report.issues.append(PrecheckItem(
                    handle=prim.handle, layer=prim.layer, issue_type="duplicate",
                    possible_causes=["块展开重复", "DXF 导出重复实体"],
                    recommended_action="保留首个，丢弃重复",
                    auto_fixable=True,
                ))

    # dangling：悬挂点检测（线端点无邻接，仅在线要素间做粗检）
    _detect_dangling(primitives, report)

    logger.info(
        "预检完成: %d 图元, %d 问题 (可自动修复 %d)",
        len(primitives), report.issue_count, report.auto_fixable_count,
    )
    return report


def _detect_dangling(primitives: List[CADPrimitive],
                     report: PrecheckReport) -> None:
    """粗粒度悬挂点检测：线端点在所有线端点集合中无近邻（距离>阈值）。

    为避免 O(n²)，仅对线要素端点做去重统计，端点出现次数==1 视为悬挂。
    本检测为提示性，auto_fixable=False。
    """
    endpoints: Dict[Tuple[float, float], int] = {}
    line_prims: List[CADPrimitive] = []
    for prim in primitives:
        g = prim.geometry
        if g is None or g.is_empty:
            continue
        if g.geom_type == "LineString" and len(g.coords) >= 2:
            line_prims.append(prim)
            for pt in (g.coords[0], g.coords[-1]):
                key = (round(pt[0], 4), round(pt[1], 4))
                endpoints[key] = endpoints.get(key, 0) + 1
        elif g.geom_type == "MultiLineString":
            line_prims.append(prim)
            for line in g.geoms:
                if len(line.coords) >= 2:
                    for pt in (line.coords[0], line.coords[-1]):
                        key = (round(pt[0], 4), round(pt[1], 4))
                        endpoints[key] = endpoints.get(key, 0) + 1

    for prim in line_prims:
        g = prim.geometry
        coords = list(g.coords) if g.geom_type == "LineString" else \
                 list(g.geoms[0].coords)
        if not coords:
            continue
        for label, pt in (("起", coords[0]), ("止", coords[-1])):
            key = (round(pt[0], 4), round(pt[1], 4))
            if endpoints.get(key, 0) == 1:
                report.issues.append(PrecheckItem(
                    handle=prim.handle, layer=prim.layer,
                    issue_type="dangling",
                    possible_causes=[f"{label}点无邻接线", "断线未连接", "图纸未画完"],
                    recommended_action="连接到邻近端点或确认为终端",
                    auto_fixable=False,
                ))


# ──────────────────────────────────────────────────────────────
# 步骤1：几何修复 [STD-16]
# ──────────────────────────────────────────────────────────────

def fix_geometries(
    primitives: List[CADPrimitive],
    precheck_report: Optional[PrecheckReport] = None,
) -> List[CADPrimitive]:
    """根据预检报告执行可自动修复的项 [STD-16]

    当前可自动修复：
      - not_closed 闭合标记与几何不一致 → 补齐首尾点
      - empty      空几何 → 丢弃（返回新列表，空图元不保留）
    不可自动修复（self_intersecting / dangling）保留原样，留给规则引擎或人工。
    """
    fixable_handles = set()
    if precheck_report is not None:
        for it in precheck_report.issues:
            if it.auto_fixable and it.issue_type == "not_closed":
                fixable_handles.add(it.handle)

    out: List[CADPrimitive] = []
    for prim in primitives:
        g = prim.geometry
        if g is None or g.is_empty:
            # empty：丢弃
            continue

        # not_closed：补齐首尾点
        if prim.handle in fixable_handles and g.geom_type == "LineString":
            coords = list(g.coords)
            if len(coords) >= 2:
                coords.append(coords[0])  # 闭合
                prim.geometry = LineString(coords)

        out.append(prim)
    logger.info("几何修复完成: 输入 %d, 输出 %d (丢弃空几何)",
                len(primitives), len(out))
    return out


# ──────────────────────────────────────────────────────────────
# 步骤2：闭合多段线→面 [STD-07]
# ──────────────────────────────────────────────────────────────

def fix_closed_polyline(
    prim: CADPrimitive,
    layer_keywords: Optional[List[str]] = None,
    area_threshold: float = 50.0,
) -> CADPrimitive:
    """根据图层名关键词/面积阈值决定闭合线→面 [STD-07]

    判定逻辑（任一满足即转面）：
      1) 图层名命中 layer_keywords（建筑/机房/用地…）
      2) 闭合线面积 > area_threshold
    否则保持 LineString + is_closed=True（保守策略，交由规则引擎决定）。
    """
    if not prim.is_closed:
        return prim
    g = prim.geometry
    if g is None or g.geom_type != "LineString":
        return prim

    coords = list(g.coords)
    # 确保闭合
    if coords and coords[0] != coords[-1]:
        coords = coords + [coords[0]]

    try:
        poly = Polygon(coords)
    except Exception:
        return prim
    if poly.is_empty or not poly.is_valid:
        # 无效面，保持原线
        return prim

    to_polygon = False
    if layer_keywords:
        layer_lower = prim.layer.lower()
        if any(kw and kw.lower() in layer_lower for kw in layer_keywords):
            to_polygon = True
    if not to_polygon and poly.area > area_threshold:
        to_polygon = True

    if to_polygon:
        prim.geometry = poly
        # 转面后 is_closed 不再语义适用，保留为 True 供溯源
    return prim


# ──────────────────────────────────────────────────────────────
# 步骤3：带洞多边形 [STD-17]
# ──────────────────────────────────────────────────────────────

def create_hole_polygon(shell: Any, holes: List[Any]) -> Polygon:
    """外轮廓.difference(内轮廓) → 带洞多边形 [STD-17]

    Args:
        shell: 外轮廓（坐标序列或 Polygon）
        holes: 内轮廓列表（每个为坐标序列或 Polygon）

    Returns:
        带洞 Polygon；若无洞则返回单纯外轮廓 Polygon。
    """
    if isinstance(shell, Polygon):
        outer = shell
    else:
        outer = Polygon(shell)
    if not outer.is_valid:
        outer = outer.buffer(0)

    if not holes:
        return outer

    inner_geoms = []
    for h in holes:
        p = h if isinstance(h, Polygon) else Polygon(h)
        if p.is_valid and not p.is_empty:
            inner_geoms.append(p)

    if not inner_geoms:
        return outer

    try:
        holes_union = unary_union(inner_geoms)
        result = outer.difference(holes_union)
        if isinstance(result, Polygon):
            return result
        # difference 可能返回 MultiPolygon，取面积最大的
        if hasattr(result, "geoms"):
            return max(result.geoms, key=lambda x: x.area)
    except Exception as ex:
        logger.warning("带洞多边形构建失败: %s", ex)
    return outer


# ──────────────────────────────────────────────────────────────
# 步骤4：断线连接 [STD-16]
# ──────────────────────────────────────────────────────────────

def merge_broken_lines(
    primitives: List[CADPrimitive],
    tolerance: float = 0.01,
) -> List[CADPrimitive]:
    """合并同图层相接 LINE，并以 tolerance 控制回写匹配 [STD-16]。

    策略：按图层分组，union/linemerge 后回写 CADPrimitive。
    用空间索引筛选可能通过最大顶点距离门限的结果，再精确匹配。
    保留旧版候选顺序、严格距离门限和 HANDLE 分配行为。

    仅处理 LineString；Polygon/Point 不参与。
    """
    if tolerance <= 0:
        return primitives

    by_layer = group_by_layer(primitives)
    merged_map: Dict[str, List[CADPrimitive]] = {}

    for layer, prims in by_layer.items():
        lines: List[CADPrimitive] = []
        others: List[CADPrimitive] = []
        for p in prims:
            g = p.geometry
            if g is not None and g.geom_type == "LineString":
                lines.append(p)
            else:
                others.append(p)

        if len(lines) < 2:
            merged_map[layer] = prims
            continue

        # 保持已有精确 union/linemerge；微小断口的语义修复在下游执行。
        geoms = [p.geometry for p in lines]
        try:
            merged = _merge_linestrings(geoms, tolerance)
        except Exception as ex:
            logger.debug("图层 %s 断线合并失败，保留原样: %s", layer, ex)
            merged_map[layer] = prims
            continue

        # 回写：unary_union+linemerge 不保序，用原始线顶点→合并结果
        # 的最大距离做空间匹配。匹配方向：原始→合并（避免贪心级联错位）
        new_prims: List[CADPrimitive] = list(others)
        merged_used: set = set()  # 已被占用的合并结果索引
        merged_tree = STRtree(merged)
        match_threshold = max(tolerance * 100, 1.0)

        for i, line in enumerate(lines):
            pts: List[Tuple[float, float]] = []
            try:
                pts = [(p[0], p[1]) for p in line.geometry.coords]
            except Exception:
                pass
            if not pts:
                continue

            # 找最大顶点距离最小的合并结果（正确匹配 → max_dist ≈ 0）
            best_j: Optional[int] = None
            best_max = float("inf")
            # Every accepted result must be within the threshold of the first
            # vertex (as well as every other vertex). Its bbox must therefore
            # intersect this square. This is a lossless candidate filter, not
            # nearest-only matching: an occupied best candidate may have a
            # second eligible result. Sorting preserves the old tie-break.
            px, py = pts[0]
            candidates = merged_tree.query(box(
                px - match_threshold, py - match_threshold,
                px + match_threshold, py + match_threshold,
            ))
            vertices = shapely.points(pts)
            for j in sorted(int(index) for index in candidates):
                if j in merged_used:
                    continue
                mg = merged[j]
                max_d = float(shapely.distance(mg, vertices).max())
                if max_d < best_max:
                    best_max = max_d
                    best_j = j

            # 正确匹配的 max_dist 应小于重合并容差（端点衔接不会让整条线位移）
            if best_j is not None and best_max < match_threshold:
                base = lines[i]
                base.geometry = merged[best_j]
                new_prims.append(base)
                merged_used.add(best_j)
            # else: 原始线被合并进更大的线里，丢弃（不产出独立实体）

        # 未被匹配的合并结果 → 新建溯源
        for j, mg in enumerate(merged):
            if j not in merged_used:
                first = lines[0]
                suffix_id = len([x for x in merged_used]) + (j - len(merged_used))
                new_prims.append(CADPrimitive(
                    handle=f"{first.handle}_m{j}",
                    entity_type=first.entity_type,
                    layer=layer,
                    geometry=mg,
                    source_file=first.source_file,
                ))

        merged_map[layer] = new_prims

    # 还原顺序：按原 primitives 顺序输出（同 handle 保留位置）
    order = {p.handle: idx for idx, p in enumerate(primitives)}
    out: List[CADPrimitive] = []
    for layer, prims in merged_map.items():
        out.extend(prims)
    out.sort(key=lambda p: order.get(p.handle, 1 << 30))
    logger.info("断线合并完成: 输入 %d, 输出 %d", len(primitives), len(out))
    return out


def _merge_linestrings(
    geoms: List[LineString], tolerance: float,
) -> List[LineString]:
    """精确 union/linemerge 工具；此处不做容差吸附或猜测断口。

    返回合并后的 LineString 列表（可能少于输入）。
    """

    if not geoms:
        return []
    # tolerance 由调用方用于回写匹配，不能视为已经执行了 snap。
    merged = unary_union(geoms)
    # 若结果已是 LineString/MultiLineString，直接返回其组件
    if merged.geom_type == "LineString":
        return [merged]
    if merged.geom_type == "MultiLineString":
        # 尝试 linemerge 合并端点相接的同向段（断线连接的本意，[STD-16]）
        try:
            from shapely.ops import linemerge
            lm = linemerge(merged)
            if lm.geom_type == "LineString":
                return [lm]
        except Exception:
            pass
        return list(merged.geoms)
    # 若 union 退化成 GeometryCollection（可能有自交点），用 polygonize 提取
    try:
        from shapely.ops import linemerge
        lm = linemerge(merged)
        if lm.geom_type == "LineString":
            return [lm]
        if lm.geom_type == "MultiLineString":
            return list(lm.geoms)
    except Exception:
        pass
    # fallback：返回原始几何
    return geoms


# ──────────────────────────────────────────────────────────────
# 步骤5：去重 [STD-16]
# ──────────────────────────────────────────────────────────────

def remove_duplicates(primitives: List[CADPrimitive]) -> List[CADPrimitive]:
    """基于 Handle 去重（同 Handle 只保留首个）[STD-16]

    Handle 为空的不参与去重，全部保留。
    """
    seen: set = set()
    out: List[CADPrimitive] = []
    for prim in primitives:
        if not prim.handle:
            out.append(prim)
            continue
        if prim.handle in seen:
            continue
        seen.add(prim.handle)
        out.append(prim)
    dropped = len(primitives) - len(out)
    if dropped:
        logger.info("去重: 丢弃 %d 个重复 Handle", dropped)
    return out


# ──────────────────────────────────────────────────────────────
# 步骤6：坐标转换 [STD-16]
# ──────────────────────────────────────────────────────────────

def reproject_geometries(
    items: List[Any],
    src_epsg: int,
    tgt_epsg: Optional[int],
) -> List[Any]:
    """pyproj 坐标转换 → 目标EPSG（通用版）[STD-16]

    接受任何带 .geometry / .handle 属性的对象列表（CADPrimitive /
    GISFeature / NetworkNode / NetworkEdge），原地修改 .geometry。
    tgt_epsg 为 None 或等于 src_epsg 时不转换。
    """
    if tgt_epsg is None or tgt_epsg == src_epsg:
        return items

    try:
        from pyproj import Transformer
        from shapely.ops import transform as shp_transform
    except ImportError as ex:
        raise PreprocessError(f"pyproj 未安装，无法做坐标转换: {ex}")

    import numpy as np
    from shapely import get_coordinates
    try:
        transformer = Transformer.from_crs(
            f"EPSG:{src_epsg}", f"EPSG:{tgt_epsg}", always_xy=True,
        )
    except Exception as ex:
        raise PreprocessError(f"无法创建坐标转换 EPSG:{src_epsg} → EPSG:{tgt_epsg}: {ex}") from ex

    pending = []
    seen = set()
    for item in items:
        if id(item) in seen:
            continue
        seen.add(id(item))
        g = getattr(item, "geometry", None)
        if g is None or g.is_empty:
            continue
        try:
            if not np.isfinite(get_coordinates(g, include_z=g.has_z)).all():
                raise ValueError('source geometry contains non-finite coordinates')
            converted = shp_transform(lambda *coords: transformer.transform(*coords, errcheck=True), g)
            if converted.is_empty or not np.isfinite(get_coordinates(converted, include_z=converted.has_z)).all():
                raise ValueError('transformed geometry is empty or non-finite')
            pending.append((item, converted))
        except Exception as ex:
            handle = getattr(item, "handle", "?")
            raise PreprocessError(
                f"坐标转换失败 handle={handle}; 未提交本批次几何: {ex}", handle=handle,
            ) from ex

    for item, geometry in pending:
        item.geometry = geometry

    logger.info("坐标转换完成: EPSG:%s → EPSG:%s", src_epsg, tgt_epsg)
    return items


def reproject(
    primitives: List[CADPrimitive],
    src_epsg: int,
    tgt_epsg: Optional[int],
) -> List[CADPrimitive]:
    """pyproj 坐标转换 → 目标EPSG [STD-16]

    tgt_epsg 为 None 时不转换。修改 primitives[i].geometry（原地）。
    委托 reproject_geometries（兼容旧签名）。
    """
    return reproject_geometries(primitives, src_epsg, tgt_epsg)


# ──────────────────────────────────────────────────────────────
# 图例符号过滤（坐标由图例识别器提供）
# ──────────────────────────────────────────────────────────────

_LEGEND_MAX_LINE_LENGTH = 2.0  # 米
_OPTICAL_CABLE_LAYER_RE = re.compile(
    r"\b(?:MICRO|LOOSE|ADSS)\s+CABLE\b",
    re.IGNORECASE,
)


def _filter_legend_elements(
    prims: List[CADPrimitive],
    bbox: Tuple[float, float, float, float],
    keep_legend: bool = False,
) -> Tuple[List[CADPrimitive], int]:
    """过滤图例区内的非业务图元。

    图例符号是设计师手绘的线型样本和点符号，不是真实 FTTH 网络要素。
    它们画在业务图层上（如 MICRO CABLE 48FO、GC EXISTING），所以靠
    ignored_name_patterns 按图层名过滤无效，必须靠空间位置+几何特征。

    过滤规则：
    - bbox 内的 Point → 过滤
    - bbox 内长度 < _LEGEND_MAX_LINE_LENGTH 的 LineString → 过滤
    - bbox 外、但属于明确光缆族图层且长度不足 2m 的 LineString → 过滤
    - 其他（bbox 外 / 长线 / Polygon）→ 保留

    Args:
        prims: 图元列表
        bbox: 图例区边界框 (xmin, ymin, xmax, ymax)
        keep_legend: True 时保留图元作证据，但仍标记非物理角色

    Returns:
        (filtered_prims, filtered_count)
    """
    if keep_legend:
        physical, _ = _filter_legend_elements(prims, bbox, keep_legend=False)
        physical_ids = {id(item) for item in physical}
        for item in prims:
            if id(item) not in physical_ids:
                item.block_attrs.setdefault("layout_role", "LEGEND")
                item.block_attrs.setdefault("layout_detector", "retained_legend_evidence")
        return prims, 0

    xmin, ymin, xmax, ymax = bbox
    kept: List[CADPrimitive] = []
    filtered = 0

    for prim in prims:
        if prim.geometry is None or prim.geometry.is_empty:
            kept.append(prim)
            continue

        geom = prim.geometry
        geom_type = geom.geom_type

        # 点：只要在 bbox 内就过滤
        if geom_type == "Point":
            if xmin <= geom.x <= xmax and ymin <= geom.y <= ymax:
                filtered += 1
                continue
            kept.append(prim)
            continue

        # 线：在 bbox 内且长度不足才过滤（长线即使穿过 bbox 也保留）
        if geom_type == "LineString":
            in_legend_bbox = (
                xmin <= geom.centroid.x <= xmax
                and ymin <= geom.centroid.y <= ymax
            )
            short_confirmed_optical_cable = (
                geom.length < _LEGEND_MAX_LINE_LENGTH
                and _OPTICAL_CABLE_LAYER_RE.search(str(prim.layer or "")) is not None
            )
            if geom.length < _LEGEND_MAX_LINE_LENGTH and (
                in_legend_bbox or short_confirmed_optical_cable
            ):
                filtered += 1
                continue
            kept.append(prim)
            continue

        # 面和其他类型：保留
        kept.append(prim)

    return kept, filtered


def _bbox_distance(a: Tuple[float, float, float, float],
                   b: Tuple[float, float, float, float]) -> float:
    """两个包络框之间的最短距离；相交/接触时为 0。"""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _axis_flags(prim: CADPrimitive) -> Tuple[bool, bool]:
    """判断图元是否呈水平/垂直制图线；返回 (horizontal, vertical)。"""
    g = prim.geometry
    if g is None or g.is_empty:
        return False, False
    if g.geom_type == "LineString":
        coords = list(g.coords)
        if len(coords) < 2:
            return False, False
        # 表格线在合并后仍可能是多段折线；只要每段近似正交即可。
        h = v = True
        for p1, p2 in zip(coords, coords[1:]):
            dx, dy = abs(p2[0] - p1[0]), abs(p2[1] - p1[1])
            if max(dx, dy) <= _DEGEN_TOL:
                continue
            tol = max(dx, dy) * 1e-6
            h = h and dy <= tol
            v = v and dx <= tol
        return h, v
    if g.geom_type == "Polygon":
        # 闭合矩形同时提供水平边和垂直边，但不把任意面当作表格。
        minx, miny, maxx, maxy = g.bounds
        box_area = max(0.0, maxx - minx) * max(0.0, maxy - miny)
        if box_area <= _DEGEN_TOL or abs(g.area - box_area) > box_area * 0.02:
            return False, False
        return True, True
    return False, False


def _mark_table_like_elements(
    prims: List[CADPrimitive],
    keep_legend: bool = False,
) -> int:
    """识别 BOM/材料表等密集正交网格，并标记为版面元素。

    该检测器只使用局部几何关系，不使用任何样图坐标框。BOM 图层本身
    允许短线既表示箱体符号又表示表格边框，所以单个短线不能直接映射
    为 BOITE；只有当多个正交线/矩形形成密集网格时才整体标记为 TABLE。
    原始图元不删除，便于审计；规则引擎会根据 layout_role 跳过业务映射。
    """
    # Retaining evidence never disables non-physical role classification.

    # 有些 Cable FO 表横线/面在 BOM，竖线却落在 CAD 默认层 0。
    # 只扫描 BOM 会漏掉这类竖线，因此这里允许 BOM + 0 共同组成一个局部网格；
    # 后续仍要求密集、正交、同时含横/竖方向，避免把普通 0 层业务线整体过滤。
    table_layers = {"BOM", "0"}
    candidates: List[Tuple[CADPrimitive, Tuple[float, float, float, float], bool, bool]] = []
    for prim in prims:
        layer_upper = (prim.layer or "").upper()
        if layer_upper not in table_layers:
            continue
        g = prim.geometry
        if g is None or g.is_empty or g.geom_type not in {"LineString", "Polygon"}:
            continue
        # 0 层的 ODF 矩形是业务候选，不作为表格候选；0 层只贡献表格竖线。
        if layer_upper == "0" and g.geom_type != "LineString":
            continue
        h, v = _axis_flags(prim)
        if h or v:
            candidates.append((prim, tuple(float(x) for x in g.bounds), h, v))
    if len(candidates) < 4:
        return 0

    # 自适应连接容差：取候选图元短边的中位数，避免把米制/英制图纸写死。
    short_dims = [min(b[2] - b[0], b[3] - b[1])
                  for _, b, _, _ in candidates
                  if min(b[2] - b[0], b[3] - b[1]) > _DEGEN_TOL]
    gap = max(statistics.median(short_dims) * 0.10 if short_dims else 0.0, 1e-6)

    parent = list(range(len(candidates)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(len(candidates)):
        for j in range(i + 1, len(candidates)):
            if _bbox_distance(candidates[i][1], candidates[j][1]) <= gap:
                union(i, j)

    groups: Dict[int, List[int]] = {}
    for i in range(len(candidates)):
        groups.setdefault(find(i), []).append(i)

    marked = 0
    for indexes in groups.values():
        if len(indexes) < 4:
            continue
        hs = sum(1 for i in indexes if candidates[i][2])
        vs = sum(1 for i in indexes if candidates[i][3])
        bom_count = sum(
            1 for i in indexes
            if (candidates[i][0].layer or "").upper() == "BOM"
        )
        # 0 层的普通正交骨架（例如 FDT—ODF 干线）不能单独触发表格规则；
        # 必须与 BOM 网格共同形成局部组，才把 0 层竖线视为表格线。
        if bom_count < 2:
            continue
        if hs < 2 or vs < 2:
            continue
        xs = [candidates[i][1][0] for i in indexes] + [candidates[i][1][2] for i in indexes]
        ys = [candidates[i][1][1] for i in indexes] + [candidates[i][1][3] for i in indexes]
        width, height = max(xs) - min(xs), max(ys) - min(ys)
        if width <= _DEGEN_TOL or height <= _DEGEN_TOL:
            continue
        for i in indexes:
            prim = candidates[i][0]
            attrs = prim.block_attrs if isinstance(prim.block_attrs, dict) else {}
            if attrs.get("layout_role") != "TABLE":
                attrs["layout_role"] = "TABLE"
                attrs["layout_detector"] = "orthogonal_grid"
                prim.block_attrs = attrs
                marked += 1
    return marked


def _set_layout_role(prim: CADPrimitive, role: str, detector: str) -> bool:
    """写入可审计的版面角色，返回是否发生了新标记。"""
    attrs = prim.block_attrs if isinstance(prim.block_attrs, dict) else {}
    if attrs.get("layout_role") == role:
        return False
    # 不覆盖已经确认的 TABLE；一个图元只保留最高优先级的版面角色。
    if attrs.get("layout_role"):
        return False
    attrs["layout_role"] = role
    attrs["layout_detector"] = detector
    prim.block_attrs = attrs
    return True


def _mark_profile_layout_elements(
    prims: List[CADPrimitive],
    profile: str = "generic",
    detail_layout_layers: Optional[List[str]] = None,
    polygon_layout_layers: Optional[List[str]] = None,
    detail_paper_layouts: Optional[List[str]] = None,
    business_paper_layouts: Optional[List[str]] = None,
    keep_legend: bool = False,
) -> int:
    """Mark profile-specific drawing/detail geometry as layout evidence.

    The Indonesian DWG stores FDT/FAT splicing sheets in modelspace. Their
    exploded primitives use names such as ``FDT STRUCTURE`` and ``Service
    Core``; treating those names as equipment creates thousands of false
    BOITE/CABLE features. They are not deleted: ``DETAIL_LAYOUT`` is consumed
    by the rule engine and written to CAD_LAYOUT for audit/QGIS inspection.

    This function is deliberately opt-in by profile. Morocco keeps the
    existing table/ODF detectors and global semantic rules unchanged.
    """
    # Retaining evidence never disables non-physical role classification.
    # Carry the detected profile into the primitive so the rule engine can
    # apply profile-local exact layer rules without changing Morocco/global
    # semantics.  This is metadata only and does not alter source geometry.
    for prim in prims:
        attrs = prim.block_attrs if isinstance(prim.block_attrs, dict) else {}
        if str(profile or "").strip():
            attrs.setdefault("drawing_profile", str(profile).strip().lower())
        prim.block_attrs = attrs
    layer_names = {
        str(value).strip().upper()
        for value in (detail_layout_layers or [])
        if str(value).strip()
    }
    # Kept as a separate config key for backwards-compatible naming; these
    # are whole-layer overrides, not polygon-only filters.
    polygon_layers = {
        str(value).strip().upper()
        for value in (polygon_layout_layers or [])
        if str(value).strip()
    }
    detail_papers = {
        str(value).strip().upper()
        for value in (detail_paper_layouts or [])
        if str(value).strip()
    }
    business_papers = {
        str(value).strip().upper()
        for value in (business_paper_layouts or [])
        if str(value).strip()
    }
    if not layer_names and not polygon_layers and not detail_papers:
        return 0

    marked = 0
    for prim in prims:
        layer = (prim.layer or "").strip().upper()
        attrs = prim.block_attrs if isinstance(prim.block_attrs, dict) else {}
        paper_layouts = {
            str(value).strip().upper()
            for value in (attrs.get("paper_layouts") or [])
            if str(value).strip()
        }
        # A primitive that is visible only through a known detail-sheet
        # viewport is evidence, not a business object.  Require that it is not
        # also visible in a network/layout viewport so a large frame or a
        # genuine device cannot be hidden by its paper-space context alone.
        if (
            detail_papers
            and paper_layouts.intersection(detail_papers)
            and not paper_layouts.intersection(business_papers)
        ):
            if _set_layout_role(prim, "DETAIL_LAYOUT", "paper_layout_viewport"):
                marked += 1
                continue
        # The Indonesian ``Line`` layer is a complete exploded detail sheet;
        # it contains both open linework and closed polygons. Treat the whole
        # configured layer as evidence, otherwise half of the same sheet still
        # leaks into the business output.
        if layer in layer_names or layer in polygon_layers:
            if _set_layout_role(prim, "DETAIL_LAYOUT", "profile_layout_layer"):
                marked += 1
    return marked


def _mark_profile_layout_tables(
    prims: List[CADPrimitive],
    table_rules: Optional[Dict] = None,
    keep_legend: bool = False,
) -> int:
    """Mark authorized model-space orthogonal tables as evidence.

    The FDT splicing sheets contain an exploded grid whose lines are on the
    generic CAD layer ``0`` and have no block/layer semantics.  Requiring a
    dense horizontal+vertical cluster prevents a normal network line from
    being promoted to a table.  The detector is explicitly Indonesian-only
    and therefore cannot change Morocco's 0-layer ODF handling.
    """
    rules = dict(table_rules or {})
    if not bool(rules.get("authorized", False)):
        return 0
    source_layers = {
        str(value).strip().upper()
        for value in (rules.get("source_layers") or ["0"])
    }
    minimum_candidates = int(rules.get("minimum_candidates", 8))
    fallback_all_source_lines = bool(
        rules.get("fallback_all_source_lines", False)
    )
    detector_prefix = str(rules.get("rule_id") or "profile_orthogonal_grid")
    candidates: List[Tuple[CADPrimitive, Tuple[float, float, float, float], bool, bool]] = []
    for prim in prims:
        if (prim.layer or "").strip().upper() not in source_layers:
            continue
        attrs = prim.block_attrs if isinstance(prim.block_attrs, dict) else {}
        if attrs.get("layout_role"):
            continue
        g = prim.geometry
        if g is None or g.is_empty or g.geom_type != "LineString":
            continue
        h, v = _axis_flags(prim)
        if h or v:
            candidates.append((prim, tuple(float(x) for x in g.bounds), h, v))
    if len(candidates) < minimum_candidates:
        return 0

    short_dims = [
        min(b[2] - b[0], b[3] - b[1])
        for _, b, _, _ in candidates
        if min(b[2] - b[0], b[3] - b[1]) > _DEGEN_TOL
    ]
    gap = max(statistics.median(short_dims) * 0.15 if short_dims else 0.0, 1e-6)
    parent = list(range(len(candidates)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(len(candidates)):
        for j in range(i + 1, len(candidates)):
            if _bbox_distance(candidates[i][1], candidates[j][1]) <= gap:
                union(i, j)

    groups: Dict[int, List[int]] = {}
    for i in range(len(candidates)):
        groups.setdefault(find(i), []).append(i)

    marked = 0
    for indexes in groups.values():
        if len(indexes) < minimum_candidates:
            continue
        hs = sum(1 for i in indexes if candidates[i][2])
        vs = sum(1 for i in indexes if candidates[i][3])
        xs = [candidates[i][1][0] for i in indexes] + [candidates[i][1][2] for i in indexes]
        ys = [candidates[i][1][1] for i in indexes] + [candidates[i][1][3] for i in indexes]
        width, height = max(xs) - min(xs), max(ys) - min(ys)
        if hs < 4 or vs < 2 or width <= _DEGEN_TOL or height <= _DEGEN_TOL:
            continue
        for i in indexes:
            if _set_layout_role(candidates[i][0], "TABLE", detector_prefix):
                marked += 1

    # Any remaining Indonesian layer-0 line has no reliable device/cable
    # identity.  It is safer to retain it as CAD_LAYOUT evidence than to let
    # the geometry fallback manufacture a business object.  This is the
    # profile's explicit abstention policy, not a global rule for Morocco.
    if fallback_all_source_lines:
        for prim in prims:
            if (prim.layer or "").strip().upper() not in source_layers:
                continue
            if prim.geometry is None or prim.geometry.is_empty:
                continue
            if _set_layout_role(
                prim, "TABLE", f"{detector_prefix}_default_layer_evidence"
            ):
                marked += 1
    return marked


def _line_endpoints(prim: CADPrimitive) -> List[Point]:
    """返回 LineString 首尾点；非线或退化线返回空列表。"""
    geom = prim.geometry
    if geom is None or geom.is_empty or geom.geom_type != "LineString":
        return []
    coords = list(geom.coords)
    if len(coords) < 2:
        return []
    return [Point(coords[0]), Point(coords[-1])]


def _mark_table_leaders(
    prims: List[CADPrimitive],
    tolerance: float = 0.25,
    keep_legend: bool = False,
) -> int:
    """过滤 Cable FO 表连接到闭合/箱体符号的引线。

    某些图纸的 BOM 斜线会被宽泛的 ``BOM + length>=2`` 规则误判为
    CABLE。它们一端贴着 TABLE，另一端贴着闭合盒 INSERT，
    是表格引线而非光缆。这里使用局部拓扑关系，不使用固定坐标。
    """
    # Retaining evidence never disables non-physical role classification.
    table_geoms = [
        p.geometry for p in prims
        if isinstance(p.block_attrs, dict)
        and p.block_attrs.get("layout_role") == "TABLE"
        and p.geometry is not None
        and not p.geometry.is_empty
    ]
    if not table_geoms:
        return 0
    point_geoms = [
        p.geometry for p in prims
        if p.geometry is not None
        and not p.geometry.is_empty
        and p.geometry.geom_type == "Point"
        and (p.layer or "").upper() not in {"BOM", "0"}
    ]
    if not point_geoms:
        return 0

    marked = 0
    for prim in prims:
        if (prim.layer or "").upper() != "BOM":
            continue
        ends = _line_endpoints(prim)
        if len(ends) != 2:
            continue
        horizontal, vertical = _axis_flags(prim)
        if horizontal or vertical:
            continue
        table_dist = [min(end.distance(g) for end in ends) for g in table_geoms]
        table_idx = min(range(len(table_dist)), key=table_dist.__getitem__)
        if table_dist[table_idx] > tolerance:
            continue
        table_end_idx = min(
            range(len(ends)), key=lambda i: ends[i].distance(table_geoms[table_idx])
        )
        other_end = ends[1 - table_end_idx]
        if min(other_end.distance(g) for g in point_geoms) > tolerance:
            continue
        if _set_layout_role(prim, "REFERENCE_LEADER", "table_leader"):
            marked += 1
    return marked


def _mark_odf_schematic_lines(
    prims: List[CADPrimitive],
    tolerance: float = 0.25,
    keep_legend: bool = False,
) -> int:
    """识别 ODF 主干/分支示意线，避免落入 0 或 CABLE。

    重复的同尺寸 0 层矩形及其分支线可表示 ODF 阵列；公共干线再连接
    Rack/FDT。
    只有在发现至少 5 个同尺寸矩形且至少 5 条线端点接触这些矩形时，
    才沿端点拓扑扩展标记，避免把普通 0 层数据全部当成版面。
    ODF 矩形本身保留，供后续 ODF/机房语义与审计使用。
    """
    # Retaining evidence never disables non-physical role classification.
    polygons = [
        p for p in prims
        if (p.layer or "") == "0"
        and p.geometry is not None
        and not p.geometry.is_empty
        and p.geometry.geom_type == "Polygon"
    ]
    lines = [
        p for p in prims
        if (p.layer or "") == "0"
        and p.geometry is not None
        and not p.geometry.is_empty
        and p.geometry.geom_type == "LineString"
        and not (isinstance(p.block_attrs, dict) and p.block_attrs.get("layout_role"))
    ]
    if len(polygons) < 5 or len(lines) < 5:
        return 0

    # 同尺寸重复矩形是 ODF 阵列的稳定特征；用中位数容忍 CAD 四舍五入误差。
    widths = [p.geometry.bounds[2] - p.geometry.bounds[0] for p in polygons]
    heights = [p.geometry.bounds[3] - p.geometry.bounds[1] for p in polygons]
    med_w, med_h = statistics.median(widths), statistics.median(heights)
    shape_tol = max(min(med_w, med_h) * 0.02, tolerance)
    odf_polygons = [
        p for p in polygons
        if abs((p.geometry.bounds[2] - p.geometry.bounds[0]) - med_w) <= shape_tol
        and abs((p.geometry.bounds[3] - p.geometry.bounds[1]) - med_h) <= shape_tol
    ]
    if len(odf_polygons) < 5:
        return 0

    def touches_polygon(line: CADPrimitive, polygon: CADPrimitive) -> bool:
        ends = _line_endpoints(line)
        return bool(ends) and min(end.distance(polygon.geometry) for end in ends) <= tolerance

    branch_targets: Dict[str, str] = {}
    branch_lines = []
    for line in lines:
        touching = [
            polygon for polygon in odf_polygons if touches_polygon(line, polygon)
        ]
        if touching:
            branch_lines.append(line)
            branch_targets[line.handle] = min(
                touching,
                key=lambda polygon: min(
                    end.distance(polygon.geometry) for end in _line_endpoints(line)
                ),
            ).handle
    if len(branch_lines) < 5:
        return 0

    marked_prims = list(branch_lines)
    marked = 0
    for line in marked_prims:
        if _set_layout_role(line, "INTERNAL_SCHEMATIC", "odf_branch"):
            attrs = line.block_attrs if isinstance(line.block_attrs, dict) else {}
            attrs["relation_target_handle"] = branch_targets.get(line.handle, "")
            attrs["relation_type"] = "FDT_ODF"
            line.block_attrs = attrs
            marked += 1

    # 沿端点邻接扩展到公共干线，数量完全由局部拓扑决定。
    changed = True
    while changed:
        changed = False
        current = [
            p for p in lines
            if isinstance(p.block_attrs, dict)
            and p.block_attrs.get("layout_role") == "INTERNAL_SCHEMATIC"
        ]
        for line in lines:
            if isinstance(line.block_attrs, dict) and line.block_attrs.get("layout_role"):
                continue
            ends = _line_endpoints(line)
            if not ends:
                continue
            if any(
                min(end.distance(other_end) for end in ends for other_end in _line_endpoints(other))
                <= tolerance
                for other in current
            ):
                if _set_layout_role(line, "INTERNAL_SCHEMATIC", "odf_trunk"):
                    attrs = line.block_attrs if isinstance(line.block_attrs, dict) else {}
                    attrs["relation_type"] = "FDT_ODF"
                    attrs["relation_target_handle"] = ""
                    line.block_attrs = attrs
                    marked += 1
                    changed = True
    return marked


# ──────────────────────────────────────────────────────────────
# 主入口
# ──────────────────────────────────────────────────────────────

def preprocess(
    primitives: List[CADPrimitive],
    source_file: str = "",
    source_epsg: int = 4547,
    target_epsg: Optional[int] = None,
    merge_tolerance: float = 0.01,
    closed_to_polygon_layer_keywords: Optional[List[str]] = None,
    closed_to_polygon_area_threshold: float = 50.0,
    do_reproject: bool = True,
    keep_legend: bool = False,
    legend_bboxes: Optional[Sequence[Tuple[float, float, float, float]]] = None,
    profile: str = "generic",
    detail_layout_layers: Optional[List[str]] = None,
    polygon_layout_layers: Optional[List[str]] = None,
    detail_paper_layouts: Optional[List[str]] = None,
    business_paper_layouts: Optional[List[str]] = None,
    layout_table_rules: Optional[Dict] = None,
    enable_zone_detection: bool = True,
    zone_eps: Optional[float] = None,
    zone_eps_factor: float = 0.05,
    zone_eps_mode: str = "max",
    zone_min_samples: int = 3,
    on_progress=None,
) -> Tuple[List[CADPrimitive], PrecheckReport]:
    """
    预处理主入口：串联步骤0-4 + 图例过滤 + 可选步骤5 [STD-16]

    Args:
        do_reproject: 是否在末尾执行坐标转换。pipeline 传 False 以把 reproject
            推迟到 semantic_map 之后（保证面积阈值按源投影坐标系米²比较）。
            直接调用默认 True，保持旧行为。
        keep_legend: True 时保留图例图元供审计，仍执行全部非物理版面标记。
        legend_bboxes: 上游图例识别器返回的区域；为空时不做任何固定坐标判断。
        enable_zone_detection: 是否启用空间区域自动检测 [STD-32]。该步骤在现有
            特化检测器之前执行（不删除旧检测器），对非物理簇写 layout_role。
        zone_eps / zone_eps_factor / zone_eps_mode / zone_min_samples:
            空间聚类参数（见 spatial_zone.detect_spatial_zones）。

    Returns:
        (cleaned_primitives, precheck_report)
    """
    def _progress(msg: str) -> None:
        if on_progress:
            try:
                on_progress(msg)
            except Exception:
                pass

    started = checkpoint = time.perf_counter()
    _progress(f"[preprocess] 输入 {len(primitives)} 图元")

    # 步骤0：预检
    report = precheck_quality(primitives, source_file=source_file)

    def _record_timing(name: str) -> float:
        nonlocal checkpoint
        now = time.perf_counter()
        elapsed = now - checkpoint
        report.timings_seconds[name] = elapsed
        checkpoint = now
        return elapsed

    _record_timing("precheck_quality")
    _progress(f"[preprocess] 预检: {report.issue_count} 问题")

    # 步骤1：几何修复
    cleaned = fix_geometries(primitives, report)
    _record_timing("fix_geometries")
    _progress(f"[preprocess] 几何修复后: {len(cleaned)} 图元")

    # 步骤2：闭合线→面
    if closed_to_polygon_layer_keywords or closed_to_polygon_area_threshold:
        n_poly = 0
        for prim in cleaned:
            if prim.is_closed:
                before = prim.geometry.geom_type if prim.geometry else ""
                prim = fix_closed_polyline(
                    prim,
                    layer_keywords=closed_to_polygon_layer_keywords,
                    area_threshold=closed_to_polygon_area_threshold,
                )
                if prim.geometry and prim.geometry.geom_type == "Polygon" \
                        and before == "LineString":
                    n_poly += 1
        if n_poly:
            _progress(f"[preprocess] 闭合线→面: {n_poly} 个")

    _record_timing("closed_to_polygon")
    # 步骤3：断线合并
    if merge_tolerance and merge_tolerance > 0:
        cleaned = merge_broken_lines(cleaned, tolerance=merge_tolerance)
        elapsed = _record_timing("merge_broken_lines")
        _progress(f"[preprocess] 断线合并后: {len(cleaned)} 图元 ({elapsed:.2f}s)")

    # 步骤4：去重
    cleaned = remove_duplicates(cleaned)
    _record_timing("remove_duplicates")
    _progress(f"[preprocess] 去重后: {len(cleaned)} 图元")

    # 空间区域自动检测 [STD-32]：在现有特化检测器之前插入，不删除旧检测器。
    # 对非物理簇（图例/材料表/原理图/制图/详图）写 layout_role，物理簇不写，
    # 由规则引擎正常处理。待新逻辑在真实图纸跑通后再考虑替换旧检测器。
    if enable_zone_detection:
        zone_report, n_zone = detect_spatial_zones(
            cleaned,
            eps=zone_eps,
            min_samples=zone_min_samples,
            eps_factor=zone_eps_factor,
            eps_mode=zone_eps_mode,
        )
        report.spatial_zone = zone_report
        elapsed = _record_timing("spatial_zones")
        _progress(f"[preprocess] 空间区域检测: {n_zone} 个非物理标记 ({elapsed:.2f}s)")

    # 图例符号过滤：只消费上游自动检测出的区域，不保存任何样图坐标。
    n_legend = 0
    for legend_bbox in legend_bboxes or []:
        cleaned, filtered = _filter_legend_elements(
            cleaned, bbox=legend_bbox, keep_legend=keep_legend,
        )
        n_legend += filtered
    report.legend_filtered = n_legend
    _record_timing("legend_filter")
    if n_legend:
        _progress(f"[preprocess] 图例过滤: {n_legend} 个")

    # 通用表格/图例网格识别：在业务规则前阻断 BOM 短线/小面被当作 BOITE。
    n_table = _mark_table_like_elements(cleaned, keep_legend=keep_legend)
    report.table_filtered = n_table
    _record_timing("table_layout")
    if n_table:
        _progress(f"[preprocess] 表格网格标记: {n_table} 个")

    # Rack/ODF 结构：Cable FO 表斜引线与 ODF 主干线均属于
    # 制图示意，不进入 CABLE 或 0 噪声业务层；保留原图元和角色供审计。
    n_leader = _mark_table_leaders(cleaned, keep_legend=keep_legend)
    n_odf = _mark_odf_schematic_lines(cleaned, keep_legend=keep_legend)
    if n_leader:
        _progress(f"[preprocess] Cable FO 表引线标记: {n_leader} 个")
    if n_odf:
        _progress(f"[preprocess] ODF 内部示意线标记: {n_odf} 个")

    # Profile-specific modelspace detail sheets. Keep them as evidence, but
    # stop generic FDT/FAT keyword rules from creating business assets.
    n_profile_layout = _mark_profile_layout_elements(
        cleaned,
        profile=profile,
        detail_layout_layers=detail_layout_layers,
        polygon_layout_layers=polygon_layout_layers,
        detail_paper_layouts=detail_paper_layouts,
        business_paper_layouts=business_paper_layouts,
        keep_legend=keep_legend,
    )
    report.profile_layout_marked = n_profile_layout
    if n_profile_layout:
        _progress(f"[preprocess] {profile} 详图/版面标记: {n_profile_layout} 个")

    # Drawing-authorized exploded grids remain evidence before rule matching.
    n_profile_table = _mark_profile_layout_tables(
        cleaned,
        table_rules=layout_table_rules,
        keep_legend=keep_legend,
    )
    report.table_filtered += n_profile_table
    if n_profile_table:
        _progress(f"[preprocess] 画像表格证据标记: {n_profile_table} 个")

    _record_timing("profile_layout")
    # 步骤5：坐标转换（可由 do_reproject 关关；pipeline 推迟到 semantic_map 后执行，
    # 保证步骤2 面积阈值与 rule_engine 的 area_min/area>50 按源投影坐标系米²比较）
    if do_reproject and target_epsg is not None:
        cleaned = reproject(cleaned, source_epsg, target_epsg)
        _progress(f"[preprocess] 坐标转换: EPSG:{source_epsg}→{target_epsg}")

    _record_timing("reproject")
    report.timings_seconds["total"] = time.perf_counter() - started
    _progress(f"[preprocess] 完成: {len(cleaned)} 图元 ({report.timings_seconds['total']:.2f}s)")
    return cleaned, report
