# 自动转换率提升方案（A→B→C→D 四路径）

> 日期：2026-07-31 | 状态：方案设计，等 v3 人工复核数据后动手
> 当前：摩洛哥 AGA 91.53%（486/531），review 45 条（43 条"0"层 + 2 条零碎制图层）
> 目标：路径 A → 95%+，A+B → 97%+，A+B+C → 98%+

---

## 瓶颈诊断

`semantic_mapper.py:48-67` 的自动接受逻辑：

```
match_type ∈ {exact_layer, code_prefix, layer_keyword, xdata_pattern, text_pattern}
  AND 无冲突 → auto accept (review_required=False)

match_type ∈ {geometry_pattern, none} → review (review_required=True)
```

45 条 review 全卡在 `geometry_pattern`（有几何形状但无语义匹配）或 `none`（完全未命中）。其中 43 条是"0"层（CAD 默认层，无图层名/CODE/文字），2 条是零碎制图层无匹配规则。

**核心问题**：`geometry_pattern` 只能分"点/线/面"三大类（如 4202012 未分类线），分不出"光缆还是管道"。但有些几何特征在 FTTH 语境下是**物理上不可混淆的**——这些可以安全升级为 auto。

**安全约束**：宁可保留 review 也不能 auto 一个错的。每条路径的判定条件必须是"不存在其他几何合理的解释"，不能是"大概率对"。

---

## 路径 A：几何特征硬推断（1 天，最安全，+3.8pp）

### 原理

FTTH 网络中各要素有不可混淆的几何特征，即使没有图层名也能推断：

```
入户缆段：0.5m ~ 3m（连接箱体到箱体或管井到箱体）
管道段：≥ 10m（管井间距至少 10m）
干线光缆：≥ 50m
机房/建筑轮廓：≥ 500㎡（100㎡ 以下可能是大型箱体或 SRO 片区）
箱体轮廓：2 ~ 10㎡（不可能更大）
```

这些是 **FTTH 网络设计的物理约束**，不是统计规律——3m 的管道在物理上不存在（管井间距不可能这么短），1.5m 的干线光缆也不存在。

### 判定规则（三条硬约束）

| 条件 | 判定类型 | 标准编码 | 为什么不可能有其他解释 |
|---|---|---|---|
| LineString 且 length < 3m | **光缆**（入户缆段） | 4203011 | 管道最短 10m+、干线 50m+。3m 以内的线只能是入户缆 |
| Polygon 且 area > 500㎡ | **机房**（建筑轮廓） | 4303013 | SRO/ZPM 有语义图层（非"0"层）；箱体 ≤ 10㎡。没有其他 Polygon 要素能达到这个面积 |
| Polygon 且 area < 5㎡ | **箱体**（箱体轮廓） | 4103011 | 机房 > 500㎡、SRO > 100㎡。5㎡ 以下只能是箱体 |

**不走几何推断的情况**（保留 review）：
- 3m ≤ LineString length ≤ 没有上限（分不出光缆 vs 管道）
- 5㎡ ≤ Polygon area ≤ 500㎡（分不出箱体 vs SRO vs 小机房）

### 实现方案

**方案 1（推荐）**：在 `rule_engine.py` 中新增 `match_by_geometric_extremes()`，插在 `geometry_pattern` 匹配之后，返回新的 `match_type = "geometric_extreme"`。

```python
# rule_engine.py 新增

GEOMETRIC_EXTREME_RULES = [
    # (geometry_type, condition_fn, target_code, target_name, match_type)
    ("LineString", lambda g: g.length < 3.0, "4203011", "光缆", "geometric_extreme_short_line"),
    ("Polygon",   lambda g: g.area > 500.0, "4303013", "机房", "geometric_extreme_large_polygon"),
    ("Polygon",   lambda g: g.area < 5.0,   "4103011", "箱体", "geometric_extreme_small_polygon"),
]

def match_by_geometric_extremes(prim: CADPrimitive) -> Optional[RuleMatch]:
    """几何硬约束推断——只在几何特征极端、FTTH语境下无其他可能时触发。"""
    geom = prim.geometry
    if geom is None:
        return None
    for geom_type, condition, code, name, match_kind in GEOMETRIC_EXTREME_RULES:
        if prim.geometry_type_name == geom_type and condition(geom):
            return RuleMatch(
                matched=True,
                match_type=match_kind,      # 新 match_type，不入 SEMANTIC_HIT_MATCH_TYPES
                target_code=code,
                target_name=name,
                mapping_type="1:1",
                ext_code=ExtCode.from_geometry_type(prim.geometry_type_name),
                r_value=0.60,               # 低于 semantic，高于纯 geometry_pattern(0.70→0.60)
            )
    return None
```

然后在 `semantic_mapper.py` 的 `SEMANTIC_HIT_MATCH_TYPES` 中**不加** `geometric_extreme_*`——这些走单独的 auto 逻辑：

```python
# semantic_mapper.py 修改

# 几何极端匹配——有物理约束支撑，可自动接受
GEOMETRIC_EXTREME_MATCH_TYPES = frozenset({
    "geometric_extreme_short_line",
    "geometric_extreme_large_polygon",
    "geometric_extreme_small_polygon",
})

def _should_review(rule_match, has_conflict=False):
    if has_conflict or not rule_match.matched:
        return True
    # 语义命中 → auto
    if rule_match.match_type in SEMANTIC_HIT_MATCH_TYPES:
        return False
    # 几何极端 → auto（有物理约束支撑）
    if rule_match.match_type in GEOMETRIC_EXTREME_MATCH_TYPES:
        return False
    # geometry_pattern / none → review
    return True
```

### 匹配顺序

现有 6 路匹配按 R 值降序：`exact_layer(0.95) → code_prefix(0.85) → layer_keyword(0.80) → xdata(0.80) → geometry(0.70) → text(0.65)`。

几何极端推断应插在 `geometry_pattern`（0.70）**之后**、`text_pattern`（0.65）**之前**——因为几何极端比通用几何兜底更可靠（有物理约束），但不如语义命中。

### 预期效果

路径 A 的覆盖面取决于 AGA "0"层要素的实际几何分布。等 v3 人工复核数据（特别是 16 条 0 层线的 CORRECT_TYPE）出来后可以精确估算。**预估**：20 条左右可安全 auto（15 条极短线 + 5 条大面积 Polygon），review 45 → 25，自动率 91.53% → **95.3%**。

### 测试

新增 8-10 条单测覆盖：
- 短线（2m）→ 光缆 auto
- 边界线（3.001m）→ 不触发，保持 geometry_pattern
- 长线（50m）→ 不触发
- 大面（800㎡）→ 机房 auto
- 中间面（200㎡）→ 不触发
- 小面（3㎡）→ 箱体 auto
- 0 层短线 + 近邻无设备 → 依然 auto（几何约束独立成立）
- 冲突场景：0 层短线但 LLM 判为管道 → 标 conflict → review（`_should_review` 中 `has_conflict` 优先）

---

## 路径 B：空间近邻投票（1-2 天，+1.9pp）

### 原理

FTTH 网络有强空间聚集性：

- 箱体群周围的短线 → 入户缆
- 机房周围的大面 → 建筑
- 管井之间的线 → 管道
- 已分类光缆旁边的线 → 大概率也是光缆

对路径 A 没覆盖的"0"层要素（如 30m 的线），看它的邻居是什么，加权投票。

### 算法

```python
# cad2gis/spatial_inference.py（新模块）

from shapely.strtree import STRtree

def spatial_neighbor_vote(
    prim: CADPrimitive,
    semantic_results: List[SemanticResult],  # 已分类的
    k: int = 10,                              # 近邻数
    radius: float = 50.0,                     # 搜索半径（米）
    vote_threshold: float = 0.6,              # 同类占比阈值
) -> Optional[Tuple[str, str, float]]:
    """空间近邻加权投票。

    对每个候选类型，计算 (同类邻居数 × 距离权重 × 置信度权重) / 总权重。
    如果最高分类型 > vote_threshold → 返回 (feature_type, standard_code, score)；
    否则 → None（保留 review）。
    """
    neighbors = _query_neighbors(prim.geometry, k, radius, semantic_results)
    if len(neighbors) < 3:       # 邻居太少，不可靠
        return None

    # 加权投票
    votes: Dict[str, float] = {}
    total_weight = 0.0
    for sr, dist in neighbors:
        # 距离权重：高斯衰减 σ=radius/3
        w_dist = math.exp(-0.5 * (dist / (radius / 3)) ** 2)
        # 置信度权重：语义命中的邻居权重大于几何兜底的
        w_conf = 1.0 if sr.mapping_type in SEMANTIC_HIT_MATCH_TYPES else 0.5
        w = w_dist * w_conf
        votes[sr.feature_type] = votes.get(sr.feature_type, 0) + w
        total_weight += w

    if total_weight == 0:
        return None

    best_type = max(votes, key=votes.get)
    best_score = votes[best_type] / total_weight

    if best_score < vote_threshold:
        return None

    # 反查 standard_code
    code = _code_for_type(best_type)  # 用 existing name→code 表
    return (best_type, code, best_score)
```

### 与现有代码的集成点

- `STRtree`：已有（`annotation_processor.py`、`topology_builder.py`）
- 近邻查询：复用 `topology_builder._nearest_geom_index` 的模式
- 置信度权重：`SEMANTIC_HIT_MATCH_TYPES` 已定义
- `name→code` 反表：`inspection.build_name_to_code` 已有

### 实现步骤

1. 新建 `cad2gis/spatial_inference.py`
2. 在 `semantic_mapper.fuse_results` 中调用：当 `rule_match.match_type == "geometry_pattern"` 时，尝试 `spatial_neighbor_vote`
3. 成功 → 升级 match_type 为 `"spatial_neighbor"` → auto accept
4. 失败 → 保持 `geometry_pattern` → review

### 预期效果

在路径 A 剩余 ~25 条 review 中，预计 5-10 条有足够密集的同类邻居（如"0"层短线嵌在箱体群中）。review 25 → 15，自动率 95.3% → **97.2%**。

### 风险与校准

| 风险 | 缓解 |
|---|---|
| 邻居投票"回声室"——已错的邻居带偏新判定 | 只对 `review_required=False`（auto accepted）的邻居计票 |
| 调参（k/radius/threshold）需要实际数据 | v3 人工复核后，在已标注行上跑 grid search 找最优参数 |
| 边界情况：0 层要素孤立无邻居 | 邻居 < 3 → 不投票，保留 review |

---

## 路径 C：拓扑角色推断（1 天，前提依赖，+1.0pp）

### 原理

0 层 LineString 的端点连接了谁，决定了它是什么：

```
端点A → 箱体PBO231 ──── LineString ──── 端点B → 箱体PBO232
                                           → 入户缆 (4203011)

端点A → 管井CH001  ──── LineString ──── 端点B → 管井CH002
                                           → 管道 (4204011)

端点A → 机房         ──── LineString ──── 端点B → (空)
                                           → 引入缆 (4203011)
```

### 前提依赖：CODE 关联策略修复

`topology_builder.link_endpoints_to_devices` 当前 ORIGINE/EXTREMITE 填充率仅 1.1%（5/464 线），因为 PBO CODE 被关联到了 LINE 而非 INSERT/Point（ISSUES §A2）。

**CODE 关联策略修复后**（1 天），INSTANCE_ID 填表率从 22% → 预计 40%+，ORIGINE/EXTREMITE 从 1.1% → 预计 15-20%。此时拓扑推断才可用。

### 实现

```python
# topology_builder.py 新增

def infer_type_by_topology(
    line_prim: CADPrimitive,
    device_map: Dict[str, str],  # handle → device_type (BOX/CHAMBER/BUILDING)
    tolerance: float = 1.0,
) -> Optional[Tuple[str, str]]:
    """通过端点连接的设备类型推断线要素类型。"""
    if line_prim.geometry_type_name != "LineString":
        return None
    coords = list(line_prim.geometry.coords)
    start_pt = Point(coords[0])
    end_pt = Point(coords[-1])

    start_dev = _find_device_at_point(start_pt, device_map, tolerance)
    end_dev = _find_device_at_point(end_pt, device_map, tolerance)

    # 两端都是箱体 → 入户缆
    if start_dev == "BOX" and end_dev == "BOX":
        return ("光缆", "4203011")
    # 一端箱体 + 另一端空 → 入户缆（末梢）
    if (start_dev == "BOX" and end_dev is None) or (end_dev == "BOX" and start_dev is None):
        return ("光缆", "4203011")
    # 两端都是管井 → 管道
    if start_dev == "CHAMBER" and end_dev == "CHAMBER":
        return ("管道", "4204011")

    return None  # 其他组合保留 review
```

### 预期效果

0 层 LineString 中端点落在已分类设备上的：预估 3-5 条。自动率 97.2% → **98.2%**。

---

## 路径 D：LLM 空间上下文兜底（0.5 天，仅 --enable-llm 时生效）

### 原理

对 A+B+C 都没覆盖的"0"层要素（~5-10 条），调用 LLM，把空间上下文作为 prompt。

### Prompt 构造

```python
def build_spatial_prompt(prim, neighbors: List[Tuple[SemanticResult, float]]) -> str:
    """构造空间上下文 prompt 给 LLM 判类型。"""
    geom_desc = f"{prim.geometry_type_name}"
    if prim.geometry_type_name == "LineString":
        geom_desc += f"，长度 {prim.geometry.length:.1f}m"
    elif prim.geometry_type_name == "Polygon":
        geom_desc += f"，面积 {prim.geometry.area:.0f}㎡，{len(prim.geometry.exterior.coords)} 顶点"

    ctx_lines = []
    for sr, dist in neighbors[:10]:
        ctx_lines.append(f"  - {sr.feature_type} ({sr.standard_code})，距离 {dist:.1f}m"
                        f"{' [语义命中]' if sr.mapping_type in SEMANTIC_HIT_MATCH_TYPES else ' [几何兜底]'}")

    return f"""你是电信FTTH网络工程师。以下CAD图元未标注图层名，请根据空间上下文判断类型。

目标图元：{geom_desc}，图层名="0"（无语义），无编号，无文字标注。
周围要素（50m内）：
{chr(10).join(ctx_lines)}

这个图元最可能是什么？只输出标准编码（7位），不确定则输出UNKNOWN：
- 4203011 = 光缆
- 4204011 = 管道
- 4303013 = 机房
- 4103011 = 箱体
- 4104011 = 技术点"""
```

### 集成点

- `llm_engine.py`：已实现 LLM 调用 + 缓存
- `semantic_mapper.fuse_results`：已有 LLM 融合逻辑（`llm_result` 参数）
- 改动：在 `_stage3_semantic_mapping` 中，先跑 A+B+C，仍 review 的行才构造 spatial prompt 调 LLM

### 为什么只对剩余 ~5% 调 LLM

- 成本控制：45 条全调 LLM 浪费 token（大多数不需要）
- 缓存复用：LLM 结果按 `(model, prompt_hash)` 缓存到 `config/llm_cache.json`
- 默认不启：`--enable-llm` 才生效，不影响默认自动率

### 预期效果

剩余 ~10 条 review 中，LLM 能判对 3-5 条（有足够空间上下文）。自动率 98.2% → **~99%**（`--enable-llm` 时）。

---

## 实施顺序与依赖

```
v3 人工复核完成
      │
      ├──→ 分析 16 条 0 层线的 CORRECT_TYPE，验证路径 A 假设
      │         │
      │         └──→ 路径 A 实现（1 天）──→ 91.53% → 95.3%
      │                   │
      │                   └──→ 路径 B 实现（1-2 天）──→ 95.3% → 97.2%
      │                             │
      │                             ├── 前提：CODE 关联策略修复（1 天，ISSUES §A2）
      │                             │
      │                             └──→ 路径 C 实现（1 天）──→ 97.2% → 98.2%
      │                                       │
      │                                       └──→ 路径 D 实现（0.5 天）──→ 98.2% → ~99%
      │
      └──→ 印尼抽检 50 条（1 天）──→ 印尼独立正确率基线
```

**总工作量**：路径 A+B 2-3 天（即可到 97.2%，竞赛够用）；ABCD 全做 4.5 天（含 CODE 关联策略 1 天）。

---

## 不推荐的方向（及原因）

| 方向 | 为什么不推荐 |
|---|---|
| 训练 ML 分类器（RF/GBDT） | 43 条训练样本太少，且"0"层特征只有几何（length/area/vertices），分不出线型 |
| GNN 图神经网络 | 过度复杂，竞赛时间窗口不够，边际收益低 |
| 把所有 0 层线标为光缆 | 自动率涨到 98%+ 但正确率崩——抽检会查出来，答辩穿帮 |
| 把 0 层 review 的"未分类线"改成 auto accept | 换口径不换效果——评委问"未分类线算正确分类吗"无法回答 |
| 重新标 v1 | v1 已被 v2+v3 覆盖且标准更严，不需要 |

---

## 相关文件

- `cad2gis/semantic_mapper.py:48-67` — `SEMANTIC_HIT_MATCH_TYPES` + `_should_review`
- `cad2gis/rule_engine.py` — 6 路匹配，路径 A 插入点
- `cad2gis/annotation_processor.py:113` — STRtree 近邻模式（路径 B 复用）
- `cad2gis/topology_builder.py:256-279` — link_endpoints_to_devices（路径 C 前提）
- `cad2gis/llm_engine.py` — LLM 调用 + 缓存（路径 D）
- `docs/progress/ISSUES.md §A2` — CODE 关联策略卡点
- `docs/inspection/抽检标注指南.md §0-3` — 抽检轮次与预期
