# -*- coding: utf-8 -*-
"""
spatial_zone.py — CAD 图纸区域自动检测（空间聚类 + 多特征簇分类）[STD-32]

参照标准：
  [STD-32] 区域自动检测：DBSCAN 空间聚类 + 9 特征决策树分类
  来源：CAD图纸区域自动检测方案.md + CAD图纸区域划分与处理策略.md

设计要点（相对方案文档的适配）：
  - 不引入 sklearn：DBSCAN 用 shapely.STRtree + 并查集自实现（项目已有 shapely）。
  - eps 自适应：以「主区画布 p5-p95」排除离群点后计算，默认 max(w,h)*0.05；
    对 Gorontalo 这类 Y 方向间隙小于 eps 的图，若 Y 方向该断未断，可切换到
    min(w,h)*0.05 或 diag(w,h)*0.05（调参点，非逻辑 bug）。
  - 验收标准第 3 条修正：Gorontalo 实测为 3 个 X 方向簇（1244+6875+149），
    最大簇（详图区 6875 要素）占 83%，不是单簇图纸。故「跳过分类」阈值按真实
    数据定为 largest/total >= 0.9（>83%），而不是文档的 0.95。
  - 角色语义：非物理簇写 layout_role（LEGEND/TABLE/SCHEMATIC_ZONE/FRAME），
    物理簇不写角色（规则引擎按正常业务处理，宁可漏标不误杀）。

功能：
  - spatial_dbscan()        基于 STRtree + 并查集的 DBSCAN 聚类
  - main_canvas()           主区画布（p5-p95 排除离群点）
  - compute_eps()           eps 自适应（max/min/diag 三种模式）
  - extract_features()      单簇 9 特征
  - classify_cluster()      决策树分类 → 角色
  - detect_spatial_zones()  顶层入口：聚类 + 分类 + 写 layout_role
"""

from __future__ import annotations

import logging
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from shapely import STRtree
from shapely.geometry import Point

from .models import CADPrimitive

logger = logging.getLogger(__name__)

# ── 角色常量（与 rule_engine._is_ignored 共享集合）──
PHYSICAL = "PHYSICAL"              # 物理区（不写角色，正常业务处理）
SCHEMATIC_ZONE = "SCHEMATIC_ZONE"  # 原理图区（被规则引擎忽略）
LEGEND = "LEGEND"                  # 图例区
TABLE = "TABLE"                    # 材料表
FRAME = "FRAME"                    # 制图装饰/图框

# 决策树默认阈值（可被 detect_spatial_zones 覆盖）
DEFAULT_THRESHOLDS: Dict[str, float] = {
    "f1_legend": 0.02,     # 贴边
    "f4_legend": 2.0,      # 线长极小（图例短线 ~1.41m）
    "f5_legend": 0.3,      # 线长变异系数极低
    "f8_table": 0.8,       # 正交线比极高
    "f4_table": 2.0,       # 线长极小
    "f6_table": 0.5,       # 点密度极高（count / 簇面积）
    "f3_schematic": 0.6,   # 0 层占比高
    "f4_schematic": 5.0,   # 线长小
    "f2_schematic": 0.1,   # 图层多样性低
    "f9_physical": 0.3,    # 簇面积占比大
    "f2_physical": 0.2,    # 图层多样性高
    "f4_physical": 2.0,    # 线长中-大
    "f1_frame": 0.05,      # 低边缘距离
    "f6_frame": 0.02,      # 点密度低
    "f9_frame": 0.05,      # 簇面积极小
    "f8_frame": 0.7,       # 正交线比高（真图框/装饰多为正交边框；防误杀长斜业务线）
}

# 跳过分类的阈值：largest_cluster / total >= 阈值 视为单簇图纸
SKIP_ZONE_FRACTION = 0.9

# 制图装饰（FRAME）安全阈值：大于该规模的簇绝不判为 FRAME。
# 真实图框/装饰簇通常只有少量散点线（<50），大簇必含业务内容，
# 防止把物理/原理主簇误判为制图装饰而丢弃业务要素（宁可漏标不误杀）。
MAX_FRAME_MEMBERS = 50


# ──────────────────────────────────────────────────────────────
# DBSCAN：STRtree + 并查集
# ──────────────────────────────────────────────────────────────

def _union_find(n: int) -> Tuple[Any, Any]:
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    return find, union


def spatial_dbscan(
    points: List[Tuple[float, float]],
    eps: float,
    min_samples: int = 3,
) -> Tuple[Dict[int, int], Dict[int, List[int]]]:
    """基于 STRtree + 并查集的 DBSCAN（不引入 sklearn）。

    Args:
        points: 图元质心 (x, y) 列表
        eps:    邻域半径（米）
        min_samples: 形成一簇的最少图元数；不足标记为噪声

    Returns:
        (labels, groups)：
          labels: {点索引 -> 根索引}
          groups: {根索引 -> [点索引, ...]}，尺寸 < min_samples 的簇仍保留在
                  groups 中，调用方通过 labels 的簇大小判断是否为噪声。
    """
    n = len(points)
    if n == 0:
        return {}, {}
    geoms = [Point(p) for p in points]
    tree = STRtree(geoms)
    find, union = _union_find(n)
    for i in range(n):
        # STRtree.query 返回 bbox 相交的候选索引（O(log n)）。对点做 eps 缓冲圆，
        # 使其 bbox 覆盖 eps 邻域，再用真实欧氏距离过滤，得到严格 DBSCAN 邻域。
        candidates = tree.query(geoms[i].buffer(eps))
        for j in candidates:
            if i != j and geoms[i].distance(geoms[j]) <= eps:
                union(i, j)
    groups: Dict[int, List[int]] = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    labels = {i: find(i) for i in range(n)}
    return labels, groups


# ──────────────────────────────────────────────────────────────
# 主区画布与 eps
# ──────────────────────────────────────────────────────────────

def main_canvas(
    points: List[Tuple[float, float]],
    pct: float = 5.0,
) -> Dict[str, float]:
    """主区画布边界（按分位数排除离群点）。

    离群点（远处孤立标题栏、零散碎片）会拉大画布使 eps 失真，
    故用 p5-p95 主区计算画布。返回 dict：xmin/ymin/xmax/ymax/w/h/diag。
    """
    if not points:
        return {"xmin": 0.0, "ymin": 0.0, "xmax": 0.0, "ymax": 0.0,
                "w": 0.0, "h": 0.0, "diag": 0.0}
    if len(points) < 20:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
    else:
        xs = sorted(p[0] for p in points)
        ys = sorted(p[1] for p in points)
        k = max(1, int(len(points) * pct / 100.0))
        xs = xs[k:-k] or xs
        ys = ys[k:-k] or ys
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    w, h = xmax - xmin, ymax - ymin
    return {
        "xmin": xmin, "ymin": ymin, "xmax": xmax, "ymax": ymax,
        "w": w, "h": h, "diag": math.hypot(w, h),
    }


def compute_eps(
    w: float,
    h: float,
    factor: float = 0.05,
    mode: str = "max",
) -> float:
    """自适应 eps。

    mode:
      'max'  -> max(w, h) * factor    （方案默认，对大间隙敏感）
      'min'  -> min(w, h) * factor    （对窄方向间隙敏感，防桥接）
      'diag' -> sqrt(w²+h²) * factor  （对角线 5%）
    """
    if mode == "min":
        return min(w, h) * factor
    if mode == "diag":
        return math.hypot(w, h) * factor
    return max(w, h) * factor


# ──────────────────────────────────────────────────────────────
# 特征提取与分类
# ──────────────────────────────────────────────────────────────

@dataclass
class ClusterFeatures:
    """单簇 9 维特征向量 [STD-32]"""
    f1_edge_dist: float = 0.0
    f2_layer_diversity: float = 0.0
    f3_layer0_ratio: float = 0.0
    f4_median_len: float = 0.0
    f5_len_cv: float = 0.0
    f6_density: float = 0.0
    f7_text_density: float = 0.0
    f8_ortho_ratio: float = 0.0
    f9_area_share: float = 0.0


def _line_length(g: Any) -> Optional[float]:
    if g is None or g.is_empty:
        return None
    t = g.geom_type
    if t in ("LineString", "MultiLineString"):
        return float(g.length)
    if t == "Polygon":
        return float(g.length)  # 周长近似线长
    return None


def _is_ortho_line(g: Any) -> bool:
    """近似水平/垂直的线（F8）。"""
    if g is None or g.is_empty or g.geom_type != "LineString":
        return False
    coords = list(g.coords)
    if len(coords) < 2:
        return False
    h = v = True
    for p1, p2 in zip(coords, coords[1:]):
        dx, dy = abs(p2[0] - p1[0]), abs(p2[1] - p1[1])
        if max(dx, dy) <= 1e-9:
            continue
        tol = max(dx, dy) * 1e-6
        h = h and dy <= tol
        v = v and dx <= tol
        if not h and not v:
            return False
    return h or v


def extract_features(
    prims: List[CADPrimitive],
    canvas: Dict[str, float],
) -> ClusterFeatures:
    """计算单簇 9 特征。prims: 该簇内图元列表。"""
    f = ClusterFeatures()
    n = len(prims)
    if n == 0:
        return f

    # 簇 bbox
    minx = min((p.geometry.bounds[0] for p in prims
                if p.geometry is not None and not p.geometry.is_empty), default=0.0)
    miny = min((p.geometry.bounds[1] for p in prims
                if p.geometry is not None and not p.geometry.is_empty), default=0.0)
    maxx = max((p.geometry.bounds[2] for p in prims
                if p.geometry is not None and not p.geometry.is_empty), default=0.0)
    maxy = max((p.geometry.bounds[3] for p in prims
                if p.geometry is not None and not p.geometry.is_empty), default=0.0)
    cw, ch = maxx - minx, maxy - miny
    c_area = max(cw * ch, 1e-6)

    diag = max(canvas["diag"], 1e-9)
    # F1 边缘距离
    dists = [
        minx - canvas["xmin"], canvas["xmax"] - maxx,
        miny - canvas["ymin"], canvas["ymax"] - maxy,
    ]
    f.f1_edge_dist = max(0.0, min(dists)) / diag

    # F2 图层多样性
    layers = {p.layer for p in prims}
    f.f2_layer_diversity = len(layers) / n

    # F3 0 层占比
    f.f3_layer0_ratio = sum(1 for p in prims if (p.layer or "").strip() == "0") / n

    # F4/F5 线长
    lengths = [ln for ln in (_line_length(p.geometry) for p in prims) if ln is not None]
    if lengths:
        f.f4_median_len = float(statistics.median(lengths))
        if len(lengths) >= 2 and statistics.mean(lengths) > 1e-9:
            f.f5_len_cv = statistics.stdev(lengths) / statistics.mean(lengths)
        else:
            f.f5_len_cv = 0.0

    # F6 点密度（图元数 / 簇 bbox 面积）
    f.f6_density = n / c_area

    # F7 TEXT 密度
    f.f7_text_density = sum(
        1 for p in prims
        if p.entity_type in ("TEXT", "MTEXT") or p.text_content
    ) / n

    # F8 正交线比
    n_lines = sum(1 for p in prims if _line_length(p.geometry) is not None)
    if n_lines:
        f.f8_ortho_ratio = sum(
            1 for p in prims if _is_ortho_line(p.geometry)
        ) / n_lines

    # F9 簇面积占比
    canvas_area = max(canvas["w"] * canvas["h"], 1e-9)
    f.f9_area_share = c_area / canvas_area
    return f


def classify_cluster(
    feats: ClusterFeatures,
    thr: Optional[Dict[str, float]] = None,
    n_members: int = 0,
) -> str:
    """决策树分类：输入 9 特征 → 角色（优先级降序）。

    Args:
        feats: 9 特征向量
        thr: 覆盖默认阈值
        n_members: 簇内图元数。> MAX_FRAME_MEMBERS 的簇永不判为 FRAME
            （防止大业务簇被误判为制图装饰而丢弃业务要素）。
    """
    t = {**DEFAULT_THRESHOLDS, **(thr or {})}

    # 1. 图例：贴边 + 线长极小 + 变异系数极低
    if (feats.f1_edge_dist < t["f1_legend"]
            and feats.f4_median_len < t["f4_legend"]
            and feats.f5_len_cv < t["f5_legend"]):
        return LEGEND

    # 2. 材料表：正交线比极高 + 线长极小 + 点密度极高
    if (feats.f8_ortho_ratio > t["f8_table"]
            and feats.f4_median_len < t["f4_table"]
            and feats.f6_density > t["f6_table"]):
        return TABLE

    # 3. 原理图：0 层占比高 + 线长小 + 图层多样性低
    if (feats.f3_layer0_ratio > t["f3_schematic"]
            and feats.f4_median_len < t["f4_schematic"]
            and feats.f2_layer_diversity < t["f2_schematic"]):
        return SCHEMATIC_ZONE

    # 4. 物理区：面积占比大 + 图层多样性高 + 线长中-大
    if (feats.f9_area_share > t["f9_physical"]
            and feats.f2_layer_diversity > t["f2_physical"]
            and feats.f4_median_len >= t["f4_physical"]):
        return PHYSICAL

    # 5. 制图装饰：规模小 + 边缘距离低 + 点密度低 + 面积极小 + 正交线比高
    #    大簇（n_members > MAX_FRAME_MEMBERS）必含业务内容，不判 FRAME；
    #    正交线比低（长斜业务线）也绝不判 FRAME，防止误杀物理区。
    if (0 < n_members <= MAX_FRAME_MEMBERS
            and feats.f1_edge_dist < t["f1_frame"]
            and feats.f6_density < t["f6_frame"]
            and feats.f9_area_share < t["f9_frame"]
            and feats.f8_ortho_ratio > t["f8_frame"]):
        return FRAME

    # 6. 保守兜底：不确定时当物理区，宁可漏标不误杀
    return PHYSICAL


# ──────────────────────────────────────────────────────────────
# 顶层入口
# ──────────────────────────────────────────────────────────────

def detect_spatial_zones(
    prims: List[CADPrimitive],
    eps: Optional[float] = None,
    min_samples: int = 3,
    eps_factor: float = 0.05,
    eps_mode: str = "max",
    thresholds: Optional[Dict[str, float]] = None,
    skip_fraction: float = SKIP_ZONE_FRACTION,
) -> Tuple[Dict[str, Any], int]:
    """空间区域自动检测：聚类 + 分类 + 写 layout_role [STD-32]

    Args:
        prims: 预处理后图元（重投影前，源投影米坐标系）
        eps: 显式指定邻域半径；为 None 时按主区画布自适应
        min_samples: DBSCAN 最小簇规模
        eps_factor / eps_mode: 自适应 eps 系数与模式（max/min/diag）
        thresholds: 覆盖决策树默认阈值
        skip_fraction: largest/total >= 此阈值视为单簇图纸，跳过分类

    Returns:
        (report, marked_count)：
          report: dict，含 canvas/eps/cluster_count/roles/noise 等统计
          marked_count: 被标记为非物理角色的图元数
    """
    pts: List[Tuple[float, float]] = []
    valid: List[CADPrimitive] = []
    for p in prims:
        g = p.geometry
        if g is None or g.is_empty:
            continue
        c = g.centroid
        pts.append((float(c.x), float(c.y)))
        valid.append(p)

    canvas = main_canvas(pts)
    if eps is None:
        eps = compute_eps(canvas["w"], canvas["h"], eps_factor, eps_mode)

    report: Dict[str, Any] = {
        "total": len(valid),
        "canvas": canvas,
        "eps": eps,
        "eps_mode": eps_mode,
        "cluster_count": 0,
        "noise_count": 0,
        "roles": {},
        "skip_zone_classification": False,
    }
    if len(valid) == 0:
        return report, 0
    labels, groups = spatial_dbscan(pts, eps, min_samples)
    cluster_members: Dict[int, List[int]] = {}
    for root, members in groups.items():
        if len(members) >= min_samples:
            cluster_members[root] = members
    report["noise_count"] = len(valid) - sum(len(m) for m in cluster_members.values())
    report["cluster_count"] = len(cluster_members)

    # 单簇 / 超大簇 → 跳过分类（修正后的阈值：>83% 而非文档 95%）
    total = len(valid)
    largest = max((len(m) for m in cluster_members.values()), default=0)
    if largest > 0 and largest / total >= skip_fraction:
        report["skip_zone_classification"] = True
        report["roles"] = {PHYSICAL: total}
        return report, 0

    role_counts: Dict[str, int] = defaultdict(int)
    marked = 0
    for root, members in cluster_members.items():
        cluster_prims = [valid[i] for i in members]
        feats = extract_features(cluster_prims, canvas)
        role = classify_cluster(feats, thresholds, n_members=len(members))
        role_counts[role] += len(members)
        if role == PHYSICAL:
            # 物理区不写角色，规则引擎正常处理
            continue
        for i in members:
            attrs = valid[i].block_attrs if isinstance(valid[i].block_attrs, dict) else {}
            # 先到先得：已有角色不覆盖（与 _set_layout_role 语义一致）
            if attrs.get("layout_role"):
                continue
            attrs["layout_role"] = role
            attrs["layout_detector"] = "spatial_zone"
            valid[i].block_attrs = attrs
            marked += 1

    report["roles"] = dict(role_counts)
    logger.info(
        "空间区域检测: %d 图元, eps=%.1fm, %d 簇(噪声%d), 角色=%s, 标记 %d",
        total, eps, report["cluster_count"], report["noise_count"],
        dict(role_counts), marked,
    )
    return report, marked
