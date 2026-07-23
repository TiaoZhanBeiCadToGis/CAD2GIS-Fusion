# -*- coding: utf-8 -*-
"""test_layer1_input_parser.py — DXF 解析层

样例输入：conftest.small_dxf（5 实体：2 POINT + 2 LWPOLYLINE + 1 TEXT）
期望输出：parse_dxf → (4 primitives, 1 annotation)
  - TEXT 单独分流到 annotations，不进 primitives [STD-05]
  - 闭合 LWPOLYLINE 保守存为 LineString + is_closed=True（不直接转 Polygon）[STD-07]
  - Handle 非空、source_file 溯源 [STD-01][STD-04]
"""

import pytest

from cad2gis.input_parser import parse_dxf, parse_cad, route_by_geometry


class TestParseDxf:
    def test_returns_primitives_and_annotations_tuple(self, small_dxf):
        result = parse_dxf(small_dxf)
        assert isinstance(result, tuple) and len(result) == 2
        primitives, annotations = result
        assert len(primitives) == 4
        assert len(annotations) == 1

    def test_text_routed_to_annotations_not_primitives(self, small_dxf):
        primitives, annotations = parse_dxf(small_dxf)
        # primitives 中无 TEXT 实体
        assert all(p.entity_type != "TEXT" for p in primitives)
        # annotations 中是 TEXT
        assert annotations[0].entity_type == "TEXT"
        assert annotations[0].text_content == "基站设备"

    def test_handles_nonempty_and_unique(self, small_dxf):
        primitives, annotations = parse_dxf(small_dxf)
        handles = [p.handle for p in primitives] + [a.handle for a in annotations]
        assert all(h for h in handles)  # 全非空
        assert len(handles) == len(set(handles))  # 唯一

    def test_point_geometry_is_point(self, small_dxf):
        primitives, _ = parse_dxf(small_dxf)
        points = [p for p in primitives if p.entity_type == "POINT"]
        assert len(points) == 2
        assert all(p.geometry.geom_type == "Point" for p in points)

    def test_closed_lwpolyline_kept_as_linestring(self, small_dxf):
        """闭合 LWPOLYLINE 保守策略：LineString + is_closed=True，不转 Polygon [STD-07]"""
        primitives, _ = parse_dxf(small_dxf)
        znro = [p for p in primitives if p.layer == "ZNRO"]
        assert len(znro) == 1
        assert znro[0].is_closed is True
        assert znro[0].geometry.geom_type == "LineString"

    def test_open_lwpolyline_is_linestring_not_closed(self, small_dxf):
        primitives, _ = parse_dxf(small_dxf)
        cable = [p for p in primitives if p.layer == "CABLE"]
        assert len(cable) == 1
        assert cable[0].is_closed is False
        assert cable[0].geometry.geom_type == "LineString"

    def test_chinese_layer_name_preserved(self, small_dxf):
        """中文图层名（基站）原样保留，供 n:1 模糊映射"""
        primitives, _ = parse_dxf(small_dxf)
        zh = [p for p in primitives if p.layer == "基站"]
        assert len(zh) == 1

    def test_source_file_traceability(self, small_dxf):
        primitives, _ = parse_dxf(small_dxf)
        assert all(p.source_file for p in primitives)
        assert small_dxf in primitives[0].source_file or primitives[0].source_file.endswith("small.dxf")

    def test_closed_polyline_has_orientation(self, small_dxf):
        """线类图元提取方向角 [STD-08]（闭合矩形首两段方向）"""
        primitives, _ = parse_dxf(small_dxf)
        lines = [p for p in primitives if p.geometry.geom_type == "LineString"]
        assert all(p.orientation is not None for p in lines)


class TestParseCad:
    def test_parse_cad_dxf_equivalent_to_parse_dxf(self, small_dxf):
        """parse_cad 对 .dxf 直接调 parse_dxf，结果一致"""
        prims_cad, annos_cad = parse_cad(small_dxf)
        prims_dxf, annos_dxf = parse_dxf(small_dxf)
        assert len(prims_cad) == len(prims_dxf)
        assert len(annos_cad) == len(annos_dxf)

    def test_parse_cad_nonexistent_raises(self):
        from cad2gis.exceptions import CAD2GISError
        with pytest.raises(CAD2GISError):
            parse_cad("nonexistent_file.dxf")


class TestEntityInventory:
    """CAD 输入审计:全图元类型计数 + 未支持清单(移植自队友 entity_inventory)"""

    def test_stats_none_by_default(self, small_dxf):
        """不传 stats 时行为不变(向后兼容)"""
        prims, annos = parse_dxf(small_dxf)
        assert len(prims) == 4 and len(annos) == 1

    def test_entity_counts_all_types(self, small_dxf):
        stats = {}
        parse_dxf(small_dxf, stats=stats)
        all_counts = stats["entity_counts"]
        # small_dxf: 2 POINT + 2 LWPOLYLINE + 1 TEXT
        assert all_counts.get("POINT") == 2
        assert all_counts.get("LWPOLYLINE") == 2
        assert all_counts.get("TEXT") == 1
        assert sum(all_counts.values()) == 5

    def test_unsupported_empty_when_all_supported(self, small_dxf):
        """small_dxf 全是支持类型,unsupported 应为空"""
        stats = {}
        parse_dxf(small_dxf, stats=stats)
        assert stats["unsupported_entity_counts"] == {}

    def test_unsupported_collected_for_unknown_type(self, tmp_path):
        """含不支持图元(RAY)时,unsupported 计数"""
        import ezdxf
        path = tmp_path / "with_unsup.dxf"
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        msp.add_point((100, 200), dxfattribs={"layer": "IMB"})  # 支持
        msp.add_ray((0, 0), (1, 0))  # RAY 不在白名单 → UNKNOWN
        doc.saveas(str(path))
        stats = {}
        prims, _ = parse_dxf(str(path), stats=stats)
        assert len(prims) == 1  # 只 POINT 进 primitives
        assert stats["entity_counts"].get("RAY") == 1
        assert stats["unsupported_entity_counts"].get("RAY") == 1

    def test_parse_cad_passes_stats_through(self, small_dxf):
        """parse_cad 透传 stats 到 parse_dxf"""
        stats = {}
        parse_cad(small_dxf, stats=stats)
        assert "entity_counts" in stats
        assert stats["entity_counts"].get("POINT") == 2


class TestRouteByGeometry:
    """route_by_geometry 四路路由 [STD-05] —— 通过 parse_dxf 输出间接验证"""

    def test_route_text_to_annotation(self, small_dxf):
        _, annotations = parse_dxf(small_dxf)
        # TEXT 进入 annotations 即说明路由为 ANNOTATION
        assert len(annotations) == 1
