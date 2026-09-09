# -*- coding: utf-8 -*-
"""test_layer2_preprocessor.py — 预处理层

样例输入：工厂造的 CADPrimitive（精确控制 5 类问题 + 闭合转面 + 断线）
期望输出：preprocess → (cleaned, PrecheckReport)；子函数各自验证
  - fix_closed_polyline：关键词命中 OR 面积>阈值 → 转 Polygon [STD-07]
  - precheck_quality：5 类问题（empty/not_closed/self_intersecting/duplicate/dangling）
  - remove_duplicates：Handle 去重
  - merge_broken_lines：首尾相接同图层 → 合并
  - reproject：EPSG:4547→4326 坐标转换；do_reproject=False 保留源坐标（决策#11）
"""

from shapely.geometry import LineString, Point, Polygon

from cad2gis.models import CADPrimitive, GISFeature, PrecheckReport
from cad2gis.preprocessor import (
    _filter_legend_elements,
    _mark_profile_layout_elements,
    _mark_profile_layout_tables,
    _mark_table_like_elements,
    create_hole_polygon,
    fix_closed_polyline,
    merge_broken_lines,
    precheck_quality,
    preprocess,
    remove_duplicates,
    reproject,
    reproject_geometries,
)


# ── preprocess 主入口 ───────────────────────────────

class TestPreprocess:
    def test_returns_cleaned_and_report(self, small_dxf, app_config):
        from cad2gis.input_parser import parse_dxf
        prims, _ = parse_dxf(small_dxf)
        cleaned, report = preprocess(prims, source_file=small_dxf,
                                     do_reproject=False)
        assert isinstance(report, PrecheckReport)
        assert len(cleaned) >= 1
        assert report.total_entities == len(prims)

    def test_do_reproject_false_keeps_source_coords(self, small_dxf):
        """do_reproject=False → 坐标保持源投影（50万,300万量级），不转 WGS84"""
        from cad2gis.input_parser import parse_dxf
        prims, _ = parse_dxf(small_dxf)
        cleaned, _ = preprocess(prims, do_reproject=False)
        # IMB POINT 原坐标 (500100, 3000100)，未转换应保留
        pts = [p for p in cleaned if p.geometry.geom_type == "Point"]
        xs = [p.geometry.x for p in pts]
        assert any(x > 400000 for x in xs)  # 仍是投影坐标

    def test_do_reproject_true_converts_to_wgs84(self, small_dxf):
        from cad2gis.input_parser import parse_dxf
        prims, _ = parse_dxf(small_dxf)
        cleaned, _ = preprocess(prims, source_epsg=4547, target_epsg=4326,
                                do_reproject=True)
        pts = [p for p in cleaned if p.geometry.geom_type == "Point"]
        xs = [p.geometry.x for p in pts]
        # WGS84 经度量级 ~114，不再是 50万
        assert any(113 < x < 115 for x in xs)


# ── fix_closed_polyline [STD-07] ────────────────────

class TestFixClosedPolyline:
    def _closed_rect(self, make_line, layer, x0, y0, w, h):
        return make_line("h1", layer, [(x0, y0), (x0 + w, y0),
                                        (x0 + w, y0 + h), (x0, y0 + h)],
                         closed=True)

    def test_keyword_hit_converts_to_polygon(self, make_line):
        """图层名含'建筑'关键词 → 转 Polygon"""
        prim = self._closed_rect(make_line, "建筑物", 0, 0, 10, 10)
        out = fix_closed_polyline(prim, layer_keywords=["建筑"])
        assert out.geometry.geom_type == "Polygon"

    def test_area_over_threshold_converts_without_keyword(self, make_line):
        """无关键词命中但面积>阈值 → 转 Polygon"""
        prim = self._closed_rect(make_line, "CABLE", 0, 0, 10, 10)  # area=100>50
        out = fix_closed_polyline(prim, layer_keywords=["建筑"], area_threshold=50.0)
        assert out.geometry.geom_type == "Polygon"

    def test_small_area_no_keyword_keeps_linestring(self, make_line):
        """无关键词且面积<阈值 → 保持 LineString（保守策略）"""
        prim = self._closed_rect(make_line, "CABLE", 0, 0, 3, 3)  # area=9<50
        out = fix_closed_polyline(prim, layer_keywords=["建筑"], area_threshold=50.0)
        assert out.geometry.geom_type == "LineString"

    def test_not_closed_unchanged(self, make_line):
        prim = make_line("h1", "建筑", [(0, 0), (10, 10)], closed=False)
        out = fix_closed_polyline(prim, layer_keywords=["建筑"])
        assert out.geometry.geom_type == "LineString"


# ── precheck_quality 5 类问题 ───────────────────────

class TestPrecheckQuality:
    def test_detects_empty(self):
        prim = CADPrimitive(handle="h1", entity_type="POINT", layer="0",
                            geometry=None)
        report = precheck_quality([prim])
        types = report.by_type()
        assert "empty" in types

    def test_detects_not_closed(self, make_line):
        """is_closed=True 但首尾不重合 → not_closed"""
        prim = make_line("h1", "X", [(0, 0), (10, 10)], closed=True)
        report = precheck_quality([prim])
        assert "not_closed" in report.by_type()

    def test_detects_self_intersecting(self):
        """8 字形自交线 → self_intersecting"""
        prim = CADPrimitive(handle="h1", entity_type="LWPOLYLINE", layer="X",
                            geometry=LineString([(0, 0), (10, 10), (10, 0), (0, 10)]))
        report = precheck_quality([prim])
        assert "self_intersecting" in report.by_type()

    def test_detects_duplicate(self, make_point):
        a = make_point("dup", "X", 1, 1)
        b = make_point("dup", "X", 2, 2)
        report = precheck_quality([a, b])
        assert "duplicate" in report.by_type()

    def test_detects_dangling(self, make_line):
        """单条孤立线两端点无邻接 → dangling"""
        prim = make_line("h1", "X", [(0, 0), (10, 0)])
        report = precheck_quality([prim])
        assert "dangling" in report.by_type()

    def test_no_dangling_in_closed_loop(self, make_line):
        """三段成环（每个端点出现2次）→ 无 dangling

        dangling 检测端点出现次数==1；闭合环端点各2次，不报。
        """
        a = make_line("h1", "X", [(0, 0), (5, 0)])
        b = make_line("h2", "X", [(5, 0), (5, 5)])
        c = make_line("h3", "X", [(5, 5), (0, 0)])
        report = precheck_quality([a, b, c])
        assert "dangling" not in report.by_type()


# ── remove_duplicates ───────────────────────────────

class TestRemoveDuplicates:
    def test_dedup_by_handle(self, make_point):
        a = make_point("h1", "X", 1, 1)
        b = make_point("h1", "X", 2, 2)  # 同 handle
        c = make_point("h2", "X", 3, 3)
        out = remove_duplicates([a, b, c])
        assert len(out) == 2
        assert {p.handle for p in out} == {"h1", "h2"}

    def test_keeps_empty_handle(self, make_point):
        a = CADPrimitive(handle="", entity_type="POINT", layer="X",
                         geometry=Point(1, 1))
        b = CADPrimitive(handle="", entity_type="POINT", layer="X",
                         geometry=Point(2, 2))
        out = remove_duplicates([a, b])
        assert len(out) == 2  # 空 handle 全保留


# ── merge_broken_lines ───────────────────────────────

class TestMergeBrokenLines:
    def test_merges_connected_segments(self, make_line):
        """两段首尾精确相接同图层 → 合并成 1 条"""
        a = make_line("h1", "CABLE", [(0, 0), (5, 0)])
        b = make_line("h2", "CABLE", [(5, 0), (10, 0)])
        out = merge_broken_lines([a, b], tolerance=0.01)
        assert len(out) == 1
        assert out[0].geometry.geom_type == "LineString"

    def test_tolerance_zero_is_noop(self, make_line):
        a = make_line("h1", "CABLE", [(0, 0), (5, 0)])
        b = make_line("h2", "CABLE", [(5, 0), (10, 0)])
        out = merge_broken_lines([a, b], tolerance=0)
        assert len(out) == 2  # 不合并


# ── create_hole_polygon [STD-17] ────────────────────

class TestCreateHolePolygon:
    def test_polygon_with_hole(self):
        shell = [(0, 0), (10, 0), (10, 10), (0, 10)]
        hole = [(3, 3), (7, 3), (7, 7), (3, 7)]
        poly = create_hole_polygon(shell, [hole])
        assert poly.geom_type == "Polygon"
        assert len(poly.interiors) == 1
        assert poly.area < 100  # 100 - 16 = 84

    def test_no_holes_returns_shell(self):
        shell = [(0, 0), (10, 0), (10, 10), (0, 10)]
        poly = create_hole_polygon(shell, [])
        assert poly.geom_type == "Polygon"
        assert len(poly.interiors) == 0
        assert poly.area == 100


# ── reproject [STD-16] ───────────────────────────────

class TestReproject:
    def test_4547_to_4326(self, make_point):
        prim = make_point("h1", "X", 500000, 3000000)
        out = reproject([prim], 4547, 4326)
        # CGCS2000 3度带中央经线114° → 经度~114，纬度~27
        assert 113 < out[0].geometry.x < 115
        assert 26 < out[0].geometry.y < 28

    def test_same_epsg_noop(self, make_point):
        prim = make_point("h1", "X", 500000, 3000000)
        out = reproject([prim], 4547, 4547)
        assert out[0].geometry.x == 500000

    def test_target_none_noop(self, make_point):
        prim = make_point("h1", "X", 500000, 3000000)
        out = reproject([prim], 4547, None)
        assert out[0].geometry.x == 500000

    def test_geometries_works_on_gisfeature(self):
        """通用版 reproject_geometries 对 GISFeature 也改 geometry（决策#15 修复点）"""
        feat = GISFeature(handle="h1", feature_type="x", standard_code="1",
                          geometry=Point(500000, 3000000))
        reproject_geometries([feat], 4547, 4326)
        assert 113 < feat.geometry.x < 115  # 原地转换生效


# ── 图例符号过滤 ───────────────────────────────

# 任意测试图例区；生产代码由图例识别器提供坐标，不保存图纸坐标。
_TEST_LEGEND_BBOX = (617888, 3706850, 617906, 3706910)


class TestFilterLegend:
    """图例区符号过滤：空间位置 + 长度阈值"""

    def test_point_in_legend_bbox_filtered(self, make_point):
        """bbox 内的点 → 被过滤"""
        prim = make_point("h1", "MICRO CABLE 48FO",
                          617890, 3706880)  # 图例区中心
        kept, n = _filter_legend_elements([prim], _TEST_LEGEND_BBOX)
        assert len(kept) == 0
        assert n == 1

    def test_point_outside_legend_bbox_kept(self, make_point):
        """bbox 外的点 → 保留"""
        prim = make_point("h1", "MICRO CABLE 48FO",
                          620000, 3700000)  # 远离图例区
        kept, n = _filter_legend_elements([prim], _TEST_LEGEND_BBOX)
        assert len(kept) == 1
        assert n == 0
        assert kept[0].handle == "h1"

    def test_short_line_in_legend_bbox_filtered(self, make_line):
        """bbox 内长度 < 2m 的线 → 被过滤（图例线 1.41m）"""
        # 1.41m 短线在 bbox 内
        prim = make_line("h1", "MICRO CABLE 48FO",
                         [(617890, 3706880), (617891, 3706881)])
        kept, n = _filter_legend_elements([prim], _TEST_LEGEND_BBOX)
        assert len(kept) == 0
        assert n == 1

    def test_zero_length_micro_cable_outside_bbox_filtered(self, make_line):
        """已复核图例退化线即使落在旧 bbox 外，也不能进入 CABLE。"""
        prim = make_line(
            "10070747_m29", "MICRO CABLE 48FO",
            [(617989.84, 3706895.93), (617989.84, 3706895.93)],
        )
        kept, n = _filter_legend_elements([prim], _TEST_LEGEND_BBOX)
        assert kept == []
        assert n == 1

    def test_very_short_micro_cable_outside_bbox_filtered(self, make_line):
        """GIS 复核的 0.025m 图例光缆样本不依赖硬编码 bbox。"""
        prim = make_line(
            "10070747_m27", "MICRO CABLE 48FO",
            [(617989.84, 3706895.92), (617989.865, 3706895.92)],
        )
        kept, n = _filter_legend_elements([prim], _TEST_LEGEND_BBOX)
        assert kept == []
        assert n == 1

    def test_normal_micro_cable_outside_bbox_kept(self, make_line):
        """18m 正常 MICRO CABLE 不得被超短图例规则误伤。"""
        prim = make_line("real", "MICRO CABLE 48FO", [(0, 0), (18, 0)])
        kept, n = _filter_legend_elements([prim], _TEST_LEGEND_BBOX)
        assert [item.handle for item in kept] == ["real"]
        assert n == 0

    def test_short_non_cable_line_outside_bbox_kept(self, make_line):
        """无 bbox 规则只适用于光缆族图层，不全局删除真实短线。"""
        prim = make_line("support", "SLING WIRE", [(0, 0), (0.5, 0)])
        kept, n = _filter_legend_elements([prim], _TEST_LEGEND_BBOX)
        assert [item.handle for item in kept] == ["support"]
        assert n == 0

    def test_long_line_in_legend_bbox_kept(self, make_line):
        """bbox 内长度 >= 2m 的线 → 保留（真实缆段可能穿过图例区）"""
        # 100m 长线穿过 bbox
        prim = make_line("h1", "CABLE",
                         [(617890, 3706880), (617990, 3706880)])
        kept, n = _filter_legend_elements([prim], _TEST_LEGEND_BBOX)
        assert len(kept) == 1
        assert n == 0
        assert kept[0].handle == "h1"

    def test_keep_legend_preserves_all(self, make_point, make_line):
        """keep_legend=True → 全部保留"""
        p1 = make_point("p1", "FDT", 617890, 3706880)  # 图例区内
        p2 = make_point("p2", "FDT", 620000, 3700000)  # 图例区外
        l1 = make_line("l1", "CABLE",
                       [(617890, 3706880), (617891, 3706881)])  # 图例短线
        l2 = make_line("l2", "CABLE",
                       [(617890, 3706880), (617990, 3706880)])  # 长线
        kept, n = _filter_legend_elements(
            [p1, p2, l1, l2], _TEST_LEGEND_BBOX, keep_legend=True,
        )
        assert len(kept) == 4
        assert n == 0
        assert p1.block_attrs["layout_role"] == "LEGEND"
        assert l1.block_attrs["layout_role"] == "LEGEND"
        assert "layout_role" not in p2.block_attrs
        assert "layout_role" not in l2.block_attrs

    def test_polygon_in_bbox_kept(self, make_point):
        """Polygon 即使 centroid 在 bbox 内也保留（可能是建筑轮廓）"""
        from cad2gis.models import CADPrimitive as CP
        from shapely.geometry import Polygon
        prim = CP(handle="h1", layer="0",
                  geometry=Polygon([
                      (617890, 3706880), (617895, 3706880),
                      (617895, 3706885), (617890, 3706885),
                  ]),
                  entity_type="HATCH", source_file="test.dxf")
        kept, n = _filter_legend_elements([prim], _TEST_LEGEND_BBOX)
        assert len(kept) == 1
        assert n == 0

    def test_mixed_batch_stats(self, make_point, make_line):
        """混合输入 → legend_filtered 计数正确"""
        prims = [
            make_point("p1", "FDT", 617890, 3706880),   # 图例 → 过滤
            make_point("p2", "FDT", 620000, 3700000),   # 正常 → 保留
            make_line("l1", "CABLE",
                      [(617890, 3706880), (617891, 3706881)]),  # 图例 → 过滤
            make_line("l2", "CABLE",
                      [(617890, 3706880), (617990, 3706880)]),  # 长线 → 保留
            make_point("p3", "OLT", 617899, 3706890),    # 图例 → 过滤
        ]
        kept, n = _filter_legend_elements(prims, _TEST_LEGEND_BBOX)
        assert len(kept) == 2
        assert n == 3
        handles = {p.handle for p in kept}
        assert handles == {"p2", "l2"}

    def test_preprocess_integration(self, small_dxf):
        """preprocess() 默认过滤图例（集成测试：small_dxf 无图例区，不应误杀）"""
        from cad2gis.input_parser import parse_dxf
        prims, _ = parse_dxf(small_dxf)
        cleaned, report = preprocess(prims, do_reproject=False)
        assert len(cleaned) >= 1
        assert report.legend_filtered == 0  # small_dxf 不在 AGA bbox 内

    def test_preprocess_keep_legend_flag(self, small_dxf):
        """preprocess(keep_legend=True) 不触发过滤"""
        from cad2gis.input_parser import parse_dxf
        prims, _ = parse_dxf(small_dxf)
        cleaned, report = preprocess(prims, do_reproject=False,
                                     keep_legend=True)
        assert len(cleaned) >= 1
        assert report.legend_filtered == 0

    def test_preprocess_filters_detector_bbox_at_unseen_coordinates(self, make_point):
        """预处理只消费检测结果，不依赖某张样图的固定坐标。"""
        prim = make_point("new-drawing-symbol", "UNKNOWN-SYMBOL", 912345, 123456)

        cleaned, report = preprocess(
            [prim], do_reproject=False,
            legend_bboxes=[(912340, 123450, 912350, 123460)],
        )

        assert cleaned == []
        assert report.legend_filtered == 1


class TestTableLayoutDetection:
    def test_dense_bom_grid_is_marked_as_layout(self):
        prims = []
        handle = 0
        # 3×3 正交网格：短线单独看像 BOM 箱体边，但整体是表格。
        for y in range(4):
            handle += 1
            prims.append(CADPrimitive(
                handle=f"h{handle}", entity_type="LINE", layer="BOM",
                geometry=LineString([(0, y), (3, y)]),
            ))
        for x in range(4):
            handle += 1
            prims.append(CADPrimitive(
                handle=f"h{handle}", entity_type="LINE", layer="BOM",
                geometry=LineString([(x, 0), (x, 3)]),
            ))
        assert _mark_table_like_elements(prims) == len(prims)
        assert all(p.block_attrs.get("layout_role") == "TABLE" for p in prims)

    def test_isolated_bom_short_line_is_not_marked(self):
        prim = CADPrimitive(
            handle="h1", entity_type="LINE", layer="BOM",
            geometry=LineString([(0, 0), (1, 0)]),
        )
        assert _mark_table_like_elements([prim]) == 0
        assert "layout_role" not in prim.block_attrs


class TestProfileLayoutDetection:
    def test_keep_legend_retains_fat_info_as_evidence_only(self):
        physical = CADPrimitive(
            handle="12DE0", entity_type="INSERT", layer="FAT DWG",
            geometry=Point(10, 20), block_attrs={"CODE": "DMPH-1.010.A09"},
        )
        info = CADPrimitive(
            handle="13482", entity_type="INSERT", layer="FAT INFO",
            geometry=Point(100, 200), block_attrs={"CODE": "DMPH-1.010.A09"},
        )
        prims = [physical, info]
        assert _mark_profile_layout_elements(
            prims, profile="indonesia", detail_layout_layers=["FAT INFO"],
            keep_legend=True,
        ) == 1
        assert prims == [physical, info]
        assert "layout_role" not in physical.block_attrs
        assert info.block_attrs["layout_role"] == "DETAIL_LAYOUT"
        assert info.block_attrs["CODE"] == physical.block_attrs["CODE"]
        assert physical.block_attrs["drawing_profile"] == "indonesia"

    def test_indonesia_detail_layers_are_evidence_not_business(self):
        prims = [
            CADPrimitive(
                handle="structure", entity_type="LINE", layer="FDT STRUCTURE",
                geometry=LineString([(0, 0), (1, 0)]),
            ),
            CADPrimitive(
                handle="line_polygon", entity_type="LWPOLYLINE", layer="Line",
                geometry=Polygon(
                    [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]
                ),
            ),
        ]
        assert _mark_profile_layout_elements(
            prims,
            profile="indonesia",
            detail_layout_layers=["FDT STRUCTURE"],
            polygon_layout_layers=["Line"],
        ) == 2
        assert all(
            prim.block_attrs.get("layout_role") == "DETAIL_LAYOUT"
            for prim in prims
        )

    def test_configured_detail_layers_do_not_depend_on_profile_name(self):
        prim = CADPrimitive(
            handle="structure", entity_type="LINE", layer="FDT STRUCTURE",
            geometry=LineString([(0, 0), (1, 0)]),
        )
        assert _mark_profile_layout_elements(
            [prim], profile="morocco", detail_layout_layers=["FDT STRUCTURE"]
        ) == 1
        assert prim.block_attrs["layout_role"] == "DETAIL_LAYOUT"

    def test_exploded_grid_requires_explicit_capability_authorization(self):
        prims = [
            CADPrimitive(
                handle=f"h-{index}", entity_type="LINE", layer="0",
                geometry=LineString(coords),
            )
            for index, coords in enumerate((
                [(0, 0), (10, 0)], [(0, 5), (10, 5)],
                [(0, 10), (10, 10)], [(0, 0), (0, 10)],
                [(5, 0), (5, 10)], [(10, 0), (10, 10)],
                [(2, 0), (2, 10)], [(8, 0), (8, 10)],
            ))
        ]

        assert _mark_profile_layout_tables(prims, {}) == 0
        assert _mark_profile_layout_tables(
            prims,
            {
                "authorized": True,
                "source_layers": ["0"],
                "minimum_candidates": 8,
                "fallback_all_source_lines": True,
                "rule_id": "synthetic_grid",
            },
        ) == 8
        assert all(item.block_attrs["layout_role"] == "TABLE" for item in prims)

    def test_indonesia_boundary_fat_is_layout_evidence(self):
        prim = CADPrimitive(
            handle="boundary-fat", entity_type="LINE", layer="BOUNDARY FAT",
            geometry=LineString([(0, 0), (1, 0)]),
        )
        assert _mark_profile_layout_elements(
            [prim], profile="indonesia", detail_layout_layers=["BOUNDARY FAT"]
        ) == 1
        assert prim.block_attrs.get("layout_role") == "DETAIL_LAYOUT"
