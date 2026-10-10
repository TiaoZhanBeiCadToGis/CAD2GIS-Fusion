# HCA03走廊、容量与逐纤草案规格

> 状态：架构已于 2026-10-10 经用户确认。本规格只定义研究测试轨的设计边界与验收标准，不构成施工批准、正式工程规则或正式 GIS 交付。

## 1. 目标

在既有 HCA03 双轨增量设计 MVP 的基础上，把 39 栋未分配建筑的两类接入候选继续推进到以下阶段：

1. 基于公开现网承载设施生成可解释的走廊候选；
2. 为每个候选 PBO 保留可比较的上联 BPE 方案；
3. 形成“最短走廊”和“增量负载均衡”两类全局推荐；
4. 计算服务需求与光缆容量需求，但不把未知的分光、端口和余纤规则伪装成事实；
5. 在显式测试模式下生成逐纤逻辑草案；
6. 对全过程执行来源、容量、拓扑、泄漏和守恒审查；
7. 候选冻结后再使用完整设计隐藏真值进行评价。

本阶段的核心原则是：**先证明候选依赖哪些公开证据，再讨论容量和逐纤；缺少施工证据时宁可保留缺口，也不伪造可施工路由。**

## 2. 事实等级与使用边界

所有输入、结果和审查结论必须带有以下四类标签之一：

| 标签 | 含义 | 本阶段允许用途 |
| --- | --- | --- |
| `SOURCE_FACT` | 原始公开场勘或现网资料直接提供 | 可作为候选设计输入 |
| `RULE_DERIVED` | 可由公开事实和确定性规则复算 | 可自动生成，但必须保留依据 |
| `TEST_ASSUMPTION` | 从模板观察得到或为评测构造的研究假设 | 仅测试推演，不得自动升级为正式规则 |
| `PENDING_CONFIRMATION` | 语义、权限或工程约束尚未确认 | 只能形成阻断项或人工复核项 |

规则的正式化必须经过独立的工程确认或新的权威资料。即使测试结果与隐藏真值高度一致，也不能仅凭拟合效果自动升级。

## 3. HCA03基线事实

以下统计来自公开的 `hca03_reuse` 场景和 HCA03 原始成果拆解，属于 `SOURCE_FACT`：

- 公开现网资源包含 54 个 BOITE、107 个 PTECH、56 条 CABLE、172 条 INFRASTRUCTURE；
- 107 个 PTECH 中有 29 个 `CHAMBRE`、78 个 `IMMEUBLE`，状态均为已建；
- 172 条 INFRASTRUCTURE 中有 105 条 `SOUTERRAIN`、67 条 `COLONNE MONTANTE`，状态均为已建；
- 54 个 BOITE 中有 14 个 BPE、40 个 PBO；BPE 标称容量为 72，PBO 标称容量为 8；
- 56 条 CABLE 中有 14 条地下干线、42 条楼宇线；
- 39 栋未分配建筑，总需求为 292；
- 14 个已建 BPE 均能通过 `CODE_PTC` 精确锚定到公开地下承载图；
- 严格地下承载图包含 29 个井节点、28 条地下设施边，形成 1 个连通分量；
- 39 栋目标建筑到最近公开井点的直线缺口约为 8.02–58.70 米，中位数约为 28.78 米；
- PM/SITE 到最近公开井点 `CHA-IAM-004` 的直线缺口约为 3.60 米。

以下模式来自完整成果统计，只能作为模板观察值：

| 关系 | 数量 | 观察到的芯数/模数 | 权限 |
| --- | ---: | --- | --- |
| BPE → PBO | 40 | 16 芯 / 4 | `TEST_ASSUMPTION` 候选目录 |
| SITE → BPE | 7 | 64 芯 / 8 | `TEST_ASSUMPTION` 候选目录 |
| BPE → BPE | 7 | 64 芯 / 8 | `TEST_ASSUMPTION` 候选目录 |
| PBO → 建筑或其他末端 | 2 | 4 芯 / 1 | `TEST_ASSUMPTION` 候选目录 |

`NB_FIBRE_U` 与 `NB_FIBRE_D` 的正式业务含义仍未确认。系统可以保留原值并报告二者之和与标称芯数的关系，但不得默认把它们解释为“已用/剩余”并据此占用现网容量。

## 4. 已选架构

采用“保守设计主链 + 测试推演层”的双层架构。

### 4.1 保守设计主链

保守主链只接受显式公开的已建地下资源作为路径核心：

- 节点：`PTECH.TYPE = CHAMBRE` 且状态为已建；
- 边：`INFRASTRUCTURE.TYPE = SOUTERRAIN` 且状态为已建；
- 边的起终点必须能通过明确编码连接到井节点；
- 几何相交但没有共享端点编码的线，不自动视为连通；
- BPE 必须通过明确的 `CODE_PTC` 锚定到合法井节点；
- BPE 还必须通过公开 CABLE 端点关系最终可追溯到 PM/SITE，才有资格作为候选上联节点。

建筑或候选 PBO 到最近井点的直线仅表示“接入缺口”，不得写入正式 CABLE，不得计为已证明的施工路径。缺少入口、道路、权属、穿越和许可资料时，端到端结果必须保持 `construction_grade = false` 和 `end_to_end_complete = false`。

### 4.2 测试推演层

测试推演层允许使用从 HCA03 模板观察到的容量模式，验证后续数据结构、审查规则和评价方法。所有此类结果必须标记为 `TEST_ASSUMPTION`，默认禁止导出为正式工程成果。

### 4.3 未采用的方案

- **激进补线方案**：直接用建筑到 BPE 或道路的直线生成光缆。未采用，因为直线不能证明可施工性。
- **只做审查、不继续设计**：能避免假设，但无法验证空间候选如何继续进入容量与逐纤关系。未采用，因为本阶段需要打通完整的数据链。
- **直接复刻隐藏真值**：未采用，因为会引入 `IMB.BPE_CODE`、隐藏 BOITE/CABLE 等答案泄漏。

## 5. 数据流

```text
HCA03双轨建筑接入候选
        ↓
公开资源过滤与泄漏检查
        ↓
严格地下承载图 + 已建BPE根可达性
        ↓
建筑/PBO接入缺口 + 每对象最多3个BPE走廊候选
        ↓
CORE_LENGTH_MIN / LOAD_BALANCED 全局分配
        ↓
服务需求与容量门控
        ↓
显式测试模式下的逐纤逻辑草案
        ↓
拓扑、守恒、证据、容量和泄漏审查
        ↓
候选冻结
        ↓
隐藏真值评价（不得反向影响候选）
```

## 6. 输入合同与反泄漏门

### 6.1 允许输入

- 公开场景中的 SITE、IMB、BOITE、PTECH、CABLE、INFRASTRUCTURE；
- HCA03 双轨 MVP 生成的候选 PBO、候选楼内 PTECH 和候选垂直 INFRASTRUCTURE；
- CRS、几何、对象编码、建设状态及可验证的端点引用；
- 显式选择的运行模式：`CONSERVATIVE` 或 `SCENARIO_TEST`。

### 6.2 禁止输入

- 目标 IMB 的 `BPE_CODE`；
- 完整设计中的隐藏 BOITE、CABLE、ZPM、ZNRO；
- 从隐藏真值反推得到的目标 BPE、路由或逐纤编号；
- 未经确认的产品、分光器、端口、机架或损耗规则作为正式约束。

### 6.3 硬失败条件

发现以下任一情况时，本阶段不得生成推荐方案：

- 输入对象含未遮蔽的目标 `IMB.BPE_CODE`；
- 公开资源与隐藏真值无法在数据容器中隔离；
- CRS 缺失或不可比较；
- 对象编码重复导致端点无法唯一解析；
- 39 栋目标建筑或 292 总需求发生丢失、重复或变更；
- 输入源图层被原地修改。

## 7. 承载图与走廊候选

### 7.1 共用承载图接口

将现有 EJA02 专用入口解耦为通用接口：

```python
PublicCarrierGraph.from_layers(
    ptech: GeoDataFrame,
    infrastructure: GeoDataFrame,
    *,
    required_status: str = "DEPLOYED",
) -> PublicCarrierGraph
```

原有 `from_planner_input(...)` 保留并委托给通用接口，以保证 EJA02 行为不变。

### 7.2 单个候选的路径构成

每个候选 PBO 的路径由两段严格分离的数据构成：

1. `access_gap`：候选 PBO 到最近合法井点的直线距离和两端对象，仅表示待补证据的接入缺口；
2. `carrier_path`：从该井点到候选 BPE 锚定井的最短公开地下承载路径，必须逐边记录 INFRASTRUCTURE 和 PTECH 证据。

`total_estimated_length = access_gap_length + carrier_core_length` 仅用于排序和测试评价，不得标记为完整施工长度。

### 7.3 候选BPE资格

候选 BPE 同时满足：

- 类型可明确识别为 BPE；
- 状态为已建；
- `CODE_PTC` 精确指向严格承载图中的井节点；
- 通过公开 CABLE 端点拓扑可追溯至 PM/SITE；
- 不依赖隐藏设计字段。

### 7.4 每对象最多三条候选

对每个候选 PBO，按以下稳定顺序保留最多 3 条不同 BPE 候选：

1. `total_estimated_length` 升序；
2. `carrier_core_length` 升序；
3. BPE 编码字典序。

候选必须保存：

- `building_code`、`candidate_pbo_code`、`candidate_bpe_code`；
- `access_node_code`、`bpe_anchor_node_code`；
- `access_gap_length_m`、`carrier_core_length_m`、`total_estimated_length_m`；
- 有序 PTECH 编码、INFRASTRUCTURE 编码与源要素标识；
- `evidence_complete`、`end_to_end_complete`、`construction_grade`；
- 每个字段的事实等级和来源摘要；
- 稳定候选 ID 与输入摘要。

## 8. 四类全局推荐方案

既有建筑接入目标为：

- `DIRECT_ATTACHMENT`：建筑直接关联候选 PBO；
- `INDOOR_PTECH`：建筑经候选楼内 PTECH 和逻辑垂直设施关联候选 PBO。

上联分配目标为：

- `CORE_LENGTH_MIN`：每个 PBO 选择排序第一的 BPE 候选；
- `LOAD_BALANCED`：在候选集合内按词典序优化：
  1. 每栋建筑恰好分配一次；
  2. 最小化单个 BPE 承担的最大新增服务需求；
  3. 最小化全部承载核心长度之和；
  4. 用 BPE 编码和候选 ID 稳定消除并列。

二者交叉形成最多四套方案：

1. `DIRECT_ATTACHMENT + CORE_LENGTH_MIN`；
2. `DIRECT_ATTACHMENT + LOAD_BALANCED`；
3. `INDOOR_PTECH + CORE_LENGTH_MIN`；
4. `INDOOR_PTECH + LOAD_BALANCED`。

两类接入方式在当前数据中可能使用相同的上联几何，但必须保留不同的设计意图、对象清单和审查结果。

“负载均衡”只平衡本次新增的服务需求，不表示现网 BPE 端口、分光器端口或纤芯余量充足。

## 9. 容量模型

### 9.1 服务需求与物理纤芯分离

每个候选 PBO 的 `required_service_units` 等于其分配建筑需求，这是 `RULE_DERIVED`。由于正式分光比、级联方式和端口结构未知，保守模式下：

- `required_fibres = None`；
- `selected_cable_capacity = None`；
- 产生 `SPLITTER_RULE_MISSING`、`PORT_RULE_MISSING`、`CABLE_CATALOGUE_MISSING`；
- 不允许自动把“户数”解释为“纤芯数”。

### 9.2 测试模式容量候选

在 `SCENARIO_TEST` 模式中，可以启用明确声明的假设：

- 每个服务单元暂按 1 个逻辑纤芯需求建模；
- BPE→PBO 候选光缆采用 16 芯、模数 4；
- 4 户或 8 户 PBO 都可选择 16 芯候选光缆；
- 多余逻辑纤芯只标记为候选未分配，不解释为正式可用余纤。

以上字段全部标记为 `TEST_ASSUMPTION`。如果需求超过候选容量，必须阻断该方案，禁止自动拆分或升级到未定义型号。

### 9.3 上游汇总

系统按选定 BPE 汇总：

- 新增建筑数；
- 新增服务需求；
- 新增候选 PBO 数；
- 候选支线数量和候选容量总量。

系统不得根据 `NB_FIBRE_U/D` 自动扣减现网容量，不得生成与现有 64 芯干线的物理熔接关系。上游必须标记 `UPSTREAM_FIBRE_UNRESOLVED`。

## 10. 逐纤逻辑草案

### 10.1 保守模式

只生成逻辑服务需求槽位：

- 槽位属于候选 PBO 和目标建筑；
- 槽位数量等于 `required_service_units`；
- 不赋予真实光缆、束管、纤芯、熔接、端口或机架编号；
- 明确记录阻断原因。

### 10.2 测试模式

仅对已经选定并冻结的 16 芯候选支线生成逐纤草案：

- 4 个候选束管，每管 4 芯；
- 纤芯序号 1–16，编号由候选光缆稳定 ID 确定；
- 前 4 或 8 芯按建筑需求标记为候选服务预留；
- 其余纤芯标记为候选未分配/未知，不标记为正式可用；
- 两端为候选 BPE 和候选 PBO；
- 所有关系状态为 `CANDIDATE`；
- 不生成进入现网 64 芯干线的熔接；
- 不生成分光器、ODF、OLT、机架、子框、托盘、端口和光功率预算。

候选逐纤草案不得直接写入表示已确认网络的 `TopologyDataset`。应使用独立的 draft 模型，待未来完成工程确认后再通过显式适配器升级。

## 11. 建议领域接口

### 11.1 走廊阶段

```python
class Hca03RouteAlternative: ...
class Hca03CorridorResult: ...

def plan_hca03_corridor_alternatives(
    planner_input: Hca03PlannerInput,
    access_option: Hca03AccessOption,
    *,
    max_alternatives: int = 3,
) -> Hca03CorridorResult: ...
```

### 11.2 方案选择阶段

```python
class Hca03RoutingObjective(str, Enum):
    CORE_LENGTH_MIN = "CORE_LENGTH_MIN"
    LOAD_BALANCED = "LOAD_BALANCED"

class Hca03SchemeResult: ...

def select_hca03_schemes(
    corridor_result: Hca03CorridorResult,
) -> tuple[Hca03SchemeResult, ...]: ...
```

### 11.3 容量阶段

```python
class Hca03DesignMode(str, Enum):
    CONSERVATIVE = "CONSERVATIVE"
    SCENARIO_TEST = "SCENARIO_TEST"

class Hca03CableRequirement: ...
class Hca03CapacityResult: ...

def plan_hca03_capacity(
    scheme: Hca03SchemeResult,
    *,
    mode: Hca03DesignMode,
) -> Hca03CapacityResult: ...
```

### 11.4 逐纤草案阶段

```python
class Hca03FibreDemandSlot: ...
class Hca03DraftTube: ...
class Hca03DraftFibre: ...
class Hca03FibreDraftResult: ...

def draft_hca03_fibres(
    capacity_result: Hca03CapacityResult,
) -> Hca03FibreDraftResult: ...
```

模块建议拆分为 `hca03_corridor.py`、`hca03_scheme.py`、`hca03_capacity.py` 和 `hca03_fibre_draft.py`，由 `hca03_planner.py` 统一编排。最终文件安排以实施计划为准，但不得破坏上述职责边界。

## 12. 确定性、可追溯性与不可变性

- 所有候选 ID 由项目、场景、建筑、接入目标、BPE、路径证据和规则版本的规范化摘要生成；
- 相同输入、规则和模式必须产生字节级稳定的结构化结果；
- 每个结果保存 `input_digest`、`ruleset_id`、`ruleset_version` 和 `source_feature_ids`；
- 源 GeoDataFrame 和源字段不得被原地修改；
- 候选冻结后生成 `candidate_digest`；隐藏真值评价必须读取冻结摘要，且不得修改候选；
- 测试假设必须出现在结果清单和审查报告中，不能只存在于代码注释。

## 13. 智能审查规则

至少实现以下审查项：

| 类别 | 审查项 | 结果级别 |
| --- | --- | --- |
| 输入 | CRS 缺失或不一致 | 阻断 |
| 编码 | 对象编码重复、端点引用不唯一 | 阻断 |
| 承载 | 承载图断裂或不存在 | 阻断候选路由 |
| 拓扑 | 几何交叉被错误当作连接 | 阻断 |
| 根节点 | PM、BPE 类型或锚点不明确 | 阻断相关候选 |
| 证据 | 接入缺口被当作已证明线路 | 阻断 |
| 泄漏 | 使用目标 `IMB.BPE_CODE` 或隐藏图层 | 阻断整次运行 |
| 守恒 | 39 栋、292 需求未守恒 | 阻断 |
| 分配 | 建筑重复分配或未分配 | 阻断方案 |
| 容量 | 需求超过选定候选容量 | 阻断方案 |
| 容量 | 正式规则缺失却选择物理型号 | 阻断 |
| 逐纤 | 束管数 × 每管芯数不等于光缆芯数 | 阻断 |
| 逐纤 | 同一候选纤芯重复服务 | 阻断 |
| 上游 | 尝试自动占用现网未知余纤 | 阻断 |
| 数据 | 源图层发生修改 | 阻断 |
| 输出 | `construction_grade` 被错误置真 | 阻断 |

## 14. 评价指标

### 14.1 输入和覆盖

- 目标建筑覆盖率：期望 39/39；
- 需求守恒：期望 292/292；
- 每建筑候选数量及具有 1、2、3 个候选的比例；
- 无候选建筑数量和原因分布。

### 14.2 空间证据

- 承载图节点、边、连通分量：基线期望 29、28、1；
- 合法锚定 BPE：基线期望 14/14；
- 公开承载证据支持的长度比例；
- 接入缺口最小值、中位数、最大值；
- `end_to_end_complete` 和 `construction_grade` 比例，当前基线应为 0。

### 14.3 方案质量

- 各 BPE 新增建筑、需求和 PBO 数；
- 最大 BPE 新增需求、负载极差和方差；
- 承载核心总长度；
- 相对最短方案增加的走廊长度；
- 四套方案中结构相同与意图不同的方案数量。

### 14.4 容量和逐纤

- `required_service_units` 守恒；
- 已知/未知 `required_fibres` 比例；
- 已选/未选容量比例及阻断原因；
- 候选束管和纤芯账本守恒；
- 重复用纤数量，期望 0；
- `UPSTREAM_FIBRE_UNRESOLVED` 数量。

### 14.5 隐藏真值评价

只在候选冻结后计算：

- 真实 BPE 是否命中 Top-1/Top-3；
- 候选承载路径与隐藏设计路径的重合率；
- 候选光缆容量模式与隐藏成果的符合率；
- 候选 PBO/接入目标与隐藏结果的差异分类。

隐藏真值指标只评价方法，不改变本轮候选、不生成正式规则。

## 15. 三类场景的验收标准

### 15.1 最小场勘场景

- 不存在公开承载图时明确阻断走廊生成；
- 不得退化为建筑到 BPE 的直线光缆；
- 仍可输出 39 栋、292 需求和“承载资料缺失”清单；
- 不生成物理容量和逐纤草案。

### 15.2 现网复用场景

- 严格识别 29 个井、28 条地下边、1 个连通分量；
- 14 个 BPE 均通过精确锚点和根可达性校验；
- 39 栋建筑均生成最多 3 个可解释候选；
- 生成最多 4 套全局方案；
- 保守模式不选择正式物理容量；
- 测试模式可生成 16 芯/模数 4 的支线逐纤草案；
- 所有方案保持 `construction_grade = false`。

### 15.3 缺失、冲突和异常场景

- 注入的编码冲突、状态冲突、端点缺失和容量缺失均被显式识别；
- 受影响候选被局部或整体阻断，不静默修复；
- 不读取隐藏 `BPE_CODE` 填补缺失；
- 错误编码只产生确定性修复建议，不自动改写源数据；
- 输出源事实、规则推导、测试假设和待确认项的独立统计。

## 16. 测试策略

实施阶段遵循测试先行：

1. 通用承载图接口的回归测试，确保 EJA02 结果不变；
2. HCA03 严格承载图、BPE 锚定和根可达性的单元测试；
3. 建筑接入缺口与 Top-3 路径排序的确定性测试；
4. 两类全局目标的守恒、最优顺序和稳定并列测试；
5. 保守模式容量门控测试；
6. 测试模式 16 芯、4×4 束管纤芯账本测试；
7. 隐藏真值泄漏、源数据不可变和冻结摘要测试；
8. 最小、复用、冲突三场景的端到端验收测试；
9. 现有 EJA02、HCA02、HCA03 双轨和全量测试回归。

真实 HCA03 场景测试必须使用公开场景输入；完整成果只能由独立评价入口在候选冻结后读取。

## 17. 本阶段交付物

- HCA03 走廊候选结构化结果；
- 最多四套全局推荐方案及其比较指标；
- 保守容量需求结果与缺失规则清单；
- 显式测试模式下的支线容量和逐纤草案；
- 全过程审查结果、来源清单和稳定摘要；
- 候选冻结后的隐藏真值评价报告；
- 对应的单元、集成和回归测试。

本阶段不生成正式 GPKG、Shapefile 或 QGZ。

## 18. 明确排除范围

- 正式道路、人行道、建筑入口、权属、禁入区、穿越点和审批限制；
- 正式管道、开挖、穿越、挂墙等工程单价；
- OSM 或其他互联网道路数据自动成为施工依据；
- PM/BPE/PBO 正式产品目录和端口结构；
- 正式分光比、级联级数和预留比例；
- 现网余纤占用和上游 64 芯干线自动熔接；
- 分光器、ODF、OLT、机架、子框、托盘和端口分配；
- 光功率预算和竣工级 Synoptique；
- 自动修复源数据、修改 develop、推送、合并或正式 GIS 交付。

这些内容只有在获得新的权威资料或明确工程授权后，才能进入后续正式设计阶段。
