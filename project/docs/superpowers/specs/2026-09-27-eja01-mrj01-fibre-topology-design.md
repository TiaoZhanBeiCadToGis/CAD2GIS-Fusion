# EJA01-MRJ01 纤芯拓扑、光路与证据追踪设计说明

## 1. 文档目的

本设计把 EJA01-MRJ01 的八层 GIS、光学交付表格和设备内部连接关系统一为一套可追溯的“双图模型”：

- 物理图回答 SITE、BOITE、PBO、CABLE 在哪里以及光缆从哪里到哪里。
- 纤芯逻辑图回答某一根 Tube/Fibre 在哪里熔接、经过、端接，以及最终形成哪条光路。
- 证据图回答每一个属性和连接结论来自哪个文件、工作表、单元格或 GIS 字段。

第一版覆盖完整 EJA01-MRJ01，包含两个 PM；以只读核查、搜索、追踪、容量展示和问题定位为主，不允许界面操作直接改写正式八层 GIS 或源 Excel。

## 2. 为什么产生这个想法

### 2.1 从 Plan de Baie 开始暴露的问题

最初阅读 `EJA01_MRJ01_Plan_de_Baie.xlsx` 时，表格中的“盘位置、Tube、Fibre、Cable、Tiroir、PBO”混合出现。仅看某一行很容易误以为：

- 位置 1～24 是24根独立光缆；
- Tube、Fibre 与托盘位置是一回事；
- 光缆容量、已用和可用一定相加等于 CAPACITE。

实际关系是：托盘位置是设备侧的端接位置，Tube/Fibre 是光缆内部的物理编号，二者需要通过明确关系才能对应。例如一个24位托盘常按位置1～12对应某个 Tube 的 Fibre1～12、位置13～24对应下一个 Tube 的 Fibre1～12。

### 2.2 `BOITE.NB_SPLICES` 无法只从 GIS 外观得到

GIS 中的 `BOITE.NB_SPLICES` 是汇总数字。地图能说明 BOITE 在哪里、与哪些光缆相邻，却不能单独证明内部有多少个熔接点。这个数字应当来自逐条熔接关系的计数，或来自有明确证据的原始字段；二者不一致时必须报告差异，不能静默覆盖。

### 2.3 `CABLE.ORIGINE/EXTREMITE` 只表示物理连接

GIS 的 `ORIGINE/EXTREMITE` 可以建立 SITE—BOITE—PBO 的物理拓扑，但不能回答：

- 上游哪一根纤芯接到下游哪一根纤芯；
- 某根纤芯在 BOITE 内是熔接继续、经过、盘留还是终止；
- 一条端到端光路最终服务哪个 PBO；
- 下游24芯光缆中究竟只有12芯被分配，还是24芯全部可用。

真正的纤芯关系需要联合《Routes Optiques》《Plans de Boite》《Plan de Baie》《Synoptique》和 GIS 属性。

### 2.4 容量不等式暴露了状态模型不足

现场数据中会出现 `CAPACITE=24、已用=10、可用=0`，但这不意味着另外14芯消失。剩余纤芯可能属于：

- `PASSAGE`：光路继续到下游；
- `EPISSURE`：已经熔接到另一根光缆；
- `STOCKEE`：盘留；
- `RESERVED`：明确预留；
- 尚未连接的暗纤；
- 源资料未记录，状态未知。

因此不能再使用“CAPACITE - 已用 = 可用”的简单公式。只有被证据明确标记为可用的纤芯，才能进入智能设计候选池。

### 2.5 地图中的多条重合光缆被压成一条线

从 `JAD-MAR-0001`、`JAD-MAR-0002` 出发的多条主配线光缆可能共用同一基础设施或具有相同/近似几何。普通 GIS 渲染只能看到最上面一条线，无法判断：

- 共敷的光缆到底有几条；
- 哪条只经过某处；
- 哪条在某个 BPE 物理结束；
- 哪条光缆结束但光路通过熔接继续；
- 哪条在 BPE 处分出多条小容量光缆。

这直接促成了“地图物理拓扑 + 独立逻辑拓扑 + 重合光缆束”的设计。

### 2.6 缺失数据证明“未知”必须是一等状态

当前全网可视化基线包含121个节点和120条光缆边，其中100个 PBO、18个 BPE、2个 PM、1个 NRO。检查发现：

- `CDI-JAD-MAR-01-1014` 的已用值缺失、可用值为0；
- `CTR-JAD-MAR-01-1002` 的已用和可用均缺失。

其中 `CTR-JAD-MAR-01-1002` 在 GIS 中有24芯容量、明确起终点，但在 MRJ01 光学表格中没有找到逐芯分配证据。正确处理方式是显示“容量24、已用未知、可用未知”，而不是把空值解释成0或24。

## 3. 设计目标

1. 覆盖完整 EJA01-MRJ01 和两个 PM，不只做 JAD-MAR-0001 样例。
2. 保持现有八层 GIS 为物理事实层，不增加伪造的业务几何层。
3. 在同一 GeoPackage 中增加非空间关系表，保存束管、纤芯、熔接、端接、光路和证据。
4. 建立物理图与纤芯逻辑图，并提供双向跳转。
5. QGIS 点击 CABLE/BOITE/PBO 后显示拓扑、纤芯矩阵、容量和证据。
6. 网站使用同一拓扑包提供全网浏览、搜索、统计和影响分析。
7. 缺失和冲突保留为 `UNKNOWN`/质量问题，禁止自动补成“可用”。
8. 为后续智能设计提供“已确认可用纤芯”输入，而不是直接让未知数据参与自动设计。

## 4. 第一版非目标

- 不在 QGIS 中直接编辑正式熔接关系。
- 不自动发布或覆盖源 Shapefile、GeoPackage、Excel。
- 不根据空间相交自动认定两条光缆相连。
- 不因光缆编号相似就自动认定其与同编号 BOITE 存在熔接关系。
- 不把 `STOCKEE`、`PASSAGE`、空值直接视为可用。
- 不在缺少端口和熔接证据时伪造端到端光路。

## 5. 总体架构

```text
八层 GIS + 四类光学工作簿
        ↓
来源解析与标准化
        ↓
关系装配 + 证据绑定 + 质量检查
        ↓
fibre_topology.gpkg + fibre_topology.json + manifest
        ↓
共享查询核心
   ├── QGIS 光纤拓扑页签
   ├── FastAPI 拓扑接口
   ├── 网站全网拓扑页面
   └── 智能设计只读输入
```

核心原则是“一次解析、一次判定、多个界面消费”。QGIS 和网站不能各自实现独立的业务计算。

## 6. 双图模型

### 6.1 物理图

- 节点：SITE、BOITE/BPE、PBO。
- 边：CABLE。
- 边属性：代码、容量、长度、类型、敷设方式、基础设施、状态、PM归属。
- 连接依据：优先使用明确 `ORIGINE/EXTREMITE`；空间邻近只能产生质量候选，不能直接成为已确认关系。

### 6.2 纤芯逻辑图

- 节点：光缆两端的纤芯端点、熔接端点、设备端口、托盘位置。
- 边：光缆内部连续段、熔接关系、端接关系。
- 光路：从 PM 端口或已知起点沿逻辑边追踪得到的有序路径。
- 追踪遇到缺失、冲突、环路或多义分支时停止，并返回原因。

### 6.3 两图之间的绑定

每根纤芯通过 `cable_code` 绑定物理 CABLE；每个熔接/端接通过 `node_code` 绑定 SITE、BOITE 或 PBO。地图选择物理对象后查询逻辑图；逻辑图选中某段后高亮对应物理几何。

## 7. 数据模型

以下表写入 GeoPackage，除现有八层空间层外均为 `attributes` 类型的非空间表。

### 7.1 数据集与证据

#### `ft_dataset`

- `dataset_id`：稳定数据集版本。
- `schema_version`：关系表模式版本。
- `project_code`：`EJA01-MRJ01`。
- `created_at`。
- `source_digest`：所有输入文件哈希汇总。
- `publication_status`：第一版固定 `NOT_PUBLISHED`。

#### `ft_evidence`

- `evidence_id`。
- `source_kind`：`GIS_FIELD`、`ROUTES_OPTIQUES`、`PLAN_DE_BOITE`、`PLAN_DE_BAIE`、`SYNOPTIQUE`。
- `source_file`、`sheet_name`、`cell_range`、`field_name`。
- `raw_value`、`normalized_value`。
- `file_sha256`。
- `confidence` 和 `review_status`。

#### `ft_claim_evidence`

把某张业务表的某条记录、某个字段与一个或多个证据绑定。任何自动推导值都必须能反向追踪到证据或规则。

### 7.2 光缆内部结构

#### `ft_cable_tube`

- 主键：`cable_code + tube_no`。
- 字段：`tube_no`、`fibre_count`、`module_size`、`colour_code`、`state`。

#### `ft_fibre`

- `fibre_id`：例如 `CDI-JAD-MAR-01-1006:T01:F01`。
- `cable_code`、`tube_no`、`fibre_no`、`global_no`。
- `service_state`。
- `connection_state`。
- `state_certainty`。

`global_no = (tube_no - 1) × module_size + fibre_no`，但只有在模块大小有明确证据或项目规则已确认时才能计算。

### 7.3 连接关系

#### `ft_fibre_endpoint`

每根纤芯在光缆两端各有一个端点，记录 `endpoint_id`、`fibre_id`、`end_role`、`node_code` 和解析状态。

#### `ft_splice`

- `splice_id`、`node_code`。
- `endpoint_a_id`、`endpoint_b_id`。
- `splice_kind`：直通熔接、分支熔接、未知。
- `status`：已确认、候选、冲突、未知。

#### `ft_termination`

- `termination_id`、`endpoint_id`、`node_code`。
- `rack_code`、`tray_code`、`tray_position`、`port_code`。
- `terminal_kind`：PM端口、PBO端口、盘留、封存等。

#### `ft_node_event`

表达某条光缆在设备处的角色：`PASS_THROUGH`、`PHYSICAL_END`、`SPLICE_CONTINUE`、`BRANCH`、`TERMINATE`、`UNKNOWN`。

### 7.4 光路、重合与质量

#### `ft_route` / `ft_route_member`

保存可复算的端到端光路及其有序成员。`route_status` 包括 `COMPLETE`、`PARTIAL`、`AMBIGUOUS`、`CONFLICT`。

#### `ft_corridor` / `ft_corridor_member`

表达一段基础设施或相同几何上包含的多条光缆。成员保留各自身份和起终点，不合并成一条业务光缆。

#### `ft_quality_issue`

记录缺失、矛盾、重复、环路、悬空、越容量、非法编号、跨 PM 归属异常、汇总不一致等问题，以及严重级别和关联证据。

## 8. 状态语义

不能用一个字段同时表达“是否在用”和“怎样连接”，因此拆成两个维度。

### 8.1 `service_state`

- `IN_SERVICE`：有证据证明承载业务。
- `RESERVED`：明确为未来业务预留。
- `AVAILABLE_CONFIRMED`：有证据确认可分配。
- `NOT_APPLICABLE`：不适合按业务占用解释。
- `UNKNOWN`：资料不足或冲突。

### 8.2 `connection_state`

- `UNCONNECTED`。
- `PASSAGE`。
- `SPLICED`。
- `TERMINATED`。
- `STORED`。
- `UNKNOWN`。

### 8.3 汇总规则

- `used_count` 只统计 `service_state=IN_SERVICE`。
- `available_confirmed_count` 只统计 `service_state=AVAILABLE_CONFIRMED`。
- `reserved_count` 单独统计。
- `passage/spliced/stored` 作为连接状态分别统计，不能自动加入可用。
- `unknown_count` 是未被可靠分类的实际纤芯数。
- UI 必须同时显示物理容量和状态覆盖率；不得强制“已用+可用=容量”。

## 9. 来源优先级与冲突处理

1. 明确逐芯的《Routes Optiques》《Plans de Boite》记录。
2. 明确托盘/端口映射的《Plan de Baie》。
3. 《Synoptique》提供设备级和光缆级拓扑佐证。
4. GIS `ORIGINE/EXTREMITE` 提供物理连接和几何事实。
5. 编号相似、空间邻近、容量匹配只能生成候选或辅助解释。

当两个高等级来源不一致时：

- 保留所有原始证据；
- 生成 `CONFLICT` 问题；
- 相关纤芯状态降为 `UNKNOWN` 或 `AMBIGUOUS`；
- 禁止进入智能设计可用池；
- 由人工审核后产生新版本，不覆盖原始证据。

## 10. 拓扑和追踪规则

1. 物理边只由明确代码关系建立。
2. 纤芯内部边连接同一 `fibre_id` 的两个端点。
3. 熔接边必须引用两个已存在且不同的端点。
4. 一个端点不能同时参与两个互相冲突的已确认熔接。
5. 端接边必须绑定存在的设备/托盘/端口；未知端口允许为空，但要产生问题。
6. 正向/反向追踪都要防环路并限制最大跳数。
7. 遇到多条已确认出边时返回 `AMBIGUOUS`，不能任意选择。
8. 遇到缺少下一跳时返回 `PARTIAL` 和最后已证实节点。
9. 空间重合只建立 `corridor_member`，不建立纤芯连接。

## 11. QGIS 交互设计

在现有 `cad2gis_design` 插件中新增独立“光纤拓扑”入口和 Dock，不把它混入候选审核状态机。

### 11.1 主要区域

- PM切换：全部、JAD-MAR-0001、JAD-MAR-0002。
- 搜索：SITE、BOITE、PBO、CABLE、Tube/Fibre、光路编号。
- 地图选择联动：选择物理对象后加载关系和拓扑。
- 拓扑树/图：显示上游、下游、经过、物理终止、熔接继续和分支。
- 纤芯矩阵：按 Tube × Fibre 显示状态和证据完整度。
- 证据页：显示文件、工作表、范围、原始值和规则。
- 问题页：显示缺失、冲突及阻断智能设计的原因。

### 11.2 重合光缆

点击重合段时显示全部 `corridor_member`。提供仅用于显示的平行错位预览，不改变源几何；选择成员后高亮其真实线路和逻辑光路。

### 11.3 第一版权限

全部为只读。QGIS 可以导出核查报告，但不能直接改源关系。未来编辑功能必须通过版本化审核事务实现。

## 12. 网站设计

网站增加 `/topology/:jobId` 页面，使用 FastAPI 查询同一版本化拓扑包。

- 全网树状/网络拓扑。
- 两个 PM 切换和跨 PM 连接展示。
- 设备/光缆搜索。
- 已用、明确可用、预留、经过/熔接、未知统计。
- 单纤芯端到端追踪。
- 断缆/设备影响分析。
- 质量问题和证据查看。
- 与现有设计工作台互跳。

第一版网站也只读，不提供直接修改熔接关系的接口。

## 13. 与智能设计的关系

智能设计读取以下经过验证的输入：

- 物理可达路径；
- `AVAILABLE_CONFIRMED` 纤芯集合；
- 明确预留和占用集合；
- BOITE/托盘/端口容量；
- 质量问题与阻断原因；
- 数据版本和证据引用。

智能设计不能使用：

- `UNKNOWN` 纤芯；
- 有冲突证据的熔接；
- 仅由编号相似推断的连接；
- 仅因 `CAPACITE-used` 得出的“可用”数量。

## 14. 输出包

每次构建生成不可原位覆盖的版本目录：

```text
fibre-topology/<dataset_id>/
├── fibre_topology.gpkg
├── fibre_topology.json
├── quality_report.json
└── run_manifest.json
```

manifest 保存模式版本、项目代码、输入哈希、输出哈希、构建时间、发布状态和统计。加载器必须校验路径、哈希、模式和两种表示的一致性。

## 15. 验收标准

### 数据验收

- 完整加载 EJA01-MRJ01 两个 PM。
- 现有八层空间层数量和几何不被修改。
- 所有关系记录可反查证据或明确标记为推导规则。
- 空值不被转换为0或可用。
- `CTR-JAD-MAR-01-1002` 显示24芯容量、使用未知、可用未知。
- `CDI-JAD-MAR-01-1014` 保留“已用未知、可用原值0”的字段事实，并提示状态覆盖不完整。
- `BOITE.NB_SPLICES` 同时显示源值、明细计算值和差异。

### 功能验收

- 可切换两个 PM 和全网。
- 可搜索任意设备/光缆并定位地图和拓扑。
- 可查看任意光缆的 Tube/Fibre 矩阵。
- 可从任意已知纤芯正向、反向追踪。
- 重合光缆能完整列出并临时展开。
- 部分光路在缺失点停止并显示原因。
- QGIS 与网站对同一数据集返回一致的统计和路径。

### 安全验收

- 第一版所有查询接口只读。
- 不接受任意服务器文件路径。
- 不允许路径穿越或符号链接逃逸。
- 拓扑包哈希不一致时拒绝加载。
- 未知和冲突纤芯不能进入智能设计可用池。

## 16. 实施阶段

1. 数据模型和状态语义。
2. 四类工作簿与 GIS 解析。
3. 证据装配、双图构建和质量检查。
4. 版本化拓扑包输出。
5. FastAPI 只读查询。
6. QGIS 光纤拓扑 Dock。
7. 网站拓扑页面。
8. EJA01-MRJ01 全量验收和智能设计输入适配。

## 17. 已确认决策

- 范围：完整 EJA01-MRJ01，而不是单个 SITE 样例。
- 第一版核心操作：点击光缆/设备，查看纤芯状态并追踪上下游。
- 架构：关系表与拓扑展示同时实现。
- 入口：QGIS 与网站共享同一核心和数据包。
- 数据政策：缺失保持未知；冲突不自动裁决；正式八层 GIS 不被改写。
