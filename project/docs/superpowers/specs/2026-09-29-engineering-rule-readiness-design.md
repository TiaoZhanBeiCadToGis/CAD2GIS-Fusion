# 工程规则登记与设计就绪门设计规格

日期：2026-09-29

状态：已确认并实现（隔离工作树，待集成）

适用阶段：统一路线 P2—P4 的第一期纵向切片

实现范围：只读规则治理、隐藏真值隔离、设计就绪判定

## 1. 背景与意图

FiberWeave 已经具备八层 GIS 转换、字段证据、冻结设计输入、工程缺口分析、局部候选设计、场勘场景和光纤拓扑只读审查等基础能力。但是这些能力目前分散在多个模块中，尚不能统一回答以下工程问题：

1. 某条设计规则来自正式规范、源数据、模板逆向、测试假设还是人工待确认事项；
2. 当前多源资料最多允许系统安全地辅助到哪一个设计阶段；
3. 哪些缺失项只是提醒，哪些必须阻止分区、路由或逐纤设计；
4. 完整设计中的隐藏真值是否误入公开设计输入；
5. 未知容量、待确认字段和合成测试值是否被错误当成工程事实。

本期的目标不是生成网络，而是建立一个只读、确定性、可追溯的“工程规则登记与设计就绪门”。它将现有设计输入包、字段证据和工程缺口整合为一份能力边界报告，明确说明当前资料可安全支持的最高设计层级以及阻断原因。

## 2. 已确认的产品约束

- 设计人员仍是最终责任主体；系统提供分阶段辅助、候选方案和审查，不直接替代工程审批。
- 完整设计可以用于隐藏真值评测，但不得作为同一场景的公开输入。
- `IMB.BPE_CODE` 在当前摩洛哥研究中属于设计分配结果，不得作为场勘输入。
- `SOURCE_FACT`、`DERIVED_RULE`、`TEST_ASSUMPTION`、`PENDING_CONFIRM`、`HIDDEN_TRUTH` 必须在数据结构中明确区分。
- `UNKNOWN` 不等于零，也不等于可用容量。
- 规则必须保留来源、版本、作用域和确认状态。
- 本期不写回上游 GIS，不生成 PM、ZPM、BOITE、PTECH、CABLE、INFRASTRUCTURE，也不生成逐纤结果。
- 本期不生成正式 GPKG、Shapefile 或 QGZ。
- 项目级逆向结论不能未经确认升级为全局工程规范。

## 3. 方案选择

### 3.1 采用方案：在现有设计域内增加薄整合层

在 `cad2gis.design` 内增加规则登记和就绪判定模块，复用：

- `DesignInputPackage` 的冻结文件、八层对象、关系和输入问题；
- `field_evidence` 的字段级证据原则；
- `spatial_status_for` 的 CRS 可信状态；
- `EngineeringGap` 的工程缺口表达；
- 场勘场景模块的输入/隐藏真值隔离原则。

这个方案不建立第二套 GIS 模型，也不替换现有候选设计接口。

### 3.2 未采用方案：立即重建统一数据库或 ORM

该方案长期可能有价值，但当前会同时牵动八层 GIS、详细光纤关系、网站、QGIS 和历史交付格式，无法形成一个低风险、可独立验收的第一期成果。

### 3.3 未采用方案：只扩充场勘场景 YAML

场景 YAML 适合生成测试输入，但不能独立治理真实工程中的规范、来源、冲突、确认状态和能力边界，因此不能作为设计就绪门的唯一实现。

## 4. 范围

### 4.1 本期包含

1. 版本化工程规则登记表；
2. 五类证据/真值分类；
3. 规则来源、作用域、状态和确定性约束；
4. 规则集的确定性摘要值；
5. 隐藏真值泄漏检查；
6. 四级设计就绪判定；
7. 阻断项、警告项和修复建议；
8. 稳定的 Python 公共接口；
9. 单元测试和现有设计输入的回归测试。

### 4.2 本期不包含

- PM/ZPM 自动划分；
- BPE/PBO 数量或位置生成；
- 技术点、基础设施或光缆路线生成；
- 光缆容量优化；
- 束管、纤芯、熔接、端口或机架分配；
- 工程量和成本计算；
- 写入 QGIS 图层；
- 新增网站页面或 QGIS 交互界面；
- 把摩洛哥逆向统计直接升级为正式工程参数。

## 5. 与现有系统的关系

### 5.1 直接复用

| 现有能力 | 本期用途 |
|---|---|
| `load_design_input` | 提供经过哈希、图层数、CRS 和编码检查的冻结输入 |
| `DesignInputPackage.issues` | 转换为就绪报告的输入完整性问题 |
| `DesignInputPackage.relations` | 检查显式引用、悬空引用和待确认关系 |
| `spatial_status_for` | 判断能否进行度量和空间路由 |
| `field_evidence` | 复用证据等级和不静默覆盖原则 |
| `analyze_engineering_gaps` | 后续可将现有缺口作为附加输入，但本期不改变其行为 |
| `survey_scenarios` | 提供测试中的公开输入、合成值和隐藏真值边界 |

### 5.2 不改变的接口

- `DesignInputPackage` 的现有字段不修改；
- 现有场勘场景策略格式不修改；
- 现有候选设计、评分、审查和版本接口不修改；
- 现有字段证据文件与策略继续有效。

### 5.3 新增公共入口

```python
from cad2gis.design import (
    EngineeringRuleRegistry,
    DesignReadinessReport,
    load_engineering_rule_registry,
    evaluate_design_readiness,
)
```

## 6. 工程规则登记模型

### 6.1 证据分类

新增枚举 `RuleEvidenceClass`：

| 值 | 含义 | 能否单独提升就绪等级 |
|---|---|---|
| `SOURCE_FACT` | 原始资料直接提供且可定位的事实 | 可以，但仍受字段和作用域限制 |
| `DERIVED_RULE` | 由已登记输入和确定性方法推导的规则 | 可以，前提是所有依赖可用且规则已激活 |
| `TEST_ASSUMPTION` | 为基准、仿真或异常测试构造的假设 | 不可以 |
| `PENDING_CONFIRM` | 有研究证据但仍需工程人员确认 | 不可以 |
| `HIDDEN_TRUTH` | 仅用于评测的完整设计结果 | 不可以进入运行输入 |

证据分类表达“这条内容是什么”，不能替代规则生命周期状态。

### 6.2 生命周期状态

新增枚举 `RuleLifecycleStatus`：

- `ACTIVE`：允许在作用域内参与就绪判定；
- `PROPOSED`：研究候选，不满足任何强制门；
- `REJECTED`：保留审计记录但不参与计算；
- `SUPERSEDED`：已被新版本替代，仅用于历史追溯。

`PENDING_CONFIRM` 即使被错误配置成 `ACTIVE` 也不得满足工程就绪门；加载器应拒绝这种组合，避免生命周期状态绕过证据分类。

### 6.3 作用域

`RuleScope` 至少包含：

- `GLOBAL`：正式通用规则；
- `PROFILE`：某类图纸、国家或交付模型；
- `PROJECT`：具体工程；
- `DRAWING`：具体源图或源文件摘要；
- `SCENARIO`：仅限测试场景。

作用域必须由显式标识约束，例如 profile id、project id、源文件 SHA-256 或 scenario id。作用域越窄的规则不得被无条件提升为更宽作用域。

### 6.4 规则记录

`EngineeringRule` 为不可变对象，至少包含：

```text
rule_id
rule_version
title
domain
evidence_class
lifecycle_status
scope_type
scope_ref
source_refs
applies_to
parameters
dependencies
derivation
design_gates
notes
```

约束：

- `rule_id + rule_version` 在一个有效规则集中唯一；
- 所有规则必须有至少一个 `source_ref`；
- `SOURCE_FACT` 的来源必须能定位到文件、工作表、页码、对象或字段；
- `DERIVED_RULE` 必须声明依赖和确定性推导说明；
- `TEST_ASSUMPTION` 必须使用 `SCENARIO` 作用域；
- `HIDDEN_TRUTH` 只能使用 `SCENARIO` 或 `PROJECT` 作用域，且不得配置 `design_gates`；
- `PENDING_CONFIRM` 不得配置为 `ACTIVE`；
- 未知参数必须显式为 `UNKNOWN`，不得省略后由加载器猜测；
- YAML 中出现未定义字段时直接拒绝，防止拼写错误静默生效。

### 6.5 来源引用

`RuleSourceRef` 是结构化引用，不只保存自由文本。字段包括：

```text
source_id
source_type
uri_or_path
locator
sha256
authority
license_or_confidentiality
```

`locator` 可以表达页码、工作表及单元格、GIS 图层及对象编码、CAD handle、表格行或人工确认记录。测试可以使用仓库内固定夹具；正式运行不得依赖开发者本机绝对路径。

### 6.6 规则集与合并

`EngineeringRuleRegistry` 包含：

```text
schema_version
registry_id
registry_version
base_registry_ref
rules
source_catalog
digest
```

第一期只支持一个基础规则文件加一个可选作用域覆盖文件。覆盖遵循以下规则：

1. 同一 `rule_id` 的新版本必须显式声明 `supersedes`；
2. 不允许仅凭文件加载顺序覆盖同一规则；
3. 更窄作用域只能补充或收紧，不能放宽基础安全限制；
4. 冲突规则导致加载失败，不采取“最后一个文件获胜”；
5. 规范化后的规则集生成稳定 SHA-256，供报告、缓存和版本比较使用。

## 7. 设计就绪模型

### 7.1 四级能力门

新增枚举 `DesignReadinessLevel`，由低到高为：

1. `AUDIT_ONLY`
   - 输入包身份可信；
   - 可以查看数据、证据和问题；
   - 不承诺能够生成任何设计候选。
2. `DEMAND_AND_PARTITION`
   - IMB 需求完整、非负且总量关系一致；
   - 建筑位置和唯一身份可用；
   - 设计根节点已知或明确标记为待选候选；
   - 没有影响需求分区的隐藏真值泄漏。
3. `ROUTE_CANDIDATE`
   - 满足上一级；
   - CRS 可度量且具有确认链；
   - 存在经规则认可的可路由承载底图或现网基础设施；
   - 禁入、穿越、挂墙等未知约束被显式登记；
   - 端点、入口或合法的待选入口策略可用。
4. `FIBRE_DETAIL`
   - 满足上一级；
   - 网络具有唯一根和无歧义的上游关系；
   - 设备容量、分光、级联、光缆芯数、束管、端口和预留规则均已确认；
   - 参与设计的现网资源容量不是 `UNKNOWN`；
   - 不存在阻断性的端点、容量或引用冲突。

报告中的 `highest_safe_level` 是所有连续通过层级中的最高值。较高层通过但较低层失败属于内部一致性错误，构造报告时必须拒绝。

### 7.2 检查结果

每个 `ReadinessCheckResult` 包含：

```text
check_id
gate
status
severity
message
object_refs
field_refs
evidence_refs
rule_refs
remediation
auto_fix_authority
context
```

其中：

- `status`：`PASS`、`WARNING`、`BLOCKED`、`NOT_APPLICABLE`；
- `severity`：`INFO`、`WARNING`、`ERROR`、`CRITICAL`；
- `auto_fix_authority`：本期固定为 `NONE`；
- 对象问题尽可能指向 `LAYER:CODE`，不能定位时指向源文件或清单字段；
- `context` 只能包含可序列化的确定性数据，不能包含 GeoDataFrame 或任意对象。

### 7.3 就绪报告

`DesignReadinessReport` 至少包含：

```text
report_schema_version
project_profile
input_manifest_digest
rule_registry_digest
highest_safe_level
gate_statuses
checks
leak_findings
unknowns
generated_at
```

报告对象只存在于内存并支持 `to_dict()`。本期不提供正式文件写入器，以避免无意形成新的交付格式。`generated_at` 不参与内容摘要和确定性比较。

## 8. 判定规则

### 8.1 输入完整性

- 无法通过 `load_design_input` 的包不进入就绪评估；
- `PROVISIONAL_INPUT` 不阻止 `AUDIT_ONLY`，但必须保留警告；
- 重复编码、图层缺失、哈希错误和 CRS 矛盾属于输入加载硬错误；
- 空几何、缺失编码和悬空引用根据影响的能力门产生阻断项。

### 8.2 需求门

对每个纳入设计范围的 IMB：

- `NB_LOC_RES`、`NB_LOC_PRO`、`NB_LOC_TOT` 必须能够解释；
- 已知值不得为负数；
- 三者均已知时必须满足 `RES + PRO = TOT`；
- 只有总数时可以用于总量分区，但报告需警告客户类型细分未知；
- 总需求未知的建筑阻止 `DEMAND_AND_PARTITION`，但不阻止 `AUDIT_ONLY`；
- `NR` 不能自动换算成零需求、零容量或“不参与设计”。

### 8.3 根节点门

- 已有且唯一的正式 SITE 根节点可以满足该检查；
- 没有正式根节点但输入明确允许“根节点候选选择”时，可以满足需求分区门，同时生成警告；
- 多个根节点且没有服务区或人工约束时阻止需求分区；
- 字符串编码相似不能替代真实对象匹配。

### 8.4 空间与路由门

- `SpatialStatus.GEOREFERENCED` 才能满足正式路由候选门；
- 相对坐标只能进行拓扑研究，不能声称长度和施工路由有效；
- 道路、管道、杆路、沿墙边界等只有在规则登记为合法承载来源时才可路由；
- 仅有完整设计中的 CABLE 几何不能被反向当作设计前道路底图；
- 缺少禁入区或审批资料时不一定阻断研究候选，但必须标记为施工约束未知，候选不得标成可施工。

### 8.5 容量和逐纤门

- `UNKNOWN`、空值和未确认值均不视为零或可用；
- 测试假设可以生成基准预期，但不能提升真实工程就绪等级；
- 只有 `ACTIVE` 的 `SOURCE_FACT` 或依赖完整的 `DERIVED_RULE` 可以满足强制容量门；
- 产品目录、端口结构、分光比、级联级数和预留比例任一阻断项未知时，最高等级不得达到 `FIBRE_DETAIL`；
- 项目逆向统计可以保持 `PENDING_CONFIRM`，并明确列出需要人工签字的参数。

## 9. 隐藏真值隔离

### 9.1 明确禁止的输入

第一期至少检查：

- 非空 `IMB.BPE_CODE`；
- 文件角色或规则来源标记为 `HIDDEN_TRUTH`；
- 场景隐藏图层或完整设计路径被登记为运行时输入；
- 由隐藏真值直接计算并未重新标记的派生字段；
- 设计结果关联表被伪装成场勘事实。

### 9.2 允许但必须说明的输入

- 现网已建设施可以进入复用场景，但必须具有来源和建设状态；
- 已有 CABLE、PTECH 或 INFRASTRUCTURE 不自动构成泄漏，是否允许由对象角色、状态和证据决定；
- 人工确认的既有建筑接入关系可以使用，但不能保留为无来源的 `BPE_CODE`；应在未来使用独立关系对象表达。

### 9.3 处理方式

- 泄漏检查只报告，不修改源数据；
- 确认泄漏阻止 `DEMAND_AND_PARTITION` 及以上等级；
- 可疑但未确认的泄漏生成 `CRITICAL` 阻断项并要求人工处理；
- 不提供自动清空字段功能，避免在错误文件上进行破坏性修改。

## 10. 数据流

```text
冻结设计输入清单
        │
        ▼
load_design_input ──────► DesignInputPackage
        │                         │
        │                         ├── 八层对象与显式关系
        │                         ├── 输入验证问题
        │                         └── 文件和证据索引
        │
工程规则基础文件 + 作用域覆盖
        │
        ▼
load_engineering_rule_registry
        │
        ▼
EngineeringRuleRegistry
        │
        └──────────────┐
                       ▼
              evaluate_design_readiness
                       │
                       ├── 输入完整性检查
                       ├── 隐藏真值检查
                       ├── 需求和根节点检查
                       ├── 空间与承载检查
                       └── 容量与逐纤规则检查
                       │
                       ▼
              DesignReadinessReport
```

整个流程只读，不调用候选设计生成器，不写回输入包。

## 11. 文件结构

### 11.1 新增文件

| 文件 | 单一职责 |
|---|---|
| `project/cad2gis/design/rule_registry.py` | 规则模型、YAML 加载、验证、合并和摘要 |
| `project/cad2gis/design/readiness.py` | 四级能力门、泄漏检测和报告模型 |
| `project/config/engineering_rules/base.yaml` | 通用安全门和规则元数据，不含未确认工程参数 |
| `project/tests/design/test_rule_registry.py` | 规则加载、作用域、冲突、状态和摘要测试 |
| `project/tests/design/test_readiness.py` | 四级门、UNKNOWN、泄漏和降级测试 |

### 11.2 修改文件

| 文件 | 修改内容 |
|---|---|
| `project/cad2gis/design/__init__.py` | 导出稳定公共接口 |

第一期不修改 `input_package.py`、场勘场景模型和现有配置格式。若实现过程中发现必须修改这些接口，视为规格升级，停止实现并重新确认。

## 12. 公共接口

### 12.1 加载规则

```python
def load_engineering_rule_registry(
    base_path: str | Path,
    overlay_path: str | Path | None = None,
    *,
    scope_context: Mapping[str, str] | None = None,
) -> EngineeringRuleRegistry:
    ...
```

行为：

- 严格解析 UTF-8 YAML；
- 拒绝重复键和未知字段；
- 验证来源、作用域、状态和证据分类组合；
- 在显式作用域上下文中加载有效规则；
- 返回不可变、已规范化、带摘要的登记表。

### 12.2 评估就绪状态

```python
def evaluate_design_readiness(
    package: DesignInputPackage,
    registry: EngineeringRuleRegistry,
) -> DesignReadinessReport:
    ...
```

行为：

- 对相同输入和规则集产生相同的检查内容与最高等级；
- 不修改 `package.layers`、manifest、证据文件或规则对象；
- 预期的数据不足返回报告，不抛异常；
- 非法对象类型、无效规则集或内部不一致抛出明确异常。

## 13. 错误处理

### 13.1 规则登记硬错误

`RuleRegistryError` 至少包含：

- `REGISTRY_NOT_FOUND`；
- `REGISTRY_READ_ERROR`；
- `INVALID_SCHEMA_VERSION`；
- `UNKNOWN_FIELD`；
- `DUPLICATE_RULE_ID`；
- `INVALID_EVIDENCE_STATUS_COMBINATION`；
- `INVALID_SCOPE`；
- `MISSING_SOURCE_REFERENCE`；
- `UNDECLARED_DEPENDENCY`；
- `UNSAFE_OVERRIDE`；
- `RULE_CONFLICT`。

异常包含稳定 `code` 和可序列化 `context`，不依赖错误字符串做机器判断。

### 13.2 就绪评估错误

常见数据问题不得抛异常，应形成 `ReadinessCheckResult`。只有以下情况抛出 `ReadinessEvaluationError`：

- 参数类型错误；
- 规则登记表未完成验证；
- 能力门出现非连续通过；
- 报告内容无法确定性序列化；
- 内部规则引用了不存在的检查器。

## 14. 基础规则文件内容边界

`base.yaml` 只登记与具体运营商产品无关的安全原则，例如：

- 隐藏真值不得作为运行输入；
- `IMB.BPE_CODE` 在公开场勘场景中禁止非空；
- 未知容量不得视为可用；
- 未确认 CRS 不得生成正式度量路由；
- 场景测试假设不得提升真实项目就绪等级；
- 逐纤设计需要确认的设备、分光、光缆和机架规则集合。

以下内容不得进入基础规则：

- 摩洛哥正式分光比；
- PM/BPE/PBO 产品容量；
- 工程单价；
- 某张图纸的颜色和图层映射；
- HCA02/HCA03 逆向统计得到的阈值；
- 未经签字的 `NR` 业务定义。

这些内容后续作为项目覆盖文件中的 `PENDING_CONFIRM` 或测试场景中的 `TEST_ASSUMPTION` 登记。

## 15. 测试设计

所有生产代码遵循测试先行。

### 15.1 规则登记测试

至少覆盖：

1. 有效基础登记表加载成功且摘要稳定；
2. YAML 键顺序变化不改变摘要；
3. 未知字段被拒绝；
4. 重复规则被拒绝；
5. `PENDING_CONFIRM + ACTIVE` 被拒绝；
6. `TEST_ASSUMPTION` 使用非场景作用域被拒绝；
7. `HIDDEN_TRUTH` 配置设计门被拒绝；
8. `DERIVED_RULE` 缺少依赖或推导说明被拒绝；
9. 更窄作用域覆盖可以收紧规则；
10. 覆盖文件不能放宽隐藏真值和 UNKNOWN 安全限制；
11. 未显式声明替代关系的同 id 新版本被拒绝；
12. 本机绝对路径不会成为正式规则的唯一来源定位。

### 15.2 就绪门测试

至少覆盖：

1. 最小可信包达到 `AUDIT_ONLY`；
2. 完整、守恒的 IMB 需求达到 `DEMAND_AND_PARTITION`；
3. 负数需求或总量不守恒阻断需求门；
4. `NR` 不会被解释为零；
5. 非空 `IMB.BPE_CODE` 被识别为泄漏并阻断设计；
6. `HIDDEN_TRUTH` 文件角色被识别为泄漏；
7. 现网资源有合法来源时不会仅因图层非空被误报；
8. 相对坐标或候选 CRS 阻断 `ROUTE_CANDIDATE`；
9. 已确认 CRS 但没有合法承载底图仍阻断路由门；
10. 缺少禁入区只产生明确警告，候选标为非施工级；
11. 任一核心容量规则为 `UNKNOWN` 时阻断 `FIBRE_DETAIL`；
12. `TEST_ASSUMPTION` 和 `PENDING_CONFIRM` 不能满足逐纤门；
13. 规则、输入和报告对象在评估前后保持不变；
14. 相同输入重复评估的检查排序和摘要一致；
15. 当前 AGA 冻结输入至少能安全生成一份就绪报告且不影响既有缺口分析。

### 15.3 回归范围

实现完成后至少运行：

```text
pytest project/tests/design/test_rule_registry.py -q
pytest project/tests/design/test_readiness.py -q
pytest project/tests/design/test_input_package.py -q
pytest project/tests/design -q
pytest project/tests -q
```

若全量测试存在实现前已经存在的失败，必须记录具体测试名称和前后对照，不得将其描述为本期通过。

## 16. 安全与审计不变量

1. 任何就绪检查不得修改输入；
2. 任何泄漏检查不得自动清空字段；
3. 没有来源的规则不得生效；
4. 未知值不得被默认值静默替换；
5. 测试假设不得进入真实项目规则上下文；
6. 隐藏真值不得出现在运行时规则依赖中；
7. 项目规则不得提升为全局规则；
8. 相同输入和规则集必须得到稳定的非时间字段；
9. 单条检查失败不能中断其他独立检查；
10. 报告必须说明阻断的是哪一级能力，而不是只给出笼统“数据质量差”。

## 17. 验收标准

本期只有同时满足以下条件才完成：

- 基础规则登记表可以严格加载并生成稳定摘要；
- 五类证据状态均有正反测试；
- 四级能力门具有连续、可解释的判定；
- `IMB.BPE_CODE` 和 `HIDDEN_TRUTH` 文件角色能够被阻断；
- UNKNOWN、PENDING_CONFIRM 和 TEST_ASSUMPTION 不会提升真实设计等级；
- 现网复用资料不会因为图层非空被简单误判为泄漏；
- 报告中的每个阻断项具有规则引用、证据引用和修复建议；
- 现有冻结输入、缺口分析和候选设计测试不回退；
- 没有生成或修改任何正式 GIS 交付成果；
- 公共 API、配置格式和行为与本规格一致。

## 18. 后续但不属于本期

完成本期后，后续工作按以下顺序进入独立规格：

1. 将赛题三规范、Plan 工作簿和公开资料整理为项目规则覆盖文件；
2. 为 EJA02、HCA02、HCA03 生成最小、复用、冲突三类受控场景；
3. 将就绪报告接入网站和 QGIS；
4. 实现需求汇总、PM/ZPM 候选分区；
5. 实现 BPE/PBO、PTECH、基础设施和路由候选；
6. 实现逐纤、端口、熔接和机架深化。

每一步都必须把自动候选、人工批准和隐藏真值分开保存。
