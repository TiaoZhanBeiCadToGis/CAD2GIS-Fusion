# BOITE 多维分类与 QGIS 表达标准草案

> 版本：Draft 0.1（2026-08-23）
> 状态：待项目负责人、GIS 组与业务方评审；尚未进入代码、DDL 或正式成果
> 适用范围：摩洛哥 FTTH/ODN CAD→GIS 项目中的 BOITE 对象识别、属性填写、QGIS 表达、回归验证和智能设计准备
> 兼容目标：SITE、BOITE、PTECH、IMB、CABLE、INFRASTRUCTURE、ZPM、ZNRO 八大业务图层

## 1. 目的

本标准解决以下问题：

1. 仅用 `PBO/BPE` 表示 BOITE，不能直观反映接续、分支、分光、楼内、外墙、井内、杆上、规划或已施工等施工语义。
2. 将 `PBO_IMMEUBLE`、`PBO_FACADE`、`PBO EN ATT` 等组合名称全部塞入 `TYPE`，会混淆设备本体、安装方式和生命周期，并造成枚举组合爆炸。
3. QGIS 图例需要直观表达多种属性，但地图显示分类不能反过来污染业务字段。
4. 后续智能设计需要知道设备功能、安装环境、网络层级、容量和施工状态，而不仅是一个箱体名称。

本标准采用“**正式字段兼容 + GPKG 开发字段扩展 + QGIS 多变量组合表达**”的模式：业务数据分维度存储，QGIS 按规则组合显示，不创建 `PBO_FACADE_EN_PROJET_24FO` 一类混合业务值。

## 2. 依据与适用边界

### 2.1 项目内依据

- 四套 Golden：`EJA02-MRJ02`、`HCA02`、`HCA03`、`Plan_de_récolement`。
- 四套 Golden 共 362 个 BOITE：PBO 294、BPE 68。
- 实测安装方式：`IMMEUBLE` 278、`CHAMBRE` 68、`AUTRE` 14、`ANCRAGE FACADE` 2。
- 实测网络角色：`DISTRIBUTION` 360、`TRANSPORT` 2；2 个 TRANSPORT 均为 Plan 中的 BPE。
- 既有文档：`code_naming_golden_analysis.md`、`golden_8layer_综合分析.md`、`摩洛哥四套Golden八图层字段填值分析_20260817.md`、`八个图层分析/BOITE.docx`。
- AGA 图纸证据：`PBxx`、`BJxx`、容量文字、块属性、符号轮廓、图例、材料表、原理图和物理区网络关系。

### 2.2 行业依据

- ITU-T L.208 将 fibre distribution box 作为室内或室外被动光节点，并按安装位置、接续/连接纤芯规模和分配功能区分设备应用。
- ITU-T L.250 将光接入网络区分 feeder、distribution、drop/home 等网络段，并区分接续盒、分配箱、用户侧盒等节点位置。
- QGIS Rule-based Renderer 支持嵌套、互斥过滤、Else 规则以及基于字段或表达式的多级图例。

行业资料只用于建立合理维度，不用于向 AGA 对象复制其他项目的具体厂家、容量、状态或安装方式。

### 2.3 非目标

- 不新增第九个业务图层。
- 不把所有 FAT/FDT/Rack 自动归成同一种 BOITE；满足唯一根节点、多端口和可追溯 footprint 的设备仍可按现行规则归 SITE。
- 不仅凭颜色、符号形状、容量或空间最近距离确定功能角色。
- 不在本草案阶段修改代码、DDL、QML、GPKG 或正式 final。

## 3. 总体分类模型

BOITE 使用六个相互独立的维度：

| 维度 | 回答的问题 | 正式/开发字段 | 是否决定 CODE 前缀 |
|---|---|---|---|
| 设备本体 | 它是什么设备 | `TYPE` | 是 |
| 功能角色 | 它在纤路中做什么 | `FUNCTION_ROLE`（开发扩展） | 否 |
| 安装方式 | 它安装在哪里、怎么装 | `MODE_POSE`；可选 `INSTALL_ENV` | 否 |
| 网络层级 | 它处于主干/配线哪个层级 | `TYPE_STRUCTURE` | 否 |
| 生命周期 | 它施工到什么状态 | `STATUT` | 否 |
| 数据审核 | 该判断是否已核实 | `REVIEW_STATUS`、证据字段 | 否 |

`TYPE`、`MODE_POSE`、`TYPE_STRUCTURE`、`STATUT` 不得互相代替。审核状态不得写入施工状态。

## 4. 设备本体 TYPE

### 4.1 正式值

| TYPE | 含义 | 准入证据 | 常见反例 |
|---|---|---|---|
| `PBO` | 用户侧分纤、分配或末级分光箱 | PBO/PB/FAT/BlackBox 标识；分光器或一进多出接入证据；图纸局部图例 | 仅有一个接续符号但没有分配/分光证据 |
| `BPE` | 光缆接续、分支、熔接保护盒 | BPE/BJ/Jonction/Closure/FSC 标识；接续符号；明确熔接/分支证据 | 仅因容量为 72/144 就判 BPE |
| `BPI` | 专线或特殊业务箱体 | 正式文字、台账或图例明确为 BPI | 四套 Golden 无实际样本，禁止仅按形状推断 |
| `PTO` | 用户侧光终端盒 | PTO/OTO/Subscriber premises box 明确标识 | 普通 PBO 或 IMB 点 |

项目扩展设备（FAT、FDT、CLOSURE、SPLITTER、BLACKBOX 等）优先保存在 `EQUIPMENT_TYPE`，再根据已确认功能映射 `TYPE`。无法合法映射时保留扩展值和复核状态，不伪装成 PBO/BPE。

### 4.2 CODE 约束

- `TYPE=PBO`：`CODE` 必须以 `PBO-` 开头。
- `TYPE=BPE`：`CODE` 必须以 `BPE-` 开头。
- AGA PBO：`PBO-AGA-ALB-TR2-<源编号>`。
- AGA BPE：`BPE-AGA-ALB-TR2-<源编号>`。
- 原图编号进入 `ORIGINAL_ID`，不得用标准 CODE 覆盖。
- HCA 模板中 `T<数字>-<序号>` 是项目内抽屉/分组段，不推广为所有项目的必选格式。

## 5. 功能角色 FUNCTION_ROLE

`FUNCTION_ROLE` 是 GPKG/审计层建议扩展字段，用于智能设计和精细 QGIS 表达；在赛方 DDL 未批准前，不强制写入 Shapefile。

| 值 | 工程含义 | 主要判断证据 |
|---|---|---|
| `PASS_THROUGH_SPLICE` | 直通接续，主路连续 | 接线图、熔接表或拓扑显示进出主缆连续，无新增分支 |
| `BRANCH_SPLICE` | 分支接续，一进多出 | 唯一上游与两个及以上独立下游分支；或明确 Jonction/branch 标识 |
| `SPLITTER_CLOSURE` | 内含分光器的接续盒 | FSC、splitter、1:n、托盘/端口证据 |
| `DISTRIBUTION_BOX` | 普通分配/分纤箱 | PBO/FAT；上游配线缆和多个入户/分配出口 |
| `BUILDING_ACCESS_BOX` | 楼宇或单元接入箱 | 服务一个或多个 IMB/单元，且具有明确建筑接入关系 |
| `TERMINATION_BOX` | 网络末端终接盒 | PTO/OTO；位于用户侧叶节点 |

填写规则：

1. 明确块属性、设备表或接线图优先于拓扑推断。
2. 拓扑推断必须基于已确认的节点化网络，不得把视觉交叉当连通。
3. 多候选或拓扑未修复时保持 NULL，并写 `FUNCTION_NULL_REASON`。
4. `TYPE=BPE` 不自动等于 `BRANCH_SPLICE`；BPE 可以是直通、分支或带分光器的接续盒。
5. `TYPE=PBO` 不自动等于楼宇箱；PBO 可以位于楼内、外墙、杆上、井内或壁龛。

## 6. 安装方式与环境

### 6.1 MODE_POSE

| MODE_POSE | 施工场景 | 典型证据 | 施工/运维影响 |
|---|---|---|---|
| `IMMEUBLE` | 楼内、弱电间、楼道 | IMB/BAT 关联；楼内图例；建筑轮廓内或明确引线 | 室内箱体、垂直布线、物业协调 |
| `ANCRAGE FACADE` | 建筑外墙/立面锚点 | FAC/FACADE、外墙引线或图例 | 支架、抱箍、外墙施工和防水 |
| `CHAMBRE` | 人井、手孔井内 | `CODE_PTC` 指向 CHAMBRE；CHA/IAM-CHA；井内图例 | 井下作业、防水密封、盘纤空间 |
| `APPUI` | 杆上/架空支撑 | `CODE_PTC` 指向 APPUI；杆号；AERIEN 图例 | 登高、抱箍、杆载和安全作业 |
| `NICHE` | 壁龛或嵌入式箱位 | NI/NICHE 文字、台账或明确图例 | 土建预留、开孔和箱体尺寸约束 |
| `ARMOIRE` | 户外柜/机柜 | ARMOIRE/CABINET 标识 | 柜体空间、防护和维护通道 |
| `AUTRE` | 已确认安装方式但现有码表无法表达 | 必须有原文和说明 | 仅作兼容，不得用来掩盖未知 |

四套 Golden 中 HCA02 使用 `MODE_POSE=AUTRE + COMMENT=NICHE` 表示 14 个壁龛 PBO。兼容输出可保留该组合；内部标准优先使用明确 `NICHE`，待 DDL/值域确认后再决定正式输出值。

### 6.2 INSTALL_ENV（可选扩展）

用于设备选型和防护要求：`INDOOR`、`OUTDOOR`、`UNDERGROUND`、`AERIAL`。它不能替代 `MODE_POSE`，例如 FACADE 与 APPUI 都可能属于 OUTDOOR。

### 6.3 自动判断证据

安装方式按以下顺序判断：

1. 对象块属性、设备表、施工说明。
2. 唯一 `CODE_PTC` 对应 PTECH 类型。
3. 对象自有文字和明确引线。
4. AGA 图纸局部图例。
5. 已确认建筑/人井/杆路空间关系。
6. 仅靠最近距离或常见频率不得正式填写。

## 7. 网络层级 TYPE_STRUCTURE

正式值：`TRANSPORT`、`DISTRIBUTION`。未知时保持 NULL，不使用 `UNRESOLVED` 伪装业务值。

| 值 | 定义 | 自动填写条件 |
|---|---|---|
| `TRANSPORT` | SITE/PM 到一级汇聚、主干接续节点的网络层级 | 唯一根、端点和主干关系均已确认 |
| `DISTRIBUTION` | 汇聚/接续节点向 PBO/接入区域分配的网络层级 | 上下游关系和分支层级均已确认 |

规则：

- 不以设备类型直接决定网络层级。
- 不以 48FO/72FO/144FO 容量直接决定网络层级。
- 四套 Golden 中 360 个为 DISTRIBUTION，2 个 BPE 为 TRANSPORT；这只能作为合理性校验，不能作为默认填值公式。
- 对象位于多层级边界时，按其上游网络归属填写，并保留拓扑证据。

## 8. 生命周期 STATUT

### 8.1 已观察正式值

| STATUT | 含义 | 地图表达 |
|---|---|---|
| `DEPLOYE` | 已完成部署/现网资产 | 实线外框 |
| `EN PROJET` | 规划新建 | 虚线外框 |
| `EN COURS DE DEPLOIEMENT` | 正在施工 | 双层或黄色外环 |

HCA03 原数据存在 `EN COURS DE DEPMOIEMENT` 拼写错误。应保留 `RAW_STATUT`，标准化结果可写正确值并记录规则，不能静默覆盖证据。

### 8.2 待业务确认扩展值

`A DEPOSER`、`HORS SERVICE`、`ABANDONNE` 可支持拆除、停用和废弃管理，但在赛方/业务方确认前只作为候选值，不进入正式值域。

### 8.3 状态边界

- CAD 中 Existing/Existing box 只证明“既有”，不必然证明仍在役；有停用证据时不能标准化为 DEPLOYE。
- `PBO EN ATT` 是显示名称或备注，不是设备 `TYPE`。如果业务含义确认为规划中，可映射 `STATUT=EN PROJET`，同时保留原文。
- `STATUT` 不得存储 `PENDING_REVIEW`、`AUTO` 或 `GIS_CONFIRMED`。

## 9. 数据审核与证据

建议开发字段：

| 字段 | 值/内容 |
|---|---|
| `SEMANTIC_STATUS` | `SOURCE_CONFIRMED`、`DERIVED`、`STANDARDIZED`、`UNRESOLVED` |
| `REVIEW_STATUS` | `AUTO_ACCEPTED`、`PENDING`、`GIS_VERIFIED`、`CONFLICT` |
| `EVIDENCE_TYPE` | `BLOCK_ATTRIBUTE`、`OWNED_TEXT`、`LAYER`、`LEGEND`、`SCHEMATIC`、`TOPOLOGY`、`GEOMETRY` |
| `EVIDENCE_REF` | HANDLE、文本 HANDLE、表格行、图例规则或关联 CODE |
| `CONFIDENCE` | 0–1；只表达自动判断强度，不等于人工正确率 |
| `RAW_*` | 标准化前原始值，如 `RAW_TYPE`、`RAW_STATUT`、`RAW_MODE_POSE` |
| `*_NULL_REASON` | 说明为什么保持空值 |

人工核实与自动接受必须分别统计。没有证据的字段保持 NULL，不以 `AUTRE`、`N/A`、`0` 或最常见值填充。

## 10. 对象身份与拓扑关系分层

### 10.1 强制原则

已由源编号、块属性、符号、图例或对象自有文字确认的 BOITE，不得因为网络方向、`CABLE_AMONT` 或外键暂未算出而移出正式 BOITE 层。

对象身份字段：

- `ORIGINAL_ID`
- `TYPE`
- `CODE`
- `CAPACITE`（有证据时）
- 原始 HANDLE、块属性、位置和符号轮廓

关系字段：

- `CABLE_AMONT`
- `TYPE_STRUCTURE`
- `FUNCTION_ROLE`
- `CODE_PTC`
- CABLE 的 `ORIGINE/EXTREMITE`

关系未确认时只将关系置空/复核，不否定对象身份。

### 10.2 线中 BOITE

- CABLE 穿过 BPE/PBO 时，内部拓扑图必须允许在线中建立设备节点。
- 可使用虚拟图边或经证据确认的逻辑分段计算方向，但必须保留源 CABLE HANDLE、原始几何和物理对象数量。
- 是否把源 CABLE 拆成多条交付记录，应由 DDL 和 GIS 业务规则决定；内部建图不得机械改变正式 CABLE 计数。
- 当前 AGA 的 `BJ-05`、`BJ-07` 和下游 `PB251/252`、`PB311/312`、`PB321/322`、`PB331/332` 是该规则的必测样本。

## 11. QGIS 表达规范

### 11.1 编码原则

| 视觉变量 | 表达维度 | 建议 |
|---|---|---|
| 基础形状 | `TYPE`/设备本体 | PBO=圆；BPE=方形/菱形；PTO=三角；扩展设备=六边形 |
| 填充颜色 | `MODE_POSE` | IMMEUBLE=青；FACADE=蓝；CHAMBRE=黄/棕；APPUI=橙；NICHE=紫；未知=灰 |
| 外框线型 | `STATUT` | DEPLOYE=实线；EN PROJET=虚线；EN COURS=双层/黄色外环 |
| 符号大小 | `CAPACITE` | 建议分 4 档：≤12、13–48、49–72、≥144；标签显示精确值 |
| 角标/中心标记 | `FUNCTION_ROLE` 或 `TYPE_STRUCTURE` | T=TRANSPORT、D=DISTRIBUTION、S=Splitter；待复核使用独立审核覆盖层 |

颜色、形状和大小应同时有图例或文本标签，避免仅靠颜色传达关键信息。

### 11.2 规则树

建议图层树：

```text
BOITE
├─ PBO
│  ├─ 楼内 IMMEUBLE
│  ├─ 外墙 ANCRAGE FACADE
│  ├─ 杆上 APPUI
│  ├─ 井内 CHAMBRE
│  └─ 壁龛 NICHE / 其他
├─ BPE
│  ├─ 直通接续
│  ├─ 分支接续
│  └─ 带分光器接续
├─ PTO/BPI/扩展设备
└─ 待复核（独立审核显示，不修改业务类型）
```

### 11.3 规则互斥

- 所有 PBO 安装方式规则必须同时包含 `TYPE='PBO'`。
- BPE 规则必须包含 `TYPE='BPE'`，再按功能或安装方式细分。
- `PBO EN ATT` 使用 `TYPE='PBO' AND STATUT='EN PROJET'`，不得作为 `TYPE` 值。
- 使用嵌套规则或 First match only，避免同一对象被重复绘制。
- 设置显式 Else/UNKNOWN 类，所有未命中对象必须可见。
- QGZ 内嵌样式与独立 QML 必须由同一规则源生成并做一致性校验。

### 11.4 标签

推荐短标签：

```text
<DISPLAY_LABEL 或 ORIGINAL_ID>
<TYPE>/<MODE_POSE>/<CAPACITE>C
```

小比例尺只显示 CODE/原始编号；大比例尺再显示安装方式和容量。标签不使用原始 CAD TEXT 图层直接覆盖地图。

## 12. 自动分类决策顺序

### 12.1 TYPE

1. 块属性、设备表、对象自有编号。
2. `PB/PBO`、`BJ/BPE/Jonction/Closure/FSC` 等明确文字。
3. AGA 图纸局部图例和符号 crosswalk。
4. 原理图/接线图中相同编号设备证据。
5. 已确认拓扑角色只用于候选排序。
6. 仅几何形状或容量不能独立产生正式 TYPE。

### 12.2 FUNCTION_ROLE

1. 分光器规格、端口、熔接表或接线图。
2. 唯一上游与下游分支集合。
3. IMB/PTO 服务关系。
4. 网络尚未节点化或存在多候选时保持 NULL。

### 12.3 MODE_POSE

按第 6.3 节执行；PTECH 关联必须指向真实对象，不能仅因几何重合编造 `CODE_PTC`。

### 12.4 STATUT

只从对象文字、图例、图层含义、施工表或正式资料填写。颜色规则必须先由本图纸图例确认，不能跨项目推广。

## 13. 智能设计应用约束

多维 BOITE 数据可支持：

1. 根据 IMB 服务簇、PBO 剩余容量和上游网络推荐接入点。
2. 判断新增节点应为接续盒、分支接续、分光盒还是用户接入盒。
3. 按楼内、外墙、井内、杆上、壁龛统计材料和施工工程量。
4. 区分既有利旧、规划新建、在建和停用对象。
5. 识别关键 BPE 分支节点及其故障/施工影响范围。
6. 检查有 IMB 无末端 PBO、PBO 容量不足、接续盒缺上游或规划对象未落位等问题。

智能设计只能提出候选。涉及设备新增、容量、路由、杆井利用和施工状态的正式结果必须保留依据，并由 GIS/设计人员确认。

## 14. 字段兼容

### 14.1 正式长字段与 Shapefile 字段

| 正式/语义字段 | Shapefile 兼容名 |
|---|---|
| `TYPE_STRUCTURE` | `TYPE_STRUC` |
| `NB_LOGEMENT` | `NB_LOGEMEN` |
| `NB_FIBRE_UTIL` | `NB_FIBRE_U` |
| `NB_CASSETTES_MAX` | `NB_CASSETT` |
| `CABLE_AMONT` | `CABLE_AMON` |
| `PROPRIETAIRE` | `PROPRIETAI` |
| `GESTIONNAIRE` | `GESTIONNAI` |
| `CODE_POSTAL` | `CODE_POSTA` |

`ADRESSE`/`ADRESSSE` 在四套模板中不一致。正式 canonical 名称须以赛方最新 DDL 为准，并维护双向别名；不得让两个字段同时存在且值不同。

### 14.2 开发字段交付策略

- GPKG、审计 JSON/Excel：可保留 `FUNCTION_ROLE`、审核和证据字段。
- 八层 Shapefile：在 DDL 未批准前只输出正式字段；开发字段写入 QMD/审计材料，不擅自扩展赛方 schema。
- QGZ 可使用 GPKG 开发字段做丰富显示；若加载 Shapefile，则使用正式字段组合表达。

## 15. AGA 示例

### 15.1 BJ01 144CL

```text
LAYER             = BOITE
ORIGINAL_ID       = BJ01
TYPE              = BPE
CODE              = BPE-AGA-ALB-TR2-01
CAPACITE          = 144
FUNCTION_ROLE     = NULL，待接线/节点化拓扑确认
MODE_POSE         = NULL，待井、外墙或其他安装证据确认
TYPE_STRUCTURE    = NULL，待根方向确认
STATUT            = NULL，待图例或施工资料确认
SEMANTIC_STATUS   = SOURCE_CONFIRMED
```

### 15.2 PB251 24C

```text
LAYER             = BOITE
ORIGINAL_ID       = PB251
TYPE              = PBO
CODE              = PBO-AGA-ALB-TR2-251
CAPACITE          = 24
FUNCTION_ROLE     = DISTRIBUTION_BOX（有明确分配证据时）
MODE_POSE         = IMMEUBLE/FACADE/其他，按源图逐对象判断
TYPE_STRUCTURE    = DISTRIBUTION（拓扑确认后）
STATUT            = 按源图证据填写
SEMANTIC_STATUS   = SOURCE_CONFIRMED
```

## 16. 验收规则

### 16.1 数据

- `TYPE` 非空对象的 CODE 前缀与 TYPE 100% 一致。
- 不存在 `PBO_FACADE`、`PBO_EN_ATT` 等混合值写入 `TYPE`。
- `MODE_POSE`、`STATUT`、`TYPE_STRUCTURE` 无证据时为 NULL，并有原因。
- 所有非空 `CODE_PTC`、`CABLE_AMONT`、CABLE 端点引用均指向真实 CODE。
- `REVIEW_STATUS` 与 `STATUT` 值域完全分离。
- 原始编号、HANDLE、块属性、原始坐标/footprint 不丢失。

### 16.2 拓扑与召回

- 已确认 BOITE 不因拓扑未解决而离开正式 BOITE 层。
- 支持线中 BPE/PBO 内部建图。
- AGA 的 10 个已知误隔离 BOITE 必须全部保留。
- 源 CABLE 不因内部节点化无依据减少；逻辑分段和物理对象统计分开。

### 16.3 QGIS

- 所有 BOITE 命中且仅命中一个基础设备符号。
- 安装方式、施工状态和容量表达可同时辨认。
- UNKNOWN/待复核对象可见，不被透明或默认符号掩盖。
- QML 与 QGZ 规则一致。
- QGZ 重载零失效，标签不改变真实几何。

### 16.4 回归

至少覆盖：

- PBO_IMMEUBLE、PBO_FACADE、PBO_NICHE/BPE。
- BPE TRANSPORT 与 BPE DISTRIBUTION。
- PBO EN PROJET 与 DEPLOYE。
- 线中 BPE 及其下游 PBO。
- 无安装方式/状态证据时保持 NULL。
- QGIS 规则互斥与 Else 类。

## 17. 待确认事项

1. 正式 DDL 是否允许 `FUNCTION_ROLE`、`INSTALL_ENV` 和审核证据字段进入 GPKG。
2. `NICHE` 是否加入正式 `MODE_POSE`，或继续使用 `AUTRE + COMMENT=NICHE`。
3. `A DEPOSER`、`HORS SERVICE`、`ABANDONNE` 是否加入正式状态值域。
4. FAT/FDT/CLOSURE 等扩展设备在正式 `TYPE` 中的落法，还是仅保留 `EQUIPMENT_TYPE`。
5. CABLE 穿过 BOITE 时，正式交付是否拆分 CABLE 记录，或只在内部拓扑图使用虚拟边。
6. 正式地址字段采用 `ADRESSE` 还是兼容历史拼写 `ADRESSSE`。

## 18. 参考资料

- ITU-T L.208, Requirements for passive optical nodes – Fibre distribution box: <https://www.itu.int/dms_pubrec/itu-t/rec/l/T-REC-L.208-201908-I%21%21SUM-HTM-E.htm>
- ITU-T L.250, Topologies for optical access network: <https://www.itu.int/epublications/publication/itu-t-l-250-2024-01-topologies-for-optical-access-network>
- ITU-T L.210, Optical wall outlets and extender boxes: <https://www.itu.int/epublications/en/publication/itu-t-l-210-2022-11-requirements-for-passive-optical-nodes-optical-wall-outlets-and-extender-boxes>
- QGIS Rule-based Renderer: <https://docs.qgis.org/3.10/en/docs/user_manual/working_with_vector/vector_properties.html#rule-based-renderer>
- `project/data/reference/golden/EJA02-MRJ02/Shape/`
- `project/data/reference/golden/HCA02/Shape/`
- `project/data/reference/golden/HCA03/Shape/`
- `project/data/reference/golden/Plan_de_récolement/Shape/`
- `project/docs/references/code_naming_golden_analysis.md`
- `project/docs/references/摩洛哥四套Golden八图层字段填值分析_20260817.md`
- `project/docs/standards/摩洛哥八图层统一入库暂行标准_20260822.md`
