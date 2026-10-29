# -*- coding: utf-8 -*-
"""
spatial_zone.py — CAD 图纸区域自动检测（空间聚类 + 多特征簇分类）[STD-32]

参照标准：
  [STD-32] 区域自动检测：DBSCAN 空间聚类 + 9 特征决策树分类
  来源：CAD图纸区域自动检测方案.md + CAD图纸区域划分与处理策略.md

设计要点（相对方案文档的适配）：
  - 不引入 sklearn：DBSCAN 用 shapely.STRtree + 并查集自实现（项目已有 shapely）。
  - eps 自适应：以「主区画布 p5-p95」排除离群点后计算，默认 max(w,h)*0.05；
    对 Y 方向间隙小于 eps 的狭长图，若 Y 方向该断未断，可切换到
    min(w,h)*0.05 或 diag(w,h)*0.05（调参点，非逻辑 bug）。
  - 「跳过分类」仅在 largest/total >= 0.9 时生效，避免把仍有显著版面区的
    多簇图纸误判为单簇；阈值来自回归样本，但逻辑不依赖样图名称。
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
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from shapely import STRtree
from shapely.geometry import Point

from .models import CADPrimitive

logger = logging.getLogger(__name__)

# ── 角色常量（与 rule_engine._is_ignored 共享集合）──
PHYSICAL = "PHYSICAL"              # 物理区（不写角色，正常业务处理）
SCHEMATIC_ZONE = "SCHEMATIC_ZONE"  # 原理图区（被规则引擎忽略）
SCHEMATIC = "SCHEMATIC"            # 报告中的标准化原理区角色
LEGEND = "LEGEND"                  # 图例区
TABLE = "TABLE"                    # 材料表
FRAME = "FRAME"                    # 制图装饰/图框
TITLE_BLOCK = "TITLE_BLOCK"        # 标题栏（图框中的属性区）
MATERIAL_TABLE = "MATERIAL_TABLE"  # 材料/数量表（标准化报告角色）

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

_SCHEMATIC_TITLE_RE = re.compile(
    r"(?i)\b(?:FIB(?:ER|RE)\s+)?(?:SCHEMATIC|SCHEMA(?:TIC|TIQUE)?|SYNOPTIC|SYNOPTIQUE|DIAGRAM)\b"
)
_TITLE_BLOCK_TEXT_RE = re.compile(
    r"(?i)^\s*(?:VERSION|DATE|DRAW(?:ING)?\s*(?:NO\.?|NUMBER)?|PROJECT|CLIENT|"
    r"SCALE|REVISION|REV\.?|TITLE|SHEET(?:\s+NO\.?)?)\s*[:#-]?\s*.*$"
)
_MATERIAL_TEXT_RE = re.compile(
    r"(?i)^\s*(?:NO\.?|ITEM|DESCRIPTION|DESIGNATION|UNIT|QTY|QUANTITY|PCS|"
    r"MATERIALS?|BILL\s+OF\s+QUANTIT(?:Y|IES)|BOQ|BOM)\s*$"
)
_LEGEND_TEXT_RE = re.compile(
    r"(?i)^\s*(?:LEGEND|LEGENDS|LEGENDE|LEGENDES|SYMBOLS?)\s*$"
)

_REPORT_ROLE_MAP = {
    "": PHYSICAL,
    PHYSICAL: PHYSICAL,
    LEGEND: LEGEND,
    TABLE: MATERIAL_TABLE,
    MATERIAL_TABLE: MATERIAL_TABLE,
    FRAME: TITLE_BLOCK,
    TITLE_BLOCK: TITLE_BLOCK,
    "INTERNAL_SCHEMATIC": SCHEMATIC,
    SCHEMATIC_ZONE: SCHEMATIC,
    SCHEMATIC: SCHEMATIC,
    "REFERENCE_LEADER": SCHEMATIC,
    "DETAIL_LAYOUT": SCHEMATIC,
}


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
    # Dense radius graphs contain millions of redundant edges. Contract cells
    # whose diameter is strictly below eps, then test whether neighbouring
    # cells have any real edge. This preserves connected components, including
    # sparse bridges (unlike sampling or centroid-only clustering).
    if n >= 10000 and math.isfinite(eps) and eps > 0:
        return _radius_components_grid(points, eps)
    import numpy as np
    import shapely

    geoms = shapely.points(points)
    tree = STRtree(geoms)
    find, union = _union_find(n)
    for i in range(n):
        # STRtree.query 返回 bbox 相交的候选索引（O(log n)）。对点做 eps 缓冲圆，
        # 使其 bbox 覆盖 eps 邻域，再用真实欧氏距离过滤，得到严格 DBSCAN 邻域。
        candidates = tree.query(geoms[i].buffer(eps))
        # GEOS evaluates the exact same distances in a vectorized call. Keep
        # STRtree order and union order so component roots stay reproducible.
        # Query one neighbourhood at a time: no dense n-by-n distance matrix.
        distances = shapely.distance(geoms[i], geoms[candidates])
        neighbours = candidates[np.logical_and(candidates != i, distances <= eps)]
        for j in neighbours:
            union(i, int(j))
    groups: Dict[int, List[int]] = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    labels = {i: find(i) for i in range(n)}
    return labels, groups


def _radius_components_grid(points, eps):
    """Exact radius connectivity; O(n) storage, no dense pair matrix.

    Cell side eps/2 gives a diameter < eps. One verified cross-cell edge is
    sufficient because each cell is connected internally. Roots are canonical
    minimum input indices; callers must use membership, not a root's identity.
    """
    import numpy as np
    from scipy.spatial import cKDTree

    xy = np.asarray(points, dtype=float)
    if not np.isfinite(xy).all():
        raise ValueError("Spatial clustering requires finite coordinates")
    scaled = (xy - xy.min(axis=0)) / (eps / 2)
    if not np.isfinite(scaled).all() or scaled.max() >= np.iinfo(np.int64).max:
        raise ValueError("Spatial clustering coordinate range exceeds grid capacity")
    cells = defaultdict(list)
    for i, key in enumerate(np.floor(scaled).astype(np.int64)):
        cells[(int(key[0]), int(key[1]))].append(i)
    find, union = _union_find(len(points))
    bounds, trees = {}, {}
    for key, members in cells.items():
        for i in members[1:]:
            union(members[0], i)
        cloud = xy[members]
        bounds[key] = (cloud.min(axis=0), cloud.max(axis=0))
    # Include separation 3 for exact-boundary and floating-point cases.
    offsets = [(dx, dy) for dx in range(4) for dy in range(-3, 4)
               if dx > 0 or dy > 0]
    for key, members in cells.items():
        amin, amax = bounds[key]
        for dx, dy in offsets:
            other = (key[0] + dx, key[1] + dy)
            neighbours = cells.get(other)
            if not neighbours or find(members[0]) == find(neighbours[0]):
                continue
            bmin, bmax = bounds[other]
            gap = np.maximum(0, np.maximum(bmin - amax, amin - bmax))
            if float(np.hypot(*gap)) > eps:
                continue
            if other not in trees:
                trees[other] = cKDTree(xy[neighbours])
            distances, _ = trees[other].query(
                xy[members], k=1, distance_upper_bound=np.nextafter(eps, np.inf))
            if np.any(distances <= eps):
                union(members[0], neighbours[0])
    components = defaultdict(list)
    for i in range(len(points)):
        components[find(i)].append(i)
    groups = {members[0]: members for members in components.values()}
    return {i: root for root, members in groups.items() for i in members}, groups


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


def detect_stacked_schematic_zone(
    prims: List[CADPrimitive],
    annotations: Optional[List[CADPrimitive]] = None,
    title_padding_ratio: float = 0.03,
    min_side_members: int = 12,
) -> Dict[str, Any]:
    """Detect a lower orthogonal schematic stacked beneath a routing plan.

    Telecom CAD sheets frequently place the geographic/routing plan in the
    upper part of model space and a rack/fibre schematic below it.  The two
    regions can share the same cable/device layers, so layer names alone are
    insufficient.  This detector first looks for an explicit schematic title
    and then falls back to a large horizontal whitespace gap whose lower side
    is strongly orthogonal.

    The lower region is retained on the CAD primitives as
    ``layout_role=SCHEMATIC_ZONE`` so it can be mined for codes/capacities, but
    the rule engine must not promote it to the eight GIS business layers.
    """
    annotations = annotations or []
    items = [
        item for item in [*prims, *annotations]
        if item.geometry is not None and not item.geometry.is_empty
    ]
    report: Dict[str, Any] = {
        "detected": False,
        "method": "none",
        "cut_y": None,
        "anchor_text": "",
        "upper_members": 0,
        "lower_members": 0,
        "marked_primitives": 0,
        "marked_annotations": 0,
    }
    if len(items) < min_side_members * 2:
        return report

    ys = [float(item.geometry.centroid.y) for item in items]
    ymin, ymax = min(ys), max(ys)
    height = ymax - ymin
    if height <= 1e-9:
        return report
    # A few title-block/control objects can sit tens of kilometres away from
    # the actual sheet.  Use a robust canvas height for divider padding and
    # whitespace thresholds so such outliers cannot disable detection.
    ordered_ys = sorted(ys)
    lo = ordered_ys[int((len(ordered_ys) - 1) * 0.02)]
    hi = ordered_ys[int((len(ordered_ys) - 1) * 0.98)]
    canvas_height = max(hi - lo, height * 0.001)

    anchors = []
    for anno in annotations:
        text = str(anno.text_content or "").strip()
        if text and _SCHEMATIC_TITLE_RE.search(text):
            anchors.append((float(anno.geometry.centroid.y), text))

    cut_y: Optional[float] = None
    method = "none"
    anchor_text = ""
    if anchors:
        # For the stacked-plan convention the highest schematic title is the
        # divider.  A small relative padding keeps title/underline geometry in
        # the lower evidence region without touching the upper routing plan.
        anchor_y, anchor_text = max(anchors, key=lambda item: item[0])
        candidate = anchor_y + canvas_height * float(title_padding_ratio)
        lower_count = sum(y <= candidate for y in ys)
        upper_count = len(ys) - lower_count
        if lower_count >= min_side_members and upper_count >= min_side_members:
            cut_y = candidate
            method = "schematic_title"

    if cut_y is None:
        # Fallback: choose the largest interior horizontal whitespace gap.
        ordered = ordered_ys
        candidates = []
        gap_candidates = []
        for index, (left, right) in enumerate(zip(ordered, ordered[1:])):
            lower_count = index + 1
            upper_count = len(ordered) - lower_count
            gap = right - left
            if (
                lower_count < min_side_members
                or upper_count < min_side_members
                or gap < canvas_height * 0.06
            ):
                continue
            gap_candidates.append((gap, (left + right) / 2.0))
        if gap_candidates:
            # Evaluate each source line once. Repeatedly walking every CAD
            # vertex for every whitespace gap made large civil sheets stall.
            # Prefix counts preserve the same <= cut and orthogonality rule.
            from bisect import bisect_right
            primitive_ids = {id(item) for item in prims}
            line_rows = sorted([
                (y, item) for item, y in zip(items, ys)
                if id(item) in primitive_ids
                and _line_length(item.geometry) is not None
            ], key=lambda row: row[0])
            line_ys = [row[0] for row in line_rows]
            ortho_prefix = [0]
            for _, item in line_rows:
                ortho_prefix.append(ortho_prefix[-1] + int(_is_ortho_line(item.geometry)))
            for gap, candidate in gap_candidates:
                count = bisect_right(line_ys, candidate)
                if count:
                    ortho = ortho_prefix[count] / count
                    if ortho >= 0.60:
                        candidates.append((gap, ortho, candidate))
        if candidates:
            _, _, cut_y = max(candidates, key=lambda item: (item[0], item[1]))
            method = "whitespace_plus_orthogonality"

    if cut_y is None:
        return report

    lower_count = sum(y <= cut_y for y in ys)
    upper_count = len(ys) - lower_count
    if lower_count < min_side_members or upper_count < min_side_members:
        return report

    def mark(item: CADPrimitive) -> bool:
        if item.geometry.centroid.y > cut_y:
            return False
        attrs = item.block_attrs if isinstance(item.block_attrs, dict) else {}
        # Preserve more specific evidence roles such as TABLE, LEGEND and
        # INTERNAL_SCHEMATIC.  They are already non-business roles.
        if not attrs.get("layout_role"):
            attrs["layout_role"] = SCHEMATIC_ZONE
            attrs["layout_detector"] = method
            item.block_attrs = attrs
            return True
        return False

    marked_prims = sum(1 for item in prims if mark(item))
    marked_annos = sum(1 for item in annotations if mark(item))
    report.update({
        "detected": True,
        "method": method,
        "cut_y": float(cut_y),
        "anchor_text": anchor_text,
        "upper_members": upper_count,
        "lower_members": lower_count,
        "marked_primitives": marked_prims,
        "marked_annotations": marked_annos,
    })
    logger.info(
        "Stacked schematic detected (%s): cut_y=%.3f, upper=%d, lower=%d, marked=%d+%d",
        method, cut_y, upper_count, lower_count, marked_prims, marked_annos,
    )
    return report


def finalize_spatial_partition(
    primitives: Sequence[CADPrimitive],
    annotations: Optional[Sequence[CADPrimitive]] = None,
) -> Dict[str, Any]:
    """Consolidate all detectors into five auditable drawing regions.

    This runs after profile, stacked-schematic, table and legend detectors.
    It does not use non-physical geometry as a business candidate: every
    non-physical item receives a shared ``layout_role`` understood by the rule
    engine, while its text/layer/block evidence remains available upstream.
    The returned report contains a bbox, confidence and evidence for each
    detected region and an explicit detected/not-detected status for all five
    required classes.
    """
    annotations = list(annotations or [])
    primitives = list(primitives)
    primitive_ids = {id(item) for item in primitives}
    items = [
        item for item in [*primitives, *annotations]
        if item.geometry is not None and not item.geometry.is_empty
    ]
    required = [PHYSICAL, SCHEMATIC, LEGEND, MATERIAL_TABLE, TITLE_BLOCK]
    if not items:
        return {
            "regions": [],
            "coverage": {role: {"status": "not_detected", "count": 0} for role in required},
            "role_counts": {},
            "source_crs_note": "source CAD coordinates",
        }

    # Strong textual anchors may be parsed separately from primitives.  Mark
    # them now so they participate in region bounds and cannot leak into GIS.
    for annotation in annotations:
        text = str(annotation.text_content or "").strip()
        if not text:
            continue
        attrs = annotation.block_attrs if isinstance(annotation.block_attrs, dict) else {}
        if _SCHEMATIC_TITLE_RE.search(text):
            attrs["layout_role"] = SCHEMATIC_ZONE
            attrs["layout_detector"] = "schematic_title_text"
        elif _LEGEND_TEXT_RE.fullmatch(text):
            attrs["layout_role"] = LEGEND
            attrs["layout_detector"] = "legend_title_text"
        elif _MATERIAL_TEXT_RE.fullmatch(text):
            attrs["layout_role"] = MATERIAL_TABLE
            attrs["layout_detector"] = "material_header_text"
        elif _TITLE_BLOCK_TEXT_RE.fullmatch(text):
            attrs["layout_role"] = TITLE_BLOCK
            attrs["layout_detector"] = "title_block_text"
        annotation.block_attrs = attrs

    points = [
        (float(item.geometry.centroid.x), float(item.geometry.centroid.y))
        for item in items
    ]
    canvas = main_canvas(points, pct=2.0)
    nonzero = [value for value in (canvas["w"], canvas["h"]) if value > 1e-9]
    eps = max(min(nonzero, default=1.0) * 0.035, 1e-6)

    def normalized_role(item: CADPrimitive) -> str:
        raw = str((item.block_attrs or {}).get("layout_role") or "")
        return _REPORT_ROLE_MAP.get(raw, PHYSICAL if not raw else SCHEMATIC)

    # TABLE is sometimes used for both BOM and title block. Reclassify a grid
    # and every annotation inside its bounds only when it contains strong
    # anchors. This lets Cable FO/BOM cells support semantic extraction while
    # preventing their geometry/text from leaking into business GIS layers.
    table_items = [
        item for item in items
        if str((item.block_attrs or {}).get("layout_role") or "") in {TABLE, MATERIAL_TABLE}
    ]
    if table_items:
        table_pts = [
            (float(item.geometry.centroid.x), float(item.geometry.centroid.y))
            for item in table_items
        ]
        _, table_groups = spatial_dbscan(table_pts, eps=max(eps, 1e-6), min_samples=1)
        title_anchors = [annotation for annotation in annotations
                         if str((annotation.block_attrs or {}).get("layout_role") or "") == TITLE_BLOCK]
        material_anchors = [annotation for annotation in annotations
                            if str((annotation.block_attrs or {}).get("layout_role") or "") == MATERIAL_TABLE]
        for members in table_groups.values():
            group = [table_items[index] for index in members]
            minx = min(item.geometry.bounds[0] for item in group)
            miny = min(item.geometry.bounds[1] for item in group)
            maxx = max(item.geometry.bounds[2] for item in group)
            maxy = max(item.geometry.bounds[3] for item in group)
            pad = max(maxx - minx, maxy - miny, eps) * 0.04
            title_hits = [
                item for item in title_anchors
                if minx - pad <= item.geometry.centroid.x <= maxx + pad
                and miny - pad <= item.geometry.centroid.y <= maxy + pad
            ]
            material_hits = [
                item for item in material_anchors
                if minx - pad <= item.geometry.centroid.x <= maxx + pad
                and miny - pad <= item.geometry.centroid.y <= maxy + pad
            ]
            if len(title_hits) >= 2 and len(title_hits) > len(material_hits):
                target_role = TITLE_BLOCK
                detector = "table_grid_plus_title_anchors"
            elif len(material_hits) >= 2:
                target_role = MATERIAL_TABLE
                detector = "table_grid_plus_material_anchors"
            else:
                continue
            contained_annotations = [
                item for item in annotations
                if minx - pad <= item.geometry.centroid.x <= maxx + pad
                and miny - pad <= item.geometry.centroid.y <= maxy + pad
            ]
            for item in [*group, *contained_annotations]:
                attrs = item.block_attrs if isinstance(item.block_attrs, dict) else {}
                attrs["layout_role"] = target_role
                attrs["layout_detector"] = detector
                item.block_attrs = attrs

    by_role: Dict[str, List[CADPrimitive]] = defaultdict(list)
    for item in items:
        by_role[normalized_role(item)].append(item)

    base_confidence = {
        PHYSICAL: 0.84,
        SCHEMATIC: 0.88,
        LEGEND: 0.93,
        MATERIAL_TABLE: 0.86,
        TITLE_BLOCK: 0.88,
    }
    regions: List[Dict[str, Any]] = []
    role_counts: Dict[str, int] = {}
    for role in required:
        role_items = by_role.get(role, [])
        role_counts[role] = len(role_items)
        if not role_items:
            continue
        role_points = [
            (float(item.geometry.centroid.x), float(item.geometry.centroid.y))
            for item in role_items
        ]
        # Physical routes can be spatially sparse but form one operational
        # plan.  Non-physical tables/legends use the tighter sheet-scale eps.
        role_eps = eps * (2.5 if role == PHYSICAL else 1.25)
        if role == SCHEMATIC and any(
            _SCHEMATIC_TITLE_RE.search(str(item.text_content or ""))
            for item in role_items
        ):
            groups = {0: list(range(len(role_items)))}
        else:
            _, groups = spatial_dbscan(role_points, eps=max(role_eps, 1e-6), min_samples=1)
        for sequence, members in enumerate(groups.values(), start=1):
            group = [role_items[index] for index in members]
            minx = min(item.geometry.bounds[0] for item in group)
            miny = min(item.geometry.bounds[1] for item in group)
            maxx = max(item.geometry.bounds[2] for item in group)
            maxy = max(item.geometry.bounds[3] for item in group)
            detectors = sorted({
                str((item.block_attrs or {}).get("layout_detector") or "")
                for item in group
                if (item.block_attrs or {}).get("layout_detector")
            })
            anchor_text = sorted({
                str(item.text_content).strip()
                for item in group
                if item.text_content and (
                    _SCHEMATIC_TITLE_RE.search(str(item.text_content))
                    or _LEGEND_TEXT_RE.fullmatch(str(item.text_content).strip())
                    or _MATERIAL_TEXT_RE.fullmatch(str(item.text_content).strip())
                    or _TITLE_BLOCK_TEXT_RE.fullmatch(str(item.text_content).strip())
                )
            })
            confidence = base_confidence[role]
            if detectors:
                confidence += 0.04
            if anchor_text:
                confidence += 0.04
            if role == SCHEMATIC and any(
                str((item.block_attrs or {}).get("layout_role") or "") == "DETAIL_LAYOUT"
                for item in group
            ) and not anchor_text:
                confidence = min(confidence, 0.72)
            confidence = round(min(confidence, 0.99), 3)
            zone_id = f"{role}-{sequence:02d}"
            primitive_count = sum(id(item) in primitive_ids for item in group)
            annotation_count = len(group) - primitive_count
            region = {
                "zone_id": zone_id,
                "role": role,
                "bbox": [float(minx), float(miny), float(maxx), float(maxy)],
                "confidence": confidence,
                "primitive_count": primitive_count,
                "annotation_count": annotation_count,
                "evidence": detectors + [f"anchor:{text}" for text in anchor_text[:8]],
            }
            regions.append(region)
            for item in group:
                attrs = item.block_attrs if isinstance(item.block_attrs, dict) else {}
                attrs["spatial_role"] = role
                attrs["spatial_zone_id"] = zone_id
                attrs["spatial_confidence"] = confidence
                if role != PHYSICAL and not attrs.get("layout_role"):
                    attrs["layout_role"] = {
                        SCHEMATIC: SCHEMATIC_ZONE,
                        LEGEND: LEGEND,
                        MATERIAL_TABLE: MATERIAL_TABLE,
                        TITLE_BLOCK: TITLE_BLOCK,
                    }[role]
                    attrs["layout_detector"] = "final_spatial_partition"
                item.block_attrs = attrs

    coverage = {
        role: {
            "status": "detected" if any(region["role"] == role for region in regions) else "not_detected",
            "count": sum(region["role"] == role for region in regions),
        }
        for role in required
    }
    return {
        "regions": regions,
        "coverage": coverage,
        "role_counts": role_counts,
        "canvas": canvas,
        "cluster_eps": eps,
        "source_crs_note": "source CAD coordinates",
    }
