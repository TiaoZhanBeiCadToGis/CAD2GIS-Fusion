> ⚠️ 已归档（2026-07-31）：方案写四层精简流水线，实际实现为六层，与代码脱节
> 当前权威文档见 docs/README.md（文档地图）、docs/赛题定位与指标.md、docs/progress/HANDOFF.md。
> 本文件保留作历史参考，内容可能与当前实现不符，不要作为开发依据。

# FTTH通信基建场景下 CAD→GIS 智能转换技术方案

> 版本：v2.0 | 日期：2026-07-17
> 定位：8周交付的竞赛级技术路线，冻结后作为开发基线

---

## 一、方案核心原则

| # | 原则 | 通俗解释 | 约束力 |
|---|------|---------|--------|
| 1 | 确定性优先，概率靠后 | 能用规则和空间算法算清楚的，绝不交给AI去"猜" | 一票否决：主流程不得强制依赖LLM/GPU |
| 2 | 业务知识即护城河 | FTTH八图层、PM/PBO编码规则、光缆端点引用逻辑，比通用AI模型更能决定准确率 | 第6周前禁止调LLM，全力沉淀规则 |
| 3 | LLM只做模糊语义确认 | 大模型的角色是"方言编译器"，生成规则草案而非转换结果 | LLM输出必须经人工审核才能入库 |
| 4 | 转换即校验 | 赛题2和赛题3不是两个独立阶段，而是同一流水线的两个视角 | 每个要素输出前必须通过校验门禁 |
| 5 | 证据链驱动 | 每条输出绑定命中规则及原始证据，错误可精确归因 | 拒绝"模型精度不够"式的笼统解释 |

---

## 二、总体技术架构（四层精简流水线）

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  第一层：输入与溯源层                                                        │
│  DWG → ODA File Converter → DXF → 文件清单 + 哈希 + CRS用户指定             │
│  每个实体绑定：source_file, handle（唯一句柄）, file_hash                     │
├──────────────────────────────────────────────────────────────────────────────┤
│  第二层：解析与规范化层                                                      │
│  ┌─────────────────────────────────────────────────────────────────────┐     │
│  │  质量预检：空几何/自相交/未闭合/重复实体/短碎线 → PrecheckReport    │     │
│  └─────────────────────────────────────────────────────────────────────┘     │
│  ┌─────────────────────────────────────────────────────────────────────┐     │
│  │  几何分流（四路）：POINT / LINE / POLYGON / ANNOTATION              │     │
│  │  - INSERT图块：只取插入点，记录block_name（位置重采集）            │     │
│  │  - 闭合多段线：先存LineString + is_closed，由closed_polygon_rules  │     │
│  │    配置决定是否转面（不硬编码）                                     │     │
│  │  - 带洞多边形：外轮廓.difference(内轮廓) → 正确面                  │     │
│  └─────────────────────────────────────────────────────────────────────┘     │
│  ┌─────────────────────────────────────────────────────────────────────┐     │
│  │  XData/块属性完整读取 → JSON序列化兜底（永不丢失原始信息）         │     │
│  └─────────────────────────────────────────────────────────────────────┘     │
├──────────────────────────────────────────────────────────────────────────────┤
│  第三层：语义映射与关系构建层（核心引擎）                                    │
│  ┌─────────────────────────────────────────────────────────────────────┐     │
│  │  规则引擎（覆盖率≥80%的主引擎，确定性输出）                         │     │
│  │  ├── 图层别名匹配（layer_aliases.yaml）—— 证据等级 L3              │     │
│  │  ├── 图块名匹配（block_aliases.yaml）—— 证据等级 L2                │     │
│  │  ├── 正则模式匹配（text_patterns.yaml）：编号/芯数/类型 —— L4      │     │
│  │  ├── 空间邻近匹配（STRtree）：文字→图元赋属性 —— L5                │     │
│  │  ├── XData业务字段匹配（CASS编码等）—— 证据等级 L1（最高）         │     │
│  │  └── 证据链记录：每条输出绑定命中规则及原始证据                     │     │
│  └─────────────────────────────────────────────────────────────────────┘     │
│  ┌─────────────────────────────────────────────────────────────────────┐     │
│  │  【可选】LLM批量聚类消歧（处理剩余≤20%未知签名）                  │     │
│  │  ├── 聚类输入：(layer + block_name + geometry_type + text)          │     │
│  │  ├── 同类签名出现N次 → 只调用LLM 1次 → 结果缓存                   │     │
│  │  ├── 输出受JSON Schema严格约束                                      │     │
│  │  └── 输出作为"候选规则草案" → H/I审核 → 纳入正式profile            │     │
│  └─────────────────────────────────────────────────────────────────────┘     │
│  ┌─────────────────────────────────────────────────────────────────────┐     │
│  │  FTTH业务关系构建（确定性空间算法）                                 │     │
│  │  ├── 闭合线→面决策（closed_polygon_rules.yaml）                    │     │
│  │  ├── CODE生成与唯一性校验                                          │     │
│  │  ├── REF_PM跨图层引用补全（BOITE→SITE/ZPM）                        │     │
│  │  ├── 端点空间重合补全（CABLE端点→BOITE/SITE，容差内）              │     │
│  │  ├── 空间包含补全（BOITE/SITE→ZPM面内）                            │     │
│  │  └── 拓扑节点构建（管线端点去重+节点编号）                          │     │
│  └─────────────────────────────────────────────────────────────────────┘     │
├──────────────────────────────────────────────────────────────────────────────┤
│  第四层：输出与校验报告层                                                    │
│  ┌─────────────────────────────────────────────────────────────────────┐     │
│  │  主输出：GeoPackage（八图层）                                       │     │
│  │  - 核心字段：CODE, REF_PM, ORIGINE, EXTREMITE, LAYER, HANDLE       │     │
│  │  - 完整字段：按layer_fields.json定义填充各图层全部字段             │     │
│  │  - 兜底字段：XDATA_JSON, BLOCK_ATTRS_JSON                          │     │
│  │  - 证据字段：evidence_list, confidence_level                       │     │
│  └─────────────────────────────────────────────────────────────────────┘     │
│  ┌─────────────────────────────────────────────────────────────────────┐     │
│  │  自动校验报告（JSON/HTML）                                         │     │
│  │  ├── 7类校验规则通过/未通过清单（与xlsx验收标准强绑定）            │     │
│  │  ├── 各图层要素数量 / 缺失图层提醒                                 │     │
│  │  ├── 引用错误清单（按Handle定位）                                  │     │
│  │  ├── 空间错误清单（按Handle定位）                                  │     │
│  │  └── 待复核要素清单（LOW/UNRESOLVED）→ 复核清单.csv                │     │
│  └─────────────────────────────────────────────────────────────────────┘     │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 与旧方案（六层）的对比

| 旧方案模块 | 处置 | 理由 |
|-----------|------|------|
| 输入层 | 保留，增加file_hash和CRS用户指定 | 溯源是硬需求 |
| 预处理层 | 合并到第二层（解析与规范化） | 质量预检和解析是一体两面，拆两层增加数据搬运 |
| 解析与特征提取层 | 合并到第二层 | 同上 |
| 智能语义映射层 | 保留为第三层，删除3引擎融合、BFR、几何降级 | 规则引擎+LLM可选两路足够 |
| 人机协同层 | 删除为独立层，改为"待复核清单.csv + QGIS定位" | 8周做不了Web UI |
| 输出层 | 保留为第四层，融入校验 | 转换即校验 |

---

## 三、核心数据契约

### 3.1 中间表示 CADPrimitive（解析层输出）

```python
@dataclass
class CADPrimitive:
    # ── 溯源字段（必须）──
    source_file: str                    # 源文件路径
    handle: str                         # CAD唯一句柄

    # ── 识别字段 ──
    entity_type: str                    # LINE / INSERT / LWPOLYLINE / TEXT / HATCH ...
    layer: str                          # 原始图层名
    block_name: Optional[str] = None    # INSERT图块名
    text_content: Optional[str] = None  # TEXT/MTEXT内容

    # ── 几何字段 ──
    geometry: Any = None                # Point / LineString / Polygon
    is_closed: bool = False             # 闭合多段线标记
    orientation: Optional[float] = None # 方向角（度，仅INSERT有意义）

    # ── 原始属性完整兜底 ──
    raw_props: Dict[str, Any] = field(default_factory=dict)   # color/linetype/等
    xdata: Dict[str, Any] = field(default_factory=dict)       # XData完整保留
    block_attrs: Dict[str, Any] = field(default_factory=dict) # 图块增强属性

    # ── 证据链（逐层填充）──
    evidence: List[str] = field(default_factory=list)
```

**与当前models.py的差异：**

| 字段 | 当前models.py | 新方案 | 处置 |
|------|-------------|--------|------|
| orientation_cos2 | 有 | 删除 | FTTH无有向点，cos2/sin2无业务语义 |
| orientation_sin2 | 有 | 删除 | 同上 |
| summary_vector | 有 | 删除 | 8维向量是学术概念，规则引擎不需要 |
| category_type | 有 | 删除 | 8图层本身就是分组，不需要thing/stuff |
| raw_props | 无(用color/linetype/attributes) | 新增，替代散列字段 | 统一收纳 |
| evidence | 无 | 新增 | 证据链核心 |
| color | 有 | 移入raw_props | 不再是顶层字段 |
| linetype | 有 | 移入raw_props | 同上 |
| attributes | 有 | 移入raw_props | 同上 |

### 3.2 语义映射结果 SemanticResult（规则引擎输出）

```python
@dataclass
class SemanticResult:
    handle: str                             # 唯一标识
    gis_layer: str                          # 目标八图层之一
    confidence_level: str                   # HIGH / MEDIUM / LOW / UNRESOLVED
    evidence: List[str] = field(default_factory=list)  # 证据链
    source: str = "RULE"                    # RULE / LLM / REVIEW
    # 命中的规则信息（用于证据链追溯）
    matched_rule_id: Optional[str] = None   # 如 "layer_aliases.SITE.3"
    matched_alias: Optional[str] = None     # 如 "PM"
    review_required: bool = False           # LOW/UNRESOLVED时为True
```

**与当前SemanticResult的差异：**

| 字段 | 当前 | 新方案 | 处置 |
|------|------|--------|------|
| feature_type | 有 | 删除 | gis_layer替代 |
| standard_code | 有 | 删除 | FTTH八图层无此概念 |
| ext_code | 有 | 删除 | FTTH八图层几何类型由图层定义 |
| confidence_geo/confidence_sem/confidence | 三个浮点 | confidence_level(str) | 简化为四级 |
| mapping_type | 有 | 删除 | 只保留simple/conditional |
| category_type | 有 | 删除 | 不需要 |
| conflict_hint | 有 | 删除BFR含义 | evidence替代 |
| gis_layer | 无 | 新增 | 直接指向目标图层 |
| matched_rule_id | 无 | 新增 | 证据链 |
| matched_alias | 无 | 新增 | 证据链 |

### 3.3 最终语义结果 FinalSemanticResult

```python
@dataclass
class FinalSemanticResult(SemanticResult):
    """规则引擎+LLM消歧后的最终结果，保留以承载复核标记"""
    pass  # 继承SemanticResult所有字段，未来可按需扩展
```

保留此类。理由：虽然删除了BFR三级消解，但输出仍需区分"规则引擎直接输出"和"经LLM/复核后的输出"，FinalSemanticResult就是这个分界点。成本极低（空dataclass），价值明确。

### 3.4 输出GIS要素 GISFeature

```python
@dataclass
class GISFeature:
    # ── 目标图层 ──
    gis_layer: str                    # IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM
    geometry: Any                     # Point / LineString / Polygon

    # ── 业务关键字段（八图层共通）──
    code: str                         # 图层内唯一编码
    ref_pm: Optional[str] = None      # BOITE/CABLE归属PM
    origine: Optional[str] = None     # CABLE/INFRA起点编码
    extremite: Optional[str] = None   # CABLE/INFRA终点编码

    # ── 溯源与证据 ──
    source_handle: str                # CAD Handle
    source_file: str                  # 源文件路径
    confidence_level: str             # HIGH / MEDIUM / LOW / UNRESOLVED
    evidence: List[str] = field(default_factory=list)

    # ── 完整字段填充 ──
    fixed_props: Dict[str, Any] = field(default_factory=dict)
    # 从layer_fields.json读取各图层字段模板，将CAD属性映射到GIS字段名
    # 如 BOITE图层的 TYPE, CAPACITE, NB_FIBRE_UTIL, CABLE_AMONT 等

    # ── 兜底字段 ──
    xdata_json: str = "{}"
    block_attrs_json: str = "{}"
```

**与当前GISFeature的差异：**

| 字段 | 当前 | 新方案 | 处置 |
|------|------|--------|------|
| feature_type | 有 | 删除 | gis_layer替代 |
| standard_code | 有 | 删除 | FTTH无此概念 |
| ext_code | 有 | 删除 | 同上 |
| orientation | 有 | 删除 | 仅INSERT有意义，存入fixed_props |
| category_type | 有 | 删除 | 不需要 |
| instance_id | 有 | 删除 | 不需要 |
| confidence(float) | 有 | confidence_level(str) | 简化 |
| layer(原始图层) | 有 | 删除 | 溯源用source_handle查回 |
| text_labels_json | 有 | 删除 | 已在evidence中体现 |
| gis_layer | 无 | 新增 | 直接指向目标图层 |
| code | 无 | 新增 | 业务核心字段 |
| ref_pm | 无 | 新增 | 业务核心字段 |
| origine | 无 | 新增 | 业务核心字段 |
| extremite | 无 | 新增 | 业务核心字段 |
| evidence | 无 | 新增 | 证据链 |
| confidence_level | 无 | 新增 | 四级置信度 |

### 3.5 FTTH八图层标准字段约束

| 图层 | 几何 | 必填字段 | 引用校验 |
|------|------|---------|---------|
| IMB | 点 | CODE | 可选关联BOITE(BPE_CODE) |
| SITE | 点 | CODE | CODE=ZPM.CODE |
| BOITE | 点 | CODE, REF_PM | REF_PM引用SITE/ZPM.CODE |
| CABLE | 线 | CODE, ORIGINE, EXTREMITE | ORIGINE/EXTREMITE引用BOITE/SITE |
| PTECH | 点 | CODE | 可承载BOITE |
| INFRASTRUCTURE | 线 | CODE, ORIGINE, EXTREMITE | 引用PTECH |
| ZNRO | 面 | CODE | 覆盖多个ZPM |
| ZPM | 面 | CODE | 包含SITE/BOITE/CABLE |

完整字段定义在 `config/layer_fields.json`（已建），每个图层20-31个字段不等。GISFeature通过 `fixed_props` 字典存储各图层的完整字段值，输出GeoPackage时按 `layer_fields.json` 模板逐字段填充。

### 3.6 校验报告数据模型

```python
@dataclass
class ValidationItem:
    """单条校验结果"""
    rule_id: str          # V-001 ~ V-009
    severity: str         # P0 / P1 / P2
    layer: str            # 图层名
    handle: str           # 定位用Handle
    message: str          # 人类可读的错误描述
    suggestion: str       # 修复建议

@dataclass
class ValidationReport:
    """校验报告（替代旧DesignHealthReport）"""
    total_features: int
    p0_errors: int
    p1_errors: int
    p2_errors: int
    pass_rate: float
    errors: List[ValidationItem]
    review_queue: List[Dict]  # LOW/UNRESOLVED待复核要素
    # 按图层统计
    layer_stats: Dict[str, Dict]  # {layer: {total, passed, failed}}
```

**与当前DesignHealthReport的差异：**

| 字段 | 当前 | 新方案 | 处置 |
|------|------|--------|------|
| geometry_relation_issues | 有 | 删除 | 平行/正交异常是学术概念不是业务需求 |
| error_analysis(三维度八分类) | 有 | 删除 | kappa/三维度八分类是论文指标 |
| topology_issues | 有 | 重构为errors中的V-003~V-007 | 与校验规则统一 |
| score | 有 | 删除 | pass_rate替代 |
| warnings/suggestions | 有 | 重构 | 每条ValidationItem自带suggestion |
| mapped_entities/unmapped | 有 | 重构 | review_queue替代 |

---

## 四、规则引擎设计

### 4.1 证据等级（硬编码在引擎中）

| 等级 | 来源 | 置信度映射 | 说明 |
|------|------|-----------|------|
| L1（最高）| XData业务字段 | HIGH | CASS编码、应用ID指定字段 |
| L2 | 精确图块名匹配 | HIGH | block_aliases.yaml |
| L3 | 精确图层名匹配 | HIGH | layer_aliases.yaml |
| L4 | 正则抽取CODE+图层推断 | MEDIUM | text_patterns.yaml |
| L5 | 空间邻近文字匹配 | MEDIUM | STRtree最近邻 |
| L6（最低）| LLM候选规则草案 | LOW→审核后HIGH | 需H/I审核启用 |

**置信度四级判定规则：**

```
L1/L2/L3 命中任一 → HIGH
L4/L5 命中且无冲突 → MEDIUM
L4/L5 命中但有冲突 → LOW（进入review_queue）
全部未命中且LLM有建议 → LOW
全部未命中且LLM无建议 → UNRESOLVED
```

不需要公式，不需要加权平均，不需要N₁N₂R。四级判定是查表法，可解释、可审计、可复现。

### 4.2 映射类型简化

| 类型 | 含义 | 使用场景 |
|------|------|---------|
| simple | 1:1，一个图层名→一个GIS图层 | 占90%，如"PM"→SITE |
| conditional | 1:n，一个图层名→多个GIS图层，按条件分流 | 如"Layer1"按面积→BOITE/ZPM |

删除n:1和n:m。FTTH场景下：
- n:1（多个CAD图层→一个GIS图层）通过layer_aliases.yaml的列表语法自然实现，不需要独立类型
- n:m（跨图层组合）在8周内不可能有业务需求

### 4.3 外部配置文件体系

```
config/
  profiles/
    ftth/                          # 当前唯一场景
      layer_aliases.yaml           # 图层名→GIS图层别名映射
      block_aliases.yaml           # 图块名→GIS图层别名映射
      text_patterns.yaml           # 正则模式：编号/芯数/类型抽取
      closed_polygon_rules.yaml    # 闭合线→面决策规则
      validation_rules.yaml        # 7类校验规则的阈值/容差配置
  layer_fields.json                # 八图层完整字段定义（已有）
  layer_mapping.csv                # 保留，作为layer_aliases.yaml的CSV fallback（已有）
  encoding_mapping.csv             # 保留，CASS编码转换（已有）
  default_config.yaml              # 全局参数（已有，需更新）
```

#### layer_aliases.yaml 示例

```yaml
# 图层名→GIS图层别名映射
# 规则引擎按此表匹配CAD图层名到八图层之一
SITE:
  - "PM"
  - "光交箱"
  - "FIBER_BOX"
  - "FTTH_BOX"
  - "P-M"
BOITE:
  - "PBO"
  - "BPE"
  - "分光箱"
  - "SPLITTER_BOX"
CABLE:
  - "光缆"
  - "CABLE"
  - "FIBER_CABLE"
  - "OPTICAL"
PTECH:
  - "井"
  - "人孔"
  - "手孔"
  - "PULL_BOX"
INFRASTRUCTURE:
  - "管道"
  - "DUCT"
  - "PIPE"
  - "杆路"
ZNRO:
  - "NRO"
  - "机房片区"
  - "CORE_NODE"
ZPM:
  - "覆盖区"
  - "PM_AREA"
  - "COVERAGE"
IMB:
  - "楼栋"
  - "BUILDING"
  - "用户点"
```

#### block_aliases.yaml 示例

```yaml
# 图块名→GIS图层别名映射
# 支持通配符
SITE:
  - "PM_*"
  - "SITE_*"
  - "BOX_*"
BOITE:
  - "PBO_*"
  - "BPE_*"
  - "SPLITTER_*"
  - "FDB_*"
PTECH:
  - "MANHOLE_*"
  - "HANDHOLE_*"
  - "POLE_*"
```

#### text_patterns.yaml 示例

```yaml
# 编号抽取正则
code_patterns:
  - regex: "([A-Z]{2,4}-\\d{3,})"
    target_field: CODE
  - regex: "(PBO-\\d{3,})"
    target_field: CODE
    gis_layer: BOITE
  - regex: "(PM-\\d{3,})"
    target_field: CODE
    gis_layer: SITE

# 芯数抽取正则
capacity_patterns:
  - regex: "(\\d+)芯"
    target_field: CAPACITE
  - regex: "(\\d+)F"
    target_field: CAPACITE

# 类型抽取正则
type_patterns:
  - regex: "(主干|配线|接入)"
    target_field: TYPE_CABLE
    gis_layer: CABLE
```

#### closed_polygon_rules.yaml 示例

```yaml
# 闭合线→面决策规则
# 规则引擎在映射时查阅此配置，决定闭合LineString是否转Polygon

rules:
  # 规则1：图层名关键词匹配
  - type: layer_keyword
    keywords:
      - "ZPM"
      - "覆盖区"
      - "PM_AREA"
      - "ZNRO"
      - "NRO"
      - "机房片区"
    action: to_polygon       # 自动转面
    target_layer: auto       # 由别名映射决定

  # 规则2：面积阈值（低于阈值的闭合线视为面）
  - type: area_threshold
    min_area: 5.0            # 平方米
    max_area: 100000.0       # 过大可能是行政区边界
    action: to_polygon
    target_layer: ZPM        # 默认归入ZPM

  # 规则3：图层名+面积联合判断
  - type: layer_keyword_and_area
    keywords: ["Layer1", "Layer2"]
    condition: "area > 50"
    action: to_polygon
    target_layer: ZPM

  # 默认策略：无法确定时保守处理
  default_action: keep_as_linestring  # 保守：不转面
  default_confidence: LOW
```

### 4.4 规则引擎核心流程

```python
class RuleEngine:
    """规则引擎：确定性映射的主引擎"""

    def __init__(self, profile_dir: str):
        self.layer_aliases = load_yaml("layer_aliases.yaml", profile_dir)
        self.block_aliases = load_yaml("block_aliases.yaml", profile_dir)
        self.text_patterns = load_yaml("text_patterns.yaml", profile_dir)
        self.closed_rules = load_yaml("closed_polygon_rules.yaml", profile_dir)

    def match(self, prim: CADPrimitive) -> SemanticResult:
        """按证据等级从高到低匹配"""
        evidence = []

        # L1: XData业务字段
        result = self._match_xdata(prim)
        if result:
            evidence.append(f"L1:XData({result.matched_alias})")
            return self._build_result(prim, result, "HIGH", evidence)

        # L2: 图块名匹配
        result = self._match_block(prim)
        if result:
            evidence.append(f"L2:block({prim.block_name}→{result.layer})")
            return self._build_result(prim, result, "HIGH", evidence)

        # L3: 图层名匹配
        result = self._match_layer(prim)
        if result:
            evidence.append(f"L3:layer({prim.layer}→{result.layer})")
            return self._build_result(prim, result, "HIGH", evidence)

        # L4: 正则抽取
        result = self._match_text_patterns(prim)
        if result:
            evidence.append(f"L4:regex({result.pattern}→{result.field})")
            return self._build_result(prim, result, "MEDIUM", evidence)

        # L5: 空间邻近文字
        result = self._match_spatial_text(prim)
        if result:
            evidence.append(f"L5:spatial({result.text}→{result.layer})")
            return self._build_result(prim, result, "MEDIUM", evidence)

        # 未命中 → UNRESOLVED
        return SemanticResult(
            handle=prim.handle,
            gis_layer="UNKNOWN",
            confidence_level="UNRESOLVED",
            evidence=["L6:未命中任何规则"],
            review_required=True,
        )
```

### 4.5 空间关联算子

保留现有 `AnnotationProcessor.spatial_join()` 的STRtree方案，这是FME SpatialRelator的等价实现，经过工业界验证，不需要改进。

### 4.6 闭合线→面决策流程

```
CADPrimitive(is_closed=True)
    ↓
查阅 closed_polygon_rules.yaml
    ↓
匹配到规则？
├── 是 → 执行action(to_polygon / keep_as_linestring)
│        └── 输出CADPrimitive(geometry=Polygon, evidence=["closed_rule:规则名"])
└── 否 → 使用default_action(keep_as_linestring)
         └── 输出CADPrimitive(geometry=LineString, confidence_level=LOW)
```

---

## 五、LLM集成方案

### 5.1 聚类签名设计

```python
def build_cluster_signature(prims: List[CADPrimitive]) -> dict:
    """
    聚类签名 = (layer, block_name, geometry_type, text_pattern_bucket)
    同一签名出现N次，只调用LLM 1次
    """
    return {
        "layer": prims[0].layer,
        "block_name": prims[0].block_name or "",
        "geometry_type": prims[0].geometry.geom_type if prims[0].geometry else "Unknown",
        "text_sample": list(set(
            p.text_content for p in prims[:20] if p.text_content
        ))[:5],  # 最多5条样本
        "occurrence_count": len(prims),
    }
```

### 5.2 LLM Prompt模板

```
你是一个通信工程FTTH领域的图纸语义分析专家。
以下是从一张CAD图纸中提取的【未知图元聚类】，该聚类共出现了 {occurrence_count} 次。

【聚类特征】
- 图层名：{layer}
- 图块名：{block_name}
- 几何类型：{geometry_type}
- 关联文字样本：{text_sample}

【FTTH标准八图层】
IMB(建筑/点), SITE(站点/点), BOITE(光箱/点), CABLE(光缆/线),
PTECH(杆井/点), INFRASTRUCTURE(管道/线), ZNRO(OLT覆盖区/面), ZPM(PM覆盖区/面)

【任务】
1. 判断该聚类应该映射到哪一个标准图层
2. 推断其CODE的生成模式
3. 给出置信度
4. 如果无法判断，标记需要人工复核

【输出格式】严格JSON：
{"candidate_layer": "...", "code_pattern": "...", "confidence": "HIGH|MEDIUM|LOW", "evidence": ["..."], "review_required": true|false}
```

### 5.3 成本与性能控制

| 控制手段 | 具体做法 |
|---------|---------|
| 聚类调用 | 同类签名只调1次，无论出现多少次 |
| 本地模型 | llama.cpp/Ollama 4B-8B量化，无需GPU |
| 缓存机制 | 相同签名+模型版本 → 直接读缓存 |
| 关闭开关 | `LLM_ENABLED=false` 时主流程完全不受影响 |
| 人工门禁 | LLM输出仅作为候选规则草案，需H/I审核才能进入正式profile |

### 5.4 LLM网关时序（第6周后启用）

```
W1-W5: LLM_ENABLED=false, 纯规则引擎运行
W6:    启用LLM网关，处理规则引擎UNRESOLVED的签名
       └── LLM输出 → 候选规则草案 → H/I人工审核
       └── 审核通过 → 写入layer_aliases.yaml → 下次自动匹配
W7-W8: LLM网关+规则引擎联合运行，LLM逐渐"消化"未知签名
```

---

## 六、自动校验与质量门禁

### 6.1 校验规则（与xlsx验收标准强绑定）

校验规则与 `design_checker.py` 已实现的7类校验规则一一对应，但重新编号以便与报告统一：

| 校验ID | 对应xlsx规则 | 规则描述 | 错误等级 |
|--------|-------------|---------|---------|
| V-001 | 1.10 | 八图层文件完整性 | P0 |
| V-002 | 2.00 | 坐标系一致性 | P0 |
| V-003 | 3.00 | 空图层检查 | P0 |
| V-004 | 4.10-4.16 | 必填字段非空+CODE唯一 | P0 |
| V-005 | 5.10-5.40 | 孤立性检查（PM↔ZPM, PM↔BOITE, PM↔CABLE, 端点引用） | P1 |
| V-006 | 6.10-6.60 | 几何检测（面重叠、点在面内、端点重合） | P1 |
| V-007 | 7.10-7.20 | 数据检测（容量≤芯数和） | P2 |

**关键：** design_checker.py 已实现的7类39条子规则完整保留，仅重新映射编号和等级。不删除任何业务校验。

### 6.2 校验报告输出格式

```json
{
  "summary": {
    "total_features": 347,
    "p0_errors": 2,
    "p1_errors": 15,
    "p2_errors": 8,
    "passed": 322,
    "pass_rate": 92.8
  },
  "layer_stats": {
    "SITE": {"total": 12, "passed": 12, "failed": 0},
    "BOITE": {"total": 51, "passed": 48, "failed": 3}
  },
  "errors": [
    {
      "id": "V-005",
      "sub_rule": "5.20",
      "severity": "P1",
      "handle": "1A2B3C",
      "layer": "BOITE",
      "message": "REF_PM='PM-999' 未在SITE或ZPM中找到对应CODE",
      "suggestion": "请检查PM编号是否拼写错误"
    }
  ],
  "review_queue": [
    {
      "handle": "5D6E7F",
      "layer": "UNKNOWN",
      "reason": "规则引擎与LLM均无法确定类型",
      "original_data": {"layer": "L3", "block_name": null, "geometry_type": "Point"}
    }
  ]
}
```

### 6.3 待复核清单输出

除JSON报告外，额外生成 `review_queue.csv`，可用QGIS直接加载定位：

```csv
handle,layer,geometry_x,geometry_y,confidence_level,reason,suggestion
5D6E7F,UNKNOWN,123.456,30.789,UNRESOLVED,规则引擎与LLM均无法确定,人工检查图层L3的图元
```

---

## 七、坐标系策略

### 7.1 问题

xlsx规定WGS84(EPSG:4326)，项目默认CGCS2000(EPSG:4547)。两者不能硬编码。

### 7.2 方案

```
用户指定source_epsg → default_config.yaml
                     ↓
            input_parser读取时记录
                     ↓
            output_writer输出时检查
            ├── source_epsg == target_epsg → 不转换
            └── source_epsg != target_epsg → pyproj转换
```

**关键变更：** default_config.yaml中的 `source_epsg: 4547` 改为 `source_epsg: null`，强制用户指定。理由：CAD图纸的坐标系无法自动检测，猜错比报错更危险。

---

## 八、8周里程碑与90%达标路径

### 8.1 周计划

| 周次 | 主题 | 核心产出 | 可验证标准 | 准确率目标 |
|------|------|---------|-----------|-----------|
| W1 | 冻结契约与数据 | IR定稿(models.py)、profile配置文件创建、工具链就绪 | 3个配置文件可被代码加载 | — |
| W2 | 最小端到端 | DXF→解析→IR→GeoPackage贯通（硬编码1个图层） | 1个DXF文件能输出GeoPackage | — |
| W3 | 规则基线 | layer_aliases + block_aliases 填充，8图层映射跑通 | 8图层都有输出 | 首次跑通 |
| W4 | 第一轮规则覆盖 | 正则抽取+空间关联+闭合线决策+五类主干对象映射 | SITE/BOITE/CABLE三个核心图层≥70% | ≥70% |
| W5 | 关系构建 | CODE生成+REF_PM引用+端点引用+design_checker校验 | 校验报告P0错误=0 | ≥78% |
| W6 | 第二轮规则迭代 | 错误分析→补充别名/正则、LLM网关就绪 | LLM网关可调通 | ≥85% |
| W7 | 冻结测试集评估 | 10张不同来源图纸测试，最终规则补充 | 冻结测试集F1≥90% | ≥90% |
| W8 | 材料提交 | 可运行Demo、校验报告、演示视频 | 现场演示无网络无GPU | ≥90% |

### 8.2 90%可达性证明

| 图元类型 | 占比 | 处理方式 | 预期准确率 |
|---------|------|---------|-----------|
| 高频常见类型（PBO、PM、NRO等） | 70% | 规则引擎精确匹配（L1-L3） | 99% |
| 中频半规范类型（有规律但图层名变化） | 15% | 正则抽取+文字关联（L4-L5） | 95% |
| 低频异常类型（陌生图纸的未知签名） | 15% | LLM聚类消歧→规则草案→人工审核（L6） | 80%自动/100%含复核 |

加权：70%×99% + 15%×95% + 15%×80% = 69.3% + 14.25% + 12% = **95.55%**

即使低频完全不做：70%×99% + 15%×95% = **83.55%**，已超80%基线。

---

## 九、核心创新点（答辩材料）

### 创新点一：聚类签名驱动的低成本LLM方言编译机制

传统方案按单个图元调用LLM，同一PBO图块出现200次就调200次。本方案提出 (layer + block_name + geometry_type + text_sample) 聚类签名，同签名只推理1次并缓存，调用成本降低200倍。LLM输出不作为最终结果，而是作为"规则草案"进入审核流水线，系统在LLM关闭时仍能完整运行。

### 创新点二：证据链驱动的全流程可追溯架构

每个GIS要素绑定 source_file → handle → 命中规则(L1-L6) → 原始XData → 置信度等级 完整证据链。转换错误时可精确归因到某一条别名、某一个正则或某一张映射表，而非"模型精度不够"。这使系统具备工业级可维护性和可审计性。

### 创新点三：赛题2/3原生融合的"转换即校验"模式

不将赛题3的设计检查作为独立后处理，而是内置为赛题2转换流程的质量门禁。每个要素输出前必须通过7类校验规则；未通过自动进入复核清单，附带错误定位和修复建议。转换完成之时，校验报告即已生成。

---

## 十、迁移扩展设计

### 10.1 Profile隔离

```
config/profiles/
  ftth/          # 当前唯一场景
  ftto/          # 未来：光纤到办公室
  mobile_5g/     # 未来：5G基站
  transmission/  # 未来：传输网
```

每个profile独立维护自己的：
- `layer_aliases.yaml` — 图层名映射
- `block_aliases.yaml` — 图块名映射
- `text_patterns.yaml` — 正则规则
- `closed_polygon_rules.yaml` — 闭合线决策
- `validation_rules.yaml` — 校验阈值

### 10.2 不变层（跨场景共用）

| 模块 | 原因 |
|------|------|
| input_parser.py | 几何分流、Handle、INSERT处理与场景无关 |
| 规则引擎框架 | 匹配优先级L1-L6与场景无关 |
| design_checker框架 | 7类校验的框架与场景无关，具体规则可配置 |
| output_writer | GeoPackage输出格式与场景无关 |
| LLM网关 | 聚类签名机制与场景无关，prompt模板按profile替换 |

### 10.3 迁移到其他场景时的变化点

| 迁移到 | 需变化 | 不变 |
|--------|--------|------|
| FTTO | aliases.yaml, rules.yaml, 可能新增OFFICE图层 | 流水线架构, Handle, 几何分流 |
| 5G基站 | 新增SITE_TYPE=5G, 可能新增SECTOR面图层 | 预处理, 输出格式, 校验框架 |
| 传输网 | 新增ODF/SDH/OTN图层, 光缆类型增加 | 几何处理, 拓扑构建 |

---

## 十一、风险控制

| 风险 | 概率 | 影响 | 应对策略 |
|------|------|------|---------|
| 测试图纸图层名完全陌生 | 高 | 规则命中率骤降 | W6启用LLM聚类消歧，6h生成候选别名 |
| DWG转换工具不可用 | 低 | 无法读DWG | QGIS内置导入/LibreDWG备选 |
| LLM推理慢 | 中 | 演示卡顿 | 默认关闭LLM，仅规则引擎演示 |
| Ground Truth不足 | 中 | 无法计算F1 | W2前启动自建GT，≥10张图纸300要素 |
| 比赛现场无网络 | 低 | 无法调云端LLM | 本地llama.cpp 4B量化，且LLM_ENABLED默认false |

---

## 十二、代码变更清单

### 12.1 需要修改的文件

| 文件 | 变更内容 | 工作量 |
|------|---------|--------|
| `cad2gis/models.py` | 删除CategoryType、cos2/sin2、summary_vector、instance_id、category_type等字段；新增evidence列表；重构SemanticResult/GISFeature/DesignHealthReport | 大 |
| `cad2gis/config.py` | 新增load_yaml for profile configs；AppConfig增加profile_dir属性；删除category_type相关 | 中 |
| `cad2gis/input_parser.py` | CADPrimitive字段对齐新模型；删除cos2/sin2/summary_vector计算 | 小 |
| `cad2gis/design_checker.py` | 输出改为ValidationReport/ValidationItem；编号映射到V-001~V-007；删除geometry_relation_issues | 中 |
| `config/default_config.yaml` | source_epsg改为null；新增profile_dir；删除active_learning相关；新增LLM_ENABLED开关 | 小 |
| `config/layer_mapping.csv` | 删除category_type列 | 小 |

### 12.2 需要新建的文件

| 文件 | 内容 | 工作量 |
|------|------|--------|
| `config/profiles/ftth/layer_aliases.yaml` | 图层别名映射 | 小 |
| `config/profiles/ftth/block_aliases.yaml` | 图块别名映射 | 小 |
| `config/profiles/ftth/text_patterns.yaml` | 正则模式规则 | 小 |
| `config/profiles/ftth/closed_polygon_rules.yaml` | 闭合线→面决策 | 小 |
| `config/profiles/ftth/validation_rules.yaml` | 校验阈值/容差 | 小 |
| `cad2gis/rule_engine.py` | 规则引擎核心（L1-L6匹配） | 大 |
| `cad2gis/llm_gateway.py` | LLM聚类签名+批量调用+缓存 | 中 |
| `cad2gis/relation_builder.py` | FTTH业务关系构建（CODE/REF_PM/端点/包含） | 大 |
| `cad2gis/output_writer.py` | GeoPackage输出+字段填充+校验报告生成 | 大 |

### 12.3 需要删除的文件/模块

| 文件/模块 | 原因 |
|----------|------|
| `cad2gis/geometry_fallback.py`（未建） | 删除几何降级引擎，不再实现 |
| `cad2gis/active_learning.py`（未建） | 删除主动学习，改为review_queue.csv |
| `models.py`中ConfidenceFramework类 | 删除N₁N₂R公式，改为四级查表 |

### 12.4 不变的文件

| 文件 | 原因 |
|------|------|
| `cad2gis/exceptions.py` | 异常定义与架构无关 |
| `cad2gis/utils.py` | 工具函数复用 |
| `cad2gis/context.py` | 上下文管理复用 |
| `cad2gis/dwg_converter.py` | DWG→DXF转换与架构无关 |
| `config/layer_fields.json` | 八图层字段定义是核心资产 |
| `config/encoding_mapping.csv` | CASS编码转换仍需要 |

---

## 十三、团队分工建议

| 角色 | 人员 | 核心职责 | W1-W4关键产出 | W5-W8关键产出 |
|------|------|---------|-------------|-------------|
| 队长/统筹 | A | 范围冻结、数据对接、答辩 | 全员基线统一 | 答辩材料 |
| 架构/工程 | B | pipeline框架、集成、部署 | 端到端框架代码 | 可运行Demo |
| 规则引擎 | C | rule_engine.py、LLM网关 | L1-L5匹配实现 | LLM网关+规则迭代 |
| GIS/空间 | D | 解析、几何、QGIS验证、GPKG | input_parser对齐 | 演示环境 |
| GIS/输出 | E | output_writer、校验报告 | GeoPackage输出 | 校验报告美化 |
| 通信语义 | F | aliases填充、正则编写、CODE规则 | FTTH别名表 | 最终规则集 |
| 通信语义 | G | 映射表迭代、标注、评估 | 初始映射表 | 验证报告 |
| 方法评审 | H | 实验设计、指标把关、消融 | 评估框架 | 消融实验 |

**约束：**
- W6前，F/G组禁止调LLM，全力沉淀规则
- W7前，任何人禁止开发第二业务场景
- 每日站会只看四个数：解析成功率、规则覆盖率、自动F1、P0阻塞数

---

## 十四、方案总结

本方案的核心取舍：

| 保留 | 删除 | 理由 |
|------|------|------|
| Handle+几何分流+INSERT位置重采集 | 3引擎融合+BFR冲突消解 | 两路（规则+LLM可选）比三路简单，BFR在8周内无数据支撑 |
| XData JSON兜底 | 几何降级引擎(CADSpotting) | 形状相似不等于语义相同，Hausdorff在FTTH无业务语义 |
| 外部映射表驱动 | 8维摘要向量+cos2/sin2 | 学术特征，规则引擎用不到 |
| 闭合线保守处理+配置化决策 | 硬编码闭合→面 | 不同图纸闭合含义不同，必须可配置 |
| 7类校验规则(design_checker) | 平行/正交异常检查 | 前者是验收标准，后者是学术概念 |
| FinalSemanticResult | 主动学习+Web UI | 前者成本极低，后者8周做不完 |
| 证据链+四级置信度 | N₁N₂R公式+浮点置信度 | 查表法可解释可复现，公式权重是拍脑袋 |
| LLM聚类签名批量调用 | LLM逐实体调用 | 200倍成本降低 |
| review_queue.csv+QGIS定位 | Web确认界面 | 1天实现同等功能 |
| P/R/F1冻结测试集 | kappa+三维度八分类+对数IoU | 标准指标人人能懂 |

8周后的擂台上，我们能展示的是一套在普通笔记本上、无网络、无GPU、稳定运行的系统，将陌生FTTH图纸的90%以上图元准确转换为八图层GIS，每一处转换有据可查、每一处错误可定位修复。
