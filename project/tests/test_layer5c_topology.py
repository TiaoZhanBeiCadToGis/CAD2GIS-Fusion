# -*- coding: utf-8 -*-
"""test_layer5c_topology.py — 网络拓扑构建

样例输入：手构 GISFeature（LineString 几何），控制是否共享端点
期望输出：build_topology → (nodes, edges)
  - 2 线共享端点 → 聚类合并成 3 节点 2 边（决策#15）
  - 不相连 2 线 → 4 节点 2 边
  - edge.id = feat.handle，us/ds_node_id 指向起止节点
  - 空输入 → ([], [])
"""

from shapely.geometry import LineString, Point

from cad2gis.models import GISFeature
from cad2gis.topology_builder import (
    TopologyBuilder,
    build_topology,
    link_endpoints_to_devices,
)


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


# ── 端点→设备 CODE 引用(ORIGINE/EXTREMITE)───────────

def _dev_feat(handle, x, y, instance_id=None, code=None):
    """设备点(Point),可单独给 instance_id 或 fixed_props.CODE"""
    props = {}
    if code:
        props["CODE"] = code
    return GISFeature(handle=handle, feature_type="箱体", standard_code="4103011",
                      layer="BOITE", geometry=Point(x, y),
                      instance_id=instance_id, fixed_props=props)


def _point_feat(handle, standard_code, x, y, code, layer):
    return GISFeature(
        handle=handle,
        feature_type=layer,
        standard_code=standard_code,
        layer=layer,
        geometry=Point(x, y),
        fixed_props={"CODE": code},
    )


def _infra_feat(handle, coords, *, topology_role=None):
    props = {}
    if topology_role:
        props["TOPOLOGY_ROLE"] = topology_role
    return GISFeature(
        handle=handle,
        feature_type="基础设施",
        standard_code="4204011",
        layer="INFRASTRUCTURE",
        geometry=LineString(coords),
        fixed_props=props,
    )


class TestLinkEndpoints:
    def test_origine_extremite_from_instance_id(self):
        """线起点接设备A、终点接设备B → ORIGINE/EXTREMITE 取 instance_id"""
        dev_a = _dev_feat("da", 0, 0, instance_id="PBO-001")
        dev_b = _dev_feat("db", 10, 0, instance_id="PBO-002")
        cable = _line_feat("c1", [(0, 0), (10, 0)])
        n = link_endpoints_to_devices([dev_a, dev_b, cable], tolerance=0.5)
        assert n == 2
        assert cable.fixed_props["ORIGINE"] == "PBO-001"
        assert cable.fixed_props["EXTREMITE"] == "PBO-002"

    def test_fixed_props_code_preferred_over_instance_id(self):
        """设备 fixed_props.CODE 优先于 instance_id"""
        dev_a = _dev_feat("da", 0, 0, instance_id="IID-A", code="CODE-A")
        dev_b = _dev_feat("db", 10, 0, instance_id="IID-B", code="CODE-B")
        cable = _line_feat("c1", [(0, 0), (10, 0)])
        link_endpoints_to_devices([dev_a, dev_b, cable], tolerance=0.5)
        assert cable.fixed_props["ORIGINE"] == "CODE-A"
        assert cable.fixed_props["EXTREMITE"] == "CODE-B"

    def test_no_device_no_write(self):
        """端点无设备 → ORIGINE/EXTREMITE 不写"""
        cable = _line_feat("c1", [(0, 0), (10, 0)])
        n = link_endpoints_to_devices([cable], tolerance=0.5)
        assert n == 0
        assert "ORIGINE" not in cable.fixed_props
        assert "EXTREMITE" not in cable.fixed_props

    def test_device_without_code_not_candidate(self):
        """设备无 instance_id 也无 CODE → 不参与(不引空)"""
        dev_no_code = _dev_feat("dx", 0, 0)  # 无 instance_id 无 CODE
        cable = _line_feat("c1", [(0, 0), (10, 0)])
        n = link_endpoints_to_devices([dev_no_code, cable], tolerance=0.5)
        assert n == 0
        assert "ORIGINE" not in cable.fixed_props

    def test_does_not_overwrite_existing(self):
        """线已有 ORIGINE/EXTREMITE → 不覆盖(语义/标注优先)"""
        dev_a = _dev_feat("da", 0, 0, instance_id="PBO-001")
        dev_b = _dev_feat("db", 10, 0, instance_id="PBO-002")
        cable = _line_feat("c1", [(0, 0), (10, 0)])
        cable.fixed_props["ORIGINE"] = "EXIST-ORIG"
        cable.fixed_props["EXTREMITE"] = "EXIST-EXT"
        n = link_endpoints_to_devices([dev_a, dev_b, cable], tolerance=0.5)
        assert n == 0  # 两个端点都已有值,均不写
        assert cable.fixed_props["ORIGINE"] == "EXIST-ORIG"
        assert cable.fixed_props["EXTREMITE"] == "EXIST-EXT"

    def test_too_far_no_link(self):
        """设备远离线(> device_search_radius) → 不关联"""
        dev_a = _dev_feat("da", 500, 500, instance_id="PBO-001")
        cable = _line_feat("c1", [(0, 0), (10, 0)])
        n = link_endpoints_to_devices([dev_a, cable], tolerance=0.5)
        assert n == 0
        assert "ORIGINE" not in cable.fixed_props

    def test_only_one_endpoint_has_device(self):
        """仅起点有设备 → 只写 ORIGINE,EXTREMITE 不写"""
        dev_a = _dev_feat("da", 0, 0, instance_id="PBO-001")
        cable = _line_feat("c1", [(0, 0), (10, 0)])
        n = link_endpoints_to_devices([dev_a, cable], tolerance=0.5)
        assert n == 1
        assert cable.fixed_props["ORIGINE"] == "PBO-001"
        assert "EXTREMITE" not in cable.fixed_props

    # ── 线 buffer 搜索(#62) ──

    def test_midline_devices_outside_endpoint_radius_are_rejected(self):
        """整线相交不等于端点关系；超出端点召回半径的中部设备拒判。"""
        dev_a = _dev_feat("da", 20, 0, instance_id="PBO-START")
        dev_b = _dev_feat("db", 80, 0, instance_id="PBO-END")
        cable = _line_feat("c1", [(0, 0), (100, 0)])
        n = link_endpoints_to_devices(
            [dev_a, dev_b, cable], tolerance=0.5, device_search_radius=5.0,
        )
        assert n == 0
        assert "ORIGINE" not in cable.fixed_props
        assert "EXTREMITE" not in cable.fixed_props

    def test_device_beyond_endpoint_still_linked(self):
        """设备在线延长线方向(距端点 15m) → 仍关联到该端点"""
        # 线 0→100，设备在 115m 处(buffer 25m 包含)
        dev = _dev_feat("dx", 115, 0, instance_id="PBO-FAR")
        cable = _line_feat("c1", [(0, 0), (100, 0)])
        n = link_endpoints_to_devices(
            [dev, cable], tolerance=0.5, device_search_radius=25.0,
        )
        assert n == 1
        # 投影到线末端 → EXTREMITE
        assert cable.fixed_props["EXTREMITE"] == "PBO-FAR"

    def test_single_midline_device_is_not_endpoint(self):
        """位于线中部但远离真实端点的设备不能写入 ORIGINE。"""
        dev = _dev_feat("dx", 30, 0, instance_id="PBO-MID")
        cable = _line_feat("c1", [(0, 0), (100, 0)])
        n = link_endpoints_to_devices(
            [dev, cable], tolerance=0.5, device_search_radius=5.0,
        )
        assert n == 0
        assert "ORIGINE" not in cable.fixed_props
        assert "EXTREMITE" not in cable.fixed_props

    def test_device_search_radius_controls_buffer(self):
        """device_search_radius 过小 → 搜不到远处设备"""
        dev = _dev_feat("dx", 50, 0, instance_id="PBO-FAR")
        cable = _line_feat("c1", [(0, 0), (100, 0)])
        n = link_endpoints_to_devices(
            [dev, cable], tolerance=0.5, device_search_radius=0.1,
        )
        # 设备在线上但 buffer 极小 → 刚好交到（点在线上）
        # 换个真实场景：设备距线 5m
        dev2 = _dev_feat("dy", 55, 5, instance_id="PBO-OFF")
        cable2 = _line_feat("c2", [(0, 0), (100, 0)])
        n2 = link_endpoints_to_devices(
            [dev2, cable2], tolerance=0.5, device_search_radius=2.0,
        )
        assert n2 == 0  # 5m 距离超出 2m buffer

    def test_cable_does_not_link_to_pole_ptech(self):
        """PTECH 电杆是物理支撑点，不是 CABLE 光网络端点。"""
        pole = _point_feat("p1", "4104011", 0, 0, "POLE-01", "PTECH")
        cable = _line_feat("c1", [(0, 0), (10, 0)])

        n = link_endpoints_to_devices([pole, cable], tolerance=0.5)

        assert n == 0
        assert "ORIGINE" not in cable.fixed_props
        assert "EXTREMITE" not in cable.fixed_props

    def test_infrastructure_does_not_link_to_boite(self):
        """INFRASTRUCTURE 端点只能引用 PTECH，不能复用 CABLE 的 BOITE 候选。"""
        boite = _point_feat("b1", "4103011", 0, 0, "PBO-01", "BOITE")
        infra = _infra_feat("i1", [(0, 0), (10, 0)])

        n = link_endpoints_to_devices([boite, infra], tolerance=0.5)

        assert n == 0
        assert "ORIGINE" not in infra.fixed_props

    def test_infrastructure_links_to_ptech_endpoints(self):
        pole_a = _point_feat("p1", "4104011", 0, 0, "POLE-A", "PTECH")
        pole_b = _point_feat("p2", "4104011", 10, 0, "POLE-B", "PTECH")
        infra = _infra_feat("i1", [(0, 0), (10, 0)])

        n = link_endpoints_to_devices([pole_a, pole_b, infra], tolerance=0.5)

        assert n == 2
        assert infra.fixed_props["ORIGINE"] == "POLE-A"
        assert infra.fixed_props["EXTREMITE"] == "POLE-B"

    def test_non_routing_sling_wire_gets_no_endpoints(self):
        pole_a = _point_feat("p1", "4104011", 0, 0, "POLE-A", "PTECH")
        pole_b = _point_feat("p2", "4104011", 10, 0, "POLE-B", "PTECH")
        sling = _infra_feat(
            "s1", [(0, 0), (10, 0)],
            topology_role="NON_ROUTING_SUPPORT",
        )
        stats = {}

        n = link_endpoints_to_devices(
            [pole_a, pole_b, sling], tolerance=0.5, audit_stats=stats,
        )

        assert n == 0
        assert "ORIGINE" not in sling.fixed_props
        assert "EXTREMITE" not in sling.fixed_props
        assert stats["skipped_non_routing"] == 1

    def test_legacy_sling_wire_cable_gets_no_optical_device_endpoints(self):
        """类别覆盖漏跑时，旧 CABLE Sling Wire 也不能伪造光网络端点。"""
        boite = _dev_feat("b1", 0, 0, instance_id="FAT-01")
        immeuble = _dev_feat("i1", 10, 0, instance_id="IMB-01")
        immeuble.standard_code = "4101011"
        immeuble.layer = "IMB"
        sling = _line_feat("s1", [(0, 0), (10, 0)])
        sling.fixed_props["TYPE_CABLE"] = "SLING_WIRE"
        stats = {}

        n = link_endpoints_to_devices(
            [boite, immeuble, sling], tolerance=0.5, audit_stats=stats,
        )

        assert n == 0
        assert "ORIGINE" not in sling.fixed_props
        assert "EXTREMITE" not in sling.fixed_props
        assert stats["skipped_non_routing"] == 1
