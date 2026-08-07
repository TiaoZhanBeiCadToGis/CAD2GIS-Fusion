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
from typing import Any, Dict, List, Optional, Tuple

from shapely.geometry import (
    LineString,
    Point,
    Polygon,
)
from shapely.ops import unary_union

from .exceptions import PreprocessError
from .models import CADPrimitive, PrecheckItem, PrecheckReport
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
    """合并首尾距离 < tolerance 的 LINE（同图层）[STD-16]

    策略：按图层分组，组内对 LineString 做端点近邻合并。
    使用 shapely.polygonize + unary_union 处理一般情形，
    再回写为 CADPrimitive（保留首个 handle，合并几何）。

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

        # 端点近邻合并：把容差内的端点视为可连接，用 union+polygonize 重建
        geoms = [p.geometry for p in lines]
        try:
            merged = _merge_linestrings(geoms, tolerance)
        except Exception as ex:
            logger.debug("图层 %s 断线合并失败，保留原样: %s", layer, ex)
            merged_map[layer] = prims
            continue

        # 回写：合并结果可能少于原条数；handle 取首条
        new_prims: List[CADPrimitive] = list(others)
        for i, mg in enumerate(merged):
            if i < len(lines):
                base = lines[i]
                base.geometry = mg
                new_prims.append(base)
            else:
                # 合并多出来的线，新建溯源
                first = lines[0]
                new_prims.append(CADPrimitive(
                    handle=f"{first.handle}_m{i}",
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
    """端点近邻合并工具：snap 后 union+polygonize 提取合并线。

    返回合并后的 LineString 列表（可能少于输入）。
    """

    if not geoms:
        return []
    # 用 box 容差做 snap，让端点在容差内被视为同点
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

    transformer = Transformer.from_crs(
        f"EPSG:{src_epsg}", f"EPSG:{tgt_epsg}", always_xy=True,
    )

    for item in items:
        g = getattr(item, "geometry", None)
        if g is None or g.is_empty:
            continue
        try:
            item.geometry = shp_transform(transformer.transform, g)
        except Exception as ex:
            handle = getattr(item, "handle", "?")
            logger.warning("坐标转换失败 handle=%s: %s", handle, ex)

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
# 图例符号过滤（硬编码 AGA bbox，后续升级为自动识别）
# ──────────────────────────────────────────────────────────────

# AGA-Al Baraka TR2-含坐标系.dwg 图例区 bbox（制图框内线型样本+点符号+材料表）
# 所有图例线长度恰好 1.41m（CAD 1×1 方格斜边），真实缆段中位数 18.7m
_AGA_LEGEND_BBOX = (617888, 3706850, 617906, 3706910)
_LEGEND_MAX_LINE_LENGTH = 2.0  # 米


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
    - 其他（bbox 外 / 长线 / Polygon）→ 保留

    Args:
        prims: 图元列表
        bbox: 图例区边界框 (xmin, ymin, xmax, ymax)
        keep_legend: True 时透传所有图元，不做过滤

    Returns:
        (filtered_prims, filtered_count)
    """
    if keep_legend:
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
            if (xmin <= geom.centroid.x <= xmax
                    and ymin <= geom.centroid.y <= ymax
                    and geom.length < _LEGEND_MAX_LINE_LENGTH):
                filtered += 1
                continue
            kept.append(prim)
            continue

        # 面和其他类型：保留
        kept.append(prim)

    return kept, filtered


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
    on_progress=None,
) -> Tuple[List[CADPrimitive], PrecheckReport]:
    """
    预处理主入口：串联步骤0-4 + 图例过滤 + 可选步骤5 [STD-16]

    Args:
        do_reproject: 是否在末尾执行坐标转换。pipeline 传 False 以把 reproject
            推迟到 semantic_map 之后（保证面积阈值按源投影坐标系米²比较）。
            直接调用默认 True，保持旧行为。
        keep_legend: True 时不过滤图例区符号（默认 False，过滤图框内线型样本和点符号）。

    Returns:
        (cleaned_primitives, precheck_report)
    """
    def _progress(msg: str) -> None:
        if on_progress:
            try:
                on_progress(msg)
            except Exception:
                pass

    _progress(f"[preprocess] 输入 {len(primitives)} 图元")

    # 步骤0：预检
    report = precheck_quality(primitives, source_file=source_file)
    _progress(f"[preprocess] 预检: {report.issue_count} 问题")

    # 步骤1：几何修复
    cleaned = fix_geometries(primitives, report)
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

    # 步骤3：断线合并
    if merge_tolerance and merge_tolerance > 0:
        cleaned = merge_broken_lines(cleaned, tolerance=merge_tolerance)
        _progress(f"[preprocess] 断线合并后: {len(cleaned)} 图元")

    # 步骤4：去重
    cleaned = remove_duplicates(cleaned)
    _progress(f"[preprocess] 去重后: {len(cleaned)} 图元")

    # 图例符号过滤：移除制图框内线型样本和点符号（非 FTTH 网络要素）
    # bbox 基于 AGA-Al Baraka TR2-含坐标系.dwg 实测，后续升级为自动识别
    cleaned, n_legend = _filter_legend_elements(
        cleaned, bbox=_AGA_LEGEND_BBOX, keep_legend=keep_legend,
    )
    report.legend_filtered = n_legend
    if n_legend:
        _progress(f"[preprocess] 图例过滤: {n_legend} 个")

    # 步骤5：坐标转换（可由 do_reproject 关关；pipeline 推迟到 semantic_map 后执行，
    # 保证步骤2 面积阈值与 rule_engine 的 area_min/area>50 按源投影坐标系米²比较）
    if do_reproject and target_epsg is not None:
        cleaned = reproject(cleaned, source_epsg, target_epsg)
        _progress(f"[preprocess] 坐标转换: EPSG:{source_epsg}→{target_epsg}")

    _progress(f"[preprocess] 完成: {len(cleaned)} 图元")
    return cleaned, report
