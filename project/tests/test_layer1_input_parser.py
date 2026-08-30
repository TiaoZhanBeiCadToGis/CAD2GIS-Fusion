# -*- coding: utf-8 -*-
"""test_layer1_input_parser.py — DXF 解析层

样例输入：conftest.small_dxf（5 实体：2 POINT + 2 LWPOLYLINE + 1 TEXT）
期望输出：parse_dxf → (4 primitives, 1 annotation)
  - TEXT 单独分流到 annotations，不进 primitives [STD-05]
  - 闭合 LWPOLYLINE 保守存为 LineString + is_closed=True（不直接转 Polygon）[STD-07]
  - Handle 非空、source_file 溯源 [STD-01][STD-04]
"""

import shutil

import pytest

from cad2gis.input_parser import parse_dxf, parse_cad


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

    def test_dwg_conversion_preserves_original_source_file(
        self, small_dxf, tmp_path, monkeypatch
    ):
        """Temporary DXF is a read transport, not the source evidence [STD-04]."""
        from cad2gis import input_parser

        original_dwg = tmp_path / "source.dwg"
        original_dwg.write_bytes(b"placeholder")
        converted_dir = tmp_path / "converted"
        converted_dir.mkdir()
        converted_dxf = converted_dir / "source.dxf"
        shutil.copy2(small_dxf, converted_dxf)
        monkeypatch.setattr(
            input_parser, "dwg_to_dxf", lambda *args, **kwargs: str(converted_dxf)
        )

        primitives, annotations = input_parser.parse_cad(str(original_dwg))

        expected = str(original_dwg.resolve())
        assert primitives and annotations
        assert {item.source_file for item in primitives + annotations} == {expected}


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

    def test_stats_includes_crs_detection(self, small_dxf):
        """parse_dxf 把坐标系检测结果塞进 stats['crs_detection']"""
        stats = {}
        parse_dxf(small_dxf, stats=stats)
        assert "crs_detection" in stats
        det = stats["crs_detection"]
        # small_dxf 坐标 50万/300万量级 → 投影米
        assert det["coord_type"] == "projected_meters"
        assert det["unit"] == "meters"
        assert det["candidate_epsg"]  # UTM 候选非空

    def test_crs_detection_failure_does_not_break_parse(self, tmp_path, monkeypatch):
        """detect_crs 异常时 parse_dxf 不崩,stats 不含 crs_detection key"""
        import ezdxf
        path = tmp_path / "t.dxf"
        doc = ezdxf.new()
        doc.modelspace().add_point((100, 200), dxfattribs={"layer": "IMB"})
        doc.saveas(str(path))

        def _boom(doc):
            raise RuntimeError("boom")
        monkeypatch.setattr("cad2gis.utils.detect_crs", _boom)
        stats = {}
        prims, _ = parse_dxf(str(path), stats=stats)  # 不抛
        assert len(prims) == 1
        assert "crs_detection" not in stats  # 失败时不写 key


class TestFaceEntities:
    """3DFACE/SOLID/TRACE 面图元 → 闭合 LineString(保守策略 [STD-07])
    移植自队友 reader.py:_face_polygon,改写为 LineString 而非 Polygon。"""

    @staticmethod
    def _dxf_with_face(face_kind: str, tmp_path):
        """造含一个面图元 + 一个 POINT 的 DXF。face_kind: '3DFACE'/'SOLID'/'TRACE'"""
        import ezdxf
        path = tmp_path / f"face_{face_kind}.dxf"
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        msp.add_point((100, 200), dxfattribs={"layer": "IMB"})
        add = getattr(msp, {"3DFACE": "add_3dface",
                            "SOLID": "add_solid",
                            "TRACE": "add_trace"}[face_kind])
        add([(0, 0), (10, 0), (10, 10), (0, 10)], dxfattribs={"layer": "FACE"})
        doc.saveas(str(path))
        return path

    @pytest.mark.parametrize("face_kind", ["3DFACE", "SOLID", "TRACE"])
    def test_face_routed_to_primitive_not_unsupported(self, face_kind, tmp_path):
        """面图元进 primitives,不进 unsupported 清单(移植前会被丢弃)"""
        path = self._dxf_with_face(face_kind, tmp_path)
        stats = {}
        prims, _ = parse_dxf(str(path), stats=stats)
        # 1 POINT + 1 面 = 2
        assert len(prims) == 2
        # entity_counts 计到面图元
        assert stats["entity_counts"].get(face_kind) == 1
        # unsupported 不含面图元
        assert face_kind not in stats.get("unsupported_entity_counts", {})

    @pytest.mark.parametrize("face_kind", ["3DFACE", "SOLID", "TRACE"])
    def test_face_kept_as_closed_linestring(self, face_kind, tmp_path):
        """面图元保守存为 LineString + is_closed=True(不转 Polygon)[STD-07]"""
        path = self._dxf_with_face(face_kind, tmp_path)
        prims, _ = parse_dxf(str(path))
        face = [p for p in prims if p.entity_type == face_kind]
        assert len(face) == 1
        assert face[0].geometry.geom_type == "LineString"
        assert face[0].is_closed is True
        # 顶点 ≥ 3(矩形四顶点,去首尾重复后至少 3)
        assert len(face[0].geometry.coords) >= 3

    def test_face_preserves_original_type_name(self, tmp_path):
        """entity_type 保留原始 3DFACE(审计可见是面图元)"""
        path = self._dxf_with_face("3DFACE", tmp_path)
        prims, _ = parse_dxf(str(path))
        assert any(p.entity_type == "3DFACE" for p in prims)

    def test_face_has_orientation(self, tmp_path):
        """面图元提取方向角 [STD-08]"""
        path = self._dxf_with_face("3DFACE", tmp_path)
        prims, _ = parse_dxf(str(path))
        face = [p for p in prims if p.entity_type == "3DFACE"][0]
        assert face.orientation is not None

    def test_degenerate_face_falls_back_to_point(self, tmp_path):
        """退化面图元(顶点<2)落 Point,不抛错"""
        import ezdxf
        path = tmp_path / "degenerate.dxf"
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        # 单点面(vtx0 有值,其余重复)→ 去重后 1 点
        msp.add_3dface([(5, 5), (5, 5), (5, 5), (5, 5)], dxfattribs={"layer": "DEGEN"})
        doc.saveas(str(path))
        prims, _ = parse_dxf(str(path))
        degen = [p for p in prims if p.entity_type == "3DFACE"]
        assert len(degen) == 1
        assert degen[0].geometry.geom_type == "Point"


class TestRouteByGeometry:
    """route_by_geometry 四路路由 [STD-05] —— 通过 parse_dxf 输出间接验证"""

    def test_route_text_to_annotation(self, small_dxf):
        _, annotations = parse_dxf(small_dxf)
        # TEXT 进入 annotations 即说明路由为 ANNOTATION
        assert len(annotations) == 1


# ── 方案3: extract_instance_code 两阶段提取 ──

class TestExtractInstanceCode:
    """extract_instance_code:白名单前缀 → CODE值模式兜底"""

    def test_whitelist_pbo_matches(self):
        """白名单前缀 PBO242 命中"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("PBO242") == "PBO242"

    def test_whitelist_pb0_matches(self):
        """白名单前缀 PB01-1 命中(PB0 在白名单)"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("PB01-1") == "PB01-1"

    def test_whitelist_full_qualified_code(self):
        """白名单前缀处理完整码 JAD-MAR-BAT-0001"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("JAD-MAR-BAT-0001") == "JAD-MAR-BAT-0001"

    def test_fallback_pb_code(self):
        """PB 不在白名单,兜底 CODE值模式匹配 PB242"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("PB242") == "PB242"

    def test_fallback_pb_variant(self):
        """PB241 兜底匹配"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("PB241") == "PB241"

    def test_fallback_odf_code(self):
        """ODF01 兜底匹配(ODF 不在白名单)"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("ODF01") == "ODF01"

    def test_fallback_bj_code(self):
        """BJ01 兜底匹配(BJ 不在白名单,2字母+2数字)"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("BJ01") == "BJ01"

    def test_short_string_rejected(self):
        """长度<4 拒绝(如 'A1'=2),4字合法码(如 BJ01)接受"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("A1") is None
        assert extract_instance_code("AB1") is None  # 只有1个数字

    def test_distribution_false_positive_rejected(self):
        """Distribution-1 假码拒绝(单数字不满足双数字要求)"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("Distribution-1") is None

    def test_english_word_rejected(self):
        """纯英文单词拒绝(无后续数字)"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("OUTPUT") is None

    def test_capacity_string_rejected(self):
        """容量串 12C/24C 拒绝(数字在字母前)"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("12C") is None
        assert extract_instance_code("24C") is None

    def test_empty_and_none(self):
        """空串/None 安全返回 None"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("") is None
        assert extract_instance_code("   ") is None

    def test_non_code_value_rejected(self):
        """非编码值 IN F0 / OUT 拒绝"""
        from cad2gis.utils import extract_instance_code
        assert extract_instance_code("IN F0") is None
        assert extract_instance_code("OUT") is None
