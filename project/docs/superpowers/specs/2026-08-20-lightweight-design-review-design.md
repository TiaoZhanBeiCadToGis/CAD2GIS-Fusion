# 子赛题三轻量智能审查系统设计说明

> 文档状态：`PROPOSED`  
> 编制日期：2026-08-20  
> 适用仓库：CAD2GIS-Fusion  
> 主线关系：子赛题二完成标准八层转换后调用；同时支持 PushPK 原生 QGIS/GPKG 工程  
> 范围边界：首版只做可解释、可验证的轻量审查，不宣称覆盖全部 244 页设计规范。

## 1. 目标

在不破坏现有 CAD→八层 GIS 主流水线的前提下，增加一个独立的轻量审查子系统，实现：

1. 审查子赛题二生成的八层 GeoPackage；
2. 审查组委会 PushPK 原生 QGIS/GPKG 工程；
3. 将规范条款、数据字段、计算证据和审查结论关联起来；
4. 输出机器可读 JSON、可在 QGIS 定位的 review GeoPackage 和中文 HTML 报告；
5. 使用人工冻结样本计算规则覆盖率和关键风险识别准确率。

首版不以 LLM 决定 `PASS/FAIL`。LLM 后续只能用于规范检索、德中解释和整改建议草拟，所有数值、空间、容量、引用和状态结论必须由确定性代码产生。

## 2. 输入事实

### 2.1 子赛题二输入

标准八层：`SITE/BOITE/PTECH/IMB/CABLE/INFRASTRUCTURE/ZPM/ZNRO`。现有 `DesignChecker` 已检查图层、字段、值域、孤立性、部分几何关系和容量关系。

### 2.2 PushPK 输入

主工程 `PushPK_Dreieich Mitte_Handwerk.qgz` 引用 14 个 GeoPackage，工程 CRS 为 EPSG:25832。核心数据包括：

| 数据 | 数量 | 审查用途 |
|---|---:|---|
| Address | 843 | 地址、用户需求、施工与线缆状态 |
| Bereich | 14 | 工程分区，不直接等同 ZPM/ZNRO |
| Einmessung | 1155 | 竣工测量证据 |
| Fotos | 18 | 带坐标照片索引 |
| Fremdleitung | 7865 | 第三方管线冲突候选 |
| GBGS | 839 | 地址业务状态及联系人信息 |
| Hauseinführung | 434 | 建筑引入段 |
| Infrastructure | 32 | 施工设施/设备 |
| Pipes | 420 | 管道、沟槽、施工方式、表面、材料与状态 |
| PitWork | 579 | 开挖点/工作坑 |
| Rotberichtigung | 92 | 竣工红线修正 |
| DT_Materials | 55 | 材料字典 |
| PO_Liste | 47 | 工单/施工组织信息 |
| Site_Nummer | 13 | 项目、区域和站点编号 |

另有 1082 张 JPG/JPEG/PNG、1 张 HEIC，以及 245 个照片目录配置文件。照片和目录是审查证据，不是八层资产。

## 3. 核心设计原则

1. **双输入、单结果模型**：八层与 PushPK 保留各自语义，仅转换为统一审查事实，不互相强制映射。
2. **资产与证据分离**：网络资产、施工事实、第三方环境、照片文档分别建模。
3. **规则可追溯**：每条规则必须记录规范章节、版本、适用对象、所需字段、阈值来源和结果状态。
4. **不发明阈值**：规范没有明确数值或数据缺少高程/管径时，只输出 `REVIEW`，不能输出确定违规。
5. **不使用动态 eval**：YAML 只保存规则元数据和参数；代码通过已注册处理器执行。
6. **四态结论**：`PASS/FAIL/REVIEW/NOT_APPLICABLE`，另用 `NOT_EVALUATED` 表示输入不足。
7. **审查输出独立**：review 图层不进入八层交付树，不污染正式业务层。
8. **证据优先**：每个 `FAIL/REVIEW` 必须包含对象标识、数据源、实际值、期望值、几何和证据说明。

## 4. 系统结构

```text
八层 GPKG ─→ EightLayerAdapter ─┐
                               ├→ ReviewDataset → RuleEngine → ReviewResult[]
PushPK 目录 ─→ PushPKAdapter ───┘                         │
                                                         ├→ review.json
                                                         ├→ review.gpkg
                                                         └→ review.html
```

### 4.1 统一事实模型

`ReviewFeature`：

- `source_kind`: `eight_layer` 或 `pushpk`
- `source_dataset`: 文件名
- `source_layer`: 原图层名
- `source_id`: 原始稳定主键
- `fact_type`: `ASSET/ADDRESS/ROUTE/DEVICE/HOUSE_ENTRY/PIT/SURVEY/FOREIGN_UTILITY/PHOTO/AREA/MATERIAL/ORDER`
- `geometry`: Shapely geometry 或 `None`
- `crs`: CRS 字符串
- `properties`: 原字段字典
- `evidence`: 来源路径及读取说明

`ReviewResult`：

- `rule_id`
- `rule_version`
- `status`
- `severity`
- `source_ref`
- `message`
- `actual`
- `expected`
- `standard_ref`
- `evidence`
- `geometry`
- `review_required`

### 4.2 适配器

`EightLayerAdapter` 读取一个多图层 GPKG，将八层要素映射为 `ASSET` 子类事实，并保留 CODE、HANDLE、ORIGINAL_ID、图层和几何。

`PushPKAdapter` 读取一个工程目录：

- 校验 QGZ 相对路径；
- 读取 14 个 GPKG 的内容表、字段、CRS 和要素；
- 保留原始德文字段，不在适配器中猜译业务含义；
- 将照片字段解析为候选文件引用；
- 建立 Address、GBGS、Site_Nummer、区域和工程编号的候选关联；
- 多候选或无法唯一关联时保留为 review 事实。

### 4.3 规则目录

规则定义使用 YAML，必须包含：

- `id/version/title/category/severity`
- `standard_ref`
- `applies_to`
- `required_fields`
- `handler`
- `parameters`
- `enabled`
- `confirmation_status`

只有 `confirmation_status=CONFIRMED` 且 `enabled=true` 的规则可以产生正式 `FAIL`。`PENDING` 规则只允许产生候选或不运行。

### 4.4 执行器

`RuleEngine.run(dataset, rules)` 负责：

1. 筛选适用事实；
2. 检查必需输入；
3. 调用注册处理器；
4. 验证处理器返回的状态和证据；
5. 汇总规则、对象和严重度统计。

空间索引由每个适配后的事实集合按需构建，避免对 7865 条 Fremdleitung 重复全表扫描。

## 5. 首版规则集

### 5.1 文件和字段完整性

| 规则 | 结论条件 |
|---|---|
| PKG-001 必需数据源存在 | 文件或图层明确缺失时 FAIL |
| PKG-002 QGZ 相对引用有效 | 本地数据源不存在时 FAIL；网络底图不可用仅 REVIEW |
| CRS-001 工程 CRS 一致 | 可比图层 CRS 不一致时 FAIL；未知 CRS 为 NOT_EVALUATED |
| ID-001 稳定主键唯一 | 同一图层主键重复时 FAIL |
| VAL-001 已确认值域 | 值不在确认码表时 FAIL |
| REF-001 文件引用存在 | 照片字段有值但本地文件不存在时 FAIL |

### 5.2 空间与拓扑

| 规则 | 结论条件 |
|---|---|
| TOP-001 入户段连接地址 | 唯一容差内无地址端点时 FAIL；多候选为 REVIEW |
| TOP-002 入户段连接管道/设施 | 唯一容差内无上游连接时 FAIL；多候选为 REVIEW |
| TOP-003 八层光缆端点完整 | 复用现有 CODE/几何端点检查 |
| GEO-001 第三方管线相交候选 | 平面相交只输出 REVIEW；缺高程不能断言冲突 |
| GEO-002 对象位于工程区域 | 明确要求在区内且完全越界时 FAIL |
| DUP-001 重复几何候选 | 主键不同且几何在确认容差内重复时 REVIEW |

### 5.3 容量和资源

| 规则 | 结论条件 |
|---|---|
| CAP-001 管道分项数量与总量一致 | 可计算字段总和与 `Pipe_Summe` 不一致时 FAIL |
| CAP-002 地址需求与入户配置一致 | 有明确需求和配置但不满足确认公式时 FAIL |
| CAP-003 八层 PBO/光缆容量 | 复用现有 `NB_FIBRE_UTIL/CAPACITE` 规则 |
| MAT-001 材料值可命中字典 | 非空材料编码不能命中 `DT_Materials` 时 FAIL |

任何预留比例、净距、管径或设备选型阈值，必须先从规范提取并由 GIS/技术负责人确认；确认前不得写入首版正式规则。

### 5.4 施工和文档闭环

| 规则 | 结论条件 |
|---|---|
| DOC-001 完工对象具备要求照片 | 状态与照片要求均已确认且照片缺失时 FAIL |
| DOC-002 完工对象具备测量记录 | 可唯一关联但记录缺失时 FAIL；无法关联为 REVIEW |
| CONS-001 Address 与 GBGS 状态一致 | 同地址可唯一关联但状态冲突时 FAIL |
| CONS-002 施工状态链顺序合理 | 状态机确认后，非法逆序或跳转时 FAIL |
| CLOSE-001 红线修正闭环 | 要求修正但无对应测量/关闭证据时 REVIEW 或 FAIL，取决于字段证据 |

首版目标为 20 条规则。不能由当前数据可靠判定的条款保留在规则登记表中，状态标记为 `PENDING/NOT_EVALUATED`，不计入自动通过率。

## 6. 输出设计

### 6.1 JSON

保存运行信息、输入指纹、规则版本、规则统计和每条结果，作为可复现实验依据。

### 6.2 Review GeoPackage

按几何类型输出：

- `REVIEW_POINT`
- `REVIEW_LINE`
- `REVIEW_POLYGON`
- `REVIEW_TABLE`（无几何）

字段统一包含规则、状态、严重度、源文件、源图层、源 ID、消息、实际值、期望值、规范章节和复核状态。

### 6.3 HTML

首页显示输入概况、规则覆盖、风险分布和严重问题；每条问题显示可复制的对象 ID、证据、规范章节和整改建议。报告不得把 `REVIEW` 计为确认错误。

## 7. 服务与演示

首版提供独立命令：

```powershell
python project/scripts/run_design_review.py --input <gpkg-or-pushpk-dir> --profile auto --output <dir>
```

FastAPI 增加 `/review`，接受已上传 GPKG 或服务器本地 PushPK 目录。现有 `/convert` 保持不变。子赛题二演示链路为：

```text
上传 CAD → /convert → 八层 GPKG → /review → 风险报告
```

首版不开发完整 QGIS 插件；QGIS 直接加载 `review.gpkg` 和 QML 即可定位问题。插件只作为后续加分项。

## 8. 指标定义

### 8.1 规则覆盖率

同时报告两个口径：

- 目标规则覆盖率：已实现且可运行的确认规则数 ÷ 首版目标规则数；
- 数据可评估率：实际得到 `PASS/FAIL/REVIEW` 的适用对象数 ÷ 全部适用对象数。

不得用“运行了多少对象”替代规范覆盖率。

### 8.2 关键风险准确率

由双人复核冻结的 GT 计算：

- `precision = TP / (TP + FP)`
- `recall = TP / (TP + FN)`
- 同时报告规则级样本数、混淆矩阵和 95% 置信区间。

`REVIEW/NOT_EVALUATED` 不伪装为正确判断，单独统计人工复核率和不可评估率。

## 9. 验收条件

1. PushPK 14 个 GPKG 和 QGZ 可完整盘点，路径失效能被报告；
2. 八层和 PushPK 两个适配器均有固定测试夹具；
3. 20 条规则中至少 16 条达到 `CONFIRMED+enabled`，目标规则覆盖率达到 80%；
4. 每条正式规则至少有正例、负例和缺输入测试；
5. PushPK 全量运行不修改源数据；
6. JSON、GPKG、HTML 三种输出结果数量一致；
7. QGIS 可加载 review GPKG 且能定位问题；
8. 冻结关键风险 GT 后，关键风险 precision 达到 95% 才能对外宣称达到指标；
9. 未达到指标时如实报告当前值和样本量；
10. 现有子赛题二全量测试和固定交付验证继续通过。

## 10. 非目标

- 不自动翻译并执行全部 244 页规范；
- 不根据平面相交直接断言地下管线真实碰撞；
- 不把 PushPK 强制转换为八层；
- 不修改 PushPK 原始 GPKG、QGZ 或照片；
- 不让 LLM 决定合规结论；
- 不在首版开发复杂 QGIS 插件、照片识别或施工视频识别。

