# 印尼 Gorontalo GIS 资料与现行规则

> 适用源图：`APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg`。
> 当前规则只代表这张锁定图纸的证据，不外推到全部印尼项目。

## 当前交付

| SITE | BOITE | PTECH | IMB | CABLE | INF | ZPM | ZNRO | 合计 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2 | 43 | 167 | 682 | 43 | 31 | 2 | 1 | 971 |

QGIS：`data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz`。

## 已实现规则

- 2 个 FDT 一律进入 SITE；每个 SITE 各直接连接 3 条正式 CABLE，源 footprint 和 3 个源端口保留。2026-09-09 按模型连续走线修正了此前错误的 4 条直连口径，见[两处路口审图与修复](06_模型路口与连续光缆修复_20260909.md)。
- 43 个 FAT/DMPH 进入 BOITE，并与 43 个 PTECH 几何完全重合；容量 43/43 为 16。
- 682 条 `Home Number` 源文字以自身锚点生成 IMB；每条只落入一个 `FAT AREA FDT 1` 服务区，43 个服务区与 43 个最终共点 FAT 构成唯一完整一一匹配。
- 679 个数字门牌按本图批准前缀生成 `IDN-GOR-BAT-#########`；3 个学校名称保留源文且不编造正式 CODE。682 条 `BPE_CODE` 均引用一个正式 FAT CODE。区域面只作关系证据，不作为 IMB 几何。
- 模型空间的源顶点连续性决定实际走线，`TOPOLOGY` 布局辅助确认身份与顺序。`DMPH-1.010` 与 `DMPH-2.011` 是两棵父树；共享 HANDLE 或共同视口不能使对象同时归属两棵树。
- 原父 ZPM 按上述两棵唯一服务树拆为 `FDT-01/FDT-02` 两区；子区 `CODE/REF_SRO/REF_PM` 对应实际 FDT，`REF_NRO=NRO-IDN-GOR`、`REF_PLAQUE=IDN-GOR`。两区 `NB_PRISES=477/202`，重叠面积和与 ZNRO 并集差异均为 0。
- “出去—回走—再转向”的源光缆仍是连续光学路径。折叠反向重复边仅建立物理承载走廊；普通路口或杆位不是光学分支/接头，不能据此重新连接 FDT。
- `CABLE TYPE` 图例中的 288C/144C/36C 样线只作容量字典，10 个图例对象均已在业务映射前排除；不能按图层名或长度把图例线当资产。
- 16 条光学路线对象按 SITE/BOITE 设备节点组装。4 个折返来源 HANDLE 还须由保存的模型原始 WKT、唯一精确设备顶点和一致顶点顺序共同确认，通过同 HANDLE 连通门禁后，直接截取原始顶点段连接相邻设备，保留约 1 米的去回程平行间距。当前共 43 条正式逻辑 CABLE，全部为 `DISTRIBUTION`；6 条物理边存在可追溯复用，不把共享走廊解释成光学接续。无源走线证明时不按编号强行串联，源证据冲突进入 review。
- 43 条正式 CABLE 的 `CODE/NOM/CAPACITE/TUBE_COUNT/LONGUEUR/TOPOLOGY_TREE_ROOT/ORIGINE/EXTREMITE/TYPE_CABLE/REF_PM` 均为 43/43；两端设备完整 43、仅一端 0、两端均无 0。`REF_PM` 引用 `FDT-01/FDT-02`，CODE 由下游稳定 CODE 派生。规划图纸未提供占用表时，按已批准画像写 `NB_FIBRE_UTIL=0`、`NB_FIBRE_DISP=CAPACITE`，并标记 `PROFILE_DEFAULT`，后续实测值可通过依赖引擎联动修订。
- 设备与挂杆共点后，7 个来源路线尾端和 36 个来源路线内部节点按 `CONNECTED_CABLE_HANDLE + 旧设备精确节点` 证据移动；同一 HANDLE 在该节点相交的全部分段一起移动，不同 HANDLE 和邻近交叉线保持不变。43/43 FAT 都是正式 CABLE 的精确端点。
- 25 条 Sling Wire 是架空承力设施，进入 `INFRASTRUCTURE`，写入 `TYPE=AERIEN`、`SOURCE_SUBTYPE=SLING_WIRE`、`TOPOLOGY_ROLE=PHYSICAL_SUPPORT`；它不是光纤，因此不含容量、束管或光学设备关系。它和另外 6 条来源派生承载记录（4 条完整折返源走线、2 条直行源走线；不代表独立实测设施数量）一起获得稳定 `INF-IDN-GOR-xxxxxx` CODE/NOM；INF 的 `ORIGINE/EXTREMITE` 只表达物理设施两端 PTECH，不把 Sling 伪装成光缆。
- FAT 最终挂杆时，同一来源句柄且经过旧精确节点的派生 INF 与来源 CABLE 同步移动，并保存修复前 WKT；不同来源 INF 和源绘 Sling Wire 不动。当前 31/31 INF 的 `CODE/NOM/TYPE/LONGUEUR/TYPE_LOG/ORIGINE/EXTREMITE` 完整且两端精确落在 PTECH，6 条派生 INF 连续覆盖 43/43 正式 CABLE，最大未覆盖长度为 0 m；原 C01/C09/C02 等可见短缺口已消除。
- `STATUT` 按源证据优先：`EXISTING→DEPLOYE`、`NEW/PROPOSED/PLANNED→EN PROJET`、明文施工中→`EN COURS DE DEPLOIEMENT`；本规划图中未单独标明的八层对象才使用画像默认 `EN PROJET`。每项均记录字段证据等级。
- `DESIGN SUMMARY`、图例、端口表和纸空间布局只提供容量/类型/拓扑证据，不作为业务几何。
- QGIS 标签使用远程底图无关的动态钩子；缩放后立即调度标签避让，不等待 OSM 瓦片完成，也不修改图层。
- 密集 IMB 不删除、不聚合：总览比例尺大于 1:2500 时隐藏 IMB 标签并保留小型点符号，放大到 1:2500 及更近时显示短源门牌/名称；完整 CODE 与 BPE_CODE 始终保留在属性表。

## 仍需人工确认

- 恢复源走线后，P055、P096 的旧中心线精确接触证据失效，保留源杆位并标记 `REVIEW_SOURCE_WALK_OFFSET`；不将约 0.41 m、0.53 m 的源偏差强行修成共点。其余 165 个 PTECH 精确落设施。

- 原父 ZPM 已按两个可证实 FDT 服务树拆为 `FDT-01`、`FDT-02` 两个子 ZPM；两区不重叠、并集保持原边界，共同隶属一个 ZNRO。它们是设计服务区，不是权威运营边界。
- 682 个 IMB 是来源派生候选关系，并非人工签字真值；`HUMAN_VERIFICATION_STATUS=NOT_VERIFIED`。没有 `Home Number + 唯一区域 + 唯一 FAT` 完整证据时仍不得从 `Base Map` 或地块轮廓臆造。
- 167 个 PTECH 中，43 个是 DMPH/FAT 共点锚点；它们不应被强制移动到 INF 上。
- 当前自动组装层和定向层均为 0 条待复核，但这只说明本图的完整有序树证据通过机器门禁；仍需人工抽查共享干线、分叉方向和设备端点。
- 全图正确率尚无人工 ground truth；971 只是当前正式要素数，43 条正式 CABLE 也不是 43 条彼此独立的源 CAD polyline。

## 证据阅读顺序

1. [源资料清单](./source/SOURCE_MANIFEST.md)
2. [资料使用与问题清单](./01_三份资料使用说明与问题清单.md)
3. [图层语义确认](./02_图层语义确认与映射建议.md)
4. [人工复核交接](./03_人工复核与开发交接清单.md)

后三份文档保存细粒度调查过程；若其中旧的 FDT→BOITE 或 v6 数字与本页冲突，以本页和仓库 Skill 为准。
