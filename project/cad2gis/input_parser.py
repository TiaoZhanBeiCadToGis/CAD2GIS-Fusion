# -*- coding: utf-8 -*-
"""
input_parser.py — CAD输入解析与特征提取

参照标准：
  [STD-05] 几何类型4路路由优先于图层路由
  [STD-06] INSERT位置重采集策略
  [STD-07] 闭合多段线保守处理
  [STD-08] 方向角提取（正北0°顺时针）
  [STD-09] XData按应用类型和位置索引解析
  [STD-01] Handle作为唯一标识
  [STD-04] source_file全链路溯源

本模块使用ezdxf从DXF文件直接解析，不复用开源插件的precise_convert()。
DWG→DXF转换使用项目自有的dwg_converter模块，不依赖lib/。
"""

from __future__ import annotations

import logging
import math
import os
import shutil
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from shapely.geometry import LineString, Point, Polygon

from .exceptions import DXFReadError
from .dwg_converter import dwg_to_dxf
from .models import CADPrimitive
from .utils import (
    cad_angle_to_gis_orientation,
    compute_line_orientation,
    extract_instance_code,
    parse_xdata,
    safe_str,
)

logger = logging.getLogger(__name__)

# ezdxf曲线离散化精度
DEFAULT_FLATTEN_DIST = 0.2


# ──────────────────────────────────────────────────────────────
# 几何类型路由 [STD-05]
# ──────────────────────────────────────────────────────────────

def route_by_geometry(entity) -> str:
    """
    第一级路由：按几何类型分4路 [STD-05]

    Returns:
        'POINT' | 'LINE' | 'LINE_CLOSED' | 'POLYGON' | 'ANNOTATION' | 'UNKNOWN'
    """
    t = entity.dxftype()

    if t in ("POINT", "INSERT"):
        return "POINT"

    if t in ("LINE", "POLYLINE", "LWPOLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
        # 检测闭合 [STD-07]
        if t in ("LWPOLYLINE", "POLYLINE"):
            try:
                if getattr(entity, "closed", False) or _is_polyline_closed(entity):
                    return "LINE_CLOSED"
            except Exception:
                pass
        return "LINE"

    # 面图元 3DFACE/SOLID/TRACE:按闭合多段线保守策略存 LineString+is_closed [STD-07]
    # (不直接转 Polygon,下游规则引擎按线处理;移植自队友 reader.py:_face_polygon)
    if t in ("3DFACE", "SOLID", "TRACE"):
        return "LINE_CLOSED"

    if t in ("HATCH", "REGION"):
        return "POLYGON"

    if t in ("TEXT", "MTEXT"):
        return "ANNOTATION"

    return "UNKNOWN"


def _is_polyline_closed(entity) -> bool:
    """判断POLYLINE/LWPOLYLINE是否闭合"""
    try:
        if hasattr(entity, "closed"):
            return bool(entity.closed)
    except Exception:
        pass
    # 几何判断：首尾点重合
    try:
        if hasattr(entity, "get_points"):
            pts = list(entity.get_points())
        elif hasattr(entity, "__iter__"):
            pts = [(v.dxf.location.x, v.dxf.location.y) for v in entity]
        else:
            return False
        if len(pts) >= 3:
            dx = pts[-1][0] - pts[0][0]
            dy = pts[-1][1] - pts[0][1]
            return math.sqrt(dx * dx + dy * dy) < 1e-6
    except Exception:
        pass
    return False


# ──────────────────────────────────────────────────────────────
# 各路由的实体提取
# ──────────────────────────────────────────────────────────────

def _extract_point_entity(entity, source_path: str) -> CADPrimitive:
    """提取POINT实体"""
    loc = entity.dxf.location
    return CADPrimitive(
        handle=entity.dxf.handle,
        entity_type="POINT",
        layer=getattr(entity.dxf, "layer", "0") or "0",
        geometry=Point(loc.x, loc.y),
        source_file=source_path,
        color=getattr(entity.dxf, "color", None),
        linetype=getattr(entity.dxf, "linetype", None),
    )


def _extract_insert_entity(entity, source_path: str) -> CADPrimitive:
    """
    INSERT位置重采集 [STD-06]

    只提取插入点坐标作为Point几何，不展开内部图元。
    block_name用于后续类型映射。
    """
    ip = entity.dxf.insert
    block_name = getattr(entity.dxf, "name", None) or ""

    # 方向角 [STD-08]
    orientation = None
    try:
        rot = float(getattr(entity.dxf, "rotation", 0.0) or 0.0)
        # ezdxf中rotation已是角度，非弧度
        orientation = cad_angle_to_gis_orientation(rot)
    except Exception:
        pass

    # 图块属性 [STD-06]
    block_attrs: Dict[str, Any] = {}
    try:
        block_attrs["rotation"] = float(getattr(entity.dxf, "rotation", 0.0) or 0.0)
        block_attrs["scale_x"] = float(getattr(entity.dxf, "xscale", 1.0) or 1.0)
        block_attrs["scale_y"] = float(getattr(entity.dxf, "yscale", 1.0) or 1.0)
        block_attrs["scale_z"] = float(getattr(entity.dxf, "zscale", 1.0) or 1.0)
    except Exception:
        pass

    # INSERT的attribs（属性标签）+ 实例编号提取
    instance_code: Optional[str] = None
    try:
        # ezdxf 较新版本 attribs 是 list 属性,旧版是方法;兼容两者
        attribs = entity.attribs
        if callable(attribs):
            attribs = attribs()
        for attr in attribs:
            tag = safe_str(getattr(attr.dxf, "tag", None))
            val = safe_str(getattr(attr.dxf, "text", None))
            if tag:
                block_attrs[f"att_{tag}"] = val
                # Duplicate tags are legal in source blocks (e.g. asset ID and
                # project reference both named FAT_SEQUENCE). Keep occurrences
                # and handles; the legacy scalar remains compatible.
                block_attrs.setdefault("attribute_occurrences", []).append({
                    "tag": tag, "value": val,
                    "handle": safe_str(getattr(attr.dxf, "handle", None)),
                })
            if not instance_code and val:
                code = extract_instance_code(val)
                if code:
                    instance_code = code
    except Exception:
        pass

    # Preserve the transformed INSERT footprint as evidence.  Telecom rack
    # symbols commonly have several cable ports on the block boundary; using
    # only the INSERT base point would collapse them into a false starburst.
    try:
        from ezdxf import bbox as _bbox

        children = list(entity.virtual_entities())
        circles = []
        for child in children:
            if child.dxftype() == 'CIRCLE':
                center = child.dxf.center
                circles.append({'center': [float(center.x), float(center.y)],
                                'radius': float(child.dxf.radius)})
        if circles:
            block_attrs['symbol_circles'] = circles
        ext = _bbox.extents(children, fast=False)
        if ext.has_data:
            block_attrs["symbol_bounds"] = [
                float(ext.extmin.x), float(ext.extmin.y),
                float(ext.extmax.x), float(ext.extmax.y),
            ]
        # Explicit frame/leader attachment points survive rotation. An AABB
        # corner is not necessarily a source vertex of the actual symbol.
        vertices = set()
        for child in children:
            if child.dxftype() == 'LINE':
                vertices.update((float(p.x), float(p.y)) for p in (child.dxf.start, child.dxf.end))
            elif child.dxftype() == 'LWPOLYLINE':
                vertices.update((float(p.x), float(p.y)) for p in child.vertices_in_wcs())
        if vertices:
            block_attrs['symbol_contact_vertices'] = sorted(vertices)
    except Exception:
        pass

    return CADPrimitive(
        handle=entity.dxf.handle,
        entity_type="INSERT",
        layer=getattr(entity.dxf, "layer", "0") or "0",
        geometry=Point(ip.x, ip.y),
        block_name=block_name,
        orientation=orientation,
        block_attrs=block_attrs,
        instance_code=instance_code,
        source_file=source_path,
        color=getattr(entity.dxf, "color", None),
        linetype=getattr(entity.dxf, "linetype", None),
    )


def _extract_line_entity(entity, source_path: str,
                         is_closed: bool = False) -> CADPrimitive:
    """
    提取LINE类实体 [STD-07]

    闭合多段线：LineString + is_closed=True，不直接转Polygon
    """
    coords = _entity_to_coords(entity)
    if not coords or len(coords) < 2:
        # 退化：单点或空
        if coords and len(coords) == 1:
            return CADPrimitive(
                handle=entity.dxf.handle,
                entity_type=entity.dxftype(),
                layer=getattr(entity.dxf, "layer", "0") or "0",
                geometry=Point(coords[0][0], coords[0][1]),
                source_file=source_path,
            )
        return CADPrimitive(
            handle=entity.dxf.handle,
            entity_type=entity.dxftype(),
            layer=getattr(entity.dxf, "layer", "0") or "0",
            geometry=Point(0, 0),
            source_file=source_path,
        )

    xy = [(c[0], c[1]) for c in coords]

    # 闭合处理 [STD-07]
    if is_closed and len(xy) >= 3:
        # 保守策略：存为LineString + is_closed=True
        if xy[0] == xy[-1]:
            xy = xy[:-1]  # 去掉首尾重复点
        geom = LineString(xy) if len(xy) >= 2 else Point(xy[0])
    else:
        geom = LineString(xy)

    # 方向角 [STD-08]
    orientation = None
    if len(xy) >= 2:
        orientation = compute_line_orientation(xy[0][0], xy[0][1],
                                               xy[1][0], xy[1][1])

    return CADPrimitive(
        handle=entity.dxf.handle,
        entity_type=entity.dxftype(),
        layer=getattr(entity.dxf, "layer", "0") or "0",
        geometry=geom,
        is_closed=is_closed,
        orientation=orientation,
        source_file=source_path,
        color=getattr(entity.dxf, "color", None),
        linetype=getattr(entity.dxf, "linetype", None),
    )


def _extract_polygon_entity(entity, source_path: str) -> CADPrimitive:
    """提取HATCH/REGION实体为Polygon"""
    polygons = _hatch_to_polygons(entity)
    if not polygons:
        return CADPrimitive(
            handle=entity.dxf.handle,
            entity_type=entity.dxftype(),
            layer=getattr(entity.dxf, "layer", "0") or "0",
            geometry=Polygon(),  # 空Polygon
            source_file=source_path,
        )

    geom = polygons[0] if len(polygons) == 1 else polygons[0]
    # 多个HATCH路径的情况暂取第一个
    return CADPrimitive(
        handle=entity.dxf.handle,
        entity_type=entity.dxftype(),
        layer=getattr(entity.dxf, "layer", "0") or "0",
        geometry=geom,
        source_file=source_path,
        color=getattr(entity.dxf, "color", None),
        linetype=getattr(entity.dxf, "linetype", None),
    )


def _extract_face_entity(entity, source_path: str) -> CADPrimitive:
    """提取3DFACE/SOLID/TRACE面实体为闭合LineString [STD-07]

    面图元天然闭合,按闭合多段线保守策略存为LineString+is_closed(不直接转Polygon)。
    从 vtx0..vtx3 提取顶点(参考队友 reader.py:_face_polygon),去相邻重复点;
    退化(点数<2)时落 Point。
    """
    et = entity.dxftype()
    handle = getattr(entity.dxf, "handle", "") or ""
    layer = getattr(entity.dxf, "layer", "0") or "0"

    # 收集 vtx0..vtx3 顶点
    xy: List[Tuple[float, float]] = []
    for name in ("vtx0", "vtx1", "vtx2", "vtx3"):
        value = getattr(entity.dxf, name, None)
        if value is None:
            continue
        try:
            pt = (float(value[0]), float(value[1]))
        except Exception:
            continue
        if not xy or xy[-1] != pt:  # 去相邻重复点
            xy.append(pt)

    # 退化:单点或空 → Point(对齐 _extract_line_entity 退化分支)
    if len(xy) < 2:
        geom = Point(xy[0][0], xy[0][1]) if xy else Point(0, 0)
        return CADPrimitive(
            handle=handle,
            entity_type=et,
            layer=layer,
            geometry=geom,
            is_closed=True,
            source_file=source_path,
            color=getattr(entity.dxf, "color", None),
            linetype=getattr(entity.dxf, "linetype", None),
        )

    # 闭合处理:首尾重合则去掉尾点(对齐 _extract_line_entity 闭合分支)
    if xy[0] == xy[-1] and len(xy) >= 3:
        xy = xy[:-1]
        if len(xy) < 2:
            geom = Point(xy[0][0], xy[0][1])
        else:
            geom = LineString(xy)
    else:
        geom = LineString(xy)

    # 方向角 [STD-08]
    orientation = None
    if len(xy) >= 2:
        orientation = compute_line_orientation(xy[0][0], xy[0][1],
                                               xy[1][0], xy[1][1])

    return CADPrimitive(
        handle=handle,
        entity_type=et,
        layer=layer,
        geometry=geom,
        is_closed=True,
        orientation=orientation,
        source_file=source_path,
        color=getattr(entity.dxf, "color", None),
        linetype=getattr(entity.dxf, "linetype", None),
    )


def _extract_text_entity(entity, source_path: str) -> CADPrimitive:
    """
    提取TEXT/MTEXT实体为注记 [STD-05]

    几何为Point（插入位置），text_content记录文字内容
    """
    t = entity.dxftype()
    try:
        ip = entity.dxf.insert
    except Exception:
        ip = None

    if ip is None:
        try:
            ip = entity.dxf.location
        except Exception:
            ip = None

    if ip is None:
        return CADPrimitive(
            handle=entity.dxf.handle,
            entity_type=t,
            layer=getattr(entity.dxf, "layer", "0") or "0",
            geometry=Point(0, 0),
            source_file=source_path,
        )

    # 文字内容
    text_content = ""
    if t == "TEXT":
        text_content = safe_str(entity.dxf.text) or ""
    elif t == "MTEXT":
        try:
            text_content = entity.plain_text() or ""
        except Exception:
            text_content = safe_str(getattr(entity, "text", None) or
                                     getattr(entity.dxf, "text", None)) or ""

    # 方向角 [STD-08]
    orientation = None
    try:
        rot = float(getattr(entity.dxf, "rotation", 0.0) or 0.0)
        orientation = cad_angle_to_gis_orientation(rot)
    except Exception:
        pass

    return CADPrimitive(
        handle=entity.dxf.handle,
        entity_type=t,
        layer=getattr(entity.dxf, "layer", "0") or "0",
        geometry=Point(ip.x, ip.y),
        text_content=text_content,
        orientation=orientation,
        source_file=source_path,
        color=getattr(entity.dxf, "color", None),
    )


def _paper_layout_regions(doc: Any) -> List[Tuple[str, Tuple[float, float, float, float]]]:
    """Return approximate Modelspace rectangles referenced by paper layouts.

    AutoCAD paper layouts store their drawing content in Modelspace and expose
    it through VIEWPORT entities.  The parser historically ignored that
    relationship, so exploded FDT/FAT detail sheets looked identical to
    network geometry.  We intentionally keep this index conservative: only a
    viewport whose ``view_center_point`` is clearly in the drawing coordinate
    system is considered, and the view is treated as an axis-aligned rectangle
    (twist/clipping are not needed for the layout-vs-network distinction).
    """
    regions: List[Tuple[str, Tuple[float, float, float, float]]] = []
    try:
        for layout in doc.layouts:
            if str(getattr(layout, "name", "")).lower() == "model":
                continue
            candidates = []
            for entity in layout:
                if entity.dxftype() != "VIEWPORT":
                    continue
                center = getattr(entity.dxf, "view_center_point", None)
                if center is None or len(center) < 2:
                    continue
                # Paper-space viewport centers are usually small paper units;
                # model-space centers are in the drawing CRS.  This guard also
                # makes the feature a no-op for ordinary local-coordinate DXF.
                if abs(float(center[0])) < 1.0e4 and abs(float(center[1])) < 1.0e4:
                    continue
                view_height = float(getattr(entity.dxf, "view_height", 0.0) or 0.0)
                paper_width = float(getattr(entity.dxf, "width", 0.0) or 0.0)
                paper_height = float(getattr(entity.dxf, "height", 0.0) or 0.0)
                if view_height <= 0.0 or paper_width <= 0.0 or paper_height <= 0.0:
                    continue
                model_width = view_height * paper_width / paper_height
                candidates.append((
                    float(center[0]) - model_width / 2.0,
                    float(center[0]) + model_width / 2.0,
                    float(center[1]) - view_height / 2.0,
                    float(center[1]) + view_height / 2.0,
                ))
            # A layout can have a small paper viewport and a model viewport;
            # retain the largest drawing viewport as the useful context.
            if candidates:
                region = max(candidates, key=lambda r: (r[1] - r[0]) * (r[3] - r[2]))
                regions.append((str(layout.name), region))
    except Exception as ex:
        logger.debug("paper layout viewport index skipped: %s", ex)
    return regions


def _attach_paper_layouts(prim: CADPrimitive,
                          regions: List[Tuple[str, Tuple[float, float, float, float]]]) -> None:
    """Attach intersecting paper-layout names as audit-only CAD attributes."""
    if not regions or prim.geometry is None or prim.geometry.is_empty:
        return
    try:
        xmin, ymin, xmax, ymax = prim.geometry.bounds
    except Exception:
        return
    matched: List[str] = []
    for name, (rx0, rx1, ry0, ry1) in regions:
        if xmax >= rx0 and xmin <= rx1 and ymax >= ry0 and ymin <= ry1:
            matched.append(name)
    if not matched:
        return
    attrs = prim.block_attrs if isinstance(prim.block_attrs, dict) else {}
    attrs["paper_layouts"] = sorted(set(matched))
    prim.block_attrs = attrs


# ──────────────────────────────────────────────────────────────
# 几何转换辅助
# ──────────────────────────────────────────────────────────────

def _entity_to_coords(entity) -> List[Tuple[float, float, float]]:
    """将DXF实体转为坐标序列"""
    t = entity.dxftype()

    # 优先使用ezdxf的path flattening（处理SPLINE、ELLIPSE等曲线）
    try:
        from ezdxf import path as ezpath
        p = ezpath.make_path(entity)
        return [(v.x, v.y, 0.0) for v in p.flattening(distance=DEFAULT_FLATTEN_DIST)]
    except Exception:
        pass

    # fallback：按实体类型手动提取
    try:
        if t == "LINE":
            s, e = entity.dxf.start, entity.dxf.end
            return [(s.x, s.y, s.z), (e.x, e.y, e.z)]

        elif t in ("LWPOLYLINE", "POLYLINE"):
            if hasattr(entity, "get_points"):
                pts = list(entity.get_points())
                return [(p[0], p[1], 0.0) for p in pts]
            pts = []
            for v in entity:
                loc = v.dxf.location
                pts.append((loc.x, loc.y, loc.z))
            return pts

        elif t == "CIRCLE":
            return _circle_to_coords(entity)

        elif t == "ARC":
            return _arc_to_coords(entity)

    except Exception as ex:
        logger.debug(f"坐标提取失败: {entity.dxf.handle} ({t}): {ex}")

    return []


def _circle_to_coords(entity, segments: int = 64) -> List[Tuple[float, float, float]]:
    """CIRCLE → 多边形坐标"""
    c = entity.dxf.center
    r = float(entity.dxf.radius)
    return [
        (c.x + r * math.cos(2 * math.pi * i / segments),
         c.y + r * math.sin(2 * math.pi * i / segments),
         0.0)
        for i in range(segments + 1)
    ]


def _arc_to_coords(entity, segments: int = 32) -> List[Tuple[float, float, float]]:
    """ARC → 线段坐标"""
    c = entity.dxf.center
    r = float(entity.dxf.radius)
    a1 = math.radians(float(entity.dxf.start_angle))
    a2 = math.radians(float(entity.dxf.end_angle))
    if a2 < a1:
        a1, a2 = a2, a1
    return [
        (c.x + r * math.cos(a1 + (a2 - a1) * i / segments),
         c.y + r * math.sin(a1 + (a2 - a1) * i / segments),
         0.0)
        for i in range(segments + 1)
    ]


def _hatch_to_polygons(entity) -> List[Polygon]:
    """HATCH → Polygon列表"""
    polygons = []

    # 尝试从边界路径提取
    try:
        for path in entity.paths:
            ring = []
            try:
                for edge in path.edges:
                    if hasattr(edge, "start"):
                        s = edge.start
                        ring.append((s[0], s[1]))
            except Exception:
                # polygon路径
                try:
                    for pt in path.polyline_vertices:
                        ring.append((pt[0], pt[1]))
                except Exception:
                    pass

            if len(ring) >= 3:
                if ring[0] != ring[-1]:
                    ring.append(ring[0])
                try:
                    polygons.append(Polygon(ring))
                except Exception:
                    pass
    except Exception:
        pass

    return polygons


# ──────────────────────────────────────────────────────────────
# 主入口
# ──────────────────────────────────────────────────────────────

def parse_dxf(dxf_path: str,
              source_epsg: int = 4547,
              on_progress=None,
              stats: Optional[Dict[str, Any]] = None,
              source_file: Optional[str] = None) -> Tuple[List[CADPrimitive], List[CADPrimitive]]:
    """
    解析DXF文件，返回(图元列表, 标注列表) [STD-05]

    - 图元列表：POINT/INSERT/LINE/POLYLINE/HATCH等几何图元
    - 标注列表：TEXT/MTEXT注记（单独存放，供标注空间关联使用）

    Args:
        dxf_path: DXF文件路径
        source_epsg: 源坐标系EPSG代码
        on_progress: 进度回调 [STD-25]
        stats: 可选输出字典,若提供则填充 CAD 输入审计:
            stats["entity_counts"] = {dxftype: 数量, ...}(全图元类型计数)
            stats["unsupported_entity_counts"] = {dxftype: 数量, ...}(route==UNKNOWN 未支持清单)
        source_file: 业务来源文件。DWG 经临时 DXF 转换读取时传原始 DWG；
            留空则使用实际读取的 DXF。

    Returns:
        (primitives, annotations)
    """
    evidence_path = os.path.abspath(source_file or dxf_path)

    try:
        import ezdxf
    except ImportError:
        raise DXFReadError("ezdxf 未安装，请运行: pip install ezdxf",
                           source_file=dxf_path)

    if not os.path.isfile(dxf_path):
        raise DXFReadError(f"文件不存在: {dxf_path}", source_file=dxf_path)

    try:
        doc = ezdxf.readfile(dxf_path)
    except Exception as ex:
        raise DXFReadError(f"DXF读取失败: {dxf_path} → {ex}", source_file=dxf_path)

    msp = doc.modelspace()
    paper_regions = _paper_layout_regions(doc)

    # 坐标系类型检测(只读 header + 坐标量级,失败不影响主流程)
    # 结果仅入报告 crs.detected 标注,不写推断 EPSG 到要素级 SOURCE_CRS
    if stats is not None:
        try:
            from .utils import detect_crs
            stats["crs_detection"] = detect_crs(doc)
        except Exception as ex:
            logger.debug("CRS 检测失败: %s", ex)

        from .source_audit import audit_document
        stats['source_audit'] = audit_document(doc, stats.get('crs_detection'))
        from .source_replay import file_hash
        from .length_evidence import extract_dimensions
        stats['parsed_dxf_sha256'] = file_hash(dxf_path)
        stats['dimension_evidence'] = extract_dimensions(doc)

    primitives: List[CADPrimitive] = []
    annotations: List[CADPrimitive] = []

    # CAD 输入审计:全图元类型计数 + 未支持清单(移植自队友 entity_inventory)
    entity_counts: Counter = Counter()
    unsupported_counts: Counter = Counter()

    count = 0
    for entity in msp:
        count += 1
        if count % 500 == 0 and on_progress:
            try:
                on_progress(f"[parse] 已处理 {count} 个实体...")
            except Exception:
                pass

        # 全类型计数(审计,route 判定前)
        try:
            entity_type = entity.dxftype()
        except Exception:
            entity_type = "UNKNOWN"
        entity_counts[entity_type] += 1

        try:
            route = route_by_geometry(entity)

            # XData [STD-09]
            xdata = parse_xdata(entity)

            if route == "POINT":
                if entity.dxftype() == "INSERT":
                    prim = _extract_insert_entity(entity, evidence_path)
                else:
                    prim = _extract_point_entity(entity, evidence_path)

            elif route == "LINE":
                prim = _extract_line_entity(entity, evidence_path, is_closed=False)

            elif route == "LINE_CLOSED":
                if entity.dxftype() in ("3DFACE", "SOLID", "TRACE"):
                    prim = _extract_face_entity(entity, evidence_path)
                else:
                    prim = _extract_line_entity(entity, evidence_path, is_closed=True)

            elif route == "POLYGON":
                prim = _extract_polygon_entity(entity, evidence_path)

            elif route == "ANNOTATION":
                prim = _extract_text_entity(entity, evidence_path)
                _attach_paper_layouts(prim, paper_regions)
                annotations.append(prim)
                continue  # 标注不加入primitives

            else:
                # UNKNOWN类型，跳过 + 计入未支持审计清单
                unsupported_counts[entity_type] += 1
                logger.debug(f"跳过未知实体类型: {entity.dxftype()} handle={entity.dxf.handle}")
                continue

            # 写入XData [STD-09]
            prim.xdata = xdata
            _attach_paper_layouts(prim, paper_regions)
            primitives.append(prim)

        except Exception as ex:
            logger.warning(f"实体解析失败: handle={getattr(entity.dxf, 'handle', '?')} → {ex}")
            continue

    if on_progress:
        try:
            on_progress(f"[parse] 完成: {len(primitives)} 图元, {len(annotations)} 标注")
        except Exception:
            pass

    # 回填审计统计(若调用方提供 stats 字典)
    if stats is not None:
        stats["entity_counts"] = dict(sorted(entity_counts.items()))
        stats["unsupported_entity_counts"] = dict(sorted(unsupported_counts.items()))
        stats["paper_layouts"] = [name for name, _ in paper_regions]
        from .project_participants import extract_embedded_text_evidence
        stats["embedded_text_evidence"] = extract_embedded_text_evidence(doc)

    return primitives, annotations


def parse_cad(cad_path: str,
              source_epsg: int = 4547,
              dwg_prefer: str = "auto",
              dxf_version: str = "ACAD2013",
              on_progress=None,
              stats: Optional[Dict[str, Any]] = None,
              keep_dxf_to: Optional[str] = None) -> Tuple[List[CADPrimitive], List[CADPrimitive]]:
    """
    解析CAD文件（DXF或DWG）的统一入口

    DWG文件会先转换为临时DXF，再调用parse_dxf。
    转换使用项目自有的dwg_converter模块（调ODA/LibreDWG命令行）。

    Args:
        cad_path: DXF或DWG文件路径
        source_epsg: 源坐标系EPSG代码
        dwg_prefer: DWG转换偏好 'auto'/'oda'/'libredwg'
        dxf_version: DWG转换的目标DXF版本
        on_progress: 进度回调
        stats: 可选输出字典,透传给 parse_dxf 填充 CAD 输入审计(entity_counts/unsupported_entity_counts)
        keep_dxf_to: 可选,保存中间DXF到此路径(用于抽检标注,供GIS组对照handle)

    Returns:
        (primitives, annotations)
    """
    cad_path = os.path.abspath(cad_path)

    if cad_path.lower().endswith(".dwg"):
        # DWG → DXF [使用自有dwg_converter]
        temp_dxf = dwg_to_dxf(
            cad_path, prefer=dwg_prefer, dxf_version=dxf_version
        )
        if on_progress:
            try:
                on_progress(f"[parse] DWG→DXF转换完成: {temp_dxf}")
            except Exception:
                pass

        # 保存中间 DXF 为产物(GIS 组抽检标注对照 handle 用)
        if keep_dxf_to:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(keep_dxf_to)), exist_ok=True)
                shutil.copy2(temp_dxf, keep_dxf_to)
                if on_progress:
                    try:
                        on_progress(f"[parse] 中间 DXF 已保存: {keep_dxf_to}")
                    except Exception:
                        pass
            except OSError:
                logger.warning("无法保存中间 DXF 到 %s", keep_dxf_to, exc_info=True)

        temp_dir = os.path.dirname(temp_dxf)
        try:
            return parse_dxf(
                temp_dxf,
                source_epsg=source_epsg,
                on_progress=on_progress,
                stats=stats,
                source_file=cad_path,
            )
        finally:
            if temp_dir and os.path.isdir(temp_dir):
                shutil.rmtree(temp_dir, ignore_errors=True)
    else:
        # DXF 输入:若指定了 keep_dxf_to 且路径不同则复制一份
        if keep_dxf_to and os.path.abspath(cad_path) != os.path.abspath(keep_dxf_to):
            try:
                os.makedirs(os.path.dirname(os.path.abspath(keep_dxf_to)), exist_ok=True)
                shutil.copy2(cad_path, keep_dxf_to)
            except OSError:
                logger.warning("无法保存 DXF 副本到 %s", keep_dxf_to, exc_info=True)
        return parse_dxf(cad_path, source_epsg=source_epsg,
                         on_progress=on_progress, stats=stats)
