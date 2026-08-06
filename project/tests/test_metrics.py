# -*- coding: utf-8 -*-
"""test_metrics.py — 评估指标计算

样例输入:合成 code 列表(已知预测/真值)+ 真成品 shp(自评估)
期望输出:
  - precision_recall_f1:已知指标值
  - cohen_kappa:完美一致=1,随机≈0
  - confusion_matrix:行真值/列预测
  - 成品自评估(预测=真值):precision=1/kappa=1 验证计算逻辑
  - evaluate_schema/distribution:字段一致性+分布对比(不配对可做)
"""

import pytest

from cad2gis.metrics import (
    cohen_kappa,
    confusion_matrix,
    evaluate_accuracy,
    precision_recall_f1,
)


# ── 指标计算纯函数 ─────────────────────────────────────

class TestPrecisionRecallF1:
    def test_perfect_match(self):
        p, r, f1 = precision_recall_f1(["A", "A", "B"], ["A", "A", "B"])
        assert p == 1.0 and r == 1.0 and f1 == 1.0

    def test_all_wrong(self):
        p, r, f1 = precision_recall_f1(["A", "A"], ["B", "B"])
        assert p == 0.0 and r == 0.0 and f1 == 0.0

    def test_half_right(self):
        # 2类各2,预测 A B,真值 A A → A: p=1 r=0.5, B: p=0 r=0
        p, r, f1 = precision_recall_f1(["A", "B"], ["A", "A"])
        # 宏平均 p=(1+0)/2=0.5, r=(0.5+0)/2=0.25
        assert p == pytest.approx(0.5)
        assert r == pytest.approx(0.25)

    def test_empty(self):
        p, r, f1 = precision_recall_f1([], [])
        assert p == 0.0 and r == 0.0 and f1 == 0.0

    def test_length_mismatch(self):
        p, r, f1 = precision_recall_f1(["A"], ["A", "B"])
        assert p == 0.0


class TestConfusionMatrix:
    def test_matrix_shape(self):
        cm, labels = confusion_matrix(["A", "B", "A"], ["A", "A", "B"],
                                       labels=["A", "B"])
        assert labels == ["A", "B"]
        assert len(cm) == 2 and len(cm[0]) == 2
        # 行=真值,列=预测
        # 真值A(idx0):预A=1(idx0真A预A),预B=1(idx1真A预B) → [1,1]
        # 真值B(idx1):预A=1(idx2真B预A),预B=0 → [1,0]
        assert cm[0] == [1, 1]
        assert cm[1] == [1, 0]

    def test_default_labels(self):
        cm, labels = confusion_matrix(["X"], ["X"])
        assert labels == ["X"]
        assert cm == [[1]]


class TestCohenKappa:
    def test_perfect_agreement(self):
        # 预测=真值,kappa=1
        k = cohen_kappa(["A", "B", "A", "B"], ["A", "B", "A", "B"])
        assert k == pytest.approx(1.0)

    def test_random_low(self):
        # 预测和真值独立,kappa 接近 0 或负
        k = cohen_kappa(["A", "B", "A", "B", "A", "B"],
                        ["B", "A", "B", "A", "B", "A"])
        assert k < 0.1  # 几乎不一致,kappa 低

    def test_empty(self):
        assert cohen_kappa([], []) == 0.0


# ── 成品自评估(预测=真值,应完美指标)──────────────────

class TestSelfEvaluation:
    def test_self_eval_perfect(self):
        """同份数据当预测=真值,precision/kappa 应=1(验证计算逻辑)"""
        codes = ["4101011", "4103011", "4203011", "4101011", "4203011"]
        r = evaluate_accuracy_codes(codes, codes)
        assert r.precision == 1.0
        assert r.cohen_kappa == pytest.approx(1.0)
        assert r.n_aligned == len(codes)

    def test_self_eval_with_mismatch(self):
        """部分错,指标降"""
        pred = ["4101011", "4103011", "4203011"]
        truth = ["4101011", "4203011", "4203011"]  # 第2个错
        r = evaluate_accuracy_codes(pred, truth)
        assert r.precision < 1.0
        assert r.cohen_kappa < 1.0


# 辅助:用 code 列表直接调 evaluate_accuracy(造简易 gdf)
def evaluate_accuracy_codes(pred_codes, truth_codes):
    """用 code 列表造简易 GeoDataFrame 自评估"""
    import geopandas as gpd
    from shapely.geometry import Point
    n = len(pred_codes)
    proj = gpd.GeoDataFrame({
        "INSTANCE_ID": [f"CODE-{i}" for i in range(n)],
        "STANDARD_CODE": pred_codes,
        "geometry": [Point(i, 0) for i in range(n)],
    }, crs=4326)
    ref = gpd.GeoDataFrame({
        "CODE": [f"CODE-{i}" for i in range(n)],
        "STANDARD_CODE": truth_codes,
        "geometry": [Point(i, 0) for i in range(n)],
    }, crs=4326)
    return evaluate_accuracy(proj, ref, align="code")


# ── 对齐函数 ────────────────────────────────────────────

class TestAlignByInstanceCode:
    def test_pairs_matched(self):
        import geopandas as gpd
        from shapely.geometry import Point
        proj = gpd.GeoDataFrame({
            "INSTANCE_ID": ["BPE-1", "BAT-2", "CDI-3"],
            "geometry": [Point(0, 0), Point(1, 0), Point(2, 0)],
        }, crs=4326)
        ref = gpd.GeoDataFrame({
            "CODE": ["CDI-3", "BPE-1", "BAT-2"],  # 顺序打乱
            "geometry": [Point(0, 1), Point(1, 1), Point(2, 1)],
        }, crs=4326)
        from cad2gis.metrics import align_by_instance_code
        pairs = align_by_instance_code(proj, ref)
        assert len(pairs) == 3
        # proj[0](BPE-1) ↔ ref[1], proj[1](BAT-2)↔ref[2], proj[2](CDI-3)↔ref[0]
        pairset = {tuple(p) for p in pairs}
        assert (0, 1) in pairset
        assert (2, 0) in pairset

    def test_no_instance_id_col(self):
        import geopandas as gpd
        from shapely.geometry import Point
        proj = gpd.GeoDataFrame({"X": [1]}, geometry=[Point(0, 0)], crs=4326)
        ref = gpd.GeoDataFrame({"CODE": ["a"]}, geometry=[Point(1, 0)], crs=4326)
        from cad2gis.metrics import align_by_instance_code
        assert align_by_instance_code(proj, ref) == []
