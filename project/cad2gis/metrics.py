# -*- coding: utf-8 -*-
"""
metrics.py — 评估指标计算(层评估,离线工具)

参照标准:
  [STD-22] 三维度八分类误差分析(混淆矩阵 + precision/recall/F1)
  [STD-15] kappa 系数(测绘领域一致性度量)

输入:预测 code 列表 + 真值 code 列表(纯函数,不依赖 GIS)
输出:EvalReport(precision/recall/F1/kappa/混淆矩阵/对齐数)

两种评估模式:
  - 精度评估(需配对):要素级对齐后算 precision/recall/F1/kappa
  - schema/分布评估(不配对可做):字段一致性 + standard_code 分布对比

不侵入 pipeline 主路径(离线评估工具,类似 active_learning)。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# 指标计算纯函数(输入 code 列表,不依赖 GIS)[STD-22]
# ──────────────────────────────────────────────────────────────

def precision_recall_f1(
    predicted: List[str],
    truth: List[str],
) -> Tuple[float, float, float]:
    """precision/recall/F1(宏平均,多分类)

    Args:
        predicted: 预测 code 列表
        truth: 真值 code 列表(等长)

    Returns:
        (precision, recall, f1),各 [0,1];无样本时返回 0
    """
    if not predicted or not truth or len(predicted) != len(truth):
        return 0.0, 0.0, 0.0
    labels = sorted(set(predicted) | set(truth))
    if not labels:
        return 0.0, 0.0, 0.0
    # 各类 precision/recall,再宏平均
    precisions: List[float] = []
    recalls: List[float] = []
    for lab in labels:
        tp = sum(1 for p, t in zip(predicted, truth) if p == lab and t == lab)
        fp = sum(1 for p, t in zip(predicted, truth) if p == lab and t != lab)
        fn = sum(1 for p, t in zip(predicted, truth) if p != lab and t == lab)
        p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        precisions.append(p)
        recalls.append(r)
    macro_p = sum(precisions) / len(precisions)
    macro_r = sum(recalls) / len(recalls)
    f1 = (2 * macro_p * macro_r / (macro_p + macro_r)
          if (macro_p + macro_r) > 0 else 0.0)
    return macro_p, macro_r, f1


def confusion_matrix(
    predicted: List[str],
    truth: List[str],
    labels: Optional[List[str]] = None,
) -> Tuple[List[List[int]], List[str]]:
    """混淆矩阵(行=真值,列=预测)[STD-22]

    Returns:
        (matrix, labels): matrix[i][j] = 真值 labels[i] 被预测为 labels[j] 的次数
    """
    if len(predicted) != len(truth):
        raise ValueError("predicted/truth 等长")
    if labels is None:
        labels = sorted(set(predicted) | set(truth))
    idx = {lab: i for i, lab in enumerate(labels)}
    n = len(labels)
    matrix = [[0] * n for _ in range(n)]
    for p, t in zip(predicted, truth):
        if p in idx and t in idx:
            matrix[idx[t]][idx[p]] += 1
    return matrix, labels


def cohen_kappa(
    predicted: List[str],
    truth: List[str],
) -> float:
    """Cohen's kappa(一致性度量,测绘标准)[STD-15]

    kappa = (po - pe) / (1 - pe)
      po = 观察一致率,pe = 机会一致率
    Returns: [0,1] 完美一致=1,随机≈0;无样本返回 0
    """
    if not predicted or not truth or len(predicted) != len(truth):
        return 0.0
    n = len(predicted)
    labels = sorted(set(predicted) | set(truth))
    if not labels:
        return 0.0
    idx = {lab: i for i, lab in enumerate(labels)}
    # 观察一致 po
    po = sum(1 for p, t in zip(predicted, truth) if p == t) / n
    # 机会一致 pe = sum( p_i * t_i ) / n^2  (各类预测占比×真值占比之和)
    pred_cnt = [0] * len(labels)
    truth_cnt = [0] * len(labels)
    for p, t in zip(predicted, truth):
        if p in idx:
            pred_cnt[idx[p]] += 1
        if t in idx:
            truth_cnt[idx[t]] += 1
    pe = sum((pred_cnt[i] / n) * (truth_cnt[i] / n)
             for i in range(len(labels)))
    if abs(1 - pe) < 1e-12:
        return 1.0 if po == 1.0 else 0.0
    return (po - pe) / (1 - pe)


# ──────────────────────────────────────────────────────────────
# 评估报告
# ──────────────────────────────────────────────────────────────

@dataclass
class EvalReport:
    """评估报告 [STD-22][STD-15]"""
    mode: str = "accuracy"          # accuracy(配对精度) / schema / distribution
    n_total: int = 0                # 总要素数
    n_aligned: int = 0              # 成功对齐数(精度模式)
    n_unaligned: int = 0            # 未对齐数
    precision: float = 0.0
    recall: float = 0.0
    f1: float = 0.0
    cohen_kappa: float = 0.0
    confusion_matrix: List[List[int]] = field(default_factory=list)
    labels: List[str] = field(default_factory=list)
    # schema/分布模式用
    schema_diff: Dict[str, Any] = field(default_factory=dict)
    distribution: Dict[str, Any] = field(default_factory=dict)

    def summary(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "n_total": self.n_total,
            "n_aligned": self.n_aligned,
            "n_unaligned": self.n_unaligned,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
            "cohen_kappa": round(self.cohen_kappa, 4),
        }


# ──────────────────────────────────────────────────────────────
# 成品加载 + 对齐(配对时才用,现在实现好待用)
# ──────────────────────────────────────────────────────────────

def load_reference(shp_dir: str) -> Dict[str, Any]:
    """加载成品 shapefile 目录为 {layer: GeoDataFrame}

    扫描目录下所有 .shp,文件名(去 .shp)作 layer key。
    """
    import os
    try:
        import geopandas as gpd
    except ImportError as ex:
        raise RuntimeError(f"geopandas 未安装: {ex}")
    result: Dict[str, Any] = {}
    for name in sorted(os.listdir(shp_dir)):
        if name.lower().endswith(".shp"):
            key = os.path.splitext(name)[0]
            result[key] = gpd.read_file(
                os.path.join(shp_dir, name), encoding="utf-8")
    logger.info("加载成品: %d 个图层 from %s", len(result), shp_dir)
    return result


def align_by_instance_code(
    project_gdf: Any,
    ref_gdf: Any,
) -> List[Tuple[int, int]]:
    """INSTANCE_CODE 主键对齐:项目输出 INSTANCE_ID ↔ 成品 CODE

    Returns:
        List[(proj_idx, ref_idx)] 配对索引列表
    """
    if "INSTANCE_ID" not in project_gdf.columns or "CODE" not in ref_gdf.columns:
        return []
    proj_codes = project_gdf["INSTANCE_ID"].dropna()
    ref_codes = ref_gdf["CODE"].dropna()
    ref_index = {v: i for i, v in ref_codes.items()}
    pairs: List[Tuple[int, int]] = []
    for pi, code in proj_codes.items():
        if code in ref_index:
            pairs.append((pi, ref_index[code]))
    return pairs


def align_by_geometry(
    project_gdf: Any,
    ref_gdf: Any,
    tolerance: float = 0.5,
    src_epsg: Optional[int] = None,
) -> List[Tuple[int, int]]:
    """几何空间对齐:STRtree 近邻(需先统一坐标系)

    成品 CRS=4326,项目输出透传源坐标;对齐前把项目 reproject 到 4326。
    Args:
        tolerance: 近邻最大距离(经纬度单位)
        src_epsg: 项目输出源 CRS(None=已是 4326 或不转)
    """
    try:
        from shapely.strtree import STRtree
    except ImportError:
        return []
    # 统一坐标系到成品 CRS
    ref_crs = ref_gdf.crs
    pgdf = project_gdf
    if src_epsg is not None and ref_crs is not None:
        try:
            pgdf = project_gdf.to_crs(ref_crs)
        except Exception as ex:
            logger.warning("几何对齐 reproject 失败: %s", ex)
            return []
    if pgdf.empty or ref_gdf.empty:
        return []
    ref_geoms = list(ref_gdf.geometry)
    tree = STRtree(ref_geoms)
    pairs: List[Tuple[int, int]] = []
    for pi, geom in enumerate(pgdf.geometry):
        if geom is None or geom.is_empty:
            continue
        candidates = tree.query(geom.buffer(tolerance))
        best_idx = None
        best_dist = float("inf")
        for ci in candidates:
            ci = int(ci)
            d = geom.distance(ref_geoms[ci])
            if d < best_dist:
                best_dist = d
                best_idx = ci
        if best_idx is not None and best_dist <= tolerance:
            pairs.append((pi, best_idx))
    return pairs


# ──────────────────────────────────────────────────────────────
# 评估模式
# ──────────────────────────────────────────────────────────────

def _load_truncation_aliases() -> Dict[str, str]:
    """加载 config/field_truncation_aliases.json(shp 截断名→全名)"""
    import os
    p = os.path.join(os.path.dirname(__file__), "..", "config",
                     "field_truncation_aliases.json")
    try:
        import json
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {k: v for k, v in data.items() if not k.startswith("_")}
    except Exception:
        return {}


def evaluate_schema(project_gdf: Any, ref_gdf: Any) -> EvalReport:
    """schema 一致性评估(不配对可做):项目输出字段 vs 成品字段

    成品 shp 字段名被截断(10字符),用 field_truncation_aliases 映射回全名
    再对比,识别 NB_LOGEMEN=NB_LOGEMENT 这类同一字段。
    系统列(fid/id/geometry)不计入业务字段对照。
    """
    aliases = _load_truncation_aliases()
    _SYS_COLS = {"geometry", "fid", "id"}  # shapefile 行号/遗留空列,非业务字段
    proj_cols = set(project_gdf.columns) - _SYS_COLS
    ref_cols_raw = set(ref_gdf.columns) - _SYS_COLS
    ref_cols = {aliases.get(c, c) for c in ref_cols_raw}
    common = proj_cols & ref_cols
    proj_only = proj_cols - ref_cols
    ref_only = ref_cols - proj_cols
    return EvalReport(
        mode="schema",
        n_total=len(proj_cols),
        schema_diff={
            "common": sorted(common),
            "project_only": sorted(proj_only),
            "reference_only": sorted(ref_only),
            "n_common": len(common),
            "n_project_only": len(proj_only),
            "n_reference_only": len(ref_only),
            "truncation_aliases_applied": len(aliases),
        },
    )


def evaluate_distribution(
    project_gdf: Any,
    ref_gdf: Any,
    code_field: str = "STANDARD_CODE",
) -> EvalReport:
    """standard_code 分布对比(不配对可做):计数/占比

    项目输出用 STANDARD_CODE,成品无此字段则用 CODE 或按图层推断。
    """
    def _counts(gdf, field):
        if field not in gdf.columns:
            return {}
        s = gdf[field].fillna("").astype(str)
        return s.value_counts().to_dict()
    proj_dist = _counts(project_gdf, code_field)
    # 成品无 STANDARD_CODE,用 CODE 首段或留空对比
    ref_field = code_field if code_field in ref_gdf.columns else "CODE"
    ref_dist = _counts(ref_gdf, ref_field)
    return EvalReport(
        mode="distribution",
        n_total=len(project_gdf),
        distribution={
            "project_field": code_field,
            "reference_field": ref_field,
            "project_counts": proj_dist,
            "reference_counts": ref_dist,
        },
    )


def evaluate_accuracy(
    project_gdf: Any,
    ref_gdf: Any,
    align: str = "code",
    src_epsg: Optional[int] = None,
    tolerance: float = 0.5,
    labels: Optional[List[str]] = None,
) -> EvalReport:
    """精度评估主入口(需配对才有效)[STD-22][STD-15]

    Args:
        align: 'code'(INSTANCE_CODE 主键) | 'geometry'(STRtree 近邻)
        src_epsg: 项目输出源 CRS(几何对齐用)
        tolerance: 几何对齐近邻阈值
        labels: standard_code 全集(kappa labels,默认从预测∪真值取)

    Returns:
        EvalReport(precision/recall/f1/kappa/混淆矩阵)
    """
    if align == "code":
        pairs = align_by_instance_code(project_gdf, ref_gdf)
    elif align == "geometry":
        pairs = align_by_geometry(project_gdf, ref_gdf, tolerance, src_epsg)
    else:
        raise ValueError(f"未知 align 模式: {align}")

    n_aligned = len(pairs)
    n_total = len(project_gdf)
    if not pairs:
        logger.warning("无对齐要素(align=%s),精度无法计算", align)
        return EvalReport(
            mode="accuracy", n_total=n_total, n_aligned=0,
            n_unaligned=n_total,
        )

    # 取对齐要素的 STANDARD_CODE(项目)vs 成品对应字段
    proj_codes = []
    ref_codes = []
    proj_field = "STANDARD_CODE" if "STANDARD_CODE" in project_gdf.columns else "CODE"
    ref_field = "STANDARD_CODE" if "STANDARD_CODE" in ref_gdf.columns else "CODE"
    for pi, ri in pairs:
        pc = project_gdf.iloc[pi].get(proj_field, "")
        rc = ref_gdf.iloc[ri].get(ref_field, "")
        proj_codes.append(str(pc) if pc is not None else "")
        ref_codes.append(str(rc) if rc is not None else "")

    p, r, f1 = precision_recall_f1(proj_codes, ref_codes)
    kappa = cohen_kappa(proj_codes, ref_codes)
    cm, lbls = confusion_matrix(proj_codes, ref_codes, labels)
    return EvalReport(
        mode="accuracy",
        n_total=n_total,
        n_aligned=n_aligned,
        n_unaligned=n_total - n_aligned,
        precision=p,
        recall=r,
        f1=f1,
        cohen_kappa=kappa,
        confusion_matrix=cm,
        labels=lbls,
    )
