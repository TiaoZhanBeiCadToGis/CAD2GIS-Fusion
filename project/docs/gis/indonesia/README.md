# 印尼 Gorontalo GIS 资料与现行规则

> 适用源图：`APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg`。
> 当前规则只代表这张锁定图纸的证据，不外推到全部印尼项目。

## 当前交付

| SITE | BOITE | PTECH | IMB | CABLE | INF | ZPM | ZNRO | 合计 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2 | 43 | 167 | 682 | 26 | 41 | 1 | 1 | 963 |

QGIS：`data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz`。

## 已实现规则

- 2 个 FDT 一律进入 SITE；逻辑光缆组装后每个 SITE 各直接连接 2 条正式 CABLE，源 footprint 和 3 个源端口仍保留为证据，不输出巨型 FDT 面。
- 43 个 FAT/DMPH 进入 BOITE，并与 43 个 PTECH 几何完全重合；容量 43/43 为 16。
- 682 条 `Home Number` 源文字以自身锚点生成 IMB；每条只落入一个 `FAT AREA FDT 1` 服务区，43 个服务区与 43 个最终共点 FAT 构成唯一完整一一匹配。
- 679 个数字门牌按本图批准前缀生成 `IDN-GOR-BAT-#########`；3 个学校名称保留源文且不编造正式 CODE。682 条 `BPE_CODE` 均引用一个正式 FAT CODE。区域面只作关系证据，不作为 IMB 几何。
- `TOPOLOGY` 布局优先。`DMPH-1.010` 与 `DMPH-2.011` 是两棵父树，父级是首要分区键；共享 HANDLE 或共同视口不能使对象同时归属两棵树。
- 对“出去—回走—再分叉”的 CAD 深度优先轨迹，按 PTECH/SITE 锚点折叠反向重复边，在分叉节点输出无回走树边，避免伪并行光缆。
- `CABLE TYPE` 图例中的 288C/144C/36C 样线只作容量字典，10 个图例对象均已在业务映射前排除；不能按图层名或长度把图例线当资产。
- 16 条源光学碎线按 SITE/BOITE 设备节点组装为 30 条候选逻辑线路，其中 26 条可由双 FDT 根树确认并正式交付，全部为 `DISTRIBUTION`；不存在已证实的 OLT/NRO→FDT 线路或入户光缆，因此 `TRANSPORT=0`、`RACCORDEMENT=0`。
- 26 条正式 CABLE 均已填写标准字段 `CODE/NOM/ORIGINE/EXTREMITE/TYPE_CABLE/REF_PM`；`REF_PM` 引用 `FDT-01/FDT-02`，CODE 由下游稳定 CODE 派生。规划图纸未提供占用表时，按已批准画像写 `NB_FIBRE_UTIL=0`、`NB_FIBRE_DISP=CAPACITE`，并标记 `PROFILE_DEFAULT`，后续实测值可通过依赖引擎联动修订。
- 25 条 Sling Wire 是架空承力设施，进入 `INFRASTRUCTURE`，写入 `TYPE=AERIEN`、`SOURCE_SUBTYPE=SLING_WIRE`、`TOPOLOGY_ROLE=PHYSICAL_SUPPORT`，不含光纤容量或光学端点；作为正式 INF 资产，和另外 16 条派生承载设施一起获得稳定 `INF-IDN-GOR-xxxxxx` CODE/NOM。
- `STATUT` 按源证据优先：`EXISTING→DEPLOYE`、`NEW/PROPOSED/PLANNED→EN PROJET`、明文施工中→`EN COURS DE DEPLOIEMENT`；本规划图中未单独标明的八层对象才使用画像默认 `EN PROJET`。每项均记录字段证据等级。
- `DESIGN SUMMARY`、图例、端口表和纸空间布局只提供容量/类型/拓扑证据，不作为业务几何。
- QGIS 标签使用远程底图无关的动态钩子；缩放后立即调度标签避让，不等待 OSM 瓦片完成，也不修改图层。
- 密集 IMB 不删除、不聚合：总览比例尺大于 1:2500 时隐藏 IMB 标签并保留小型点符号，放大到 1:2500 及更近时显示短源门牌/名称；完整 CODE 与 BPE_CODE 始终保留在属性表。

## 仍需人工确认

- ZPM/ZNRO 各 1 个是现有规则下的待复核服务区，不是权威运营边界。
- 682 个 IMB 是来源派生候选关系，并非人工签字真值；`HUMAN_VERIFICATION_STATUS=NOT_VERIFIED`。没有 `Home Number + 唯一区域 + 唯一 FAT` 完整证据时仍不得从 `Base Map` 或地块轮廓臆造。
- 167 个 PTECH 中，43 个是 DMPH/FAT 共点锚点；它们不应被强制移动到 INF 上。
- 18 条无设备分叉/悬端路径和 4 条无法从配置根到达的逻辑 CABLE 已进入专用复核层，没有混入正式 26 条 CABLE。
- 全图正确率尚无人工 ground truth；963 只是当前正式要素数。

## 证据阅读顺序

1. [源资料清单](./source/SOURCE_MANIFEST.md)
2. [资料使用与问题清单](./01_三份资料使用说明与问题清单.md)
3. [图层语义确认](./02_图层语义确认与映射建议.md)
4. [人工复核交接](./03_人工复核与开发交接清单.md)

后三份文档保存细粒度调查过程；若其中旧的 FDT→BOITE 或 v6 数字与本页冲突，以本页和仓库 Skill 为准。
