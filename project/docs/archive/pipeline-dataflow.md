# 六层流水线数据流详解

> 本文档用一个具体例子从头到尾走通六层流水线，讲清楚每一层**进的是什么、出来的是什么、变了什么**。
> 面向项目成员，帮助理解模块间数据传递逻辑。

---

## 一、前提：核心纽带 — Handle

整条流水线最关键的设计是 **Handle** [STD-01]。

CAD文件中每个实体都有唯一的Handle（如"1A3F"），它像身份证号一样贯穿六层：

```
层1:  CADPrimitive  ────── handle="1A3F" ──────→
层2:  CADPrimitive  ────── handle="1A3F" ──────→  (修复后还是同类型)
层3:  SemanticResult ───── handle="1A3F" ──────→  (类型变了！但Handle对齐)
层4:  SemanticResult ───── handle="1A3F" ──────→  (可能更新confidence)
层5:  GISFeature     ───── handle="1A3F" ──────→  (拼合两种数据)
层6:  NetworkEdge    ───── attributes["handle"]="1A3F"  (溯源回原始图元)
```

没有Handle，层3的语义结果就找不到层2的几何，层5就拼不出最终的GISFeature。

---

## 二、示例数据

假设有一张通信工程的CAD图纸，里面画了4个东西：

| 实体 | CAD类型 | 图层 | 几何 | 附加信息 |
|------|---------|------|------|---------|
| 基站 | INSERT | "基站" | 插入点(100,200) | 块名ANTENNA_5G，旋转45°，CASS扩展数据 |
| 光缆 | LINE | "光缆" | (50,100)→(150,100) | 无扩展数据 |
| 机房 | LWPOLYLINE(闭合) | "机房" | 矩形轮廓 | 闭合但首尾不完全重合 |
| 文字 | TEXT | "标注" | 插入点(95,125) | "10kV配电站" |

---

## 三、逐层数据流

### 层1：输入解析（input_parser.py）

**输入：** DXF文件路径

**做的事：** 用ezdxf读取文件，遍历modelspace每个实体，按几何类型4路路由 [STD-05]

**输出：** 两个列表，存入 `PipelineContext`

```python
ctx.primitives = [
    # ── 基站 ──
    CADPrimitive(
        handle="1A3F",                      # ★ 唯一标识
        entity_type="INSERT",
        layer="基站",
        geometry=Point(100.0, 200.0),       # 只取插入点 [STD-06]
        block_name="ANTENNA_5G",            # 块名，供后续类型映射
        orientation=45.0,                   # 已转为GIS方位角 [STD-08]
        block_attrs={"rotation": 45, "att_型号": "AAU"},
        xdata={"south": [131100, ...]},     # CASS扩展数据 [STD-09]
        source_file="图纸.dxf",             # 溯源 [STD-04]
    ),
    # ── 光缆 ──
    CADPrimitive(
        handle="2B7C",
        entity_type="LINE",
        layer="光缆",
        geometry=LineString([(50, 100), (150, 100)]),
        orientation=90.0,                   # 东西走向 → GIS方位角90°
        is_closed=False,
        source_file="图纸.dxf",
    ),
    # ── 机房（闭合多段线）──
    CADPrimitive(
        handle="3D9E",
        entity_type="LWPOLYLINE",
        layer="机房",
        geometry=LineString([(80,80), (120,80), (120,120), (80,120)]),
        is_closed=True,                     # 保守标记 [STD-07]，不转Polygon
        source_file="图纸.dxf",
    ),
]

ctx.annotations = [
    # ── 文字注记（单独存放）──
    CADPrimitive(
        handle="4F1A",
        entity_type="TEXT",
        layer="标注",
        geometry=Point(95, 125),            # 文字插入位置
        text_content="10kV配电站",
        orientation=0.0,
        source_file="图纸.dxf",
    ),
]
```

**关键变化：** DXF文件 → 结构化的Python对象列表。Handle从这一步开始贯穿全程。

**为什么标注单独存放？** 标注不是几何图元，它的主要用途是"给几何图元赋属性"（层3空间关联），不参与几何修复和拓扑构建。如果混在primitives里，会干扰后续处理。

---

### 层2：预处理（preprocessor.py）

**输入：** `ctx.primitives` + `ctx.annotations`

**做的事：**

| 步骤 | 操作 | 对示例的影响 |
|------|------|------------|
| 步骤0 | 质量预检 → 生成PrecheckReport | 检出机房首尾不闭合 |
| 步骤1 | 几何修复 | 机房：首尾点闭合修复 |
| 步骤2 | 断线合并 | 本例无断线，跳过 |
| 步骤3 | 重复删除 | 本例无重复，跳过 |
| 步骤4 | 坐标转换 | 如果source≠target，坐标重投影 |

**输出：**

```python
ctx.precheck_report = PrecheckReport(
    source_file="图纸.dxf",
    total_entities=4,
    issues=[
        PrecheckItem(
            handle="3D9E",
            issue_type="not_closed",
            possible_causes=["首尾点不完全重合"],
            recommended_action="自动闭合修复",
            auto_fixable=True,
        ),
    ],
)

ctx.cleaned_primitives = [
    # 基站（无变化，INSERT不需要几何修复）
    CADPrimitive(handle="1A3F", ...),      # 同层1输出

    # 光缆（坐标可能变了——如果做了EPSG转换）
    CADPrimitive(
        handle="2B7C",
        geometry=LineString([...]),          # 坐标可能变了
        ...
    ),

    # 机房（已修复闭合）
    CADPrimitive(
        handle="3D9E",
        geometry=LineString([(80,80), (120,80), (120,120), (80,120), (80,80)]),
        is_closed=True,                     # 仍然标记闭合
        ...
    ),
]
```

**关键变化：** 同样是 `List[CADPrimitive]`，但几何已经修复、坐标已经统一。**数据类型没变，内容变了。**

**预检报告的作用：** 预检报告不会直接改变数据，但它会传递到层6（design_checker），用于对比"修复前的问题"和"最终输出的质量"。

---

### 层3：语义映射（最复杂的一层，分3个子步骤）

层3是整条流水线的核心创新点，也是数据类型发生根本变化的地方。

#### 层3a：标注空间关联（annotation_processor.py）

**输入：** `ctx.cleaned_primitives` + `ctx.annotations`

**做的事：** 把文字注记通过空间近邻匹配，关联到最近的几何图元上

```
"10kV配电站" 这个TEXT的插入点(95,125) 离机房轮廓(80~120, 80~120)最近
→ 把 "10kV配电站" 写入机房图元的 attributes["_text_labels"]
```

**对机房图元的改变：**

```python
# 之前
CADPrimitive(handle="3D9E", attributes={}, ...)

# 之后
CADPrimitive(
    handle="3D9E",
    attributes={
        "_text_labels": ["10kV配电站"],
        "_has_neighbors": True,            # 影响N₂的邻居项(+0.1)
    },
    ...
)
```

**为什么不是直接把文字内容写进feature_type？** 因为文字内容可能是描述性的（"10kV配电站"≠标准分类名"机房"），需要经过规则引擎或LLM进一步判断。

#### 层3b：规则引擎（rule_engine.py）

**输入：** `ctx.cleaned_primitives` + 两张映射表（layer_mapping.csv + encoding_mapping.csv）

**做的事：** 对每个CADPrimitive，依次尝试4种匹配，返回RuleMatch

4种匹配的优先级从高到低：

| 优先级 | 匹配方式 | 对应R值 | 示例 |
|--------|---------|--------|------|
| 1 | 图层名精确匹配 | R=0.95 | "基站"图层 → 查表 → 基站类型 |
| 2 | XData编码查表 | R=0.80 | south[1]=131100 → 查表 → 对应类型 |
| 3 | 几何模式匹配 | R=0.70 | 闭合LineString + 面积>50 → 建筑面 |
| 4 | 文字模式正则 | R=0.65 | "10kV配电站"匹配"配电站"关键词 |

**示例匹配过程：**

```
基站 INSERT (handle="1A3F"):
  1. match_by_layer("基站") → ✅ 精确匹配 layer_mapping.csv
     → RuleMatch(matched=True, match_type="exact_layer",
                 target_code="4301011", R=0.95)

光缆 LINE (handle="2B7C"):
  1. match_by_layer("光缆") → ✅ 精确匹配
     → RuleMatch(matched=True, match_type="exact_layer",
                 target_code="3501013", R=0.95)

机房 闭合LINE (handle="3D9E"):
  1. match_by_layer("机房") → ✅ 精确匹配
     → RuleMatch(matched=True, match_type="exact_layer",
                 target_code="4303013", R=0.95)
```

如果图层名匹配不上（如图层叫"Layer1"），fallback顺序：

```
  图层名 → XData编码 → 几何模式 → 文字模式 → 都不匹配 → RuleMatch(matched=False)
```

**RuleMatch不是最终输出**，它是传递给置信度框架的输入，决定R值。

#### 层3c：置信度融合 + LLM增强（semantic_mapper.py）

**输入：** `ctx.cleaned_primitives`（每个配一个RuleMatch）

**做的事：**

1. 对每个图元计算N₁、N₂、R
2. 用公式 `Confidence = (N₁×0.5 + N₂×0.3) × R` 计算综合置信度
3. 置信度 < 0.6 的实体 → 调LLM增强
4. LLM返回结果与规则结果融合 → 输出SemanticResult

**示例计算：**

```
基站 (handle="1A3F"):
  N₁ = 0.3(有图层"基站") + 0.25(有几何Point) + 0.2(是INSERT) + 0.1(有颜色) = 0.85
  N₂ = 0.4(有xdata) + 0.2(有block_attrs) = 0.60
  R  = 0.95 (exact_layer精确匹配)
  Confidence = (0.85×0.5 + 0.60×0.3) × 0.95
             = (0.425 + 0.18) × 0.95
             = 0.574
  → 规则已匹配，但置信度偏低，因N₁子项可能不满

光缆 (handle="2B7C"):
  N₁ = 0.3(有图层) + 0.25(有几何) + 0.2(是LINE) = 0.75
  N₂ = 0.0 (无xdata、无文字、无block_attrs)       ← 信息太少！
  R  = 0.95 (exact_layer)
  Confidence = (0.75×0.5 + 0.0×0.3) × 0.95
             = 0.375 × 0.95
             = 0.356
  → 置信度低！触发LLM增强

  LLM输入：{几何类型:LineString, 图层:"光缆", 文字:"", 标准分类体系上下文}
  LLM返回：{feature_type:"光缆段", standard_code:"3501013", confidence:0.85}
  融合后：source="LLM", confidence=0.85

机房 (handle="3D9E"):
  N₁ = 0.3(有图层) + 0.25(有几何) + 0.2(是LWPOLYLINE) = 0.75
  N₂ = 0.3(有text_content via 空间关联"10kV配电站") + 0.1(neighbors) = 0.40
  R  = 0.95 (exact_layer)
  Confidence = (0.75×0.5 + 0.40×0.3) × 0.95
             = (0.375 + 0.12) × 0.95
             = 0.471
  → review_required=True，需人工审核
```

**输出：** `ctx.semantic_results`

```python
ctx.semantic_results = [
    SemanticResult(
        handle="1A3F",                  # ★ 与CADPrimitive对齐
        feature_type="基站",
        standard_code="4301011",       # ext_code=1(SIMPLE_POINT)，独立字段 [STD-02]
        confidence_geo=0.85,            # N₁
        confidence_sem=0.60,            # N₂
        confidence=0.574,               # 综合置信度
        source="RULE",
        ext_code=1,                     # SIMPLE_POINT
        review_required=False,          # >0.6（具体阈值可调）
    ),
    SemanticResult(
        handle="2B7C",
        feature_type="光缆段",
        standard_code="3501013",       # ext_code=3(SIMPLE_LINE)，独立字段
        confidence_geo=0.75,
        confidence_sem=0.50,            # LLM补充后提升
        confidence=0.85,                # LLM增强后的值
        source="LLM",
        ext_code=3,
        review_required=False,
    ),
    SemanticResult(
        handle="3D9E",
        feature_type="机房",
        standard_code="4303013",       # ext_code=7(POLYGON)，独立字段
        confidence_geo=0.75,
        confidence_sem=0.40,
        confidence=0.471,
        source="RULE",
        ext_code=7,
        review_required=True,           # <0.6，需人工审核
    ),
]
```

**关键变化：** `CADPrimitive` → `SemanticResult`。**数据类型变了！** 几何数据（在cleaned_primitives里）和语义数据（在semantic_results里）**通过Handle关联**，但分属两个不同的列表。

**为什么分开而不是合并？** 因为：
- 不是所有图元都能映射成功（可能有未匹配的，只有CADPrimitive没有SemanticResult）
- 人机协同层需要独立操作SemanticResult
- 最终输出时才合并（层5的Handle拼合）

---

### 层4：人机协同（active_learning.py）

**输入：** `ctx.semantic_results` 中 `review_required=True` 的项

**做的事：** 筛选低置信度样本，展示给人工确认

```
机房 (handle="3D9E", confidence=0.471) → 展示给用户
  原始信息：图层="机房", 几何=闭合矩形, 文字="10kV配电站"
  规则建议：feature_type="机房", standard_code="4303013"

用户确认："是机房，编码4303013正确"
  → review_required=False, confidence=1.0, source="REVIEW"

或者用户修正："不是机房，是配电室，编码应为4303021"
  → feature_type="配电室", standard_code="4303021", confidence=1.0
  → 映射表新增规则：图层"机房"→配电室（覆盖原规则）
```

**输出：** 更新后的 `ctx.semantic_results` + 映射表回写

```python
# 机房的SemanticResult被更新
SemanticResult(
    handle="3D9E",
    feature_type="机房",              # 用户确认
    standard_code="4303013",
    confidence=1.0,                   # 人工确认=最高
    source="REVIEW",                  # 标记为人工确认
    review_required=False,
)
```

**关键变化：** 少数SemanticResult的confidence和source被更新。映射表可能增加新规则（闭环学习）。

**闭环机制：** 人工确认的结果回写到映射表 → 下次遇到相同图层名时，规则引擎直接匹配成功 → 不再需要调LLM或人工 → 系统越来越准。

---

### 层5：GIS输出（output_writer.py）

**输入：** `ctx.cleaned_primitives`（几何数据）+ `ctx.semantic_results`（语义数据），**通过Handle拼合**

**做的事：**

1. 建Handle索引：`prim_by_handle["1A3F"]` → CADPrimitive，`sem_by_handle["1A3F"]` → SemanticResult
2. 逐个Handle拼合：几何+语义+兜底JSON → GISFeature
3. 写入GeoJSON/GeoPackage/Shapefile

**拼合过程（核心操作）：**

```
CADPrimitive (handle="1A3F", geometry=Point(100,200), layer="基站",
              xdata={"south":[131100,...]}, block_attrs={"rotation":45,...})
                    +
SemanticResult (handle="1A3F", feature_type="基站", standard_code="4301011",
                confidence=0.574, ext_code=1)
                    ↓ Handle对齐 ↓
GISFeature (handle="1A3F", geometry=Point(100,200),
            feature_type="基站", standard_code="4301011",
            confidence=0.574, ext_code=1, layer="基站",
            cad_xdata_json='{"south":[131100,...]}',        ← JSON兜底 [STD-18]
            block_attrs_json='{"rotation":45,...}',          ← JSON兜底
            text_labels_json='[]')
```

**为什么需要双层结构 [STD-18]？**

| 层级 | 字段 | 用途 |
|------|------|------|
| 固定字段 | FEATURE_TYPE, STANDARD_CODE, HANDLE, CONFIDENCE... | 所有GIS软件都能直接读取、筛选、统计 |
| JSON兜底字段 | CAD_XDATA, BLOCK_ATTRS, TEXT_LABELS | 保留原始CAD全部信息，不做字段拆分，需要时JSON解析 |

**输出：** `ctx.gis_features` → 写入文件

**最终GeoJSON示例：**

```json
{
  "type": "Feature",
  "geometry": {"type": "Point", "coordinates": [100.0, 200.0]},
  "properties": {
    "FEATURE_TYPE": "基站",
    "STANDARD_CODE": "4301011",
    "EXT_CODE": 1,
    "LAYER": "基站",
    "HANDLE": "1A3F",
    "SOURCE_FILE": "图纸.dxf",
    "CONFIDENCE": 0.574,
    "ORIENTATION": 45.0,
    "CAD_XDATA": "{\"south\": [131100, ...]}",
    "BLOCK_ATTRS": "{\"rotation\": 45, \"att_型号\": \"AAU\"}",
    "TEXT_LABELS": "[]"
  }
}
```

**关键变化：** 两种数据类型（CADPrimitive + SemanticResult）→ 一种（GISFeature）。几何和语义通过Handle拼合，形成最终输出。

**未匹配图元怎么处理？** 只在cleaned_primitives中存在、没有对应SemanticResult的图元：
- 仍然生成GISFeature，但 `FEATURE_TYPE="未映射"`, `CONFIDENCE=0.0`
- 写入输出文件，方便人工排查

---

### 层6：检查与拓扑（design_checker.py + topology_builder.py）

**输入：** `ctx.gis_features`

**做的事：**

| 子模块 | 操作 | 示例 |
|--------|------|------|
| topology_builder | 提取LineString端点→聚类去重→构建节点和边 | 光缆的起点(50,100)和终点(150,100)成为两个节点 |
| design_checker | 统计映射率、缺失类型、拓扑问题 | 发现图纸中缺少"接头盒" |
| error_analysis | 三维度八分类误差 | 完整性/准确性/一致性各分类的错误计数 |

**输出：**

```python
ctx.network_nodes = [
    NetworkNode(id="N1", geometry=Point(50, 100), connected_edges=["E1"]),
    NetworkNode(id="N2", geometry=Point(150, 100), connected_edges=["E1"]),
]

ctx.network_edges = [
    NetworkEdge(
        id="E1",
        geometry=LineString([(50, 100), (150, 100)]),
        us_node_id="N1",
        ds_node_id="N2",
        attributes={"feature_type": "光缆段", "handle": "2B7C"},
    ),
]

ctx.health_report = DesignHealthReport(
    total_entities=3,
    mapped_entities=3,
    unmapped_entities=[],
    missing_types=["接头盒"],           # 标准要求有但图中没找到
    topology_issues=[],
    error_analysis=ErrorAnalysis(
        integrity={"missing_layer": 0, "missing_feature": 1, "missing_attribute": 0},
        accuracy={"position_error": 0, "geometry_type_error": 0,
                  "semantic_error": 0, "attribute_value_error": 0},
        consistency={"topology_error": 0},
    ),
    score=0.92,
    suggestions=["图纸中未发现接头盒要素，请确认是否遗漏"],
)
```

**关键变化：** 衍生数据，不替代GISFeature。health_report和拓扑数据独立输出，用于质量评估和管网分析。

---

## 四、数据类型变迁总结

| 阶段 | 数据类型 | 包含什么 | 关键变化 |
|------|---------|---------|---------|
| 层1→2 | `CADPrimitive` | 几何+原始属性 | 内容变化（修复/重投影），类型不变 |
| 层2→3 | `CADPrimitive` → `SemanticResult` | 几何数据 → 语义数据 | **类型变化！** 几何和语义分离 |
| 层3→4 | `SemanticResult` | 语义+置信度 | 少数项被人工确认更新 |
| 层4→5 | 两种合并 → `GISFeature` | 几何+语义+兜底JSON | **Handle拼合**，两种类型合一 |
| 层5→6 | `GISFeature` → 拓扑+报告 | 衍生数据 | 不替代GISFeature，独立输出 |

**两次关键转折：**

1. **层2→3：分裂**。一个CADPrimitive"分裂"出几何部分（留在cleaned_primitives）和语义部分（变成SemanticResult），靠Handle维系关联。
2. **层4→5：合体**。两种分离的数据通过Handle重新拼合成GISFeature。

---

## 五、PipelineContext：贯穿六层的容器

所有数据都存在 `PipelineContext` 里，pipeline.py负责在每层之间更新它：

```python
@dataclass
class PipelineContext:
    # ── 输入 ──
    input_path: str

    # ── 层1 输出 ──
    primitives: List[CADPrimitive]           # input_parser写入
    annotations: List[CADPrimitive]           # input_parser写入

    # ── 层2 输出 ──
    precheck_report: PrecheckReport           # preprocessor写入
    cleaned_primitives: List[CADPrimitive]    # preprocessor写入

    # ── 层3 输出 ──
    semantic_results: List[SemanticResult]    # semantic_mapper写入

    # ── 层5 输出 ──
    gis_features: List[GISFeature]            # output_writer写入

    # ── 层6 输出 ──
    network_nodes: List[NetworkNode]          # topology_builder写入
    network_edges: List[NetworkEdge]          # topology_builder写入
    health_report: DesignHealthReport         # design_checker写入
```

**设计原则：**
- 每层只写入自己的输出字段
- 每层只读取上游的输出字段
- 不允许跳层写入

---

## 六、全景数据流图

```
DXF文件
  │
  ▼
┌──────────────────────────────────────────────────────────────────┐
│ 层1  input_parser.py                                             │
│                                                                  │
│  DXF文件 ──ezdxf──→ List[CADPrimitive]  +  List[CADPrimitive]   │
│                     (几何图元)             (标注annotations)      │
│                                                                  │
│  写入: ctx.primitives, ctx.annotations                           │
└────────────┬──────────────────────────────────┬──────────────────┘
             │                                  │
             ▼                                  │
┌────────────────────────────────────┐          │
│ 层2  preprocessor.py               │          │
│                                    │          │
│  List[CADPrimitive]                │          │
│  → 预检 → PrecheckReport          │          │
│  → 几何修复                        │          │
│  → 坐标转换                        │          │
│  → List[CADPrimitive] (修复后)     │          │
│                                    │          │
│  写入: ctx.precheck_report,        │          │
│        ctx.cleaned_primitives      │          │
└────────────┬───────────────────────┘          │
             │                                  │
             │  ┌───────────────────────────────┘
             │  │
             ▼  ▼
┌──────────────────────────────────────────────────────────────────┐
│ 层3  语义映射（3个子模块串行）                                     │
│                                                                  │
│  ┌─ 3a annotation_processor.py ─────────────────────────────┐    │
│  │  输入: ctx.cleaned_primitives + ctx.annotations          │    │
│  │  操作: 空间近邻匹配，把文字关联到图元上                     │    │
│  │  输出: 更新 ctx.cleaned_primitives 的 attributes          │    │
│  └───────────────────────────┬──────────────────────────────┘    │
│                              │                                   │
│  ┌─ 3b rule_engine.py ──────┤                                   │
│  │  输入: ctx.cleaned_primitives + 映射表(CSV)               │    │
│  │  操作: 4种匹配(图层/几何/文字/XData)                       │    │
│  │  输出: List[RuleMatch]  (每个图元一个，内部中间结果)        │    │
│  └───────────────────────────┬──────────────────────────────┘    │
│                              │                                   │
│  ┌─ 3c semantic_mapper.py ──┤                                   │
│  │  输入: ctx.cleaned_primitives + RuleMatches               │    │
│  │  操作: 置信度计算 → 低置信度调LLM增强 → 融合               │    │
│  │  输出: List[SemanticResult]                               │    │
│  └───────────────────────────┬──────────────────────────────┘    │
│                              │                                   │
│  写入: ctx.semantic_results                                      │
└────────────┬─────────────────────────────────────────────────────┘
             │
             ▼
┌──────────────────────────────────────────────────────────────────┐
│ 层4  active_learning.py                                           │
│                                                                  │
│  输入: ctx.semantic_results 中 review_required=True 的项          │
│  操作: 筛选展示给人工确认 → 更新confidence → 映射表回写            │
│                                                                  │
│  更新: ctx.semantic_results (少数项被修改)                         │
└────────────┬─────────────────────────────────────────────────────┘
             │
             │  同时需要读取：
             │  ctx.cleaned_primitives (几何数据，通过Handle拼合)
             │
             ▼
┌──────────────────────────────────────────────────────────────────┐
│ 层5  output_writer.py                                             │
│                                                                  │
│  关键操作：Handle拼合                                             │
│                                                                  │
│  cleaned_primitives[h="1A3F"]  +  semantic_results[h="1A3F"]     │
│         ↓ Handle对齐 ↓                                            │
│  GISFeature(h="1A3F", geometry=..., feature_type=...,            │
│             confidence=..., xdata_json=..., attrs_json=...)       │
│                                                                  │
│  写入: ctx.gis_features → 输出GeoJSON/GPKG/SHP文件               │
└────────────┬─────────────────────────────────────────────────────┘
             │
             ▼
┌──────────────────────────────────────────────────────────────────┐
│ 层6  design_checker.py + topology_builder.py                      │
│                                                                  │
│  输入: ctx.gis_features                                          │
│  操作:                                                           │
│    topology_builder: 提取端点→聚类→NetworkNode+NetworkEdge        │
│    design_checker: 映射率/缺失类型/拓扑问题→DesignHealthReport     │
│                                                                  │
│  写入: ctx.network_nodes, ctx.network_edges, ctx.health_report    │
└──────────────────────────────────────────────────────────────────┘
```

---

## 七、常见问题

### Q1：层3为什么要把几何和语义分开，而不是直接在CADPrimitive上加字段？

1. **不是所有图元都能映射成功**：未匹配的图元没有语义字段，混在一起会污染数据结构
2. **人机协同层需要独立操作语义结果**：修改confidence不影响几何数据
3. **置信度框架需要两种不同维度的评分**：N₁来自几何属性，N₂来自语义上下文，分开更清晰
4. **最终合并时才能确定完整字段**：GISFeature的双层结构（固定字段+JSON兜底）需要几何和语义都确定后才能构建

### Q2：Handle拼合在层5怎么实现？

```python
# output_writer.py 核心逻辑
def build_gis_features(primitives, semantic_results):
    # 建语义索引
    sem_by_handle = {sr.handle: sr for sr in semantic_results}

    features = []
    for prim in primitives:
        sr = sem_by_handle.get(prim.handle)

        if sr:
            # 匹配成功 → 完整GISFeature
            feat = GISFeature(
                handle=prim.handle,
                feature_type=sr.feature_type,
                standard_code=sr.standard_code,
                geometry=prim.geometry,           # ← 几何来自primitive
                confidence=sr.confidence,         # ← 置信度来自semantic_result
                orientation=prim.orientation,
                cad_xdata_json=json.dumps(prim.xdata),
                block_attrs_json=json.dumps(prim.block_attrs),
                ...
            )
        else:
            # 未匹配 → 保留几何，标记为未映射
            feat = GISFeature(
                handle=prim.handle,
                feature_type="未映射",
                confidence=0.0,
                geometry=prim.geometry,
                ...
            )
        features.append(feat)

    return features
```

### Q3：annotations（标注列表）是怎么被消费的？

```
层1: 产生 annotations
层2: 不处理（标注不需要几何修复）
层3a: annotation_processor 读取 annotations，做空间近邻匹配，
      把文字内容写入 cleaned_primitives 的 attributes
      → annotations 的使命完成，后续不再使用
层4-6: 不再涉及 annotations
```

### Q4：预检报告（PrecheckReport）是怎么被消费的？

```
层2: 产生 precheck_report
层3-4: 不使用
层5: 不使用
层6: design_checker 读取 precheck_report，对比"修复前的问题"和"最终输出的质量"
     → 写入 health_report.precheck_comparison
```

### Q5：如果同一个Handle的图元在层2被合并了怎么办？

断线合并会将多条LINE合并为一条，此时：
- 保留第一条LINE的Handle作为主Handle
- 被合并的其他LINE的Handle存入attributes["_merged_handles"]
- 后续语义映射只对主Handle进行，但可以通过_merged_handles溯源
