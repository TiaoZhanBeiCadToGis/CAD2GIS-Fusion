# -*- coding: utf-8 -*-
"""
topology_builder.py — 网络拓扑构建（层5c）

从线要素（光缆段/管道）构建网络拓扑：端点提取 → 距离聚类去重 →
节点编号 → 为每条线分配上下游节点 ID。

四步法（刘江涛论文第2.1.2-2.1.3节）：
  1. extract_endpoints   提取所有线端点
  2. _cluster_points     基于距离的聚类去重（并查集 + STRtree）
  3. 编号                NODE_NNNNNN
  4. _assign_edges       每条线 → 上下游节点 + connected_edges 回填

参照标准：
  [STD-20] 网络拓扑节点/边

设计原型见 docs/技术路线_方案.md §5.1/§5.3。原型用 scipy KDTree 且
_cluster_points 未实现；本项目统一用 shapely STRtree（不引入 scipy 依赖，
与 annotation_processor / design_checker 一致），并查集聚类实现去重。

输入为 List[GISFeature]（语义映射后的线要素），在 reproject 前执行——
topology_tolerance 按源投影坐标系米，与面积阈值 [决策#11]、标注距离
[决策#14] 同理。节点/边几何随后由 stage4 reproject 转至目标坐标系。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from shapely.geometry import Point
from shapely.strtree import STRtree

from .models import GISFeature, NetworkEdge, NetworkNode
from .topology_tree import feature_topology_roots, topology_compatible

logger = logging.getLogger(__name__)

ENDPOINT_DEVICE_CODES_BY_LINE = {
    # 光网络端点：楼宇、站点、箱体/分光箱。PTECH 是物理支撑点，不是光设备。
    "4203011": frozenset({"4101011", "4102011", "4103011", "4105011"}),
    # 物理承载路径端点：杆、井、锚固等 PTECH。
    "4204011": frozenset({"4104011"}),
}
ENDPOINT_DEVICE_CODES = frozenset().union(*ENDPOINT_DEVICE_CODES_BY_LINE.values())
NON_ROUTING_TOPOLOGY_ROLES = frozenset({
    "NON_ROUTING_SUPPORT", "NON_OPTICAL_SUPPORT", "NON_OPTICAL_ROUTE",
})
NON_OPTICAL_CABLE_TYPES = frozenset({
    "SLING_WIRE", "DROP_DUCT", "FEEDER_CABLE_ROUTE",
})


def _is_non_routing_line(feature: GISFeature) -> bool:
    props = feature.fixed_props or {}
    topology_role = str(props.get("TOPOLOGY_ROLE") or "").strip().upper()
    cable_type = str(
        props.get("TYPE_CABLE") or props.get("SOURCE_SUBTYPE") or ""
    ).strip().upper().replace(" ", "_")
    return (
        topology_role in NON_ROUTING_TOPOLOGY_ROLES
        or (
            str(feature.standard_code) == "4203011"
            and cable_type in NON_OPTICAL_CABLE_TYPES
        )
    )


def _framework_ids(feature: GISFeature) -> set:
    value = (feature.fixed_props or {}).get("TOPOLOGY_FRAMEWORK_IDS")
    if isinstance(value, (list, tuple, set)):
        return {str(item) for item in value if str(item)}
    return {item for item in str(value or "").split("|") if item}


# ──────────────────────────────────────────────────────────────
# 步骤1：端点提取
# ──────────────────────────────────────────────────────────────

def extract_endpoints(features: List[GISFeature]) -> List[Point]:
    """提取所有线要素的首尾端点 [STD-20]

    LineString 取 coords[0] / coords[-1]；
    MultiLineString 对每一段取首尾（多段合并时中间端点也作为节点候选）。

    Args:
        features: GISFeature 列表（取几何为线者）

    Returns:
        端点 Point 列表（每条线贡献 ≥2 个端点）
    """
    endpoints: List[Point] = []
    for feat in features:
        g = feat.geometry
        if g is None or g.is_empty:
            continue
        if g.geom_type == "LineString":
            coords = list(g.coords)
            if len(coords) >= 2:
                endpoints.append(Point(coords[0]))
                endpoints.append(Point(coords[-1]))
        elif g.geom_type == "MultiLineString":
            for part in g.geoms:
                coords = list(part.coords)
                if len(coords) >= 2:
                    endpoints.append(Point(coords[0]))
                    endpoints.append(Point(coords[-1]))
    return endpoints


# ──────────────────────────────────────────────────────────────
# 步骤2：距离聚类去重（并查集 + STRtree）
# ──────────────────────────────────────────────────────────────

def _cluster_points(points: List[Point], tolerance: float) -> List[Point]:
    """基于距离的聚类去重 [STD-20]

    tolerance 内的点归为同一簇（并查集合并），每簇取质心为代表节点。
    用 STRtree 加速近邻查询，避免 O(n²)。

    Args:
        points: 原始端点列表
        tolerance: 聚类距离阈值（源投影坐标系米）

    Returns:
        去重后的代表点列表（每簇一个质心 Point）
    """
    n = len(points)
    if n == 0:
        return []
    if n == 1:
        return [points[0]]

    # 并查集
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]  # 路径压缩
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    tree = STRtree(points)
    for i, p in enumerate(points):
        # STRtree.query 返回与 buffer 相交的候选下标（shapely≥2.0）
        try:
            candidates = tree.query(p.buffer(tolerance))
        except Exception:
            candidates = tree.query(p)
        for j in candidates:
            j = int(j)
            if j != i and points[j].distance(p) <= tolerance:
                union(i, j)

    # 按根分簇，每簇取质心
    clusters: dict = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(i)

    result: List[Point] = []
    for members in clusters.values():
        xs = [points[m].x for m in members]
        ys = [points[m].y for m in members]
        cx = sum(xs) / len(xs)
        cy = sum(ys) / len(ys)
        result.append(Point(cx, cy))
    return result


# ──────────────────────────────────────────────────────────────
# 步骤4：边上下游关联
# ──────────────────────────────────────────────────────────────

def _nearest_node(
    tree: STRtree, nodes: List[NetworkNode], pt: Point, tolerance: float,
) -> int:
    """在已建节点 STRtree 中找距 pt 最近且 ≤ tolerance 的节点下标

    Returns:
        节点在 nodes 中的下标，无匹配返回 -1
    """
    try:
        candidates = tree.query(pt.buffer(tolerance))
    except Exception:
        candidates = tree.query(pt)
    best_idx = -1
    best_dist = tolerance
    for c in candidates:
        i = int(c)
        d = pt.distance(nodes[i].geometry)
        if d < best_dist:
            best_dist = d
            best_idx = i
    return best_idx


def _line_endpoints(feat: GISFeature) -> Tuple[Point, Point]:
    """取线要素的起点与终点（MultiLineString 取首段首点 / 末段末点）"""
    g = feat.geometry
    if g.geom_type == "LineString":
        coords = list(g.coords)
        return Point(coords[0]), Point(coords[-1])
    # MultiLineString
    parts = list(g.geoms)
    first = list(parts[0].coords)
    last = list(parts[-1].coords)
    return Point(first[0]), Point(last[-1])


def _nearest_geom_index(tree: STRtree, geoms: List[Any], pt: Point,
                        tolerance: float) -> int:
    """在裸几何 STRtree 中找距 pt 最近且 ≤ tolerance 的几何下标

    与 _nearest_node 同模式，但 geoms 为裸 Shapely 几何列表（无 .geometry 属性）。
    供 link_endpoints_to_devices 复用。

    Returns:
        geoms 内的下标，无匹配返回 -1
    """
    try:
        candidates = tree.query(pt.buffer(tolerance))
    except Exception:
        candidates = tree.query(pt)
    best_idx = -1
    best_dist = tolerance
    for c in candidates:
        i = int(c)
        d = pt.distance(geoms[i])
        if d < best_dist:
            best_dist = d
            best_idx = i
    return best_idx


# ──────────────────────────────────────────────────────────────
# 语义引用：线 buffer → 沿线设备点 CODE（ORIGINE/EXTREMITE）
# ──────────────────────────────────────────────────────────────

def link_endpoints_to_devices(
    features: List[GISFeature],
    tolerance: float = 0.01,
    device_search_radius: float = 25.0,
    on_progress=None,
    audit_stats: Optional[Dict[str, Any]] = None,
) -> int:
    """线要素 → 真实端点附近设备 CODE，写 ORIGINE/EXTREMITE。

    与 build_topology 的几何节点聚类是不同维度：build_topology 产 NODE_NNNNNN
    （端点聚类的几何节点），本函数产 ORIGINE/EXTREMITE（语义设备引用，赛方成品
    字段，引用 BOITE/SITE/PTECH 的 CODE）。

    算法：
      1. 25m 只作为每个真实端点的候选召回半径，不再沿整线抓取中部设备；
      2. 分别计算距离、沿线投影、设备置信度和类型兼容性；
      3. 低分、前两名分差不足、同一设备竞争两端时拒判；
      4. 不覆盖已有值。

    不覆盖已有值（语义映射/标注优先）。

    设备 CODE 取值：fixed_props["CODE"] 优先，否则 instance_id。
    无 CODE 的点不参与；仅站点、箱体、技术点、分光箱四类业务设备参与。

    在 reproject 前执行，distance 按源投影坐标系米。

    Args:
        features: GISFeature 列表（线 + 点混合，自动分拣）
        tolerance: 精确端点重合容差；精确命中获得最高距离分。
        device_search_radius: 每个真实端点的候选召回半径（源投影米）。
        on_progress: 进度回调
        audit_stats: 可选 dict，写候选/接受/拒绝统计。

    Returns:
        写入的端点数（ORIGINE + EXTREMITE 各计 1）
    """
    stats = audit_stats if audit_stats is not None else {}
    stats.update({
        "endpoint_candidates": 0,
        "accepted": 0,
        "rejected_low_score": 0,
        "rejected_ambiguous": 0,
        "rejected_same_device": 0,
        "skipped_non_routing": 0,
    })
    if not features:
        stats["skipped_reason"] = "no_features"
        return 0

    # 设备点候选：Point 且有 CODE
    dev_geoms: List[Any] = []
    dev_codes: List[str] = []
    dev_indices: List[int] = []  # 在 features 中的下标
    for i, feat in enumerate(features):
        g = feat.geometry
        if (
            g is None
            or g.is_empty
            or g.geom_type != "Point"
            or feat.standard_code not in ENDPOINT_DEVICE_CODES
        ):
            continue
        code = feat.fixed_props.get("CODE") or feat.instance_id
        if not code:
            continue
        dev_geoms.append(g)
        dev_codes.append(str(code))
        dev_indices.append(i)
    if not dev_geoms:
        stats["skipped_reason"] = "no_coded_business_devices"
        logger.info("端点→设备引用跳过: 无有 CODE 的设备点")
        return 0
    tree = STRtree(dev_geoms)

    n_linked = 0
    n_lines = 0
    for k, feat in enumerate(features):
        g = feat.geometry
        if g is None or g.is_empty:
            continue
        if g.geom_type not in ("LineString", "MultiLineString"):
            continue
        if _is_non_routing_line(feat):
            stats["skipped_non_routing"] += 1
            continue
        # Source-walk assembly has already exhausted exact device contacts.
        # A later radius-based label guess must not undo its refusal to connect
        # a displaced annotation symbol. Keep absent endpoints absent.
        if (feat.fixed_props or {}).get('ASSEMBLY_RULE_ID') == 'EXACT_SOURCE_WALK_CONTACTS_V1':
            stats['skipped_exact_source_walks'] = stats.get('skipped_exact_source_walks', 0) + 1
            continue
        allowed_device_codes = ENDPOINT_DEVICE_CODES_BY_LINE.get(feat.standard_code)
        if not allowed_device_codes:
            continue
        n_lines += 1
        try:
            start_pt, end_pt = _line_endpoints(feat)
        except (IndexError, ValueError):
            continue

        radius = max(float(device_search_radius), float(tolerance), 1e-9)

        def rank_endpoint(
            endpoint: Point,
            is_origin: bool,
            line_geometry=g,
            search_radius=radius,
            device_codes=allowed_device_codes,
        ):
            try:
                raw_candidates = tree.query(
                    endpoint, predicate="dwithin", distance=search_radius
                )
            except Exception:
                raw_candidates = tree.query(endpoint.buffer(search_radius))
            ranked = []
            line_frameworks = _framework_ids(feat)
            for raw_candidate in raw_candidates:
                ci = int(raw_candidate)
                dev_pt = dev_geoms[ci]
                distance = float(endpoint.distance(dev_pt))
                if distance > search_radius:
                    continue
                try:
                    projection = float(line_geometry.project(dev_pt, normalized=True))
                except Exception:
                    projection = 0.0 if is_origin else 1.0
                endpoint_projection = 1.0 - projection if is_origin else projection
                dev = features[dev_indices[ci]]
                if dev.standard_code not in device_codes:
                    continue
                if not topology_compatible(feat, dev):
                    continue
                confidence = max(0.0, min(1.0, float(dev.confidence or 0.0)))
                compatibility = 1.0
                dev_frameworks = _framework_ids(dev)
                framework_match = bool(line_frameworks & dev_frameworks)
                tree_match = bool(
                    feature_topology_roots(feat) & feature_topology_roots(dev)
                )
                distance_score = (
                    1.0 if distance <= tolerance
                    else 1.0 - distance / search_radius
                )
                score = (
                    0.50 * max(0.0, distance_score)
                    + 0.25 * max(0.0, min(1.0, endpoint_projection))
                    + 0.15 * confidence
                    + 0.10 * compatibility
                    # Paper-space topology is corroborating evidence only.  A
                    # large bonus previously allowed a distant device on the
                    # same layout framework to beat a physically touching one.
                    + (0.08 if tree_match else 0.0)
                    + (0.03 if framework_match else 0.0)
                )
                ranked.append((score, distance, dev.handle, ci, framework_match))
            ranked.sort(key=lambda item: (-item[0], item[1], item[2]))
            stats["endpoint_candidates"] += len(ranked)
            if not ranked:
                return None
            if ranked[0][0] < 0.35:
                stats["rejected_low_score"] += 1
                return None
            if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.08:
                stats["rejected_ambiguous"] += 1
                return None
            return ranked[0]

        origin_pick = rank_endpoint(start_pt, True)
        extremity_pick = rank_endpoint(end_pt, False)
        if (
            origin_pick is not None
            and extremity_pick is not None
            and origin_pick[3] == extremity_pick[3]
        ):
            stats["rejected_same_device"] += 1
            if origin_pick[0] >= extremity_pick[0]:
                extremity_pick = None
            else:
                origin_pick = None

        if not feat.fixed_props.get("ORIGINE") and origin_pick is not None:
            feat.fixed_props["ORIGINE"] = dev_codes[origin_pick[3]]
            n_linked += 1
            stats["accepted"] += 1

        if not feat.fixed_props.get("EXTREMITE") and extremity_pick is not None:
            feat.fixed_props["EXTREMITE"] = dev_codes[extremity_pick[3]]
            n_linked += 1
            stats["accepted"] += 1

        if on_progress and (k + 1) % 1000 == 0:
            try:
                on_progress(f"[topo-link] 已处理 {k + 1}/{len(features)} 要素")
            except Exception:
                pass

    stats["lines"] = n_lines
    logger.info(
        "端点→设备引用: %d 线, %d 端点写入 (endpoint radius=%.0fm, ambiguous=%d)",
        n_lines,
        n_linked,
        device_search_radius,
        stats["rejected_ambiguous"],
    )
    return n_linked


# ──────────────────────────────────────────────────────────────
# 主入口：四步法
# ──────────────────────────────────────────────────────────────

def build_topology(
    features: List[GISFeature],
    tolerance: float = 0.01,
    on_progress=None,
) -> Tuple[List[NetworkNode], List[NetworkEdge]]:
    """从线要素构建网络拓扑 [STD-20]

    四步：端点提取 → 聚类去重 → 编号 → 上下游关联。

    Args:
        features: GISFeature 列表（自动过滤非线要素）
        tolerance: 端点聚类距离阈值（源投影坐标系米）
        on_progress: 进度回调

    Returns:
        (nodes, edges) — NetworkNode / NetworkEdge 列表
    """
    # 仅取线要素
    line_features = [
        f for f in features
        if f.geometry is not None and not f.geometry.is_empty
        and f.geometry.geom_type in ("LineString", "MultiLineString")
    ]
    if not line_features:
        logger.info("拓扑构建跳过: 无线要素")
        return [], []

    # 步骤1：端点提取
    endpoints = extract_endpoints(line_features)

    # 步骤2：聚类去重
    unique_pts = _cluster_points(endpoints, tolerance)

    # 步骤3：编号
    nodes: List[NetworkNode] = [
        NetworkNode(id=f"NODE_{i:06d}", geometry=pt)
        for i, pt in enumerate(unique_pts)
    ]

    # 步骤4：边上下游关联
    node_tree = STRtree([nd.geometry for nd in nodes])
    edges: List[NetworkEdge] = []
    for k, feat in enumerate(line_features):
        try:
            start_pt, end_pt = _line_endpoints(feat)
        except (IndexError, ValueError):
            continue
        si = _nearest_node(node_tree, nodes, start_pt, tolerance)
        ei = _nearest_node(node_tree, nodes, end_pt, tolerance)
        if si < 0 or ei < 0:
            continue
        edge = NetworkEdge(
            id=feat.handle,
            geometry=feat.geometry,
            us_node_id=nodes[si].id,
            ds_node_id=nodes[ei].id,
            attributes=dict(feat.fixed_props),
        )
        edges.append(edge)
        nodes[si].connected_edges.append(feat.handle)
        nodes[ei].connected_edges.append(feat.handle)

        if on_progress and (k + 1) % 1000 == 0:
            try:
                on_progress(f"[topo] 已处理 {k + 1}/{len(line_features)} 线要素")
            except Exception:
                pass

    logger.info("拓扑构建: %d 线 → %d 节点, %d 边",
                len(line_features), len(nodes), len(edges))
    return nodes, edges


class TopologyBuilder:
    """管线/光缆段拓扑构建器（与设计原型同名，封装 build_topology）

    持有 tolerance，build(features) 串联四步法。
    """

    def __init__(self, config=None, tolerance: float = 0.01,
                 endpoint_tolerance: float = 1.0,
                 device_search_radius: float = 25.0):
        if config is not None:
            t = getattr(config, "topology_tolerance", None)
            if t is None and hasattr(config, "get"):
                t = config.get("topology_tolerance", 0.01)
            if t is not None:
                tolerance = float(t)
            et = getattr(config, "endpoint_link_tolerance", None)
            if et is None and hasattr(config, "get"):
                et = config.get("endpoint_link_tolerance", 1.0)
            if et is not None:
                endpoint_tolerance = float(et)
            dsr = getattr(config, "device_search_radius", None)
            if dsr is None and hasattr(config, "get"):
                dsr = config.get("device_search_radius", 25.0)
            if dsr is not None:
                device_search_radius = float(dsr)
        self.tolerance = float(tolerance)
        # 端点→设备 CODE 匹配容差（与 design_checker 6.6 重合检查共用，自洽不误报）
        self.endpoint_tolerance = float(endpoint_tolerance)
        # 每个真实端点的设备候选召回半径。
        self.device_search_radius = float(device_search_radius)
        self.last_link_stats: Dict[str, Any] = {}

    def build(
        self,
        features: List[GISFeature],
        on_progress=None,
    ) -> Tuple[List[NetworkNode], List[NetworkEdge]]:
        return build_topology(features, self.tolerance, on_progress)

    def link_endpoints(
        self,
        features: List[GISFeature],
        on_progress=None,
    ) -> int:
        """线的两个真实端点分别评分并写 ORIGINE/EXTREMITE。"""
        return link_endpoints_to_devices(
            features,
            tolerance=self.endpoint_tolerance,
            device_search_radius=self.device_search_radius,
            on_progress=on_progress,
            audit_stats=self.last_link_stats,
        )
