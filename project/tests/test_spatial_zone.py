# -*- coding: utf-8 -*-
"""test_spatial_zone.py — CAD 图纸区域自动检测 [STD-32]

验证：
  - spatial_dbscan：STRtree + 并查集 DBSCAN（不引入 sklearn），簇分离/噪声
  - main_canvas / compute_eps：主区画布排除离群点、eps 三种模式
  - extract_features / classify_cluster：9 特征 + 决策树各角色
  - detect_spatial_zones：顶层聚类+分类+写 layout_role（图例标记/单簇跳过/物理不动）
"""

from shapely.geometry import LineString, Point, Polygon

from cad2gis.models import CADPrimitive
from cad2gis.spatial_zone import (
    LEGEND,
    PHYSICAL,
    SCHEMATIC_ZONE,
    TABLE,
    ClusterFeatures,
    classify_cluster,
    compute_eps,
    detect_spatial_zones,
    extract_features,
    main_canvas,
    spatial_dbscan,
)


def _mk(handle, geom, layer="X", etype="LINE"):
    return CADPrimitive(handle=handle, entity_type=etype, layer=layer, geometry=geom)


def _line(h, x0, y0, x1, y1, layer="X"):
    return _mk(h, LineString([(x0, y0), (x1, y1)]), layer=layer)


# ── DBSCAN ───────────────────────────────────────────────

class TestSpatialDbscan:
    def test_two_clusters_separated_by_gap(self):
        """两组密集点，间隙 > eps → 2 簇"""
        a = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)]
        b = [(100.0, 100.0), (101.0, 100.0), (100.0, 101.0), (101.0, 101.0)]
        labels, groups = spatial_dbscan(a + b, eps=2.0, min_samples=2)
        assert len(groups) == 2
        roots = set(labels.values())
        assert len(roots) == 2

    def test_gap_less_than_eps_merges(self):
        """间隙 < eps → 1 簇"""
        a = [(0.0, 0.0), (1.0, 0.0)]
        b = [(3.0, 0.0), (4.0, 0.0)]
        labels, groups = spatial_dbscan(a + b, eps=5.0, min_samples=2)
        assert len(groups) == 1

    def test_noise_small_clusters(self):
        """孤立点（簇大小 < min_samples）视为噪声"""
        pts = [(0.0, 0.0), (10.0, 10.0), (20.0, 20.0), (30.0, 30.0)]
        labels, groups = spatial_dbscan(pts, eps=1.0, min_samples=3)
        # 每个点自成簇，但都 < min_samples → 无 >=3 的簇
        assert all(len(m) < 3 for m in groups.values())

    def test_empty(self):
        labels, groups = spatial_dbscan([], eps=1.0)
        assert labels == {} and groups == {}


# ── 主区画布 / eps ───────────────────────────────────────

class TestCanvasAndEps:
    def test_main_canvas_excludes_outliers(self):
        """大量主区点 + 少数远端离群点 → p5-p95 排除离群点"""
        pts = [(500.0 + i, 500.0 + i) for i in range(100)]
        pts += [(100000.0, 100000.0), (200000.0, 200000.0)]
        c = main_canvas(pts)
        assert c["w"] < 1000      # 主区宽度，非 20 万
        assert c["h"] < 1000

    def test_small_points_no_trim(self):
        pts = [(0.0, 0.0), (10.0, 0.0), (0.0, 10.0)]
        c = main_canvas(pts)
        assert c["w"] == 10.0
        assert c["h"] == 10.0

    def test_compute_eps_modes(self):
        # max*0.05 = 50, min*0.05 = 10, diag*0.05 = sqrt(1000^2+200^2)*0.05
        assert compute_eps(1000, 200, 0.05, "max") == 50.0
        assert compute_eps(1000, 200, 0.05, "min") == 10.0
        assert abs(compute_eps(1000, 200, 0.05, "diag")
                   - (1000 ** 2 + 200 ** 2) ** 0.5 * 0.05) < 1e-6


# ── 特征提取 ─────────────────────────────────────────────

class TestExtractFeatures:
    def test_legend_like_cluster(self):
        """全部 1.41m 短线 → 中位线长小、变异系数低、正交线比高"""
        prims = [_line(f"l{i}", 990, 990 + i, 991, 991 + i) for i in range(6)]
        f = extract_features(prims, {"xmin": 0, "ymin": 0, "xmax": 1000,
                                     "ymax": 1000, "w": 1000, "h": 1000,
                                     "diag": 1414.2})
        assert f.f4_median_len < 2.0
        assert f.f5_len_cv < 0.3

    def test_layer_diversity(self):
        prims = [_mk("a", Point(0, 0), "L1"), _mk("b", Point(0, 0), "L2"),
                 _mk("c", Point(0, 0), "L1")]
        f = extract_features(prims, {"xmin": 0, "ymin": 0, "xmax": 1, "ymax": 1,
                                     "w": 1, "h": 1, "diag": 1.41})
        assert abs(f.f2_layer_diversity - 2 / 3) < 1e-6


# ── 决策树分类 ───────────────────────────────────────────

class TestClassifyCluster:
    def test_legend(self):
        f = ClusterFeatures(f1_edge_dist=0.0, f4_median_len=1.4, f5_len_cv=0.0)
        assert classify_cluster(f) == LEGEND

    def test_table(self):
        f = ClusterFeatures(f1_edge_dist=0.1, f4_median_len=1.0,
                            f6_density=1.0, f8_ortho_ratio=0.9)
        assert classify_cluster(f) == TABLE

    def test_schematic(self):
        f = ClusterFeatures(f1_edge_dist=0.1, f4_median_len=3.0,
                            f2_layer_diversity=0.05, f3_layer0_ratio=0.8)
        assert classify_cluster(f) == SCHEMATIC_ZONE

    def test_physical(self):
        f = ClusterFeatures(f9_area_share=0.5, f2_layer_diversity=0.4,
                            f4_median_len=10.0)
        assert classify_cluster(f) == PHYSICAL

    def test_frame_small_ortho(self):
        f = ClusterFeatures(f1_edge_dist=0.0, f6_density=0.001,
                            f9_area_share=0.01, f8_ortho_ratio=0.9,
                            f4_median_len=30.0)
        assert classify_cluster(f, n_members=10) == "FRAME"

    def test_large_cluster_not_frame(self):
        """大簇（> MAX_FRAME_MEMBERS）即使特征像制图装饰也不判 FRAME（防误杀）"""
        f = ClusterFeatures(f1_edge_dist=0.0, f6_density=0.001,
                            f9_area_share=0.01, f8_ortho_ratio=0.9,
                            f4_median_len=30.0)
        assert classify_cluster(f, n_members=200) == PHYSICAL

    def test_frame_requires_ortho(self):
        """长斜业务线（正交比低）不判 FRAME"""
        f = ClusterFeatures(f1_edge_dist=0.0, f6_density=0.001,
                            f9_area_share=0.01, f8_ortho_ratio=0.1,
                            f4_median_len=30.0)
        assert classify_cluster(f, n_members=10) == PHYSICAL


# ── 顶层 detect_spatial_zones ────────────────────────────

class TestDetectSpatialZones:
    def test_marks_legend_cluster(self):
        """贴边短线簇 → 写 LEGEND 角色；物理簇不动"""
        legend = [_line(f"lg{i}", 995, 995 + i, 996, 996 + i,
                        layer=f"L{i}") for i in range(10)]
        physical = [_line(f"ph{i}", 100 + i, 100, 200 + i, 300,
                          layer="CABLE") for i in range(40)]
        prims = legend + physical
        report, marked = detect_spatial_zones(prims, eps=20.0)
        assert marked >= 10
        legend_marked = [p for p in legend
                         if isinstance(p.block_attrs, dict)
                         and p.block_attrs.get("layout_role") == LEGEND]
        assert len(legend_marked) == 10
        # 物理簇不写角色
        ph_marked = [p for p in physical
                     if isinstance(p.block_attrs, dict)
                     and p.block_attrs.get("layout_role")]
        assert not ph_marked

    def test_single_cluster_skips_classification(self):
        """单簇占比 >= 0.9 → 跳过分类，全部视为物理"""
        prims = [_line(f"p{i}", i, 0, i + 1, 0) for i in range(30)]
        prims += [_line(f"q{i}", i, 1, i + 1, 1) for i in range(5)]
        report, marked = detect_spatial_zones(prims, eps=5.0)
        assert report["skip_zone_classification"] is True
        assert marked == 0
        assert all(
            not (isinstance(p.block_attrs, dict) and p.block_attrs.get("layout_role"))
            for p in prims
        )

    def test_physical_cluster_untouched(self):
        """纯物理簇 → 不写任何 layout_role"""
        prims = [_line(f"c{i}", 100 + i * 2, 100, 300 + i, 400,
                       layer="CABLE") for i in range(25)]
        report, marked = detect_spatial_zones(prims, eps=10.0)
        assert marked == 0
        assert all(
            not (isinstance(p.block_attrs, dict) and p.block_attrs.get("layout_role"))
            for p in prims
        )

    def test_empty_input(self):
        report, marked = detect_spatial_zones([])
        assert marked == 0
        assert report["cluster_count"] == 0
