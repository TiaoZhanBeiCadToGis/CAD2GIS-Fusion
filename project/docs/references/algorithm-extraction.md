# 开源插件可参考算法提取与详解

> 来源：`docs/references/cad_to_gis_convert/services/conversion_service.py`
> 本文档将开源插件中有参考价值的算法逐个提取，给出完整的伪代码、流程图、复杂度分析和本项目适用场景。
> **注意：本文档仅作参考，实际开发时根据项目标准 [STD-XX] 重新实现。**

---

## 算法总览

| # | 算法 | 源函数 | 适用模块 | 参考价值 | 页码 |
|---|------|--------|---------|---------|------|
| 1 | 端点网格对齐 | `_grid_snap_lines()` | preprocessor.py | ★★★ | 下文 |
| 2 | 鲁棒线段合并 | `_merge_lines_robust()` | preprocessor.py | ★★★ | 下文 |
| 3 | 图论贪心缝合 | `_merge_lines_graph()` | preprocessor.py | ★★★★ | 下文 |
| 4 | INSERT实例空间分配 | `_assign_block_instance_ids()` | annotation_processor.py | ★★★ | 下文 |
| 5 | 几何集合降维 | `_collapse_gc_preserve_multis()` | input_parser.py / preprocessor.py | ★★ | 下文 |
| 6 | 线性几何提取 | `_extract_lineal()` | preprocessor.py | ★★ | 下文 |
| 7 | INSERT元数据提取 | `_extract_block_meta()` | input_parser.py | ★★ | 下文 |
| 8 | 断线合并组合策略 | 三级fallback链 | preprocessor.py | ★★★★ | 下文 |

---

## 算法1：端点网格对齐（Grid Snap）

### 1.1 问题

CAD图纸中断线的端点理论上应该重合，但因绘图精度误差，实际坐标有微小偏移（如0.0001单位）。直接用 `linemerge` 要求端点完全相同才能合并，导致大量本应连通的线段无法合并。

### 1.2 算法思路

将端点坐标"吸附"到容差网格上：`q(x) = round(x / tol) * tol`。中间点保持原样，只动端点。

### 1.3 完整伪代码

```
输入: lines: List[LineString], tol: float (容差)
输出: lines_snapped: List[LineString] (端点对齐后的线段)

若 tol <= 0 或 lines 为空 → 原样返回

定义 q(x) = round(x / tol) * tol   // 将x吸附到最近的tol整数倍

对每条 LineString ls:
    coords = ls 的坐标列表
    若 len(coords) < 2 → 跳过

    head = (q(coords[0].x), q(coords[0].y))        // 首点对齐
    tail = (q(coords[-1].x), q(coords[-1].y))       // 尾点对齐
    mid  = coords[1:-1]                              // 中间点不动

    new_coords = [head] + mid + [tail]

    // 去重：相邻相同点只保留一个
    clean = [new_coords[0]]
    for p in new_coords[1:]:
        if p != clean[-1]:
            clean.append(p)

    若 len(clean) >= 2 且 LineString(clean).length > 0:
        加入结果
```

### 1.4 示例

```
tol = 0.5, 原始端点 (100.12, 200.37)

q(100.12) = round(100.12 / 0.5) * 0.5 = round(200.24) * 0.5 = 200 * 0.5 = 100.0
q(200.37) = round(200.37 / 0.5) * 0.5 = round(400.74) * 0.5 = 401 * 0.5 = 200.5

对齐后: (100.0, 200.5)
另一条线的端点 (100.08, 200.41) 也对齐到 (100.0, 200.5) → 两者重合 → 可合并
```

### 1.5 关键特性

| 特性 | 说明 |
|------|------|
| 只动端点 | 中间点不变，保持线段形状精度 |
| 去重保护 | 对齐后首尾可能相同，去重避免退化 |
| 长度检查 | 零长度线段（端点对齐后重合）被过滤 |
| 时间复杂度 | O(N)，N = 总坐标点数 |
| 空间复杂度 | O(N) |

### 1.6 在本项目中的适用场景

**模块：** `cad2gis/preprocessor.py` → `merge_broken_lines()`

**调用时机：** 在 `unary_union` + `linemerge` 之前，先用 grid_snap 对齐端点，使原本因微小偏移无法合并的断线能够连通。

**与 [STD-07] 的关系：** Grid snap 只修改端点，不影响 is_closed 标记的判定逻辑。闭合检测应在 snap 之前完成。

---

## 算法2：鲁棒线段合并（Robust Merge）

### 2.1 问题

将多条线段合并为尽可能少的连通路径。CAD图纸中一根管道可能被画成多段LINE，需要还原为一条完整线。

### 2.2 算法思路

两级策略：
1. **tol > 0**：先 grid_snap 对齐端点 → `unary_union` 去重 → `linemerge` 合并
2. **tol ≤ 0**：直接 `unary_union` + `linemerge`（要求端点精确重合）

### 2.3 完整伪代码

```
输入: lines: List[LineString], tol: float
输出: LineString | MultiLineString | None

若 lines 为空 → 返回 None

try:
    // 第一步：端点对齐（可选）
    if tol > 0:
        L1 = grid_snap_lines(lines, tol)
    else:
        L1 = lines

    若 L1 为空 → 返回 None

    // 第二步：几何并集（去除重叠部分）
    U = unary_union(L1)

    // 第三步：线合并（首尾相连的线段合并为一条）
    M = linemerge(U)

    若 M 非空 → 返回 M
except:
    返回 None
```

### 2.4 核心API说明

| Shapely API | 功能 | 行为 |
|-------------|------|------|
| `unary_union(geoms)` | 几何并集 | 重叠部分合并为一条，消除重复 |
| `linemerge(geom)` | 线段连通合并 | 首尾相接的LineString合并为更长的LineString；不相接的返回MultiLineString |

### 2.5 关键特性

| 特性 | 说明 |
|------|------|
| 幂等性 | 多次调用结果相同 |
| 自适应精度 | tol=0 严格合并，tol>0 容差合并 |
| 失败安全 | 异常时返回None，不崩溃 |
| 依赖Shapely | 核心计算由GEOS引擎完成，性能好 |

### 2.6 局限性

- `linemerge` 只合并**端点精确重合**的线段，因此 tol=0 时可能漏合并
- 对于分叉线网（一条线分叉为多条），只能生成 MultiLineString，不会选择主路径
- 大量线段时 `unary_union` 可能较慢（O(N log N) 到 O(N²)）

### 2.7 在本项目中的适用场景

**模块：** `cad2gis/preprocessor.py` → `merge_broken_lines()`

**使用方式：** 作为第一级合并策略，快速合并简单的首尾相接线段。无法合并的交给算法3（图论缝合）处理。

---

## 算法3：图论贪心缝合（Graph Stitch）

### 3.1 问题

鲁棒合并依赖 Shapely 的 `linemerge`，对于环形闭合路径、分叉路口、多点交汇等复杂拓扑可能失败。需要一个更灵活的算法，能按拓扑关系逐段缝合。

### 3.2 核心思想

将线段网络建模为**无向图**：
- **节点** = 线段端点（容差范围内视为同一节点）
- **边** = 线段本身

然后从**非2度节点**（分叉点或端点）出发，沿2度节点（中间过渡点）贪心遍历，构建最长路径。

### 3.3 图论基础

```
度数(degree)定义：
  - 0度：孤立点
  - 1度：线段末端（端点/悬挂点）
  - 2度：线段中间过渡点（恰好两条线段在此相连）
  - 3度及以上：分叉点/交叉口

路径构建规则：
  - 从 1度 或 ≥3度 节点出发
  - 沿 2度 节点前进（直行）
  - 遇到非2度节点时停止（到达分叉或端点）
  - 全部2度的环：从任意未访问边开始，绕一圈回来
```

### 3.4 完整伪代码

```
输入: lines: List[LineString], tol: float
输出: LineString | MultiLineString | None

第一步：构建图
─────────────────────
endpoints = []
对每条线段 ls:
    coords = ls 的坐标列表
    若 len(coords) < 2 → 跳过
    a = (q(coords[0].x), q(coords[0].y))    // 首端点吸附
    b = (q(coords[-1].x), q(coords[-1].y))   // 尾端点吸附
    endpoints.append((a, b, coords))

// 邻接表 + 度数
node_deg = {}     // 节点 → 度数
adj = {}          // 节点 → 相邻边列表
edges = []        // 边列表: (节点a, 节点b, 原始坐标)
used_edge = [False] * len(edges)

for i, (a, b, coords) in enumerate(endpoints):
    edges.append((a, b, coords))
    adj[a].append(i)
    adj[b].append(i)
    node_deg[a] += 1
    node_deg[b] += 1

第二步：从非2度节点出发构建路径
─────────────────────────────────
def build_path(start_node):
    path = []       // 最终坐标列表
    cur = start_node
    while True:
        // 找下一条未使用的邻接边
        nxt = None
        for ei in adj[cur]:
            if not used_edge[ei]:
                nxt = ei
                break
        if nxt is None → 退出循环

        used_edge[nxt] = True
        a, b, coords = edges[nxt]

        // 判断方向：如果当前节点是a，正向走；如果是b，反向走
        if a == cur:
            seg = coords        // 正向
            other = b
        else:
            seg = reversed(coords)  // 反向
            other = a

        // 拼接坐标
        if path 为空:
            path.extend(seg)
        else:
            // 去掉重复的连接点
            if path[-1] == seg[0]:
                path.extend(seg[1:])
            else:
                path.extend(seg)

        // 遇到非2度节点 → 停止（到达分叉或末端）
        if node_deg[other] != 2:
            cur = other
            break
        cur = other
    return path

merged = []
for node, deg in node_deg.items():
    if deg != 2:    // 从端点和分叉点出发
        while 存在未使用的邻接边:
            coords = build_path(node)
            if len(coords) >= 2:
                merged.append(LineString(coords))

第三步：处理全2度环（闭合回路）
──────────────────────────────
for ei, used in enumerate(used_edge):
    if not used:    // 还有未访问的边 → 一定是闭合环
        从这条边开始，沿2度节点绕一圈
        合并为 LineString

第四步：输出
────────────
if merged 为空 → 返回 None
if len(merged) == 1 → 返回 LineString
else → 返回 MultiLineString(merged)
```

### 3.5 图解示例

```
输入线段：A-B, B-C, C-D, C-E, F-G

        A ── B ── C ── D
                   │
                   E
        F ── G

构建图：
  节点度数: A=1, B=2, C=3, D=1, E=1, F=1, G=1
  分叉点: C (度=3)
  过渡点: B (度=2)
  端点: A, D, E, F, G (度=1)

路径构建：
  从A出发 → A-B-C (C度=3，停) → 路径1: A-B-C
  从C出发 → C-D (D度=1，停)     → 路径2: C-D
  从C出发 → C-E (E度=1，停)     → 路径3: C-E
  从F出发 → F-G (G度=1，停)     → 路径4: F-G

输出：MultiLineString([A-B-C, C-D, C-E, F-G])
```

### 3.6 闭合环示例

```
输入线段：A-B, B-C, C-A

所有节点度数都是2（纯环），没有非2度起点。

第三步处理：从任意未访问边(A-B)开始，沿2度节点：
  A → B → C → A → 闭合

输出：LineString([A, B, C, A])
```

### 3.7 关键特性

| 特性 | 说明 |
|------|------|
| 处理分叉 | 在分叉点自动截断，不会错误合并不同路径 |
| 处理闭合环 | 全2度节点构成环时也能正确处理 |
| 方向感知 | 反向遍历时自动翻转坐标序列 |
| 贪心策略 | 不保证全局最优，但实用性好 |
| 时间复杂度 | O(V + E)，V=节点数，E=边数 |
| 空间复杂度 | O(V + E) |

### 3.8 在本项目中的适用场景

**模块：** `cad2gis/preprocessor.py` → `merge_broken_lines()`

**使用方式：** 作为鲁棒合并的补充。当 `_merge_lines_robust()` 因分叉或环而失败时，用此算法兜底。

**与 [STD-07] 的关系：** 闭合环的输出是首尾重合的 LineString，可以配合 `is_closed=True` 标记使用。算法本身不判定闭合，由上层路由决定。

---

## 算法4：INSERT实例空间分配（Block Instance Assignment）

### 4.1 问题

在OGR路径下，INSERT被展开为线段，失去了与原始INSERT点的关联。需要将展开后的线段重新分配回其所属的INSERT实例，才能按实例分组合并。

本项目虽然使用"位置重采集"策略 [STD-06]，不展开INSERT，但此算法的空间匹配思路可用于**标注空间关联**（annotation_processor.py）。

### 4.2 算法思路

两遍扫描：
1. **第一遍**：对每条线段，用STRtree在同名INSERT点中找最近邻，记录距离
2. **学习匹配半径**：根据所有线段到最近INSERT的距离分布，自动学习每种block_name的合理匹配半径
3. **第二遍**：距离在匹配半径内的线段分配给该INSERT实例

### 4.3 完整伪代码

```
输入: lines_gdf: GeoDataFrame (线段), inserts: List[INSERT信息], tol_eff: float
输出: lines_gdf 新增 '_blk_id' 列

第一步：构建空间索引
──────────────────
ins_df = DataFrame(inserts)  // block_name, x, y, rot, sx, sy, sz, layer
ins_df.geometry = Point(x, y) for each insert

// 按 block_name 分组，每组建一个STRtree
trees = {}
name_groups = {}
for name, sub in ins_df.groupby('block_name'):
    trees[name] = STRtree(sub.geometry)
    name_groups[name] = sub

第二步：最近邻查找
──────────────────
nearest_id = [None] * len(lines_gdf)
nearest_dist = [inf] * len(lines_gdf)

for i, (line_centroid, block_name) in enumerate(lines_gdf):
    if block_name in trees:
        idx = trees[block_name].nearest(line_centroid)
        ins_row = name_groups[block_name].iloc[idx]
        d = line_centroid.distance(ins_row.geometry)
        nearest_id[i] = (block_name, idx)
        nearest_dist[i] = d

第三步：自动学习匹配半径
──────────────────────
max_by_name = {}
for name, distances in group_by_block_name(nearest_dist):
    if len(distances) >= 8:
        p80 = percentile(distances, 80)
        p50 = percentile(distances, 50)
        R = max(3 * tol_eff, min(max(p80*1.5, p50*2.0), p80*3.0))
    else:
        R = max(10 * tol_eff, 1.0)    // 样本不足，用保守值
    max_by_name[name] = R

第四步：分配实例ID
──────────────────
blk_ids = [None] * len(lines_gdf)
for i, nid in enumerate(nearest_id):
    if nid is None → 跳过
    name, j = nid
    R = max_by_name[name]
    if nearest_dist[i] <= R:
        blk_ids[i] = f"{name}#{j}"   // 如 "天线#3"

lines_gdf['_blk_id'] = blk_ids
```

### 4.4 匹配半径学习策略详解

这是该算法最精妙的部分。核心思想：**不同类型的block有不同的空间尺度**，不能用统一半径。

```
场景1：小型设备（如井盖）
  - block直径约1米
  - 80%线段距INSERT < 0.5m
  - p80=0.5 → R = max(0.9, min(0.75, 1.0)) = 0.9m

场景2：大型建筑（如机房）
  - block直径约20米
  - 80%线段距INSERT < 10m
  - p80=10 → R = max(0.9, min(15, 30)) = 15m

场景3：样本不足（仅2条线段）
  - 无法统计 → 保守用 10 * tol_eff
```

| 样本数 | 策略 | 公式 |
|--------|------|------|
| ≥ 8 | 统计学习 | R = max(3×tol, min(max(p80×1.5, p50×2.0), p80×3.0)) |
| < 8 | 保守默认 | R = max(10×tol, 1.0) |

### 4.5 关键特性

| 特性 | 说明 |
|------|------|
| 按名分组 | 同名block才匹配，避免跨类型误匹配 |
| 自适应半径 | 自动学习每种block的空间尺度 |
| 统计鲁棒 | 用p80而非max，不受异常值干扰 |
| STRtree加速 | 空间索引O(log N)查询，非暴力O(N) |
| 未匹配安全 | 无法匹配的线段blk_id=None，不强制分配 |

### 4.6 在本项目中的适用场景

**模块：** `cad2gis/annotation_processor.py` → `spatial_join()`

**改造方向：**

原始用途是将线段分配给INSERT实例。本项目改为：**将TEXT/MTEXT注记分配给最近的非注记图元**。

```
原始：线段 → 最近INSERT点（同名优先）
改造：注记 → 最近图元（同图层优先）

学习半径策略可复用：
  - 通信工程图纸中，"光缆段A"注记通常距光缆线 < 5m
  - "机房"注记通常距机房面 < 3m
  - 通过统计学习自动确定匹配半径
```

---

## 算法5：几何集合降维（GeometryCollection Collapse）

### 5.1 问题

OGR读取DXF时，某些实体（特别是被inline展开的INSERT）会产生 `GeometryCollection`，包含混合的 Point、LineString、Polygon。需要按类型拆分并合并同类几何。

### 5.2 算法思路

递归遍历 GeometryCollection，将子几何分为 Point/LineString/Polygon 三类，同类合并。

### 5.3 完整伪代码

```
输入: sgeom: Shapely几何对象（可能是任意类型）
输出: Dict[str, Geometry]  // "LINE"/"POLYGON"/"POINT" → 合并后的几何

pts = [], lines = [], polys = []

def visit(g):
    if g 为空 → 返回
    if g 是 Point → pts.append(g)
    if g 是 MultiPoint → pts.extend(g.geoms)
    if g 是 LineString 且 length > 0 → lines.append(g)
    if g 是 MultiLineString → lines.extend(长度>0的子线段)
    if g 是 Polygon → polys.append(g)
    if g 是 MultiPolygon → polys.extend(g.geoms)
    if g 是 GeometryCollection → 递归visit每个子几何

visit(sgeom)

out = {}
if lines 非空:
    merged = linemerge(unary_union(lines))   // 线段合并
    out["LINE"] = merged

if polys 非空:
    out["POLYGON"] = unary_union(polys)      // 面合并

if pts 非空:
    if len(pts) == 1: out["POINT"] = pts[0]
    else: out["POINT"] = MultiPoint(pts)
```

### 5.4 关键特性

| 特性 | 说明 |
|------|------|
| 递归深度 | 理论无限，实际DXF嵌套不超过3层 |
| 同类合并 | 线段自动合并，面自动合并，避免碎片 |
| 保留Multi | MultiLineString/MultiPolygon不会被拆散 |
| 空值安全 | 跳过空几何和None |

### 5.5 在本项目中的适用场景

**模块：** `cad2gis/input_parser.py` 或 `cad2gis/preprocessor.py`

**场景：** 解析3DFACE、SOLID等罕见实体类型时，可能产生混合几何。此算法可作为几何规范化的后处理步骤。

**注意：** 本项目用ezdxf解析，一般不会产生GeometryCollection，此算法作为防御性编程手段备用。

---

## 算法6：线性几何提取（Extract Lineal）

### 6.1 问题

从任意几何中提取纯线状几何（LineString或MultiLineString），丢弃点、面等非线部分。

### 6.2 完整伪代码

```
输入: geom: 任意Shapely几何
输出: LineString | MultiLineString | None

if geom 为 None → 返回 None
if geom 是 LineString 或 MultiLineString → 直接返回（非空时）
if geom 是 GeometryCollection:
    lines = 收集所有 LineString 和 MultiLineString 子几何
    if lines 为空 → 返回 None
    try:
        return linemerge(unary_union(lines))    // 合并
    except:
        return MultiLineString([展平所有线段])   // fallback
返回 None
```

### 6.3 在本项目中的适用场景

**模块：** `cad2gis/preprocessor.py` → `fix_geometries()`

**场景：** 几何修复后，某些 LineString 可能退化为 Point 或产生混合集合。用此算法清洗，确保路由到 LINE 的图元只包含线状几何。

---

## 算法7：INSERT元数据提取（Block Meta Extraction）

### 7.1 问题

从INSERT实体提取块名、插入点坐标、旋转角、缩放因子、属性标签等信息。

### 7.2 提取字段对照

| ezdxf属性 | 提取字段名 | 类型 | 说明 |
|-----------|-----------|------|------|
| `dxf.name` | `block_name` | str | 块定义名称 |
| `dxf.insert` | `BLK_X/Y/Z` | float | 插入点坐标 |
| `dxf.rotation` | `BLK_ROT` | float | 旋转角（度） |
| `dxf.xscale` | `BLK_SX` | float | X缩放 |
| `dxf.yscale` | `BLK_SY` | float | Y缩放 |
| `dxf.zscale` | `BLK_SZ` | float | Z缩放 |
| `attribs()` | `ATT_{TAG}` | str | 属性标签键值对 |

### 7.3 属性标签清洗规则

```python
# 原始 tag → 清洗后 key
# "设备类型" → "ATT_设备类型"  (保留中文)
# "Voltage Level" → "ATT_VOLTAGE_LEVEL"  (非字母数字替换为_)
tag_cleaned = "ATT_" + re.sub(r"[^0-9A-Za-z_]+", "_", tag.upper())
```

### 7.4 与本项目 input_parser.py 的对比

| 设计点 | 开源插件 `_extract_block_meta()` | 本项目 `_extract_insert_entity()` |
|--------|--------------------------------|----------------------------------|
| 输出格式 | 扁平dict (`BLK_X`, `BLK_ROT`, `ATT_*`) | `CADPrimitive` 对象 |
| 坐标存储 | `BLK_X/Y/Z` 作为属性 | `geometry=Point(x, y)` |
| 方向角 | 存原始rotation（CAD角） | 转为GIS方位角 [STD-08] |
| 属性键 | `ATT_` + 清洗后的tag | `att_` + 原始tag |
| Handle | 不提取 | 必须提取 [STD-01] |

### 7.5 在本项目中的适用场景

**模块：** `cad2gis/input_parser.py` → `_extract_insert_entity()`

**已实现差异：** 本项目的实现已经参考了此算法的提取逻辑，但做了以下改造：
- 方向角从CAD角转为GIS方位角
- 属性键名保留原始tag（不做大写清洗），存入 `block_attrs` dict
- 几何统一为 Shapely Point

---

## 算法8：断线合并三级Fallback策略

### 8.1 问题

线段合并没有"万能"算法，不同场景需要不同策略。开源插件采用**三级降级**保证总能得到结果。

### 8.2 策略链

```
一级: _merge_lines_robust(lines, tol)
  │   grid_snap + unary_union + linemerge
  │   适用: 简单首尾相接，容差范围内可合并
  │   失败: 分叉、环、拓扑复杂
  │
  ├── 成功 → 返回合并结果
  │
  └── 失败 ↓

二级: _merge_lines_graph(lines, tol)
  │   图论贪心缝合
  │   适用: 分叉、环、多路径交汇
  │   失败: 几乎不会失败（总能产出MultiLineString）
  │
  ├── 成功 → 返回合并结果
  │
  └── 失败 ↓

三级: _as_single_multiline(lines)
      将所有线段打包为一个MultiLineString
      保底策略，不做任何合并
```

### 8.3 在本项目中的集成方式

```python
# cad2gis/preprocessor.py 中的 merge_broken_lines() 建议实现

def merge_broken_lines(primitives: List[CADPrimitive],
                       tol: float = 0.2) -> List[CADPrimitive]:
    """断线合并 [参照开源插件三级fallback策略]"""
    # 按图层+is_closed分组
    groups = group_by(primitives, key=lambda p: (p.layer, p.is_closed))

    results = []
    for (layer, is_closed), group in groups.items():
        lines = [p.geometry for p in group if isinstance(p.geometry, LineString)]
        if not lines:
            results.extend(group)
            continue

        # 三级fallback
        merged = _merge_lines_robust(lines, tol)
        if merged is None:
            merged = _merge_lines_graph(lines, tol)
        if merged is None:
            merged = _as_single_multiline(lines)

        # 构建合并后的CADPrimitive
        prim = group[0]  # 取第一个的属性作为代表
        prim.geometry = merged
        results.append(prim)

    return results
```

### 8.4 注意事项

| 注意点 | 说明 |
|--------|------|
| 合并后Handle | 多条线段合并为一条，Handle应取哪个？建议保留第一条的Handle，其余存入 xdata |
| is_closed保留 | 合并不改变 is_closed 标记。如果原来闭合，合并后仍然标记为闭合 |
| 属性冲突 | 合并的线段可能有不同属性（颜色、线型），需明确保留策略 |
| 分组合并范围 | 按图层分组合并，不要跨图层合并（否则属性混乱） |

---

## 附录：算法依赖关系图

```
                    ┌─────────────────────┐
                    │  preprocessor.py     │
                    │  merge_broken_lines()│
                    └──────────┬──────────┘
                               │ 调用
              ┌────────────────┼────────────────┐
              ▼                ▼                ▼
    ┌─────────────────┐ ┌──────────────┐ ┌──────────────────┐
    │ 算法1: grid_snap │ │ 算法2: robust │ │ 算法3: graph     │
    │ 端点对齐         │ │ 线段合并      │ │ 贪心缝合         │
    └────────┬────────┘ └──────┬───────┘ └──────────────────┘
             │                 │
             └──── 算法2调用 ──┘
                   grid_snap

    ┌──────────────────────────────────────────────────────┐
    │  annotation_processor.py                              │
    │  spatial_join()                                       │
    └──────────────────────┬───────────────────────────────┘
                           │ 参考思路
                  ┌────────▼────────┐
                  │ 算法4: INSERT   │
                  │ 实例空间分配     │
                  │ (STRtree+学习半径)│
                  └─────────────────┘

    ┌──────────────────────────────────────────────────────┐
    │  input_parser.py / preprocessor.py                    │
    │  几何规范化 (防御性)                                   │
    └──────────────────────┬───────────────────────────────┘
                           │
            ┌──────────────┼──────────────┐
            ▼              ▼              ▼
    ┌──────────────┐ ┌──────────┐ ┌──────────────┐
    │ 算法5: gc    │ │ 算法6:   │ │ 算法7:       │
    │ 降维         │ │ 线性提取  │ │ INSERT元数据  │
    └──────────────┘ └──────────┘ └──────────────┘
```

---

## 附录：参数推荐值

| 参数 | 推荐值 | 适用场景 | 说明 |
|------|--------|---------|------|
| `tol` (grid_snap) | 0.2 | 一般CAD图纸 | 单位与图纸坐标一致（米） |
| `tol` (grid_snap) | 0.001 | 高精度工程图 | 微米级精度 |
| `tol` (grid_snap) | 1.0 | 概略规划图 | 米级精度 |
| `line_merge_tol` | 0.0 | 已知端点精确重合 | 不做grid_snap，直接精确合并 |
| `line_merge_tol` | 0.2 | 一般场景 | 同grid_snap推荐值 |
| `flat_dist` (曲线离散化) | 0.2 | SPLINE/ELLIPSE/ARC | 越小越精确，越慢 |
| 匹配半径最小值 | 3×tol | 算法4 | 避免半径过小导致漏匹配 |
| 匹配半径统计样本 | ≥ 8 | 算法4 | 少于8个样本时用保守值 |
