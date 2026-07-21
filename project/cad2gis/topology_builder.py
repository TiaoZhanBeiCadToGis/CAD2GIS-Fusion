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
from typing import Any, List, Tuple

from shapely.geometry import Point
from shapely.strtree import STRtree

from .models import GISFeature, NetworkEdge, NetworkNode

logger = logging.getLogger(__name__)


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

    def __init__(self, config=None, tolerance: float = 0.01):
        if config is not None:
            t = getattr(config, "topology_tolerance", None)
            if t is None and hasattr(config, "get"):
                t = config.get("topology_tolerance", 0.01)
            if t is not None:
                tolerance = float(t)
        self.tolerance = float(tolerance)

    def build(
        self,
        features: List[GISFeature],
        on_progress=None,
    ) -> Tuple[List[NetworkNode], List[NetworkEdge]]:
        return build_topology(features, self.tolerance, on_progress)
