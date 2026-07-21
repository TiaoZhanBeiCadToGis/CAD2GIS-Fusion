# -*- coding: utf-8 -*-
"""test_layer5c_topology.py — 网络拓扑构建

样例输入：手构 GISFeature（LineString 几何），控制是否共享端点
期望输出：build_topology → (nodes, edges)
  - 2 线共享端点 → 聚类合并成 3 节点 2 边（决策#15）
  - 不相连 2 线 → 4 节点 2 边
  - edge.id = feat.handle，us/ds_node_id 指向起止节点
  - 空输入 → ([], [])
"""

import pytest
from shapely.geometry import LineString

from cad2gis.models import GISFeature
from cad2gis.topology_builder import TopologyBuilder, build_topology


def _line_feat(handle, coords):
    return GISFeature(handle=handle, feature_type="光缆", standard_code="4203011",
                      layer="CABLE", geometry=LineString(coords))


class TestBuildTopology:
    def test_two_connected_lines_three_nodes(self):
        """2 线共享 (5,0) → 3 节点 2 边"""
        f1 = _line_feat("h1", [(0, 0), (5, 0)])
        f2 = _line_feat("h2", [(5, 0), (10, 0)])
        nodes, edges = build_topology([f1, f2], tolerance=0.01)
        assert len(nodes) == 3
        assert len(edges) == 2

    def test_disconnected_lines_four_nodes(self):
        """2 线不相连 → 4 节点 2 边"""
        f1 = _line_feat("h1", [(0, 0), (5, 0)])
        f2 = _line_feat("h2", [(100, 100), (110, 100)])
        nodes, edges = build_topology([f1, f2], tolerance=0.01)
        assert len(nodes) == 4
        assert len(edges) == 2

    def test_empty_returns_empty(self):
        nodes, edges = build_topology([], tolerance=0.01)
        assert nodes == [] and edges == []

    def test_edge_id_is_feature_handle(self):
        f1 = _line_feat("h1", [(0, 0), (5, 0)])
        f2 = _line_feat("h2", [(5, 0), (10, 0)])
        _, edges = build_topology([f1, f2], tolerance=0.01)
        assert {e.id for e in edges} == {"h1", "h2"}

    def test_edge_has_upstream_downstream_nodes(self):
        f1 = _line_feat("h1", [(0, 0), (5, 0)])
        _, edges = build_topology([f1], tolerance=0.01)
        assert len(edges) == 1
        e = edges[0]
        assert e.us_node_id != e.ds_node_id
        assert e.us_node_id and e.ds_node_id  # 非空

    def test_node_ids_sequential(self):
        """节点 id 形如 NODE_xxxxxx"""
        f1 = _line_feat("h1", [(0, 0), (5, 0)])
        f2 = _line_feat("h2", [(5, 0), (10, 0)])
        nodes, _ = build_topology([f1, f2], tolerance=0.01)
        for n in nodes:
            assert n.id.startswith("NODE_")

    def test_shared_node_has_two_connected_edges(self):
        """共享节点 (5,0) 应连接 2 条边"""
        f1 = _line_feat("h1", [(0, 0), (5, 0)])
        f2 = _line_feat("h2", [(5, 0), (10, 0)])
        nodes, _ = build_topology([f1, f2], tolerance=0.01)
        # 中间节点 connected_edges 应有 2 条
        max_conn = max(len(n.connected_edges) for n in nodes)
        assert max_conn >= 2


class TestTopologyBuilder:
    def test_builder_delegates_to_build_topology(self):
        f1 = _line_feat("h1", [(0, 0), (5, 0)])
        f2 = _line_feat("h2", [(5, 0), (10, 0)])
        builder = TopologyBuilder(tolerance=0.01)
        nodes, edges = builder.build([f1, f2])
        assert len(nodes) == 3
        assert len(edges) == 2
