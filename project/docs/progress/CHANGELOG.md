# 开发进度追踪

> 每次开发会话结束后更新本文档。最新状态在最上方。
> 2026-08-28 起，以根目录 `README.md`、`docs/progress/HANDOFF.md`、`ISSUES.md` 和 `RUNBOOK.md` 为现行口径；以下旧条目只记录当时事实，不再覆盖后续规则。

---

## 2026-09-06

### GIS 复核基线、材料指纹与计划校正

- 前向合并 DEV-A `1768c5e` 到智能设计集成分支，保留双方能力并按最新正式回归契约解决 CHANGELOG、HANDOFF 和回归测试三处冲突；合并锚点 `41faa03`。
- 正式复核锁定 Morocco 125 / Indonesia 981，智能设计输入继续锁定 AGA v31 124 PROVISIONAL；e162c44 / 963 和 final99 仅作历史证据，不静默混算或切换。
- 新增 [GIS 复核基线与前置资料清单](../gis/20260906_GIS复核基线与前置资料清单.md)，登记 DWG/DXF、正式包、v31/final99/e162、代码/config/profile 指纹、109/111 状态及 GIS 方案逐项修正；同步更新任务板、Indonesia 复核清单和双国来源 manifest。
- 合并点聚焦回归 610 passed、1 skipped；当前正式交付校验通过。业务人工签字、Indonesia 权威 DXF/109—111 差异、manifest 自描述元数据及真实设计候选交互验收仍待对应 owner。

---

## 2026-09-05—09-06（智能设计同步前记录）

### 智能设计候选验收与离线技术预演

- 截至 2026-09-06 00:14 的复核点，两次 fetch 均无外部新提交；当时沿用四条设计分支和 DEV-A `9464bf6` 基线，本组主动推进 Task16/18 可独立完成的技术子集。后续 DEV-A 新基线另见下方 2026-09-06 条目和最新复核记录。
- 新增只读候选包验收 API/CLI：文件/哈希/JSON-GPKG 一致性、几何类型、引用、审核状态与约束/评分矛盾检查，分别报告内部有效和接受阻断；外部事实、端口、QGIS、历史与发布差异未核实时明确 NOT_CHECKED。
- 新增离线合成演示构建器、自检、QGIS 相对路径启动入口和两份操作/边界手册；A/B 两套不同 COMPLETION 与相对空间共 3 包，审核动作及完整撤销由真实服务执行，业务参数为空，始终 SYNTHETIC_TEST / NOT_PUBLISHED。
- 独立评审修复超大整数和无效 CRS 异常未转为验收失败，以及 QGIS 批处理启动器不能使用 `-I` 的手册问题。仓库外中文/空格路径搬移自检、最终包真实 QGIS 3.44.13/Qt offscreen 和输入只读核对通过；不冒充人工桌面验收。
- 当时最终合并代码 `c32ec13` 两轮全量均 1311 passed、1 skipped、70 既有 CRS warnings；污染门禁 ok=true/runs_completed=2，反馈哈希和 Git 状态不变。当时正式 125/980 交付、v31 PROVISIONAL 输入与负责人三份原方案均未修改。
- 技术契约更新至 TL-0.5，任务板、交接入口和 [第五次 TL 复核](./智能设计阶段一TL第五次集成复核_20260905.md) 同步；DEV-A 真实候选/重校验、GIS 事实/参数/人工配对基线与 CAP 阶段签署仍是后续依赖。

---

## 2026-09-04

### 智能设计组内技术推进

- 接收 DEV-A `9464bf6` 的证据化拓扑、DWG 项目参与方和双国 125/980 转换底座；不重建或改写其正式成果。
- 隔离活动 AGA v31 的冻结字段规则，10 项 manifest 文件哈希保持可核对；仍为 124 要素、ZNRO=0、PROVISIONAL，不静默切换输入。
- 新增候选审核/影响分析/完整事务撤销、独立 GPKG/JSON/manifest 候选包、人工/辅助配对指标和统一公共 API；所有输出均为 NOT_PUBLISHED，无正式发布或人工效率结论。
- 新增 QGIS 本地候选审核技术预览，支持证据/约束/评分/备选、五种审核动作和新文件审计。修改后需要上游重新校验，真实候选和 GIS 桌面验收仍待交接。
- 补强 FDT 来源身份/源坐标/正式连接分项门禁，修复审核来源容器误转换、长会话递归历史、ISO Z/M 几何、SQLite 连接释放和宿主取消卸载等集成问题。
- 分项、最终全量/污染门禁及实际 QGIS 验证见 [第四次 TL 集成复核](./智能设计阶段一TL第四次集成复核_20260904.md)；面向最终用户的概述见 [本周成果](./本周用户可见成果概述_20260904.md)。这些是技术验证，不替代 GIS/CAP 业务签署；旧转换报告规则 5.30 ERROR 及警告口径仍待核对。

---

## 2026-09-06

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 120 | CABLE 推断值的 QGIS 可见审计标记 | 最终字段收敛不再依赖 `FINAL_EVIDENCE_INFER_*` 规则名前缀判断审计提示，而是检查 CABLE 最终账本中置信度低于1.0的 `RULE_INFERRED/PROFILE_DEFAULT` 证据；在不覆盖原 COMMENT 且不超过 Shapefile 254字符上限时，统一附加 `INFERRED_DEFAULTS=REVIEWABLE`。旧长提示可收敛为同一紧凑标记，严格源/拓扑/人工字段和值均不改变。 | 原 DWG 双国重建：Morocco 25/25、Indonesia 43/43 CABLE 的 GPKG 与 QGIS Shapefile COMMENT 均含紧凑标记，长度188/214；相对归档 `52dc46a`，两国125/981对象全部稳定匹配，八层数量、全部几何及除 COMMENT 外标准业务字段变化均为0。候选交付校验通过。 |
| 119 | 跨图纸字段后置收敛与双国同步发布 | 新增不依赖国家名的最终字段收敛层，在拓扑、对象重组、多维分类和证据迁移全部结束后统一处理软字段。正式光缆仅在 `CAPACITE` 具备源/拓扑/人工严格证据、容量为正且可被12整除时，按低置信可复核默认写 `MODULO=12` 并推导 `TUBE_COUNT`；规划光缆统一写 `TYPE_PROP=CONSTRUCTION`。晚生成的 INF 由正式 CODE、声明 CRS 和唯一承载光缆关系补 `NOM/LONGUEUR/TYPE_LOG`。源值、人工值和严格拓扑字段不覆盖，冲突保持未决；Sling Wire 等非光学对象不套用光纤默认。校验器新增 `--candidate-root`，可在覆盖 final 前验收暂存包。 | 原 DWG 同轮重建：Morocco 25/25 CABLE 新增 `MODULO/TUBE_COUNT/TYPE_PROP`（18条48芯→4管、7条144芯→12管），34/34 INF 新增 `NOM/LONGUEUR/TYPE_LOG`；Indonesia 43/43 CABLE 与41/41 INF 原完整值保持，18条48芯继续为经审核的4管。锁定字段、规范化几何和 QGIS 语义指纹双国 `ok=true`；发布前后交付校验均通过，全量 `831 passed、63 warnings`。旧双国 final 各68文件逐文件 SHA-256 核验后归档至 `20260906_before_cross_drawing_field_convergence_0717823/`，新 final manifest 均为 `PUBLISHED`。 |
| 118 | 证据能力组合调度与双国非退化门禁 | 新增 SOURCE/DELIVERY 两阶段能力报告、显式依赖规划器和通用执行适配器；服务关系由 `Imm+建筑边界+PBO`、`Home Number+服务区+FAT` 等完整证据自动选择 building/Homepass/hybrid/conservative，不以国家名选择整条流水线。布局表、支撑语义、标识归一、多维分类和原理表纤芯均由 capability settings 授权。新增版本化 `conversion_manifest.json` 供网站/插件使用，旧 HTTP 字段保持不变。 | 锁定提交 `44e7626a34eea45385849b64691d935fa6cdc2aa` 的字段、规范化几何和 QGIS 语义指纹；从原 DWG 重建 staging 后，Indonesia 981 与 Morocco 125 在八层数量、严格字段、几何、图例/标签/比例尺上均 0 差异。Indonesia 自动选择 `homepass_fat_area`，Morocco 自动选择 `terminal_pbo_building`，均与旧策略一致并启用硬阻断；QGIS 两包 0 invalid layer。全量测试 `821 passed、63 warnings`。旧 final 已分别完整归档为 `20260906_before_capability_composition_44e7626_Indonesia/`（67 文件）与 `20260906_before_capability_composition_44e7626_Morocco/`（69 文件），新双国包已发布且 manifest 为 `PUBLISHED`，发布后指纹仍为 `ok=true`。 |
| 117 | 多服务根 ZPM 拆分与区域引用传播 | 新增通用服务根解析器：由正式 CABLE 端点/`REF_PM`/`CABLE_AMONT`、BOITE 与 IMB 服务关系、PTECH/INF 引用确定 FDT/SRO 归属；一个父 ZPM 覆盖多个唯一服务根时，在父区内按归属种子构造互斥子区，确保并集严格保持父边界。子 ZPM 的 `CODE/REF_SRO/REF_PM` 绑定实际 SITE，并将 `REF_NRO/REF_PLAQUE/REF_PM` 沿唯一图关系传播到八层。检查器统一接受 PM/FDT/SRO 服务根和 PBO/FAT 末端角色，同时避免把 FAT 用户端口总数错误地与上联 PON 芯数比较；多根 CABLE 生成时同步登记 `REF_PM` 拓扑证据。 | Indonesia 由 1 个父 ZPM 拆为 `FDT-01/FDT-02` 两区，`NB_PRISES=477/202`，两区重叠面积 0、并集与 ZNRO 差异 0，总数 981；字段证据 0 invalid、设计检查 0 错误。Morocco 单根保持 1 个 ZPM，设计检查 0 错误，字段门禁仅保留既有 BPE05/BPE07 两条 `CABLE_AMONT` 缺证据。正式交付验证、双 QGIS 图例/计数重载及全量 `783 passed、63 warnings` 均通过。旧包哈希一致后归档至 `20260906_010210_before_fdt_zone_split_9464bf6_Morocco/`（69 文件）与 `20260906_010210_before_fdt_zone_split_9464bf6_Indonesia/`（67 文件）；新 staging 67 文件/国与 final 逐文件哈希一致，Morocco 两个历史额外文件保留。 |

---

## 2026-09-05

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 116 | 标准字段、区域身份与能力化流水线 | IMB 总户数字段统一为赛方 `NB_LOC_TOT`，修复字段来源登记中的六个非标准别名；新增由审核 CODE 语法、NRO 模板和唯一 PM/SITE 关系共同驱动的 ZPM/ZNRO 身份回填。原先以 `profile == indonesia` 控制的密集路由折叠、FAT/PTECH 共点和候选输出改为 semantic profile 能力开关，核心不依赖国家名。源/人工值优先，模板错误、多对象或无唯一对象关系时不覆盖。 | 先获得 6 个定向失败再完成实现；定向 127 passed，全量 775 passed、63 warnings。原 DWG 双国重建保持 Morocco125/Indonesia980，所有几何及 CABLE 七个严格/核心字段零变化；Morocco 区域身份回填5项，Indonesia回填4项且 ZPM `REF_SRO` 因双 FDT 保持未解析。交付验证和 QGIS 计数图例通过；旧 final 69/67 文件完整归档，新标准67文件逐文件哈希一致。 |
| 115 | SITE 共杆安装值域收口 | 精确共点仍以 PTECH `APPUI` 作为物理支撑证据，但写入 SITE `MODE_POSE` 时转换为官方安装方式枚举 `AERIEN`；不再把支撑物类型混写进 SITE 安装方式。 | 从原 DWG 重建 980 要素；八层几何及 CABLE 五个严格字段与上一版逐项一致，2/2 SITE 为 `AERIEN`。旧 67 文件完整归档，新 67 文件与 staging 逐文件 SHA-256 一致。 |
| 114 | 分级证据软字段推断与 Indonesia 正式发布 | 新增通用 profile 驱动字段推断器，把 DWG 地址层级、规划状态、源图层杆高、块属性、精确共点、唯一 Homepass/FAT 关系和具名公共设施转成带来源/规则/置信度/范围的可复算证据；项目事实只保留在 `gorontalo_dmph.yaml`。43 个含学校服务集合按“学校不计住宅但计占用纤芯”收口。CABLE 直径、Existing 杆高、杆额定荷载等无证据严格项继续为空。人工/LLM 只做规则发现与审核，正式重建由确定性程序执行。 | 原 DWG 全量重建仍为 980 要素；八层数量、几何和 CABLE 严格字段与旧 final 完全一致。`VILLE` 892/892、CABLE `TYPE_PROP` 43/43、PTECH 新杆高度 118/118、IMB 分类/户数/接入 682/682、ZPM/ZNRO `NB_PRISES=679/682`；字段证据 0 invalid。双国交付与 QGIS 图例验证通过，全量 768 passed、63 warnings。旧 Indonesia 67 文件完整归档后，新包与 staging 逐文件 SHA-256 一致。 |

---

## 2026-09-03

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 113 | DWG 项目参与方自动提取与分级回填 | 新增通用参与方提取器：读取模型空间标题文字、TEXT/MTEXT/ATTDEF/ATTRIB、纸空间嵌套块及 OLE/Logo 可搜索回退文字；`CLIENT/MASTER OF WORK/ENTREPRISE` 等角色栏关系强于公司词典，词典只作名称规范化和无角色候选分类。唯一运营方按低等级项目默认填写适用资产 `PROPRIETAIRE/GESTIONNAIRE`，对象自身运营方证据可覆盖；工程/供应单位仅写 COMMENT 标记，并在独立 `PROJECT_ENGINEERING_SUPPLIER` 证据项保存来源与置信度，不冒充产权/管理方，也不覆盖原 COMMENT 证据。多个无角色运营方、纯图片 Logo 或角色冲突保持未解析。最终字段报告现进入公开 JSON；Morocco 159 个可审计严格字段完成账本迁移，25 组原理表已用/可用纤芯补齐 `TOPOLOGY_STRICT` 证据。长线图例要求同列语义样线与 DWG 内可搜索标题共同成立；只有标题存在时允许转换后残缺的三行片段，无标题仍保持五行门禁。 | Morocco 正式包 125 要素，自动解析 `INWI + FiberHome`，106 个适用资产产权/管理方、125 个供应方证据项；Indonesia 正式包 980 要素，自动解析 `PT Eka Mas Republik (MyRepublic) + PT FiberHome Technologies Indonesia`，296 个适用资产产权/管理方、980 个供应方证据项。两套字段门禁均为 0 invalid，双国交付契约与 QGIS 工程验证通过。983 要素诊断构建多出的 3 条均为 `CABLE TYPE` 25 m 样线，未发布；修复后正式 INF 恢复 41、图例伪设施 0。全量 714 passed、63 warnings。 |

---

## 2026-09-02

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 112 | 派生 INF 挂杆节点同步与连续覆盖门禁 | 根因是 `ensure_infrastructure_coverage` 在 FAT 最终挂杆前复制来源 CABLE，后续同 HANDLE 节点修复只移动 CABLE，导致 16 条派生 INF 仍停在旧设备点；正式逻辑 CABLE 虽已连到 PTECH，视觉上仍有 7 个 INF 未包覆尾段。现仅对 `DERIVED_FROM_CABLE/DERIVED_CONFIRMED_ENCASEMENT`、来源 HANDLE 匹配、旧节点精确重合且新挂杆点在限距内的 INF 应用同一节点移动，并保存 `PRE_MOUNT_GEOMETRY_WKT` 与修复证据。源绘 Sling Wire、不同 HANDLE、邻近线和无证据交点均不移动；核心无国家名、编号或坐标特判。新增 INF 双 PTECH 端点和派生覆盖交付门禁。 | 原 DWG 全流程重建为 980 要素：CABLE 43/43 两端完整，容量/束管/长度/树根均 43/43；INF 41/41 的 CODE/NOM/TYPE/LONGUEUR/TYPE_LOG/ORIGINE/EXTREMITE 完整并双端落 PTECH，其中派生 16、Sling 25。派生 INF 覆盖正式 CABLE 43/43，最大未覆盖由约 5.05 m 降至 0；C01/C09/C02 为 0。Morocco 125 基线及其 CABLE/INF 0 缺口保持；正式交付回归、QGIS 图例验证通过，全量 690 passed、63 warnings。旧成品保存在 `20260902_before_infrastructure_mount_sync_Indonesia/` 和 `20260902_locked_export_before_infrastructure_mount_sync_Indonesia/`。 |
| 111 | DMPH 正式光缆端点闭环与重组顺序修复 | 根因是 FAT/PTECH 共点修复发生在 multi-root CABLE finalizer 之前，后续重组从旧来源路线再次建缆，导致成品短断口复现；旧验收又把 review 几何计入“记录光缆”，未要求 FAT 成为正式 CABLE 端点。现改为在重组前按 `CONNECTED_CABLE_HANDLE + 旧点精确路线节点` 移动同 HANDLE 的全部相交分段，再由图纸 profile 门控的唯一根、连续有序分支和无环物理树从根向下收缩设备间链路。核心无国家名、坐标或 HANDLE 特判，Morocco 未启用该画像。 | 原 DWG 全流程重建为 980 要素：CABLE 43、INF 41；43/43 FAT 同时与 PTECH、记录来源路线和正式 CABLE 端点精确共点，7 个尾端 + 36 个路线节点修复；组装/定向 review 均为 0；43 条均为 Distribution，24C 25 条、48C 18 条。Morocco 保持 125 要素；交付回归与 QGIS 图例验证通过，全量 689 passed、63 warnings。旧 Indonesia 已归档到 `data/archive/final_snapshots/20260902_before_dmph_endpoint_repair_e162c44_Indonesia/`。 |
| 110 | 字段证据等级、规划状态和 INF 身份收口 | 新增字段级证据账本及门禁、可失效依赖图、八图层 profile-gated `STATUT` 推断和 Gorontalo INF finalizer。CABLE 严格字段仅接受源/唯一拓扑/人工确认；`MODULO/TUBE_COUNT/已用/可用` 可按批准画像推断或默认并保留来源。`EXISTING→DEPLOYE`、`NEW→EN PROJET`，其余授权对象按规划图默认；41 条 INF 以稳定键生成 `INF-IDN-GOR-{SEQ:06d}`，NOM 无源名时等于 CODE。产权方/管理方仍不从项目名推填 | 原 DWG 候选重建为 963 要素：证据门禁 0 invalid/0 status conflict，PTECH 状态 49 DEPLOYE + 118 EN PROJET，26 条 CABLE 已用均 0/可用均等于容量，41 条 INF CODE/NOM 唯一且 `TYPE_LOG=DISTRIBUTION`。QGIS 0 失效层，双国回归验证通过，全量 682 passed、63 warnings。旧 Indonesia 已复制归档到 `data/archive/final_snapshots/20260902_before_field_evidence_d6b24b5_Indonesia/` |
| 109 | Gorontalo 光缆 `MODULO` 与束管冲突裁决 | 仅在 `gorontalo_dmph.yaml` 启用人工确认的 `MODULO=12`；容量可整除时按 `TUBE_COUNT=CAPACITE/MODULO` 生成束管数。源图层 `FO Cable 48C_2T` 与图例 `FIBER 48C/4T` 冲突时，正式值采用 4T，同时在 GPKG 保存源 2T、图例 4T、计算值和 `HUMAN_REVIEW_20260902`。不修改全球默认，也不把容量用于猜测光缆角色 | 从原 DWG 全量重建正式 Indonesia：963 要素，26 条 CABLE 的标准 `CODE/NOM/ORIGINE/EXTREMITE/TYPE_CABLE` 均完整；10 条 24C 为 `MODULO=12/TUBE_COUNT=2`，16 条 48C 为 `MODULO=12/TUBE_COUNT=4` 且 16/16 冲突审计完整；Sling Wire 在 CABLE 为 0、INF 为 25。旧 final 归档至 `data/archive/final_snapshots/20260902_before_modulo12_65e89eb_Indonesia/`；双国交付验证通过，全量 655 passed、63 warnings |

---

## 2026-09-01

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 107 | DMPH 光缆尾端挂杆共点修复 | 修复 BOITE/FAT 先落到有证据的光缆接触点、再与 PTECH 共点后，光缆尾端仍留在旧接触点形成短断口的问题。只在 `CONNECTED_CABLE_HANDLE` 一致、旧设备点唯一命中该源路由某一分段的唯一端点、最终支撑点仍在限定距离内时移动该尾端；同 HANDLE 多分段逐一判定，邻近光缆、内部顶点和多分支交汇均不改。P056/P057 路口已有源端点/布局证据且当前已节点化，本轮不改路口逻辑 | Indonesia 正式成品重建后 43/43 FAT 到记录光缆距离为 0；其中 11 个尾端随最终支撑点共址。截图对应 `DMPH-1.010.C01`、`DMPH-1.010.C09`、`DMPH-2.011.C02` 的 BOITE—CABLE—PTECH 距离均为 0。P056 仍为 3 个 `13546` 分段端点，P057 仍为 `13542/13546/13552` 三线共同端点。该关系已纳入双国交付门禁；合并后全量 654 passed、63 warnings |
| 108 | Indonesia 图例排除、Sling Wire 重分类与双根 CABLE 成品 | 通用图例检测器支持由对齐语义文字列识别 25 m 长样线；Gorontalo profile 将 `SLING_WIRE` 从源 CAD CABLE 类覆盖为 `INFRASTRUCTURE/AERIEN/PHYSICAL_SUPPORT`；新增设备节点光缆组装、多根 BFS 定向、角色判定和下游 CODE 派生。QGIS CABLE 图例固定为 Transport/Distribution/Raccordement 主类，容量只作子分类。标准字段显示名保持无别名。检查器将 FDT 作为配线 CABLE 的合法 SITE 根，但 ZPM/PBO 专属规则仍只认 PM | 正式成品 963 要素：CABLE 26、INF 41；26 条均为 Distribution 且 `CODE/NOM/ORIGINE/EXTREMITE/TYPE_CABLE/REF_PM` 完整，25 条 Sling 无光学字段；尾缆合并后 15 条组装异常和 7 条根不可达线路进入复核，总数仍为 22。旧 final 归档到 `data/archive/final_snapshots/20260901_211425_Indonesia_219353c`，合并前 `8323654` 成品另存为 `20260901_before_remote_tail_merge_8323654.zip`；设计检查 0 错误、QGIS 0 失效层、非空字段别名 0；双国 `validate_current_deliveries.py` 通过；全量 654 passed、63 warnings；Morocco QGZ SHA-256 保持 `D75DF502…B3ED6` |

### 证据口径

- 此前本地 `work` 中的两份“锁定样本（二次校对）”没有冻结 manifest、源/配置/代码指纹、双人签字和可复算分层指标，且部分层归属与现行统一模型不同。它们已不作为仓库输入；若今后找回，只能迁入 `data/output/inspection/` 作为重新裁决的种子，不能直接宣称为当前正确率基线。

---

## 2026-08-31

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 103 | CAD 图例/图层状态证据映射 | 图例明确写 `Existing` 时回填 `STATUT=DEPLOYE` 并保留原始状态来源；`Blockage` 只写工况与 `COMMENT`，不冒充部署状态；`Manhole INWI` 只保留运营商标签，不推断产权。视觉图例仅在 CAD 图层、颜色、线型、几何类型及技术含义均唯一时应用；若对象自身图层已明写状态，则优先采用图层证据。冲突留待复核，`NEW` 暂不强映射 | Indonesia 正式重建后 49/167 个 `EXISTING POLE` 的 `STATUT=DEPLOYE`，其余 118 个 `NEW POLE` 保持空值。Morocco 源 DXF 的矢量图例识别为 1 区/33 项，三条 `Existing` 均可解析，但对应图层在图例外无物理几何，成品保持空值。相关回归 71 passed；全量 600 passed、1 skipped；`validate_current_deliveries.py` 通过 |
| 104 | 证据驱动服务策略与 Indonesia Homepass 关系 | 新增通用策略路由器，按 `Imm+建筑边界+PBO`、`Home Number+FAT AREA+FAT` 的结构证据选择建筑、Homepass、混合或保守策略，不按国家名硬分支。Homepass 以源文字点生成 IMB，区域只作关系证据；设备完成共点后用唯一完整二部匹配关联 FAT。通用默认禁止开放线闭合和 CODE 前缀，Gorontalo profile 单图授权 11 个源开放多段线并提供批准前缀。`FAT` 子型不再被 generic profile 改成 PBO，正式关系 CODE 可在字段最终化后按源 HANDLE 回填。密集 IMB 使用 2.4 mm 小符号，1:2500 以外隐藏标签；Shapefile QGZ 缺少扩展字段时按结构使用源门牌/名称，不退回长 CODE | 正式 DWG 重建为 959 要素；682/682 Homepass 唯一区域、43/43 区域—FAT 唯一完整匹配、关系复核 0；679 个数字 CODE、3 个具名无虚构 CODE、682 个有效 BPE_CODE。Morocco/Indonesia 交付合同与完整 `[0]` 图例验证通过；1:5000/1500/500 标签渲染均 0 重叠，近景已视觉确认短门牌。全量 625 passed、1 skipped（可选大型 Morocco DXF 不在仓库） |
| 105 | 服务策略证据流隔离与 Morocco 回归修复 | Homepass 区域解析继续使用保留源顶点顺序的原始图元；终端楼栋/PBO 解析恢复使用预处理后的 `cleaned_primitives`。修复 Indonesia Homepass 调度接入后误把原始图元传给 Morocco 建筑解析、导致正式重建从 17 条关系退化为 3 条的问题，不改变两套匹配算法 | Morocco 正式重建恢复 17/17 IMB—PBO 唯一关系、复核 0、17 个 PBO `MODE_POSE=IMMEUBLE`；两国交付验证与 QGIS 图例验证通过；全量 631 passed、0 skipped |
| 106 | Indonesia 标准字段显示名修复 | QGIS 构建器在加载既有 Shapefile/QML 后、保存新 QML/QGZ 前统一清空展示别名，阻断旧样式把 `ORIGINE/EXTREMITE` 再序列化成 `From Asset/To Asset`，并覆盖 `CODE→Asset ID`、`TYPE_CABLE→Cable Role` 等同类问题；实际 DBF/GPKG 字段和值不变 | Morocco/Indonesia 八个业务图层的 sidecar QML 与 QGZ 内嵌工程均为 0 个非空别名；双国回归门禁已加入测试。Indonesia 旧 final 已先归档，再只重建 QGIS 表现层；GPKG 恢复并核对为归档原哈希；`validate_current_deliveries.py` 通过；全量 631 passed |

---

## 2026-08-30

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 98 | 原理表纤芯回填 | 以表头/行列版式识别 9 张纤芯分配表，按 PBO 分组与 CABLE `ORIGINE/EXTREMITE` 唯一拓扑连接回填，不用大模型猜容量或编号 | Morocco 25/25 条 CABLE 的 `NB_FIBRE_UTIL + NB_FIBRE_DISP = CAPACITE`；3 组无实体线路证据保持未解析 |
| 99 | CABLE 与 BOITE 分类确认 | 恢复项目负责人确认的 `0 Transport / 25 Distribution / 0 Raccordement`；17 个被 IMB 唯一引用且精确共点的 PBO 写入 `MODE_POSE=IMMEUBLE` 与建筑接入角色 | 当前交付 17/17 IMB 的 `BPE_CODE` 均指向相应 PBO；门禁要求确认来源、唯一引用和精确共点同时成立 |
| 100 | QGIS 图例与服务区可见性（初版，BOITE 后由 #102 修订） | 初版曾隐藏 BOITE 零数量项并按 PBO 父组组织；ZPM/ZNRO 提高可见度，ZNRO 用更宽、更深外轮廓形成视觉外环，正式几何不变 | ZPM/ZNRO 几何仍完全重合，ZNRO 保持 `COINCIDENT_PROVISIONAL` |
| 101 | 正式 Morocco 重建 | 修复 Windows QGIS DLL 启动与 `D:/Tools/QGIS *` 自动发现，重建 GPKG、Shape、QML/QMD、QGZ、报告和预览 | 590 passed、1 skipped；`validate_current_deliveries.py` 通过；QGIS 图例验证返回 0，正式包 125 要素 |
| 102 | BOITE 完整分层图例 | 按项目负责人确认恢复 BOITE `[0]` 项，参照 CABLE 采用父类—小分类：PBO 下分安装环境，FAT 下分杆装/待定，BPE 与 Unknown 保持顶层；只改 QGIS 图例，不改业务要素 | 正式 QGZ 图例树为 `PBO → 6` 个叶子、`FAT → 2` 个叶子；计数 `17/0/0/0/0/20 + 9 + 0/0 + 0 = 46`，图例验证退出码 0 |

### 仍需外部证据

- ZNRO 真正扩大必须有权威边界；当前仅改变视觉轮廓。
- 原理图中 BPE05/BPE07 主缆及 PBO342/PBO343 分配组没有唯一实体 CABLE，不自动生成。
- 旧设计检查器仍把 FDT SITE 排除在端点索引外，产生 7 条假阳性；详见 `ISSUES.md`。

---

## 2026-08-28

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 89 | 团队成果通用化吸收 | 对照团队版 `c270943`，把 IMB 接触关系、FDT 汇聚、纸空间 TOPOLOGY 和来源治理吸收到通用模块与语义 profile；未建立以 AGA/Gorontalo 命名的一次性流水线 | 两国继续走同一主流水线；地区差异只由配置和证据驱动 |
| 90 | 通信树与八层口径统一 | 所有 FDT/Rack 归入 SITE；FDT 源块外框及端口仅作证据，逻辑 SITE 为汇聚点；印尼以 DMPH 父级为首要分区键；Sling Wire、Drop Duct、Feeder Cable Route 保留为 CABLE 非光学子类，INF 不再作识别失败兜底 | 摩洛哥 SITE 接入 7 条 CABLE 并保留 7 个源端口；印尼 2 个 SITE 各接入 3 条 CABLE；43 个 FAT 与 PTECH 精确共点且容量为 16 |
| 91 | 两国正式交付更新 | 重新生成可在 QGIS 检查的 QGZ、Shapefile、GPKG、样式、报告及复核材料；恢复 ZPM/ZNRO，字段和 CODE 仅按证据填充 | 摩洛哥 116 个要素；印尼 277 个要素；详细计数见 `HANDOFF.md` |
| 92 | 仓库清理与文档收口 | 唯一 GIS 证据迁入 `docs/gis/**/source`，历史进展材料移入 `docs/progress/archive`；删除可再生 validation/staging/label-validation 和临时截图，并补充忽略规则、运行手册与 Git 同步指南 | 活跃文档统一指向现行八层、证据和拓扑口径；远端目标分支已 fetch，未替用户 commit/rebase/push |
| 93 | 八层细分类与符号目录通用化 | 吸收团队版可泛化的细分类和符号语义，将 QGIS 构建从手写样式改为统一目录按实际字段证据生成：FDT 仍归 SITE；BOITE 综合 `TYPE`/`MODE_POSE`；CABLE 兼容角色、容量和非光学子类；INF 兼容多语言类型及证据状态。支持 Shapefile 截断字段别名和 `COMMENT` 证据恢复，不新增国家或图纸专用流水线 | 两国 QGZ 均仅显示有实际要素的图例项；印尼 Sling Wire、24/36/48/144/288 FO 和摩洛哥 Transport/Distribution 均按证据细分；空层不再保留数量为 0 的图例 |
| 94 | QGIS 完整分类目录与动态计数 | 按最新展示要求保留八层全部标准细分类及符号，启用 QGIS 原生 `showFeatureCount`；父图层与子类均显示实际数量，0 数量子类不再过滤。计数不写入业务字段，也不生成占位要素 | 两国 QGZ 重建后父层显示 `[实际数量]`；规则计数总和等于各层要素总数；空 PTECH/IMB 仍显示完整 `[0]` 子类目录 |
| 95 | IMB 证据边界与标注碰撞修复 | 删除 AGA profile 中缺少源安装证据的 `IMM-08→PBO` 人工绑定；通用分类器禁止 IMB 服务关系反推 `BOITE.MODE_POSE`。源 `Imm xx` 即使服务面歧义也保留正式 IMB，关系字段留空并待复核。QGIS 点标注优先级移入通用目录，设为 `IMB > SITE > BOITE > PTECH`，不改全局地图钩子 | Morocco 保持 116 要素/17 IMB；PBO IMMEUBLE=0、人工确认 IMB=0；`Imm 08` 正式保留且 `BPE_CODE=NULL`；QML/QGZ 中 IMB/BOITE 优先级为 10/7 |
| 96 | 共墙 IMB 的唯一完整图匹配 | 为通用建筑服务解析器增加标签—候选服务面二部图校验；只有完整一一匹配存在且唯一时才消解共墙文字，第二套匹配存在即维持复核。规则不读取工程名、IMM/PBO 特定编号、HANDLE 或坐标 | `Imm 08` 从面 `[2,11]` 唯一解析至面 11 的末端 `PBO-AGA-ALB-TR2-241`，几何距离 0；17 个 IMB 全部落入通信结构，人工确认计数仍为 0 |
| 97 | SITE/IMB 符号收敛与确认承载网节点化 | SITE 所有子类统一使用六边形，FDT 与黑色方形 IMB 明确区分；IMB 保留源 `TYPE_BATIMENT` 但图例收敛为单一 `Building / premise`。对有明确承载确认的图纸，将光学 CABLE 线网 noding/dissolve 为 node-to-node INF，并逐段保留源 CABLE HANDLE；无确认项目不套用该分段结论 | 两国 QGZ 已重建；摩洛哥 CABLE 25、INF 34、总数 125，34/34 使用 `INF-CARRIER-v4-NODED-NETWORK`；印尼仍为 277 个要素 |

### 仍需人工或多图复核

- 目前只有两张代表性图纸，尚无跨更多国家/设计院的完整真值集；“通用”表示代码入口和约束可配置，不表示业务准确率已获普遍证明。
- 摩洛哥 17 个 IMB 的源命名均保留并由图约束获得唯一服务关系；这些自动关系仍待 GIS 双人签字。
- 两国 ZPM/ZNRO 边界当前为候选服务区，不能被解释为官方行政或运营边界。
- 在线底图时标签钩子已与瓦片刷新解耦，但网络瓦片本身的首次加载延迟不属于本地交付可消除范围。

---

## 2026-08-25

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 85 | 印尼 CABLE/INF 归属纠偏 | 按源 `CABLE TYPE` 表将 `SLING WIRE`、`DROP DUCT`、`FEEDER CABLE ROUTE` 保留在 CABLE；分别标记非光学支撑/路由，无容量、无光学端点。INF 仅接收明确承载设施，不再作为未识别 CABLE 兜底 | 印尼正式重跑：CABLE=34（Sling 25 + 光学 9）、INF=9；25 条 Sling 容量/CODE 全空；光学 CABLE 无杆号污染 |
| 86 | 路口细粒度与挂杆共点 | 印尼优先使用源 HANDLE、块外框接触和命名 TOPOLOGY 框架；仅同框架同网络修复 0.05m 内微断口。BOITE/PTECH 保留双记录，源块唯一重合时输出同一点并写 `SUPPORT_POLE/CODE_PTC` | 27 组 BOITE/PTECH 共点距离为 0；PTECH 127/167 明确落 INF，其余 40 保留未决，不做长距离强吸附 |
| 87 | FDT 业务几何修复 | FDT 统一输出 Point；源块外框只作为端口接触/审计证据，不再由 QGIS Geometry Generator 渲染巨型黑面 | 印尼 2 个 FDT、摩洛哥 1 个 FDT 均为 Point；摩洛哥 7 条关联 CABLE 仍保留 7 个独立端口 |
| 88 | 两国正式重跑与 Skill 同步 | 重跑两国固定 `final/Morocco`、`final/Indonesia`，同步仓库 Skill 方法论、GIS 印尼文档、验收脚本与测试 | 印尼 345.1s；摩洛哥 10.5s；全量 504 passed、1 skipped；两套 QGZ 均零失效图层 |

### 仍需 GIS 人工复核

- 自动结构验收不能代替两人独立复核。印尼尚有 40 个 PTECH 没有足够 INF 证据，程序保留未决而没有长距离强吸附。
- 印尼 FDT 的物理侧多条线在源图共享同一入口点；未依据纸面端口表强行拆成虚构的 Model 空间端口。
- 大型印尼图断线合并仍需约 4 分钟，尚无中间 DXF/空间索引指纹缓存。

---

## 2026-08-21

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 84 | 二次校对真实数据重跑验证 | 摩洛哥 AGA + 印尼 Gorontalo 各跑一遍，验收二次校对 4 项硬指标 | AGA：`10070747_m27/m29` 图例符号从八层+复核队列消失、CABLE=25 无误伤；`100712D0`（PB312）→2 条 `CABLE_SPLIT_CANDIDATE` 不改写正式 CABLE；印尼：CABLE 不再连 PTECH（`no_coded_business_devices`）、PTECH 167 全 `PHYSICAL_SUPPORT`、sling wire 25 全 `NON_ROUTING_SUPPORT`、`CODE_PTC=0`（杆全无编号正确不编造）；印尼 DXF 声明 EPSG:3857 自动重投影 4326 |

---

## 2026-08-20

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 83 | 二次校对争议修复 | 按队长最终裁决恢复印尼 POLE→`PTECH/APPUI` 与 SLING WIRE→`INFRASTRUCTURE/AERIEN`；吊线标记为非路由支撑。CABLE 只接 IMB/SITE/BOITE，INFRASTRUCTURE 只接 PTECH。光箱挂杆仅将唯一、近邻、有源编号的电杆写入正式 `BOITE.CODE_PTC`，其余留审计状态。已知摩洛哥超短光缆图例指纹前置过滤；光缆穿箱输出 review-only 拆分候选，不改正式 CABLE | 同步到 D 盘后聚焦回归 202 passed；全量 482 passed、63 warnings；全量测试复现反馈日志追加 3 条测试记录，已按测试前 SHA-256 恢复。正式两国成品尚待重跑与 GIS 组复核，自动测试通过不等于人工正确率 |

### 当前交付口径

- 旧“电杆、吊线移出八层”的 2026-08-20 中间成品作废，不得继续作为印尼最终样本。
- 不新增未经 DDL 批准的 `SUPPORT_POLE` 字段；当前正式等价字段为 `BOITE.CODE_PTC`。
- ZPM/ZNRO 沿用 #79 的已确认处理，本轮不改边界。

---

## 2026-08-16

### 已完成

| # | 模块 | 说明 | 验证 |
|---|---|---|---|
| 75 | 五区空间分区与证据回填 | 新增 `spatial_zone.py`、`legend_recognizer.py`、`semantic_enricher.py` 并接入主流水线；物理区生成业务几何，原理图、图例、材料表、标题栏只提供语义证据 | 两国最终项目均只交付八大业务层 |
| 76 | 确定性网络后处理 | 新增 `network_postprocessor.py`；修复 BOITE/PBO 小间隙、PTECH 对 INFRASTRUCTURE，并保留原始坐标、修复方式和置信度 | 印尼 PTECH 167/167 位于 INFRASTRUCTURE 上 |
| 77 | FDT/Rack 多端口保真 | 严格 Point Shapefile 用 FDT 源轮廓质心作为记录点，在 `COMMENT` 保留精确 WKT；QGIS 用 Geometry Generator 重建源矩形，所有 CABLE/INFRASTRUCTURE 源端口保持独立 | 摩洛哥 FDT 7 条关联线、7 个独立端口、7/7 端口落在轮廓上；印尼两处 FDT 各 3 条关联线 |
| 78 | 模板式两国成品 | 固定生成八层 `.shp/.shx/.dbf/.prj/.cpg/.qml/.qmd`、QGZ、GPKG、审计报告和预览；淘汰旧 `AGA/Gorontalo` 成品目录 | QGIS 重载零失效图层；最终目录为 `Morocco/Indonesia` |
| 79 | 标签与底图交互 | 重要点对象采用字段驱动标签、外置标注和缓冲；CABLE 默认不重复贴 FO 文本；OSM 与 Google Satellite Hybrid 保留为全局 XYZ 底图 | 两套 QGZ 可直接切换底图；标签无需等待 Python 动态重算 |
| 80 | 团队 Skill 与仓库收口 | 将 `cad2gis-semantic-enrichment` 纳入 `skills/`，增加项目级 `AGENTS.md`、一键安装脚本、发布说明和目录忽略规则 | Skill 快速校验通过；完整测试 452 passed |
| 81 | 长任务可观测性 | `build_template_delivery.py` 将流水线阶段回调实时输出并打印累计耗时，避免大型印尼 DWG 数分钟无输出被误判为卡死 | 构建入口逐阶段 `flush=True` 输出 |
| 82 | 仓库职责收口 | 项目仅保留图纸生成、八层输出、属性回填和成品验证能力；固定样本、GT 与人工裁决由 GIS 组在仓库外维护；实验操作手册补充团队 Skill 安装步骤 | 452 passed、63 warnings；两国当前成品校验通过 |

### 已知不足

- 两国 ground truth 尚未由 GIS 组复核冻结，自动接受率不能写成真实正确率。
- 印尼缺可靠显式 CRS；在线底图仅用于辅助定位，正式配准仍需控制点或权威坐标。
- ZPM/ZNRO 的真实边界证据仍不充分，宁可输出空层也不能从 IMM/外框猜测。
- 大型 DWG 的中间 DXF/空间索引尚未做指纹缓存，印尼全量运行仍可能需要数分钟。
- 远程 XYZ 底图速度依赖网络与服务商，Google 图层还存在服务条款和端点稳定性风险。

---

## 2026-08-09

### 已完成

| 72 | 印尼独立 profile 语义确认与版面隔离 v6 | `config/default_config.yaml` + `cad2gis/preprocessor.py` + `cad2gis/rule_engine.py` + `cad2gis/semantic_mapper.py` + `docs/progress/INDONESIA_RULE_KNOWLEDGE.md` + `docs/progress/INDONESIA_MIGRATION_REPORT.md` | 从 `TEXT/MTEXT`、块名/属性、图层名和布局上下文确认真实设备；`SPLICING FDT/FDT LAYOUT` 作为详图证据；默认层 `0` 的表格/无语义线不进入八大层；`FO 24/48 CORE` 明确进入 CABLE，`SLING WIRE` 进入 INFRASTRUCTURE；无法确认对象保留 `CAD_LAYOUT`。规则只在 Indonesia profile 生效。 | v6：253 个确认业务对象，253/253 自动接受，复核 0；BOITE/CABLE/PTECH/INFRASTRUCTURE=47/9/172/25；CAD_TEXT=1364，证据=8015，健康 0.730。摩洛哥回归 173/173、健康 0.750；131 个核心测试通过。 |

| 71 | 印尼 profile 版面/详图隔离 | `config/default_config.yaml` + `cad2gis/preprocessor.py` + `cad2gis/pipeline.py` + `cad2gis/rule_engine.py` + `cad2gis/report_writer.py` + tests | 将 `FDT STRUCTURE/FAT SP/FAT INFO/BOUNDARY FAT/Line/COVER/lcp1_f1` 等印尼详图图层标为 `DETAIL_LAYOUT`，保留在 `CAD_LAYOUT`，不再按 FDT/FAT 关键词污染 BOITE/CABLE/机房；真实 `FDT DWG/FAT DWG` 保留为设备。 | Indonesia v4：BOITE 47（FAT DWG 44 + FDT DWG 3），业务 430/430 映射，6474 CAD_LAYOUT + 1364 CAD_TEXT；Morocco 回归 173/173 自动、7/7 ODF、健康 0.750；434 passed, 1 skipped。 |

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 70 | Morocco ODF/Cable direction/semantic evidence | `cad2gis/annotation_processor.py` + `cad2gis/semantic_mapper.py` + `cad2gis/preprocessor.py` + `cad2gis/pipeline.py` + `cad2gis/output_writer.py` + `cad2gis/design_checker.py` + `config/default_rules.json` + `tests/test_morocco_semantic.py` | Link semantic TEXT before mapping; write ODF01-ODF07 and 144FO capacity; distinguish 144FO upstream and 48FO downstream; retain FDT-to-ODF gray lines as `SCHEMATIC_LINK`; retain table/layout/text evidence in `CAD_LAYOUT`/`CAD_TEXT` without diluting business metrics. | AGA: 173 business features; **100% (173/173)** auto; 7/7 ODF; 14 upstream + 57 downstream cables; 9 relations; 750 evidence features; 12 GPKG layers/932 features; health 0.750; 431 passed. |
| 69 | 摩洛哥 Cable FO 表/ODF 内部示意线过滤与报告分项 | `cad2gis/preprocessor.py` + `cad2gis/rule_engine.py` + `cad2gis/report_writer.py` + `tests/test_layer3_rule_engine.py` + `docs/progress/AGA_MOROCCO_RULE_KNOWLEDGE.md` | 跨 `BOM`/`0` 层识别密集表格；过滤 27 条 Cable FO 表竖线、9 条表格引线、9 条 Rack/ODF 内部示意线；保留 7 个 ODF 面和 `ODF01`–`ODF07` 标注。 | AGA：173 业务要素；自动接受 `166/173=95.95%`；BOITE/CABLE/机房/未分类线=`95/71/7/0`；拓扑 121 节点/71 边；局部规则回归 99 passed。 |

---

## 2026-08-08

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 73 | 图例感知层（层2.5）+ 图例字典 + legend_local 兜底 + LLM 少样本 | `cad2gis/legend_recognizer.py`(新建：`detect_legend_regions`/`build_legend_dictionary`/`legend_contains`/`_symbol_point`)+`cad2gis/models.py`(+`LegendRegion`/`LegendEntry`/`LegendDictionary`)+`cad2gis/pipeline.py`(+`_stage2d_legend`)+`cad2gis/rule_engine.py`(+`match_by_legend`+`legend_layer_hints`)+`cad2gis/semantic_mapper.py`(+`legend_layer_hints`+`legend_local`证据)+`cad2gis/llm_engine.py`(+`color/linetype`+`legend_context`入 prompt)+`cad2gis/context.py`(+`legend_dictionary`)+`config/default_rules.json`(+`legend`配置段)+`config/llm_prompts.yaml`(+视觉特征字段)+`tests/test_legend_recognizer.py`(新建 18 测试)+`data/temp/p0_legend_forensics*.py`(5 取证脚本) | **(1) 取证(Phase 0)**：5 轮取证确认——图例符号多为每业务图层各 1 个 LWPOLYLINE 闭合小符号/INSERT 点符号聚簇；图例区天然"高图层多样性+LEGENDS 标题"；32 符号仅 15 种唯一指纹(color+linetype 跨类型重叠)→视觉指纹不独立分类，仅作 LLM 补充证据。**(2) 图例区自动识别**：`detect_legend_regions` 网格聚类(cell=15)+图层多样性校验(min_layers=5)+LEGENDS 锚点，替代硬编码 bbox，适配未知图纸。morocco 实测识别出 1 真图例区(33 符号/32 图层/LEGENDS 锚点)。**(3) 图例字典**：`build_legend_dictionary` 将区内符号↔最近 TEXT 配对，产出 `layer_hints`(图层→设计师标注, 33 条)+`designer_labels`(供 LLM 少样本)。**(4) legend_local 兜底**：`rule_engine.match_by_legend` 对全局规则未命中图层用图例标注兜底(R=0.5, 必须 review)。**(5) LLM 少样本**：`build_llm_prompt` 注入 color/linetype 视觉特征 + `legend_context` 图例设计师标注作先验。**(6) pipeline 集成**：新增层2.5，串联预处理与语义映射。**关键修复**：层2 硬编码图例过滤(_AGA_LEGEND_BBOX)会删掉大部分符号致 `cleaned_primitives` 残缺，层2.5 改为基于层1 parse 原始完整图元(layer_hints 按图层名索引, preprocess 不改名, 安全)。修复后 layer_hint 4→33。 | ✅ 435 passed(+18 图例测试)零回归；morocco 实测识别 1 真图例区 33 符号/32 图层 + 33 条 layer_hints；legend_local 在 morocco 无净收益(图层已被规则覆盖, 符合预期——边际价值在未知图纸) |
| 68 | 摩洛哥版面/块名规则修复 + 标准空层输出 | `cad2gis/preprocessor.py` + `cad2gis/rule_engine.py` + `cad2gis/output_writer.py` + `config/default_rules.json` + `docs/progress/AGA_MOROCCO_RULE_KNOWLEDGE.md` | `New Duct + FDT1111` 按块名优先映射为 BOITE；普通 `New Duct` 映射为 INFRASTRUCTURE；BOM 密集正交网格标记为 `TABLE/IGNORED_LAYOUT`，不再把 Cable FO/Version/Date/图例网格写成 BOITE/CABLE；GPKG 显式建立空标准层。 | AGA：539 图元/506 标注→579 清洗→218 业务要素；TABLE 208 个且 0 个进入业务映射；BOITE/CABLE/机房/未分类线=95/80/7/36；421 passed，1 skipped。 |
| 67 | AutoCAD 优先路径复核 | `docs/progress/实验操作手册.md` + `docs/progress/HANDOFF.md` | 修正转换器结论：此前 `validation_20260808/` 为显式 ODA 复验；最新 `prefer="auto"` AGA 检查由 AutoCAD 成功产出持久 DXF，失败时继续由 `try-except` 降级 ODA。 | `project/data/output/manual_dxf/AGA-Al Baraka TR2-含坐标系.dxf`，2,885,285 bytes。 |
| 66 | 实验手册重构与正确率口径澄清 | `docs/progress/实验操作手册.md` + `README.md` + `docs/progress/HANDOFF.md` + `docs/progress/ISSUES.md` | 退役旧 PowerShell 指令清单，新增转换器实际路径判断、持久化 DXF 查看、两国真实 DWG 操作、输入输出说明和人工正确率基线协议；明确本机本次成功转换器为 ODA，而非 AutoCAD。 | 已同步当前真实结果：AGA 自动接受率 `383/426=89.91%`；Gorontalo 自动接受率 `4064/6938=58.58%`；人工抽检批次 `128/128` 仅作为样本结果。 |
| 65 | Unicode 路径兼容 + 两国 DWG 复验 + PowerShell 指令清单 | `cad2gis/dwg_converter.py` + `tests/test_dwg_converter.py` + `docs/progress/HANDOFF.md` + `docs/progress/POWERSHELL_COMMANDS.md` + `README.md` | AutoCAD `.scr` 目标路径含中文时，局部 `try-except` 切换到 ASCII 临时 DXF 路径，转换成功后回写到原 Unicode 路径；ASCII 路径保持原行为。同步修正测试数、抽检批次和两国真实 DWG 结果。 | `418 passed`；Unicode 回归 `21 passed`；AGA `383/426=89.91%`、健康 `0.750`；Gorontalo `4064/6938=58.58%`、健康 `0.730` |

### 关键决策记录

41. **图例感知基于原始 parse 图元而非 cleaned**:层2 的硬编码图例过滤会先删掉大部分图例符号,导致 `cleaned_primitives` 里图例区残缺。图例字典的 layer_hints/designer_labels 仅按图层名索引,preprocess 不改图层名,故层2.5 改用层1 parse 原始完整图元,识别质量从 4→33 条 hint。
42. **视觉指纹只作 LLM 补充证据,不作独立分类**:取证发现 32 图例符号仅 15 种唯一 color+linetype 指纹,跨类型重叠严重,独立分类会大量误判。降级为 LLM 提示中的补充字段。
43. **legend_local 是未知图纸兜底,非 morocco 增益**:morocco 的图例图层已被 layer_keyword 等全局规则命中,legend_local 净收益 0(合理)。其价值在规则未覆盖的未知图纸图层上,是本方案对未知图纸泛化能力的核心,需印尼等未知数据验证。

---

## 2026-08-07

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 64 | 图例符号过滤 + BOEDER 正则修复 | `cad2gis/preprocessor.py` + `cad2gis/rule_engine.py` + `cad2gis/pipeline.py` + `cad2gis/__main__.py` + `cad2gis/models.py` + `cad2gis/report_writer.py` + `tests/test_layer2_preprocessor.py` | 识别并过滤图例区符号，修复 BOEDER/COMPASS 制图元素污染；AGA 业务层不再吸收图例几何。 | ✅ 417 passed；AGA 图例污染归零 |

### 关键决策记录

38. **图例过滤放 preprocessor 非 rule_engine**:依据是空间位置+几何长度，不是图层名正则。preprocessor 在语义映射前执行，图例元素不进规则引擎。与 IGNORED_LAYOUT（层名正则→rule_engine）是两条独立防线。不过 `IGNORED_LEGEND` 独立 feature_type——直接移除，避免枚举值膨胀。
39. **图例不能做独立验证基准**:图例和 pipeline 的 `layer_keyword` 规则读同一信号源（图层名），对已分类要素是循环论证。正确用法：空间排除区 + 长度过滤器 + 视觉指纹词典（用于 0 层线分类）。
40. **CLAUDE.md > Skill**:项目规则需要自动加载（CLAUDE.md），不是手动触发（skill）。Skill 适合一次性工作流模板，不适合「每次对话都要遵守的项目宪法」。

---

## 2026-08-02

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 63 | 早期人工复核结论 | 规则、图例过滤与空间分区 | 复核暴露 BOM LineString 误判、0 层模糊几何与制图元素污染，后续分别进入语义分流、图例过滤和五区分区。 | 历史结论已固化到主流水线 |

### 关键决策记录

36. **GIS 组标注降级方案**:如果 GIS 组标注质量或速度不达预期，四种替代：A) 我能标的直接从 CSV 判（本次已做 42 条）；B) LLM 预标 + 人只确认（降低认知负荷）；C) heuristic-label 零人工机械基线；D) 0 层全标 2 先出明确层正确率。每一步都有产出，不空等。
37. **通用引擎重构不现在做**:路线图明确「纵深打通一条线」优先——摩洛哥 ≥95% → 印尼 ≥70% → 再抽象通用引擎。当前阶段 1 未完，重构打断主线且无消融基线兜底。

---

## 2026-07-31

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 61 | 抽检扩样 v3 + AI 预标 + 文档更新 | `data/output/inspection/v3/sample_heuristic.csv`+`docs/抽检标注指南.md`+`docs/progress/*` | **(1) 扩样**:v2(99条)→v3(**130条**),review 批过采样 29→**45**(review 全量覆盖),auto 85。合并去重后 31 条新增(v2 已有 99 条已标注)。**(2) AI 预标**:`heuristic-label` 跑 130 条——61 条 IS_CORRECT=1(语义命中)、23 条 IS_CORRECT=0(几何兜底)、46 条 IS_CORRECT=2(不确定)。46 条按根因:0 层 27 条(无语义)、BOM Polygon 无编号 12 条(箱体/机房歧义)、GC 歧义 2 条、非 FTTH 制图层 5 条(BOEDER/COMPASS/Blockage/facade/New Duct)。**(3) 抽检标注指南更新**:v2→v3 口径全量同步(§0/§0-1/§1/§5/§8/§9/§10),修正 0 层 20→27 条、BOM 12→12 条不变、补充非 FTTH 图层明细。**(4) HANDOFF/CHANGELOG 同步**:HANDOFF 抽检行新增"130 条总样本"备注、最近进展加 #61、P1 加"人工复核 46 条"步骤。 | ✅ 130 条样本合并去重正确;AI 预标 84 条(65%)可确定;46 条待人工复核 |

### 关键决策记录

34. **review 批过采样策略**:v2 每层抽 review 2 条(共 14),v3 改为 `--review-per-layer 0`(不限,全量覆盖)。原因:(a) review 批是规则引擎的盲区(几何兜底/未命中),正确率修正主要靠这批;(b) 全量覆盖让每类错误都有样本,规则回写能覆盖更多 case;(c) v2 29 条 review 不足以代表 45 条全量分布。
35. **AI 预标做完不再重标的 84 条**:61 条 IS_CORRECT=1(语义命中)和 23 条 IS_CORRECT=0(几何兜底)由 heuristic-label 判定,人工只需抽查不必逐条重标。只对 IS_CORRECT=2 的 46 条做人工复核——这是 AI+人工分工的实践:AI 判确定性高的,人判模糊地带。

---

## 2026-07-30

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 60 | H4 文档同步 + A5/H8 shp 几何拆分 | `cad2gis/output_writer.py`+`tests/test_layer5_output_writer.py`+`docs/*` | **(1) 文档数字全量同步**:README + 全景导览同步自动率与规则进展；移除死链和重复历史草稿。**(2) shp 几何混合拆分**:`write_shapefile_by_layer` 将同层混合几何类型按 `_point/_line/_polygon` 自动拆分为独立 .shp；`except: continue` 静默吞异常改为 `raise OutputError`；新增 `_group_by_geom_type`+`_write_one_shapefile` 辅助函数；AGA 实测 BOITE 层拆为 3 文件。**(3) 新建协作开发指南**，并在 README 补充能力边界与诊断说明。 | ✅ 全量测试零回归；AGA BOITE 3 文件验证 |

### 关键决策记录

32. **Shp 同层几何拆分优于前置过滤**:Shapefile 限制每文件单一几何类型,旧代码 GPS 同层混合 LineString+Polygon 时抛异常→静默跳过→缺层不报错。方案选"按几何类型后缀拆分"(`BOITE_point/_line/_polygon.shp`)而非"前置强制过滤",原因:(a) 保留全部数据不丢要素;(b) 拆分后每文件几何类型一致,后续 GIS 工具可正常打开;(c) `warnings.warn` 显式告知拆分,不比静默跳过。
33. **协作开发指南 AI 不绑定工具**:`docs/协作开发指南.md` 覆盖 Claude Code/Cursor/Copilot/通义灵码/通用 6 种 AI,给统一启动提示。核心规则——每个事实只有一个权威来源(数字→HANDOFF,问题→ISSUES,历史→CHANGELOG),所有 AI 按同一套文档干活。



| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 58 | 配置校准:4套成品字段对照 → required/别名/值域/码表 | `config/layer_fields.json`+`config/field_truncation_aliases.json`+`config/value_domains/l_boite_type_structure.csv`(新)+`config/value_domains_observed.json`(新)+`cad2gis/design_checker.py`+`scripts/sync_field_config_from_xlsx.py`(新)+`tests/test_layer6_design_checker.py` | 基于 `data/reference/field_specs/有问题字段校对.xlsx` 两个 Sheet(图表 Sheet 4套成品字段值横向对比 + EJA02—MRJ02 Sheet 单套逐层问题清单)做三件事。**(1)必填性校正(24字段)**:方法论=4套全部有数据→O,部分有→C,全0/NULL/NA占位→N。主要变更:NB_LOC_PRO O→C(3套=0)、GESTION C→N(全NA/NR)、TYPE_BATIMENT 留空→O(4套全有值IMMEUBLE COLLECTIF)、REF_NRO N→O(总表标N但4套全有数据)、HAUTEUR_APPUI C→N(4套全=0)、EFFORT_APPUI O→N(4套全=0)、TYPE_FIBRE N→O(4套全有值)、TYPE_PROP N→O(4套全CONSTRUCTION)、DIAMETRE O→C(2套=0)、MODULO O→C(1套=0)、REF_PRODUIT O→C(EJA02=NA)、COMMENT 7层统一→N(全NULL)。**(2)字段名对齐xlsx标准**:`COLONNE_MONTANTE`→`COL_MONTANTE`、`SOUS_SOL_COUNT`→`SOUS_SOL_COMMUN`、`NUM_GESTION`→`NUM_GESTIONNAIRE`、`NB_CASSETTES`→`NB_CASSETTES_MAX`;补漏字段 `CODE_VOIE`(xlsx标准有,4套成品中字段名不统一)。**(3)别名映射补全**:`field_truncation_aliases.json` 从 22 条扩到 37 条,新增 ADRESSE→ADRESSSE、CODE_POSE→CODE_POSTAL、COMPL_VOIE→COMPLEMENT_VOIE、COMPL_NUM→COMPLEMENT_NUM、NB_CASSETTI→NB_CASSETTES_MAX;修正 COMPLEME_1→COMPLEMENT_VOIE(旧映射到 COMPLEMENT_2 是错的)。**(4)值域码表**:新建 `l_boite_type_structure.csv`(TRANSPORT/DISTRIBUTION,4套全为DISTRIBUTION),挂到 `design_checker.VALUE_DOMAIN_MAP`,激活 TYPE_STRUCTURE 值域校验;`value_domains_observed.json` 文档化 4 套成品观测值域。**(5)第一轮抽检复盘**:记录 `docs/progress/inspection_round1_retrospective.md`——129条全部标IS_CORRECT=1,CORRECT_TYPE全空→0规则生成→对规则完善零贡献;原因是标注标准太松(几何大类对的就算对)且未填CORRECT_TYPE,下一轮改进:重点看review批次+必填CORRECT_TYPE | ✅ 367 passed 零回归;现有码表(imb_bat/fibre_type/type_prop/cable_type/statut等)5个观测值全覆盖;2个测试用例更新断言方向(旧名→新名) |

### 关键决策记录

27. **4套成品一致性方法论定required口径**:不再沿用 xlsx Obligatoire 列(O/C/N 混合总表与附表两套标准),改为纯数据驱动——4套全部有实际值→O,部分有/部分0→C,全0/NULL/NA/NON占位→N。好处:(a)与赛方成品实测一致,不因 xlsx 笔误/留白歪曲口径;(b)design_checker 规则4非空校验基于校正后的 rule_required,减少误报(原 EFFORT_APPUI=O 但 4 套全=0 会刷 ERROR)。已跑通 367 全绿验证无回归。
28. **SHP 10字符截断→标准名 37条全覆盖**:`field_truncation_aliases.json` 覆盖 8 层全部截断实例,跨层通用(PROPRIETAI→PROPRIETAIRE等3条)+ 层特定(34条)。注意 ADRESSE→ADRESSSE 不是拼写纠正——xlsx 标准字段名本身就含双 S(ADRESSSE),SHP 截断去掉了末尾 S;成品原样 typo 不在此映射中(码表/layer_fields 直接对齐成品原样)。

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 56 | instance_code 两阶段提取(方案3):白名单前缀→CODE值模式兜底,INSTANCE_ID 填表率大幅提升 | `cad2gis/utils.py`+`cad2gis/input_parser.py`+`cad2gis/annotation_processor.py`+`cad2gis/semantic_mapper.py`+`tests/test_layer1_input_parser.py` | **根因诊断**:同一块属性值 "PB242" 入了 CODE(经 `_fill_technical_fields` 的 block_attrs→CODE 路径)却不入 INSTANCE_ID(旧 whitelist 正则 `build_code_regex` 要求前缀+连字符,PB242/PB241/ODF01/BJ01 等短码全不匹配)。`input_parser._extract_insert_entity` 和 `annotation_processor.link_codes_to_primitives` 两处各自维护正则,不一致。**解法**:`utils.py` 新增 `extract_instance_code(text, prefixes)` 两阶段提取——阶段1 白名单前缀 `build_code_regex`(处理 JAD-MAR-BAT-0001 完整码,长度≥6);阶段2 `_CODE_VALUE_RE`(`^[A-Z]{2,6}\d{2,}(?:-\d+)*$`) 兜底(PB242/PB241/ODF01/BJ01 等短码,长度≥4)——`input_parser`/`annotation_processor`/`semantic_mapper` 三处统一调,删掉三处各自维护的正则副本。**实测**:BOITE INSTANCE_ID 21%→**40%**(+95%),机房 INSTANCE_ID 0%→**26%**(新增),总 INSTANCE_ID 填表率 7%→**22%**(+200%)。PB242/PB241/BJ01/ODF01 等短码全收,Distribution-1/OUTPUT/12C 假码拒绝。**Why**:INSTANCE_ID 是 topology 引用字段 ORIGINE/EXTREMITE 的数据源(引用设备 CODE),填表率提升直接解锁孤立性检查覆盖率;两阶段提取白名单优先保证假码不污染,兜底模式收短码不丢真数据 | ✅ 367 passed(原354+13新 extract_instance_code 单测);PB242 两端对账一致(CODE=PB242,INSTANCE_ID=PB242);Distribution/OUTPUT/12C 假码零误收 |
| 57 | 空字段说明文档化(方案5):行政字段确认不可修复,HTML报告三分类文档 | `cad2gis/report_writer.py` | **数据扫描结论**(摩洛哥 AGA 全量):(1)块属性只有 CODE/CAPACITE/OUT 7 个 key;(2)XData **完全为空**(0 实体);(3)TEXT 506 条含 62 CODE-like + 82 芯数 + 10 标题栏名称("URBAN COMMUNITY OF Agadir"/"FiberHome")——标题栏是**全局制图文本**,非逐要素结构化数据;(4)golden 参考成品**所有 IMB 要素共享同值 REGION/PROVINCE/COMMUNE**(51 条 IMB 全同)——证明行政字段是项目级常量,来自运营商 GIS 业务库 JOIN,非 CAD 数据源。**解法**(用户决策"5 是确定不可修复么"):报告加"空字段说明"节(HTML section 2e),三分类文档化——✅ CAD 数据可填(CODE/CAPACITE/TYPE/TYPE_CABLE,带实时填表率);🟡 CAD 可填但覆盖率受限(INSTANCE_ID/ORIGINE/EXTREMITE/LONGUEUR);⚫ 需运营商业务库 JOIN(CAD 无此数据:行政区域7字段/产权管理3字段/厂商产品3字段/地址门牌/容量端口/技术参数/网元引用/安装施工,共~40 字段)。每类带中文说明+当前实填率(动态计算)。JSON 报告同步输出 `empty_fields_explanation`。**Why**:竞赛评委看到大量空字段会质疑工具质量;文档化区分"我们能填但数据缺"vs"CAD 本无此数据需业务库 JOIN",诚实说明非能力缺陷 | ✅ 367 passed 零回归;HTML 报告 section 2e 三分类可折叠;摩洛哥 AGA 实跑 JSON 报告含完整 empty_fields_explanation |

### 关键决策记录

25. **instance_code 两阶段提取:白名单优先,CODE值模式兜底**:白名单(DEFAULT_CODE_PREFIXES: PBO/PB0/PM/BPE/BPI/PTO/CDI/BAT)先匹配完整码如 JAD-MAR-BAT-0001(长度≥6);白名单不命中再用 `_CODE_VALUE_RE`(`[A-Z]{2,6}\d{2,}`)兜底短码如 PB242(长度≥4)。白名单路径防 Distribution 等英文假码(短码路径不收单词),兜底路径收不在白名单但结构合法的短码(如 BJ01/ODF01,换不同运营商数据时白名单可能没覆盖)。`input_parser`/`annotation_processor`/`semantic_mapper` 三处统一调 `extract_instance_code`,不再各自维护正则。
26. **行政字段确认为 CAD 无数据源(非工具缺陷)**:全量摩洛哥 CAD 数据扫描结论——块属性仅 7 个 key(CODE/CAPACITE/OUT/EQPT_TYPE/HAUTEUR/NB_ETAGE/Annee),XData 0 实体,TEXT 中"URBAN COMMUNITY OF Agadir"是全局标题栏不是逐要素属性,golden 成品 51 条 IMB 行政字段全同印证是项目级常量。REGION/PROVINCE/COMMUNE 等 ~40 个字段**在 CAD 输入中不存在任何数据源,无法通过代码修复**。文档化到报告 HTML/JSON,诚实说明:这些字段需运营商 GIS 业务库 JOIN 填充,是赛题数据约束非能力缺陷。

---

## 2026-07-24

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 53 | CODE 正则白名单:杀 Distribution 假码,CODE 提取率 9.9%→14.3% | `cad2gis/utils.py`+`cad2gis/input_parser.py`+`cad2gis/annotation_processor.py`+`cad2gis/config.py`+`cad2gis/pipeline.py`+`config/default_config.yaml` | **根因诊断**(推翻旧"9.9% 是 CAD 标注密度天花板"判断):摩洛哥 AGA 实测两问题——(1)**正则太宽吃噪声**:55 个 TEXT 命中 CODE 里 18 个是 `Distribution-1/2` 英文单词假码(旧泛正则 `[A-Za-z]{2,4}\d{2,}` + 连字符分支误收);(2)**关联对了空间错了对象**:55 个 CODE 全关联到 LINE(PBO 箱体 CODE 标在入户缆旁,空间最近的是 LINE 不是箱体 INSERT),非关联保守(命中率 100%,5米容差够,距离 0.76-1.41m)。**改进1(白名单正则,已落地)**:`utils.py` 加 `DEFAULT_CODE_PREFIXES`(`PBO/PB0/PM/BPE/BPI/PTO/CDI/BAT`)+ `build_code_regex(prefixes)` 共享函数(按长度降序避免 PB0 被 PB 吞;尾段必须白名单前缀+数字防英文单词;前导可带多段连字符如 `JAD-MAR-BAT-0001`);`input_parser`/`annotation_processor` 两处正则统一调它;`default_config.yaml` 加 `code_prefixes` 可配(换数据改配置不改代码)+ `config.py` `code_prefixes` 属性 + `pipeline._stage2b_link_codes` 传参。**实测**:CODE 提取率 9.9%→**14.3%**(+4.4pp),18 个 Distribution 假码**全清除**,真 PBO/PB0 共 76 个**全保留**;质量提升大于数字提升(假码不再污染分类/拓扑)。**改进2(关联策略)待定**:按 CODE 前缀选目标类型(PBO/PM/BPE 找 INSERT/Point,CDI 找 LINE),让 topology 引用字段能真正用上,见 ISSUES §A2。**Why**:假码误导分类与拓扑,白名单先清噪声再谈关联优化;换数据前缀不同改 config 不改代码 | ✅ 323 passed 全绿无回归(含旧有 test_links_code_to_prim 的 JAD-MAR-BAT-0001 多段连字符用例验证前导段不被吞;test_layer3b_annotation+test_layer1_input_parser 45 用例直接覆盖正则);AGA 端到端 instance_id 9.9%→14.3%,Distribution 假码 0,真 PBO/PB0 76 全保留 |
| 54 | output_writer 分组 standard_code 同源 + 报告口径双轨(BOM 1:n 不再塌缩) | `cad2gis/pipeline.py`+`cad2gis/output_writer.py`+`cad2gis/report_writer.py`+`config/default_rules.json`+`config/layer_mapping.csv`+`tests/test_layer5_output_writer.py`+`tests/test_report_writer.py` | **根因诊断**(用户报"morocco_report.html 只有 BOITE 有数据"):两层根因——(1)**假象层**:用户看的是 07-21 旧 gpkg(463 未分类线/108 未分类点),config 规则 07-23 已更新(BOM exact_layer 三路分流+CABLE/BOX keyword+BOEDER/outline 过滤),实测当前 config 重跑未分类线 463→41、光缆 0→142、箱体 0→185,问题图层全已自愈。(2)**真 bug 层**:**Bug1** `pipeline.py:52-57` `_layer_to_gis` 用 `setdefault(row.source_layer, row.gis_layer_type)` 把 BOM 1:n 三路分流(layer_mapping.csv 行22-24:短线→BOITE/长线→CABLE/面→机房)塌缩成 BOM→BOITE 单路,CABLE/机房被丢 → 连累 `counters.layer_BOITE=288`(含本该 CABLE/机房的)、`write_gpkg_by_layer` 分表全写 BOITE 表、`_stage6_design_check` 全按 BOITE 字段校验。规则引擎本身分流是对的(gpkg FEATURE_TYPE 正确),只有统计/分表/校验三条侧链错。**Bug2** 统计 `counters.layer_*` 用英文 gis_layer_type(BOITE),写入 `FEATURE_TYPE` 用中文 standard_categories.name(箱体),结构性口径分裂,用户拿 BOITE 搜 FEATURE_TYPE 必得 0。**解法**:(1)废弃 `_layer_to_gis`,改 `_code_to_gis_layer`(从 `feat.standard_code` 反查标准层,构建 `{4103011:BOITE,4203011:CABLE,4303013:机房,...}`),三处调用点(pipeline :337/:353/:411)+下游 output_writer 3 函数+report_writer `_count_by_standard_layer` 查找 key 统一从 `feat.layer` 改 `feat.standard_code`(空则回退 feat.layer);(2)report_writer `STANDARD_LAYERS` 加"机房"(否则 4303013 被 layer_other 吞),新增 `_count_by_feature_type` + `feature_type_counts` 中文字段(与 gpkg FEATURE_TYPE 同源),HTML 加 2d 节直接中文对账——双轨:保留英文 `layer_*`(向后兼容 services 契约)+ 新增中文 feature_type_counts;(3)补 8 条 layer_keyword(FLAT TYPE/AIGUILLAGE→光缆,BLOCKAGE/FACADE→管道,FSC→箱体,CH IAM/CH INWI/NEW DUCT→技术点)把残留未分类 47→38(剩 36 条"0"层数据缺失留 review);(4)layer_mapping.csv 行11 机房行 gis_layer_type 补"机房"消除单点依赖。**实测**:gpkg 分表 BOITE 288→**186**/CABLE 0→**145**/机房 0→**152** 三方对账一致(counters.layer_*=gpkg分表=feature_type_counts);未分类线 41→36、未分类点 6→2。**Why**:侧链用错映射致统计数字假、分表错、校验误,用户对账困惑;同源 standard_code 一次修三处 | ✅ 324 passed(原323+1新增 BOM 分表回归测试 test_bom_split_by_code_to_gis_layer;改2个旧 layer_map 测试 key 从 layer→standard_code);AGA 端到端 gpkg 分表 186/145/152 + feature_type_counts 中文对账一致 |
| 55 | 实跑验证(无代码变更):重跑 AGA 真实 DWG + 同步文档数字 | `docs/progress/HANDOFF.md`+`docs/progress/project_status.md`+`docs/progress/ISSUES.md` | **2026-07-24 重跑** `data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg`(ODA→DXF→6 层流水线→分表 gpkg+报告)。自动率 89.8%→**91.53%**(auto_accepted 486/531,复核 54→45:43 个"0"层 + 2 零碎制图层),健康评分 0.75。**三方对账一致**:counters.layer_BOITE/CABLE/机房=186/145/152 = feature_type_counts 箱体/机房/光缆=186/152/145 = gpkg 实测表 BOITE/CABLE/机房=186/145/152(#54 修复在真实 DWG 上验证生效,不再有"全挤 BOITE 288"塌缩)。残留确认(均 ISSUES 已记):① shp BOITE 写入失败 `non-point to point shapefile`(A5/B2 几何混合待修,gpkg 9 表 531 要素完整不受影响);② 7633 错误全 `missing_attribute`(golden 字段 CAPACITE/NB_FIBRE 等 CAD 无数据源,CODE 提取率仅 14.3%;accuracy/consistency 错误=0 即分类拓扑无误,数据约束非能力缺陷);③ 拓扑端点引用 0/271(改进2 按前缀选目标类型待定);④ 36 条"0"层未分类线(A3 赛题约束留 review)。**Why**:用户打开旧 morocco_report.html 见"只有 BOITE 有数据",#54 已修代码侧,本条用真实 DWG 重跑实证修复生效 + 把文档里 89.8%/477/531/复核54/261/305 等过时数字统一刷到 91.53%/486/531/45/324 | ✅ AGA 端到端实跑无报错;gpkg 三方对账一致;3 文档数字同步 |

---

## 2026-07-23

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 51 | 自动转换率口径:语义命中即自动 + BOM 分流映射 + 字段检查评分封顶 | `cad2gis/semantic_mapper.py`+`cad2gis/active_learning.py`+`cad2gis/report_writer.py`+`cad2gis/pipeline.py`+`cad2gis/llm_engine.py`+`cad2gis/design_checker.py`+`config/layer_mapping.csv`+`config/default_rules.json`+`tests/` | **根因诊断**:实测摩洛哥 AGA 531 要素 review_required=531(100%)、自动接受=0。不是规则没补全,是**置信度公式数学封顶**:`Confidence=(N₁×0.5+N₂×0.3)×R`,N₂ 四来源(xdata/text/block_attrs/neighbors)对真实 CAD 线要素几乎全空→N₂≈0→最高 exact_layer(R0.95)才 0.475<阈值 0.6。**补规则在当前公式下白干**——即使 exact_layer 全命中也全 review。**(1)口径改动(用户决策)**:语义命中(exact_layer/code_prefix/layer_keyword/xdata_pattern/text_pattern)且无规则/LLM 冲突=自动接受(review_required=False);geometry_pattern/未命中/冲突=review。confidence 降级为复核队列排序用。semantic_mapper 加 SEMANTIC_HIT_MATCH_TYPES 常量+_should_review 函数,fuse_results RULE/LLM 两路 review_required 改用 match_type 判定。**关键陷阱**:active_learning.select_active_samples 原筛选 `review_required or conf<threshold`,必须改只信 review_required,否则 conf<0.6 仍进 review_queue、counters.review_required 仍=531、自动率仍 0。**(2)BOM 分流映射(用户决策,实测驱动)**:AGA BOM 288 条(54%)是冲 90% 命门。实测 BOM.shp 三态:85 条恒长 1.13m 箱体符号(无 CODE、最近邻 1.05 极聚集)→BOITE(length<2);144 条 124m 带 PBO CODE 入户缆段→CABLE(length>=2,TYPE_CABLE=RACCORDEMENT);118 条 Polygon 建筑轮廓(面积 883)→机房(4303013)。layer_mapping.csv 加 3 行 BOM 1:n 按 length/geometry 分流(exact_layer R0.95→auto)。BOM CODE 全是 PBO 系列(PBO111~PBO312),PBO 无连字符(PBO242)与 code_prefix 规则 PBO-(带连字符)substring 不匹配→#42 漏匹配没修干净,加 PBO/BPE/BPI/PTO 无连字符 4 条。零碎层 keyword 补 OLT/FTTS→SITE、CHAMBER→PTECH、GC EXISTING/TRADITIONNELLE→INFRASTRUCTURE。**(3)报告显示自动转换率**:counters 加 auto_accepted/auto_conversion_rate(mapped - review_queue),HTML/JSON 自动渲染;pipeline _stage7_report 填 ctx.stats 供 services API summary(契约不破坏,新 key 纯新增)。**(4)字段检查评分封顶(用户决策,连带修复)**:BOM 分类正确后 design_checker 检查必填字段全空,6875 ERROR 致健康评分 0.000(原 0.95)。评分公式改:结构性错误(孤立性/拓扑/几何/文件完整性)按原公式扣分;"字段检查"(必填字段空,属数据补全范畴 CAD 输入本无 GIS 成品属性)单独封顶扣 0.2(max(field_errs×0.001, 0.2)),不刷穿评分。**(5)印尼 Base Map ignored**:印尼 Line(2211)+Core(421)泛名层无 CODE 无 text 无语义线索(用户决策留 review,数据缺失非能力缺陷),但 Base Map/BASIC MAP/BOUNDARY CLUSTER 制图底图 3237 条 ignored 过滤(本不该进 FTTH GIS)。**实测**:摩洛哥 AGA auto_rate 0→**0.8983**(auto 477/531,review 54:43 个"0"层留 review 设计+11 零碎制图层),健康评分 0→**0.75**;印尼 auto_rate 0→**0.5858**(auto 4064/6938,Base Map 过滤后 mapped 10175→6938,Line/Core 泛名层留 review),健康评分 0.93。两份数据特性不同:摩洛哥有 PBO CODE 可救,印尼泛名层无解。**Why**:竞赛要求"自动转换率>90%",旧口径数学封顶致 0%,口径不改补多少规则都白干 | ✅ 261 passed(原241+20新:7 auto_accept policy+5 BOM/prefix/keyword+1 auto_rate report+1 base_map+1 field_cap+改2 active_learning);AGA 端到端 auto_rate 89.83%、health 0.75;印尼 auto_rate 58.58%、health 0.93 |
| 50 | 产品化 stage1:services/ FastAPI 薄壳(锁接口契约) | `services/conversion_api.py`(新)+`services/__init__.py`+`requirements.txt`+`tests/test_services_api.py`(新) | README §11 三预留目录之一落地。薄壳包 `cad2gis.pipeline.run()`,**不实现算法**(§12 职责边界),保证 CLI 与 HTTP 行为一致。接口:`GET /` 极简上传表单(评委浏览器可点)、`GET /health`、`POST /convert`(multipart 上传 .dxf/.dwg 或 form 传 `input_path` 本地路径,二选一;`output_format`+`enable_llm` 可选)、`GET /files/{job_id}/{filename:path}` 下载产物。**核心契约**:响应只吐 `ctx.summary()`+`health_report`+`stats` 聚合字段(job_id/output_files/report_html/download_base 等),**不暴露 `ctx.gis_features` 等原始对象**——后续核心代码改数据模型不牵连 API(新字段往 summary() 加 key 即可,HTTP 天然向后兼容)。序列化用 `dump_json→json.loads` 双保险兜底 dataclass/Path(health_report 是 dataclass)。output_path 契约对齐 pipeline._stage5b_write:geojson 传文件路径、gpkg/shapefile 传目录。路径穿越防护(`..`/绝对路径/`.relative_to` 校验)。DWG 需服务器装 ODA(设 ODA_CONVERTER),DXF 无外部依赖。requirements 加 fastapi/uvicorn[standard]/python-multipart/httpx。**Why now**:6 层流水线已定型(#1-#49 两轮融合全在层内,run() 签名零变化),壳做晚做不比早做多花事;薄壳对外暴露 run() 反倒倒逼后续不破坏签名,自动落地"新东西往 summary() 加 key"纪律 | ✅ 241 passed(原230+11新:health/index/upload/local_path/download×3/bad_format/bad_suffix/no_input/missing_path/traversal);uvicorn 真实启动 /health=ok + /convert 本地路径模式跑通产 gpkg+shapefile 双格式+报告 html/json,服务正常停止 |

---

## 2026-07-22

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 46 | 官方口径厘清:相似参考非配对真值(文档修正) | `docs/progress/project_status.md`+`README.md`+`docs/fusion_analysis.md`+`docs/fusion_stage1_compare.md`+`memory/no-paired-data-official.md`+`memory/MEMORY.md` | 赛方官方原话:"目前摩洛哥地区的CAD有相似的GIS工程文件对应,但印尼地区的CAD没有参考gis工程文件。"——4 份摩洛哥成品是**相似GIS参考非配对真值**,不会有配对数据。此前文档反复纠结 AGA↔EJA02 坐标差80km/工程代号不一致"不配对",误为缺陷。修正:(1)project_status 4.1 从"需外部(赛方配对数据)最大卡点"改"真精度评估——官方不可得(已厘清)",卡点3 改"要素级真精度不可得(官方口径已厘清)",下一步4 从"索要配对数据"改"schema/分布对照评估",并加删除线说明不再列为卡点;(2)README golden 目录角色改"相似GIS参考(非配对真值)",最大卡点改"要素级真精度不可得(官方口径已厘清)",下一步表第1项改 schema/分布对照;(3)fusion_analysis 阶段1/不在范围/section6 对照维度从"配对数据来之前先比"改"官方只给相似参考非配对真值,永久无配对数据";(4)fusion_stage1_compare 结论5 改"永久约束非待解卡点"。memory 新增 no-paired-data-official.md(type:project)记官方原话+Why+How to apply。**影响**:要素级 precision/recall/F1/kappa 永久做不了(赛题约束非能力缺陷);metrics 的 align_by_instance_code/align_by_geometry 用不上,evaluate_schema/evaluate_distribution + design_checker 间接佐证路径成为唯一能量化方向。竞赛"90%准确率"在无配对数据下无法严格验证 | ✅ 文档口径一致;不再出现"索要配对数据"作为待解卡点 |
| 47 | schema/分布对照评估(对着4份相似成品) | `scripts/compare_schema_distribution.py`+`docs/schema_distribution_compare.md` | 真精度不可得下唯一能量化的佐证路径:对着 4 份摩洛哥相似成品(EJA02-MRJ02/HCA02/HCA03/Plan_de_récolement,共2422要素)做图层组织+schema字段+分布对照(不配对,不做要素级对齐)。脚本复用 metrics.evaluate_schema/_load_truncation_aliases,输出:golden 8标准层每层要素数+字段并集,我们 AGA_guess(5层+UNCLASSIFIED)对照。**发现**:golden 分布 INFRASTRUCTURE 32.9%>PTECH 20.4%>CABLE 18.7%>BOITE 14.9%>IMB 12.5%;我们 BOITE 13.7%/CABLE 11.8% 与 golden 量级接近(猜测映射对这两类较准),但 PTECH 0.4%/INFRASTRUCTURE 0.7%/IMB 0% 严重偏低+UNCLASSIFIED 73.2%偏高(图层名失配,BOM/BOEDER/outline 全落UNCLASSIFIED,印证卡点1)。schema 字段名级公共=0 但语义对齐:golden.CODE↔我们.INSTANCE_ID(#39双字段决策,值同命名异);我们额外带 STANDARD_CODE(YSDM分类,golden无此概念)+溯源元字段;golden业务属性(CAPACITE/NB_FIBRE/LONGUEUR/ORIGINE等)layer_fields.json已定义但运行时未填满(卡点2 CODE提取率9.9%)。**能宣称**:输出schema与4份相似成品字段语义对齐、图层组织收敛到标准8层中5层、BOITE/CABLE分布量级合理;不可宣称要素级准确率 | ✅ 脚本跑通输出报告;BOITE/CABLE 量级接近 golden 印证猜测映射方向对,PTECH/INFRASTRUCTURE/IMC 严重偏低定位图层失配待解 |
| 48 | 融合 stage2:CAD审计+HTML报告+review_queue+dtype校准 | `cad2gis/input_parser.py`+`cad2gis/pipeline.py`+`cad2gis/utils.py`+`cad2gis/__main__.py`+`cad2gis/report_writer.py`(新)+`cad2gis/metrics.py`+`config/layer_fields.json`+`config/field_truncation_aliases.json`+`tests/` | 移植队友三大审计能力(阶段1对照确认我们全缺)+layer_fields dtype校准,均走最小侵入/复用现有等价物路线,不引入队友 SemanticCandidate/Evidence/SourceRef 一整套 dataclass。**(1)CAD输入审计**:parse_dxf/parse_cad 加可选 stats out-param,Counter 在主循环按 route==UNKNOWN 分流计 entity_counts/unsupported(route_by_geometry 即现成白名单,比队友 if/elif 简洁);_stage1_parse 写 ctx.stats["entity_inventory"]={all,unsupported},形状对齐队友。**(2)review_queue**:复用 active_learning.select_active_samples(筛选条件几乎一样,零侵入,不改 GISFeature/SemanticResult 字段);_stage7_report 建 review_queue 存 ctx.stats,注释标明审计复核队列不回写规则(区别于 active_learning 闭环)。**(3)HTML/JSON报告**:新建 report_writer.py(丰富版6 section:统计/CAD图元清单/输出图层分布/校验结果按category折叠/review_queue折叠/ErrorAnalysis三维度八分类+topology/unmapped);utils 加 dump_json/json_default(处理 dataclass/Enum/Path);_stage7_report lazy import ReportWriter 调用,报告输出到 GIS 同目录;__main__ 摘要打印报告路径+图元审计+复核队列数。**(4)dtype校准**:layer_fields.json 1硬错(PTECH.TYPE_APPUI Double→Text)+4字段名对齐成品原样(COL_MONTante→COLONNE_MONTANTE/NUM_GESTIONNAIRE→NUM_GESTION/SOUS_SOL_COMMUN→SOUS_SOL_COUNT/NB_CASSETTES_MAX→NB_CASSETTES,FABRIQUANT/ADRESSSE 含typo保留对齐成品原样)+10数据漂移冲突保留json原值;field_truncation_aliases.json 删2条不该改拼法的(FABRIQUANT→FABRICANT/ADRESSSE→ADRESSE)+补4条遗漏(TYPE_CLIEN/COMPL_VOIE/NB_FIBRE_D/COMPOSITIO);metrics.evaluate_schema 剔除 fid/id 系统列;删2个临时审计脚本。**实测**:摩洛哥 AGA entity_inventory.all={INSERT:108/LINE:140/LWPOLYLINE:254/POLYLINE:37/TEXT:505/MTEXT:1/OLE2FRAME:1} 与队友 entity_inventory **完全一致**(印证移植正确);review_queue 739 项(全低置信/几何兜底,图层失配);layer_other=739(标准8层全0,精确定位图层失配,分布 BOM288/BOEDER152/...)。**未做**(超出范围):Evidence 结构化(先用 llm_hint/conflict_hint 顶替)、SemanticCandidate/SourceRef dataclass、rules.yaml DSL、Profile 驱动、HTTP API | ✅ 207 passed(原192+15新:5 entity_inventory+5 report_writer+5 dtype);AGA 端到端 report.html+report.json 生成,entity_inventory 与队友一致 |
| 49 | 融合 stage2 剩余:Evidence结构化+版面过滤+子类型taxonomy+IMB前缀 | `cad2gis/models.py`+`cad2gis/rule_engine.py`+`cad2gis/semantic_mapper.py`+`cad2gis/llm_engine.py`+`cad2gis/active_learning.py`+`cad2gis/pipeline.py`+`cad2gis/report_writer.py`+`config/default_rules.json`+`config/value_domains/Type boite.csv`+`tests/` | stage2 三大移植后剩四项低优先补全,3 agent 通读两边代码+真实数据定落点。用户决策:① subtype 填 fixed_props["TYPE"](不改 GISFeature 模型);② Evidence 仅报告不进 GIS 输出列(GISFeature 不带 evidence,留 SemanticResult 内存供 report_writer)。实施顺序 B→A→C(IMB 独立)。**(B)版面过滤**:default_rules.json 加 ignored_name_patterns(BORDER/FRAME/TITLE/LEGEND/OUTLINE/COMPASS/BOEDER,"0"层不进因可能含真实数据);rule_engine.match() 最前置 _is_ignored(layer+block_name 拼接正则);semantic_mapper.map_one 返回 IGNORED_LAYOUT;pipeline._stage5 跳过不建 GISFeature 但计数 ctx.stats["ignored_layout_features"];report_writer counters 显示。**(A)Evidence 结构化**:models.py 新增 Evidence dataclass(kind/value/rule_id/source_handles)+ SemanticResult.evidence 字段 + from_semantic 拷贝(防漏拷 bug);semantic_mapper.fuse_results 新增 _append_rule_evidence(从 match_type+命中行构造,不必改6个match函数)+ _fill_subtype;LLM 胜出时把规则 evidence append 作补充;llm_engine.enhance 填 llm_inference evidence;active_learning.select_active_samples 序列化 evidence 进 review_queue dict;report_writer review_queue 表加 evidence 列。**(C)子类型taxonomy**:两步——先补 layer_keyword_rules(BOX/BOITE/CLOSURE/FDT/FAT/SPLITTER,BOX 子串命中 Slimbox/Blackbox 解决 BOITE 19缺口);再加 subtype_rules(4103011 BOITE 9子型/4203011 CABLE 3子型);rule_engine 新增 extract_subtype(corpus=layer+block+text 正则);semantic_mapper._fill_subtype 写 TYPE(BOITE/PTECH/SITE)或 TYPE_CABLE(CABLE,setdefault 不覆盖)+ subtype_inference evidence;Type boite.csv 扩值域加 FDT/FAT/CLOSURE/SPLITTER/OTB/ONT/SLIMBOX/BLACKBOX/ACCESS_BOX。**(IMB)前缀**:agent 实测确认是 PTECH 层 CODE 子类型前缀(HCA 工程 TYPE=IMMEUBLE,166条),非图层名前缀;但当前 AGA/印尼两份 CAD 输入都不用此 CODE 体系,属完备性补全;code_prefix_rules 加 IMB-→4104011(substring match 已验证无碰撞:golden其他7层CODE 0命中IMB-)。**附带改进**:report_writer 加 classification_by_code(按 standard_code 统计,反映分类结果不受图层名失配影响,比 layer 计数更准)。**实测**:摩洛哥 AGA ignored_layout=208(OUTLINE/COMPASS/BOEDER过滤),mapped 739→531;classification_by_code 显示 4103011 BOITE=100(原0,Slimbox/Closure/FDT 经keyword+subtype落此)+4203011 CABLE=84+4202012未分类线186+4303013建筑物152;review_queue 各项含 evidence(如 layer_keyword:layer_keyword \| subtype_inference:subtype_rule)。BOITE 100 接近队友 120(差20是版面过滤口径) | ✅ 230 passed(原207+23新:6 ignored+5 subtype+1 imb+6 evidence/subtype+2 value domain+3 report);AGA BOITE 从0→100 印证子类型移植生效,版面过滤消除208噪音 |

---

## 2026-07-21

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 38 | 坐标透传改造 + SOURCE_CRS 元字段 | `config/default_config.yaml`+`cad2gis/config.py`+`context.py`+`models.py`+`output_writer.py`+`pipeline.py`+`__main__.py`+`tests/` | 赛方 4 份 GIS 成品实测**全部 EPSG:4326**(非用户初始说的摩洛哥 26191/26192)。用户决策:不做精准重投影,沿用官方图纸现有坐标系,甲方自主重投影。探查发现数据层透传早已成立(`_stage4_reproject` 在 target_epsg=None 时短路)。真正改:(1)`source_epsg` 默认 4547→null(不再对中国外数据错误声明),改 Optional;(2)output_writer 不再硬编码 4326(write_geojson/gpkg/gpkg_by_layer/_write_shapefile 的 crs 透传 source_crs),移除"应使用WGS84"误报;(3)新增 SOURCE_CRS 双层元字段:文件级 GDF crs + 要素级 GISFeature.source_crs(to_geojson_properties 输出);(4)reproject 作显式可选能力保留(`--source-epsg X --target-epsg 4326`),reproject 后更新要素 source_crs=target 使两级一致。reproject 函数/design_checker 坐标检查已兼容 None(falsy 短路)无需改逻辑。test_pipeline_e2e reproject 测试补 source_epsg + 改名 test_reproject_when_explicitly_enabled,新增 test_passthrough_no_crs_declared/test_source_crs_propagated_when_declared | ✅ 143 passed;默认透传 GPKG CRS=None+SOURCE_CRS=None+坐标不变;声明 4326 透传 CRS=4326;reproject 4547→4326 坐标转经纬度且两级 CRS 一致 |
| 39 | CODE 双字段:INSTANCE_CODE 提取 + 前缀匹配 | `cad2gis/models.py`+`rule_engine.py`+`input_parser.py`+`output_writer.py`+`annotation_processor.py`+`config/default_rules.json`+`tests/` | 赛方成品 CODE 用法国 FTTH 编号(JAD-MAR-BAT-0001/BPE-/CDI-/IAM-),项目用中国 YSDM 7位码——两套不同维度(实例编号 vs 分类),双字段并存:STANDARD_CODE(YSDM 分类)+ INSTANCE_CODE(法国实例,做评估主键+拓扑引用)。改:(1)CADPrimitive 加 `instance_code` 字段;(2)rule_engine 新增 `match_by_code_prefix`(R=0.85,插 exact_layer 后、xdata 前),检查 instance_code/text_content/block_attrs 三源,子串匹配(prefix in cand,因 CODE 格式不一前缀可能在中间如 IMB 的 JAD-MAR-BAT-0001);(3)default_rules.json 加 code_prefix_rules(BAT→4101011, BPE/PBO/BPI/PTO→4103011, CDI→4203011, IAM/NI→4104011, UNF-INF→4204011);(4)input_parser `_extract_insert_entity` 从 block_attrs 提 CODE 存 prim.instance_code;(5)build_gis_feature `instance_id=prim.instance_code`(替换陈旧 TODO 的 None);(6)annotation_processor stage3b 兜底把 TEXT CODE 写 feat.instance_id(不覆盖)。**附带修复既有 bug**:input_parser `entity.attribs()` 在 ezdxf 新版是 list 属性非方法,被 try/except 静默吞,INSERT 块属性从没被提取过(block_attrs 的 att_* 一直空);改兼容写法(属性优先+callable 兜底)。test_layer3_rule_engine 加 TestMatchByCodePrefix(8 用例),load_mapping_tables 改 5 key | ✅ 152 passed;INSERT CODE→instance_code→instance_id 全链路打通;前缀匹配子串命中(layer/xdata/geometry 优先级不破坏);端到端 INSERT→4103011/IMB→4101011 |
| 40 | DWG 转换器接入 + 真实数据验证 | `cad2gis/dwg_converter.py` | 用户装 ODA File Converter 到 D:\Tools(非默认路径,需设 ODA_CONVERTER 环境变量让 find_oda 找到)。**修复 dwg_converter cmd 参数错位**:原 cmd `[exe, in, out, "*", version, "DXF", "0", dwg_path]` 把 filespec 放在 version 位置致参数全错位,ODA 静默退出(rc=0 无输出不转换);改正确 ODA CLI 顺序 `[exe, in, out, version, "DXF", "0", "1", "*.dwg"]`(input/output/version/type/recurse/audit/filter,filter 在最后可选)。parse_cad 早已集成(检测 .dwg→dwg_to_dxf→parse_dxf),零改动。印尼+摩洛哥 2 份 DWG 端到端跑通。**真实数据暴露 3 问题**(见 reference_output_analysis 第10节):(1)图层名失配——两国 DWG 图层名(印尼 FDT/FAT/POLE,摩洛哥 BOM/Slimbox)都不是项目预设 IMB/SITE 8 层,layer_mapping 失配 95%+ 走几何兜底,"映射率98%/99%"是假象;(2)赛方 DWG→GIS 有图层重映射(BOM→BOITE?),项目需 replicate 但两国图层名不同难统一;(3)CODE 提取正则泛化不足——当前要求连字符,漏 PBO112/P001 无连字符编号 | ✅ 印尼 10175 要素/98.1%、摩洛哥 739 要素/99.9% 端到端跑通;但 95% 是几何兜底(未分类线 4202012),真实分类正确率待 metrics 评估 |
| 41 | metrics 评估模块(不配对,框架+schema/分布+单测) | `cad2gis/metrics.py`+`tests/test_metrics.py` | 赛方 2 份 DWG 和 4 份成品**不配对**(工程代号不一致,分别输入/输出样例),无法端到端精度评估。但模块对竞赛仍有价值:(1)指标计算纯函数 precision_recall_f1/confusion_matrix/cohen_kappa(宏平均,测绘 kappa 标准),配对数据来即算;(2)两种对齐策略 align_by_instance_code(INSTANCE_ID↔CODE 主键)/align_by_geometry(STRtree 近邻,对齐前 reproject 统一坐标系);(3)不配对可做的评估:evaluate_schema(字段一致性,项目输出 vs 成品字段差异)+evaluate_distribution(STANDARD_CODE 分布对比);(4)EvalReport dataclass(precision/recall/f1/kappa/混淆矩阵/对齐数)。不侵入 pipeline(离线工具)。test_metrics 14 用例:指标计算已知值+完美/随机 kappa+混淆矩阵+对齐+自评估 | ✅ 166 passed;geometry 自评估真实成品 51 对齐 precision/kappa=1.0 验证计算逻辑;schema 评估印尼输出 vs 成品IMB 仅1公共字段(印证字段差异);分布评估印尼 9685 几何兜底(4202012)vs 成品每要素唯一CODE |
| 42 | 剩余待办批量(4 done + 2 延后) | `design_checker.py`+`metrics.py`+`input_parser.py`+`rule_engine.py`+`models.py`+`config/default_rules.json`+`config/field_truncation_aliases.json`+`config/value_domains/`+`tests/` | (1)**design_checker 扩别名+值域校验**:FIELD_ALIASES_BY_LAYER 加 ADRESSSE↔ADRESSE(BOITE/PTECH/SITE)/COMPLEMEN↔COMPL_NUM(IMB),双向互指;新增 _check_value_domain + VALUE_DOMAIN_MAP(8 字段→码表),复制赛方 13 个 l_*.csv 到 config/value_domains/ 做值域校验(项目输出无字段时跳过)。(2)**截断名别名表**:config/field_truncation_aliases.json(22 条 shp 截断名→全名),metrics evaluate_schema 用它识别 NB_LOGEMEN=NB_LOGEMENT。(3)**CODE 正则泛化**:input_parser 正则加无连字符分支 `[A-Za-z]{2,4}\d{2,}`(PBO112),摩洛哥 instance_id 提取率 4%→9.1%;不收 P001(1字母太宽)。(4)**layer_keyword 关键词匹配**:rule_engine 新增 match_by_layer_keyword(R=0.80,插 code_prefix 后 xdata 前),default_rules.json 加 CABLE→光缆/POLE→电杆/PIPE→管道(保守高置信,模糊 BOM/Slimbox 不收);摩洛哥 DWG 几何兜底 4202012 从 463→379 降 18%,光缆 84+管道 1 正确分类。**延后**:(a)layer_fields.json 字段类型逐字段校准(工作量大);(b)topology 引用字段 ORIGINE/EXTREMITE(依赖 TEXT 预关联+instance_id 提升率 9%,硬做大部分空) | ✅ 167 passed;摩洛哥 DWG 几何兜底降 18%(463→379),关键词匹配生效;instance_id 提取率 4%→9.1% |
| 43 | TEXT 标注 CODE 预关联(stage2b) | `cad2gis/annotation_processor.py`+`cad2gis/pipeline.py`+`tests/test_layer3b_annotation.py` | INSTANCE_CODE 原 INSERT 块属性路径提取率仅 9.1%(大部分 CODE 在 TEXT 标注不在块属性),且 TEXT 在 parse 分流到 annotations 不进 prim,match(stage3)用不到。新增模块级 `link_codes_to_primitives(annotations, primitives, max_distance)`:STRtree 建 prim 几何索引(复用 spatial_join 模式),对每个 TEXT 用 _CODE_RE(与 input_parser 一致,#34 泛化)提取 CODE,找最近 prim(max_distance 内)填 prim.instance_code(**不覆盖 INSERT 路径**)。pipeline 加 _stage2b_link_codes(stage2 后 stage3 前),让 match_by_code_prefix 能用 TEXT CODE + instance_id 输出。直接填 prim 不通过 handle 中转(避免 cleaned_primitives 经 preprocess handle 变化)。与 stage3b 协同(预关联填 instance_code,stage3b 写其他 fixed_props+兜底 instance_id 不覆盖)。test_layer3b 加 TestLinkCodes(5 用例:关联/不覆盖/无CODE/超距/PBO112)。**真实提升有限**:摩洛哥 9.1%→9.9%(TEXT CODE 少,主要在块属性);印尼 P001 不收预期无效 | ✅ 172 passed;摩洛哥 instance_id 9.1%→9.9%;解锁 topology 引用字段(依赖 instance_id) |
| 44 | topology 引用字段 ORIGINE/EXTREMITE + 孤立性检查激活 | `cad2gis/topology_builder.py`+`design_checker.py`+`pipeline.py`+`config.py`+`config/default_config.yaml`+`tests/` | 赛方成品靠 CODE 字段引用建要素关系(CABLE.ORIGINE/EXTREMITE 引端点设备 CODE,见 reference_output_analysis 第6节),项目 topology_builder 现仅做几何端点聚类(NODE_NNNNNN)。改:(1)topology_builder 新增 `link_endpoints_to_devices`:线端点→近邻设备点(Point 且有 CODE)的 CODE 写 fixed_props.ORIGINE(起点)/EXTREMITE(终点),不覆盖;设备 CODE 取 fixed_props["CODE"] 优先否则 instance_id;不限定设备图层(真实图层名失配,近邻过滤自然排除远处);新增 `_nearest_geom_index` 复用 STRtree 模式;TopologyBuilder 加 `link_endpoints` 方法 + `endpoint_tolerance`(与 topology_tolerance 分离,端点→设备是语义近邻需更宽容差)。(2)**design_checker `_device_code` 兜底**:CODE 空时读 INSTANCE_ID,让既有孤立性检查(5.4/6.6 建设备映射读 CODE)对 #39/#43 提取的 instance_id 设备生效(此前 instance_id 在 INSTANCE_ID 字段未同步到 fixed_props.CODE,孤立性检查读不到);_get_code_map + 6.6 boite/site 坐标映射用它。(3)**check_all 加 `endpoint_tolerance` 参数**,6.6 端点重合检查从硬编码 0.001 改用之;pipeline 传 cfg.endpoint_link_tolerance,与 link_endpoints **共用同一容差**(默认 1.0)——保证填的 ORIGINE 不触发 6.6 误报。config 加 `endpoint_link_tolerance`(默认 1.0 米 CAD 误差容差,赛方理想 0.001 可配回)。test_layer5c 加 TestLinkEndpoints(7),test_layer6 加 TestDeviceCode(4)+TestEndpointTolerance(2)。**真实提升有限**:摩洛哥 ORIGINE 3+EXTREMITE 2(5/464 线 1.1%),因 instance_id 覆盖 9.9%(仅 39 设备点)+ 端点-设备中位距离 22 米(CAD 绘制不精确);健康评分 0.950 不降(6.6 共用容差不误报)。机制完整(13 单测),待 instance_id 提升或配对数据 | ✅ 185 passed;摩洛哥 ORIGINE/EXTREMITE 各填数个,6.6 不误报,孤立性检查对 instance_id 设备生效 |
| 45 | 输出按标准8层分文件(Shapefile+GPKG 双格式) | `cad2gis/output_writer.py`+`cad2gis/pipeline.py`+`cad2gis/__main__.py`+`tests/test_layer5_output_writer.py`+`README.md` | 赛方 golden 成品是 **Shapefile 按标准8层分文件**组织(`Shape/IMB.shp`+`.shx/.dbf/.prj/.cpg` 共8组),项目原输出单 `.gpkg`(全要素混一图层),组织方式不一致。用户决策:双格式并存+分文件夹+按标准8层分组。改:(1)output_writer 新增 `write_shapefile_by_layer`:按 layer_map 分组,每层写一组 .shp(geopandas 自动 .shp/.shx/.dbf/.prj),**手写 .cpg**(UTF-8,避免中/法文字段值乱码,赛方 golden 有 .cpg;OGR 不一定生成);(2)`write_gpkg_by_layer` 增 `layer_map` 参数(默认 None=按 feat.layer 原行为,向后兼容),按标准层而非原始层分组;(3)新增 `write_output_by_layer` 主入口:建 `out_dir/shapefile/`+`out_dir/gpkg/<base>.gpkg` 双格式;(4)pipeline `_stage5b_write` 改:geojson 走单文件,gpkg/shapefile 默认走按层分文件双格式(`data/output/<工程名>/`);(5)`__main__` -o 目录时 gpkg/shapefile 不拼文件名(传目录让 pipeline 建工程名子目录),仅 geojson 拼。test_layer5 加 TestWriteShapefileByLayer(3)+TestWriteGpkgByLayerMap(2)+TestWriteOutputByLayer(1)。**真实数据暴露限制**:摩洛哥 AGA 输出 shapefile/ 下是 BOM/Slimbox/FDT 等几十个原始 CAD 层名 shp,非标准8层——因 `_layer_to_gis`(layer_mapping.csv)无 BOM→BOITE 等映射规则(图层名失配根问题),fallback 到原始层名。这是已记录的图层名失配卡点非输出 bug,待赛方配对数据补全映射后输出即对齐8层。.qml/.qgz 样式需 QGIS 手动配(非代码生成,超出范围) | ✅ 192 passed;摩洛哥 AGA 输出 AGA/shapefile/+AGA/gpkg/ 双格式结构正确,每层一组 .shp/.shx/.dbf/.cpg;但层名是原始 CAD 名非标准8层(图层失配) |

### 关键决策记录

21. **坐标透传而非重投影(赛方实测修正)**:赛方 4 份摩洛哥 GIS 成品 .prj 实测全为 EPSG:4326 经纬度(坐标值 -8.5,33.2 印证),无 26191/26192。用户原以为摩洛哥标准是 26191/26192,实测不符——成品统一用 WGS84 存。决策:不做精准重投影,沿用输入原坐标系,甲方自主适配。`source_epsg` 从硬编码 4547 改 null(对中国外数据不再错误声明),语义从"源坐标系(用于转换)"变为"声明的源坐标系(用于 SOURCE_CRS 元字段 + 可选转换)"。reproject 保留为显式可选能力。关键认知:**GeoJSON 格式规范(RFC 7946)天然默认 WGS84**,geopandas 写 GeoJSON 时 crs=None 也会标记 4326——这是格式行为非代码硬编码,真实 CRS 看 SOURCE_CRS 字段+坐标值;GPKG/Shapefile 不受此约束能如实声明 CRS(None=未声明)。见 `docs/reference_output_analysis.md`。
22. **SOURCE_CRS 双层记录 + reproject 后两级一致**:SOURCE_CRS 同时文件级(geopandas GDF crs)和要素级(GISFeature.source_crs 字段输出到 properties)。但 build_gis_feature 在 reproject 前执行(传 ctx.source_epsg),reproject 后要素坐标已转 target,若 source_crs 仍标 source 会误导。修复:`_stage4_reproject` 末尾遍历 gis_features 设 `feat.source_crs=ctx.target_epsg`(透传时短路保持 None 或声明的源)。SOURCE_CRS 语义=要素当前坐标的声明 CRS:透传时为源/None,reproject 后为目标。
23. **endpoint_link_tolerance 与 6.6 重合检查共用(自洽不误报)**:link_endpoints 填 ORIGINE/EXTREMITE 的匹配容差,与 design_checker 6.6 端点重合检查容差必须同一值——否则填的 ORIGINE(按 1.0 匹配)会被 6.6(赛方 0.001)判"端点不重合"误报,净增 ERROR。故 config 加 `endpoint_link_tolerance`(默认 1.0),link_endpoints 与 check_all(`endpoint_tolerance` 参数)共用。赛方成品理想 0.001(端点精确重合),但 CAD 输入绘制误差大(摩洛哥实测端点-设备中位 22 米、min 0.42 米),默认 1.0 为合理工程容差;精确输入/配对数据可调回 0.001。源投影坐标系米(与 topology_tolerance/annotation_max_distance 同)。
24. **_device_code 兜底 INSTANCE_ID(激活既有孤立性检查)**:design_checker 孤立性检查(5.4 端点↔BOITE/SITE、6.6 端点坐标重合)按 `CODE` 字段建设备映射,但 INSTANCE_CODE 提取(#39 INSERT 块属性 / #43 TEXT 预关联)后存在 `INSTANCE_ID` 字段、semantic_mapper 不写 CODE 到 fixed_props——故 instance_id 提取了孤立性检查却读不到(失效)。加 `_device_code(feat)`:fixed_props["CODE"] 优先否则 INSTANCE_ID 兜底;_get_code_map + 6.6 坐标映射用它。仅用于建设备映射(被引用方),要素自身 CODE(报错消息)仍用 _get_prop("CODE")。两者语义同(FTTH 实例编号),兜底安全。

---

### 关键决策记录

17. **测试驱动发现并修复 merge_broken_lines bug**：写 `test_merges_connected_segments` 时发现端点相接两段经 `unary_union` 返回 MultiLineString，而 `_merge_linestrings` MultiLineString 分支未调 linemerge（仅 GeometryCollection 分支调），断线连接对端点相接段不生效。修复该分支（#37）。这是测试套件首个副产物——护栏先于功能扩展。
18. **断言以 target_code 数值为准**：`default_rules.json` 的 `target_name`（建筑物/接头盒/光交箱）与 `standard_categories` 的 `name`（机房/箱体）对同码命名不一致，测试断言统一用 `target_code` 数值（4101011/4303013 等），不硬断言 name 字符串，避免命名漂移误红。
19. **小 DXF 动态生成而非入库**：`.gitignore` 忽略 `*.dxf`，静态 DXF 不入库。`conftest.small_dxf` 用 ezdxf 在 tmp_path 动态生成（2 POINT+2 LWPOLYLINE+1 TEXT），可复现且不依赖 git；工厂 fixture 造内存 CADPrimitive 供层2/3/5/6 精确控制输入。端到端断言坐标转 WGS84（决策#15 回归点）、TEXT 不进 gis_features、映射率>0。
20. **置信度样例反映 STD-14 设计**：层3 测试中 IMB 纯几何 prim 的 conf=(0.75×0.5+0×0.3)×0.95=0.356<0.6 → review_required=True；需带 xdata+text+block_attrs（n2=0.9）才 conf>0.6。测试如实反映"纯几何图层不足以高置信，需语义佐证"的 n1∧n2 设计，而非造一个虚假高置信样例。

---

## 2026-07-20

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 29 | 标准分类体系补全 | `config/default_config.yaml` | `standard_categories` 由 3 条扩展到 14 条，覆盖 layer_mapping.csv / encoding_mapping.csv / default_rules.json 出现的全部 target_code；区分 YSDM(41/42/43 前缀) 与 GB/T(末位=ext) 两套编码体系并加注释 | ✅ 14 个 target_code 100% 覆盖，脚本校验无遗漏 |
| 30 | 面积阈值坐标系修复 | `cad2gis/preprocessor.py` + `cad2gis/pipeline.py` | `preprocess` 增 `do_reproject` 参数(pipeline 传 False 保留源投影坐标系)；新增 `pipeline._stage4_reproject` 在 semantic_map 之后、output 之前转换坐标，保证 `area_min=50` / `area>50` 按源投影坐标系米²比较 | ✅ 端到端映射率 90%→100%；Layer1 1:n 面积过滤(Point≤50→BOITE / Polygon>50→ZPM)验证通过；无 reproject 路径(target_epsg=null)正常 |
| 31 | 编码体系复核修正 | `config/layer_mapping.csv`+`default_rules.json`+`default_config.yaml`+`docs/development-standards.md`+`docs/pipeline-dataflow.md` | 四类问题修正：(1)跨表冲突统一(光交箱/基站/机房/管孔重指,删配电站)；(2)图层名与FTTH域语义对齐(xlsx OBJET 证据:IMB=楼宇非基站、ZNRO=NRO片区非机房、BOITE=箱体、ZPM=SRO片区)；(3)STD-02措辞修正(ext_code字段为几何权威,第7位历史子类标识)；(4)未分类点回退独立码4101000(ext=0)。新增4101000/4305011两码。pipeline-dataflow 8位编码示例→7位 | ✅ 16码全有名/单规范名/ext↔几何一致;端到端映射率100% |
| 32 | 设计文档历史值对齐 | `docs/技术路线_方案 .md` | Table1(要素重分类对照表)后插入修订标注：原设计表保留为历史记录，附「历史值→现值对照表」(9行:道路/光缆段/Layer1/基站/光交箱/管道/机房/配电站)与结构性变更说明(PT/LN/PL→8层名)，指向 config/layer_mapping.csv 为准与 #31 | ✅ 历史编码(4401001/4102021/4202012)仅存于Table1,正文举例未动 |
| 33 | 标注空间关联模块 | `cad2gis/annotation_processor.py`+`cad2gis/pipeline.py` | 新增 AnnotationProcessor 四步法(classify_annotation 6类正则→CAPACITE/NB_ETAGES/MATERIAL/CODE/SPECIFICATION/ANNO_NAME；spatial_join STRtree近邻+距离过滤+空列表防护；apply_to_features 写 fixed_props 不覆盖语义已有值+TEXT_LABELS)。pipeline stage5 拆为 5a build / 5b write，插入 _stage3b_annotation 在 build 后 reproject 前(按源投影坐标系米)。原 semantic_mapper 的 annotations 参数从未消费问题修复 | ✅ 7类分类+spatial_join+apply+process 单测全绿；端到端标注 1个→1要素，TEXT_LABELS 由空→['基站设备']，映射率100%不回归 |
| 34 | 网络拓扑构建模块 | `cad2gis/topology_builder.py`+`pipeline.py`+`preprocessor.py` | 新增 TopologyBuilder 四步法(extract_endpoints 线端点提取→_cluster_points 并查集+STRtree 聚类去重→NODE编号→上下游关联+connected_edges回填)。输入 List[GISFeature] 线要素,用 shapely STRtree 不引入 scipy。pipeline 加 _stage5c_topology(reproject 前构建,tolerance 按源投影米)。**修复 stage4 reproject 漏转 gis_features bug**:原仅转 cleaned_primitives,而 gis_features.geometry 引用源坐标不可变对象未跟随,致输出声明WGS84实为源坐标(4547大数);preprocessor 抽出通用 reproject_geometries(任意带.geometry对象),stage4 改转 gis_features+network_nodes/edges | ✅ 5类单测全绿(端点/聚类/相连线段节点合并/空防护/串联);端到端坐标 500000,3000000→114.0,27.11(WGS84);2线→4节点2边;映射率100%不回归 |
| 35 | 主动学习闭环模块 | `cad2gis/active_learning.py` | 新增 ActiveLearner 三步法(select_active_samples 低置信/review_required 筛选+置信度升序;apply_human_feedback 人工确认→layer/text/geometry 规则建议+JSONL反馈日志;update_rules 增量回写 layer_mapping.csv/default_rules.json 去重)。默认 apply=False(dry_run)不破坏既有规则。离线工具不接入 pipeline.run()(pipeline 已统计 n_review) | ✅ 5节单测全绿(筛选升序/primitives补全/layer+text建议/dry_run/apply去重+写入/闭环);CSV source_layer+geometry_type 去重、JSON pattern 去重验证通过 |

### 关键决策记录

11. **面积阈值坐标系：reproject 推迟到语义映射之后**：rule_engine 的 `area_min=50` / `area>50` 与闭合线→面阈值均按"平方米"设计。原 pipeline 在 preprocess 末尾 reproject 到 WGS84 后再做语义映射，Polygon 面积变度²导致大面积地物 `geometry_pattern` 失配(映射率仅 90%)。修正：`preprocess` 增 `do_reproject` 开关(pipeline 传 False 保留源投影坐标系米)，新增 `pipeline._stage4_reproject` 在 semantic_map 之后、output 之前转换坐标。design_checker 仅用拓扑谓词(`contains`/`intersects`/`touches`，CRS 不变)与一处 `equals_exact(0.001)`(坐标重合判定，reproject 为双射不影响重合性)，在任一坐标系下均成立，故运行于目标坐标系(WGS84)不影响校验。
12. **standard_categories 两套编码体系并存**：YSDM 通信要素代码(41/42/43 前缀 → Point/Line/Polygon，ext=1/3/7) 与 encoding_mapping 的 GB/T 基础地理代码(ext=编码末位) 混用。`3101013 一般房屋` ext=3(GB/T 末位) 与 geometry=Polygon 在 YSDM 体系下看似矛盾，实为两套体系并存，忠实保留不强行改写。`standard_categories` 仅 `code`+`name` 被 `semantic_mapper._resolve_feature_name` 使用(避免 feature_type 退化为"未分类")，`ext_code`+`geometry` 供 `llm_engine` prompt schema 展示。
13. **编码体系复核（layer_mapping 语义映射）**：xlsx 无 YSDM/编码列（仅字段定义+校验规则），故"实际编码体系"= 项目设计的 YSDM 方案（`技术路线_方案.md`+STD-02），无外部发布标准可对照。复核发现四类问题并修正（见#31）：①跨表语义冲突（同一概念在三表编码不一）；②图层名与 FTTH 域语义失配（以 xlsx `OBJET:` 表头为权威证据，如 IMB=IMMEUBLE 楼宇却名为基站）；③STD-02"第7位=ExtCode"未被实际编码遵循（线码末位1/2、面码末位3/1，ext_code 实为独立字段）；④未分类点回退错占 4101011。三项用户决策：结构→修规范措辞（保留所有编码）；IMB/基站→4101011 改名"楼宇"+基站重指 4102011(SITE)；ZNRO/机房→拆分（4303013=机房/建筑物，ZNRO 新增 4305011 NRO片区）。新增 4101000(未分类点,ext=0 NO_DETAIL)、4305011(NRO片区)；删配电站（电力设施非通信域）。`技术路线_方案.md` 原设计（如机房→4303013、管道→4401001）为历史记录不改。
14. **标注关联独立阶段 + reproject 前执行**：annotation_processor 作为 _stage3b 独立阶段，在 GISFeature 构建(5a)后、坐标转换(层4)前执行——`annotation_max_distance=5.0` 按源投影坐标系米，与面积阈值同理需在 reproject 前比较。关联对象为 GISFeature（语义映射后），结构化值写 fixed_props 且**不覆盖语义已有值**（语义映射优先于标注推断）；CODE 仅当要素无值时写。原 semantic_mapper.map_all 接收 annotations 参数但从未消费（信息全丢），现修复。pipeline stage5 拆为 5a(build)/5b(write) 以让标注插在中间。
15. **拓扑构建 reproject 前执行 + 修复 gis_features 坐标 bug**：topology_tolerance=0.01 按源投影坐标系米设计(与 merge_tolerance 一致),故 _stage5c_topology 在 _stage4_reproject 前执行(决策#11/#14 同理)。节点/边几何随后由 stage4 转至目标坐标系。实现中发现并修复 stage4 原有 bug：build_gis_feature 用 `geometry=prim.geometry` 引用源坐标不可变几何对象,而 reproject 给 prim.geometry 赋新对象后 gis_features.geometry 仍指旧(源坐标)对象——输出声明 CRS84 实为 EPSG:4547 坐标(端到端核对:输出 500000,3000000 而非经纬度)。修正:preprocessor 抽出 reproject_geometries(泛型,接受 CADPrimitive/GISFeature/NetworkNode/NetworkEdge 任意带 .geometry 对象),reproject 委托它;stage4 改为转 gis_features+network_nodes/edges(cleaned_primitives 下游无人用不再转)。reproject 为双射,共点性不变,故拓扑聚类在源坐标系结果与目标坐标系一致。设计原型用 scipy KDTree 且 _cluster_points 未实现,改用 shapely STRtree(与 annotation_processor/design_checker 一致,不引入 scipy 依赖),并查集做距离聚类,每簇取质心为代表节点。
16. **主动学习闭环 + 安全回写**：active_learning 三步(select→feedback→update)实现"映射→低置信筛选→人工确认→回写规则"闭环(参照STD-15/30)。安全设计:update_rules 默认 apply=False(dry_run)仅返回统计,apply=True 才写文件;回写 layer_mapping.csv 用追加模式(source_layer+geometry_type 去重,已存在则跳过,不重写既有行),default_rules.json 读后追加 pattern 去重再写回;空 source_layer 的 layer 规则被跳过(无法做映射)。category_type 由几何推断(Point=thing/线面=stuff)。本模块为离线产品化工具,不接入 pipeline.run() 主路径(pipeline 已在 stage3 统计 n_review 待复核数);前端按需调 select 拉样本、feedback 提交、update 合并规则。

---

## 2026-07-19

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 20 | xlsx↔json 对比修正 | `config/layer_fields.json` | 区分两套必填口径：`required`(字段表Obligatoire列) vs `rule_required`(校验规则sheet4.x)；8层124字段加 rule_required；BOITE 4错位行+ZNRO COMMENT 标 source=xlsx_inferred；ZPM 加 _rule_note(REF_PM→REF_SRO 笔误)；_meta 补口径说明与法英类型映射 | ✅ 124字段与xlsx规则4.x 100%对齐 |
| 21 | 规则4字段检查修正 | `cad2gis/design_checker.py` | `_check_fields` 必填判定由 `required==O` 改为 `rule_required==O`(严格对齐xlsx规则4.x,不回退required)；新增 `FIELD_ALIASES_BY_LAYER` 实现ZPM REF_PM↔REF_SRO 双向兜底；空值判定改用 strip()；新增 `_has_value` 方法 | ✅ 5用例冒烟测试+CODE唯一性回归全绿 |
| 22 | 预处理层 | `cad2gis/preprocessor.py` | 8函数：precheck_quality(5类问题)/fix_geometries/fix_closed_polyline/create_hole_polygon/merge_broken_lines/remove_duplicates/reproject/preprocess。参照 STD-16/07/17 | ✅ 冒烟测试全绿(预检/闭合转面/带洞/去重/坐标转换/端到端) |
| 23 | 规则引擎 | `cad2gis/rule_engine.py` | 4路匹配(layer/xdata/text/geometry)+filter_condition解析+1:n过滤+n:1聚合。短路优先级:几何兜底放最后避免压过精确匹配。参照 STD-12/13/09 | ✅ 13用例全绿(精确/n:1/1:n过滤/几何fallback/文字优先/XData/优先级/filter) |
| 24 | GIS输出层 | `cad2gis/output_writer.py` | build_gis_feature(双层结构)+write_geojson/write_gpkg/write_gpkg_by_layer/write_output。固定字段+JSON兜底字段(CAD_XDATA/BLOCK_ATTRS/TEXT_LABELS)。参照 STD-18/10 | ✅ 三格式全绿(单/多图层GPKG、Shapefile) |
| 25 | LLM引擎 | `cad2gis/llm_engine.py` | build_prompt/call_llm(OpenAI兼容API)/parse_response/enhance。API不可用时优雅降级。参照 STD-15/10/02 | ✅ prompt构建+响应解析验证(mock LLM路径) |
| 26 | 双引擎融合 | `cad2gis/semantic_mapper.py` | apply_rule_engine/apply_llm_if_needed/fuse_results/map_all。规则优先+LLM补充+置信度综合(N₁∧N₂∧R)+BFR冲突消解。参照 STD-14/15/13/30 | ✅ 纯规则+mock LLM路径全绿(置信度阈值/触发/不触发/encoding优先级) |
| 27 | 总调度器+CLI | `cad2gis/pipeline.py`+`__main__.py` | 串联1→6层+命令行入口。修复原始layer→标准GIS图层分组映射。`python -m cad2gis.pipeline -i x.dxf -o x.geojson` 可运行 | ✅ 端到端跑通(10图元→10要素,映射率90%,85校验项) |
| 28 | design_checker 映射率修复 | `cad2gis/design_checker.py` | _build_report 映射率由 `total-字段检查项数` 改为 `standard_code非空图元数`(解耦字段缺失,修复负值bug) | ✅ 映射率0%~100%区间正常 |

### 关键决策记录

6. **`required` 与 `rule_required` 双口径分离**：xlsx 字段表的 Obligatoire 列(O/C/N)反映"字段定义层面必填性"，而校验规则 sheet 4.x 的"必填非空字段清单"口径更宽(含部分 required=C/N 的字段，如 BOITE.REF_NRO、PTECH.NB_BOITIERS、IMB.VILLE 等 20 个字段)。两者混用会导致 design_checker 既漏检(漏掉 required=C/N 但规则必填的字段)又误伤(required=O 但规则4未列的字段如 IMB.NOM_BATIMENT/QUARTIER)。修正：layer_fields.json 分别记录，design_checker 规则4严格用 rule_required。
7. **xlsx 错位行标注来源**：BOITE 的 TYPE_STRUCTURE/NB_LOGEMENT/NB_SPLICES/NB_FIBRE_UTIL 及 ZNRO.COMMENT 在 xlsx 原表列对齐错乱，json 已人工校正取值并标 `source: xlsx_inferred`，design_checker 对此类字段只做软告警。
8. **ZPM REF_PM/REF_SRO 笔误兼容**：xlsx 校验规则4.11原文把 REF_SRO 误写为 REF_PM(ZPM 别名 ZASRO，字段表无 REF_PM)。design_checker 加图层感知别名表，ZPM 层 REF_PM↔REF_SRO 双向兜底，任一非空即视为有值，避免对真实数据误报缺失。
9. **规则引擎短路优先级（几何兜底）**：RuleEngine.match 不取"R值最高"，而按 layer→xdata→text→geometry 短路返回首个命中。R值留给 semantic_mapper 的置信度综合阶段 (N₁×0.5+N₂×0.3)×R 使用。避免几何 fallback("未分类点" R=0.70)压过精确文字匹配(R=0.65)。R值降序仅在同层比较时成立。
10. **原始layer→标准GIS图层分组**：design_checker 按8标准层(IMB/SITE...)分组，但 GISFeature.layer 是原始CAD图层名。pipeline 用 layer_mapping.csv 的 gis_layer_type 列做原始层→标准层映射后分组，解决设计检查与原始图层名失配。

### 发现的 xlsx 原表缺陷（已全部兼容处理）

- **BOITE 列错位**：NB_LOGEMENT/NB_SPLICES/TYPE_STRUCTURE 整行残缺，NB_FIBRE_UTIL 行值左移(3/Saisie libre/O)
- **ZNRO 多1列**：COMMENT 行整体右移错位，type/length 落到错误列
- **ZPM 笔误**：规则4.11 必填字段写 REF_PM，实为 REF_SRO
- **IMB 规则4笔误**：原文 CODE_VOIE 在字段表不存在(应为 NOM_VOIE)，备注已说明"图层中不存在的字段名"

### 已知待优化项（不阻塞，记录备改）

- ✅ **[已修复 2026-07-20] 面积阈值坐标系失配**：见 #30。geometry_patterns 的 area_min=50 原在 reproject 到 WGS84 后比较致度²失效，现 reproject 推迟到 semantic_map 之后。
- ✅ **[已修复 2026-07-20] 闭合线→面 + reproject 顺序**：见 #30。转面阈值与下游面积比较均在源投影坐标系(米)下执行。
- ✅ **[已修复 2026-07-20] standard_categories 未补全**：见 #29。已扩展到 14 条全覆盖。
- ✅ **[已修复 2026-07-20] layer_mapping 语义映射与编码体系复核**：见 #31。IMB→4101011 改名"楼宇"、ZNRO→4305011 NRO片区、跨表冲突统一、STD-02 措辞修正。
- **IMB 层映射仅覆盖 Point（已知特性）**：layer_mapping 的 IMB 行 geometry_type=Point → 4101011 楼宇；IMB 作为建筑轮廓 Polygon 时不匹配该行，走 geometry_pattern 回退 → 4303013 机房/建筑物（per 决策#13，4303013 为建筑面码）。若实际 IMB 数据以 Polygon 为主且需在 IMB 层级高置信识别（R=0.95 而非回退 R=0.70），可补 `IMB,Polygon,4303013` 行；当前不补以避免 IMB Point/Polygon 同名分裂（Point→楼宇、Polygon→机房）。

---

## 2026-07-16

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 17 | 开源插件归档 | `docs/references/` | cad_to_gis_convert/ 和 lib/cad_to_gis_convert/ 两份副本合并为一份，移至 docs/references/ | 目录结构验证 |
| 18 | 开源插件文档 | `docs/references/README.md` | 完整说明：架构、与本项目关系、冲突分析、可参考算法、使用方式 | 已评审 |
| 19 | 项目引用更新 | README.md, architecture.md, development-roadmap.md | 所有 lib/ 引用更新为 docs/references/ | 已验证 |

### 关键决策记录

5. **开源插件代码归档至 docs/references/**：两份副本完全相同，保留一份作为参考实现。lib/ 目录已清空。项目完全解耦，不依赖开源插件任何代码。

---

## 2026-07-15

### 已完成

| # | 模块 | 文件 | 说明 | 验证 |
|---|------|------|------|------|
| 1 | 开发参照标准 | `docs/development-standards.md` | 26条[STD-XX]标准，每条含学术来源+[WHY-XX]理由 | 已评审 |
| 2 | 数据模型 | `cad2gis/models.py` | ExtCode、CADPrimitive、SemanticResult、GISFeature、ConfidenceFramework、ErrorAnalysis等全部数据类 | ✅ 单元验证通过 |
| 3 | 自定义异常 | `cad2gis/exceptions.py` | 4层继承10个异常类 | ✅ import验证 |
| 4 | 工具函数 | `cad2gis/utils.py` | 方向角转换、XData解析、图层名清洗 | ✅ 方向角转换验证通过 |
| 5 | 配置加载 | `cad2gis/config.py` | YAML/CSV/JSON加载、AppConfig类 | ✅ 映射表加载验证通过 |
| 6 | 流水线上下文 | `cad2gis/context.py` | PipelineContext跨模块状态传递 | ✅ summary验证通过 |
| 7 | 输入解析 | `cad2gis/input_parser.py` | DXF解析主入口、4路几何路由、INSERT位置重采集、闭合保守处理、方向角提取、XData解析 | ⚠️ 需真实DXF验证 |
| 8 | 配置骨架 | `config/default_config.yaml` | 全局参数 | 已创建 |
| 9 | 映射表初版 | `config/layer_mapping.csv` | 10条示例规则 | 已创建，需补全 |
| 10 | 编码映射初版 | `config/encoding_mapping.csv` | 4条示例规则 | 已创建，需补全 |
| 11 | 规则集初版 | `config/default_rules.json` | 文字模式+几何模式规则 | 已创建 |
| 12 | LLM Prompt | `config/llm_prompts.yaml` | 分类prompt模板 | 已创建 |
| 13 | 架构文档 | `docs/architecture.md` | 技术架构完整记录 | 已更新 |
| 14 | 开发路线图v2 | `docs/development-roadmap.md` | 核心变化：不复用开源插件解析逻辑 | 已更新 |
| 15 | 虚拟环境 | `.venv/` | Python 3.12.6 + 核心依赖安装 | ✅ 验证通过 |
| 16 | IDE配置 | `.idea/` | PyCharm解释器指向.venv | 已配置 |

### 关键决策记录

1. **不复用开源插件的`precise_convert()`**：它不暴露Handle/XData/方向角，INSERT展开逻辑与本方案冲突
2. **input_parser.py用ezdxf从头实现**：开源插件仅提供DWG→DXF转换
3. **output_writer计划用GeoPandas直写**：保证双层结构不被开源插件的字段清洗逻辑破坏
4. **DWG→DXF转换完全解耦**：`cad2gis/dwg_converter.py`独立实现，不再调用lib/的dwg_support.py

---

## 2026-07-15 /

### 已完成

- 项目目录结构梳理
- README.md理解（6层流水线架构设计）
- 开源插件代码阅读（cad_to_gis_convert v1.4.0）
- 项目现状评估：核心代码全部为空，开源插件已完成
---

## #65 修复 merge_broken_lines 几何张冠李戴（2026-08-09）

**Bug**：`merge_broken_lines` 使用 `unary_union` + `linemerge` 合并同层线段后，按数组索引将合并结果回写原 handle（`merged[i] → lines[i]`）。但 `linemerge` 不保证输出顺序与输入一致，导致 handle A 拿到 handle B 合并后的几何，handle B 拿到 handle C 的几何……大规模错位。实测 AGA MICRO CABLE 48FO 层 56 条线中 29 条（52%）错位，最远离谱 1458m。

**修复**：将回写逻辑从索引匹配改为空间匹配。对每条原始线计算其顶点到每个合并结果的最大距离，选距离最小的作为正确归属（`original → merged` 方向，避免贪心级联错位）。距离 < 1m 判定为匹配，超阈值的原始线视为被合并进更大的线（丢弃），未匹配的合并结果新建 `_m` 溯源 handle。

**效果**：AGA 实测 37 个 DXF↔GPKG 公共 handle 全部匹配（距离 <5m），修复前无一匹配。检测 + 修复到验证共 ~2h。

**影响**：输出要素数 426→400（-26，旧代码重复计算错位实体）。417 passed 零回归。

Co-Authored-By: Claude <noreply@anthropic.com>

## #71 老分支结构吸收、文字证据审计与印尼迁移验证（2026-08-09）

## #72 输出目录收敛与指标口径统一（2026-08-09）

- 将最新 AGA semantic v3 和 Indonesia profile v6 提升到 `data/output/final/AGA/`、`data/output/final/Gorontalo/`。
- 将旧 `validation_*`、重复报告和旧最终输出移至 `data/archive/output_cleanup_20260809/`，保留可恢复历史；增加 `.gitignore` 规则，避免验证产物再次污染输出顶层。
- 文档统一声明：100% 是已确认业务对象的自动接受率，不是整个 CAD 的真实正确率；下一步必须用人工 ground truth 建立对象级正确率、召回率和混淆矩阵。
- 新增 `docs/progress/OUTPUT_CLEANUP_20260809.md`，记录目录清单、当前权威结果、重大意义和后续 P0/P1/P2 计划。

审阅 `D:\Avid\CAD2GIS\CAD2GIS-Fusion-legend-recognition`：吸收其”独立文字/块属性证据 + 空间关联”的组织思想，确认当前分支已有 `CAD_TEXT`/`CAD_LAYOUT`，没有整套引入旧分支规则。`report_writer.py` 增加 `text_inventory`，明确记录 TEXT/MTEXT、非空文字、CAD_TEXT 保留数和 POINT 锚点语义；13 个报告测试通过。

真实迁移验证：印尼 DWG 由 AutoCAD `accoreconsole.exe` 转换，解析 5354 个图元和 1364 个文字标注，输出 8268 条记录；映射率 6762/6904=97.94%，严格自动接受率 4060/6904=58.81%，健康 0.730；1364 个文字全部写入 `CAD_TEXT.TEXT_CONTENT`。摩洛哥 AGA 同步重跑后保持 173/173 严格自动接受，506/506 文字保留。

---

## #73 重大发现：CAD 图纸分物理平面图与原理图两个区域（2026-08-11）

**发现**：AGA 一张 CAD 图纸内同时包含**上半截物理平面图**（实物光缆/电杆/箱体，有真实坐标，269 图元）和**下半截原理图**（ODF 端子接线图 + 图例 + 说明文字，270 图元）。Y 坐标中位数自动分界检测实测 Y=3706434。

**影响**：原理图区 0 层 LINE/POLYGON 无图层语义 → `geometry_pattern` 兜底 → 误判为 CABLE/机房。校对 3.0 CSV 中 IS_CORRECT=2 的全部 0 层图元（36 线 + 7 面）均来自原理图区。

**关键认识**：原理图区的点线面**具体尺寸和坐标不重要**，只有**拓扑连接关系**有价值——哪个 ODF 端口连到哪个 FDT/FAT，分光器级联关系是什么。SCHEMATIC_LINK 图层应优先记录 `RELATION_TYPE`、`FROM_DEVICE`、`TO_DEVICE` 等连接属性，而非精确几何。

**当前覆盖**：队友 `preprocessor.py` 只处理"连着 ODF 框的 BOM 层线"→ INTERNAL_SCHEMATIC → SCHEMATIC_LINK（仅 9 条），未做通用空间分区。

**已做**：
- ISSUES.md 新增 🆕 记录 + 详细方案 `docs/archive/plans/空间分区_物理图原理图分离方案.md`
- 主流水线已接入 Y 坐标、版面结构和证据密度联合分区，非物理区仅参与语义辅助，不生成业务几何

**待做**（方案 3.25 天）：
1. preprocessor 加通用 Y 分界检测 + `SCHEMATIC_ZONE`/`LEGEND_SYMBOL` 标记
2. semantic_mapper 新增 SCHEMATIC_ZONE → SCHEMATIC_LINK/CAD_LAYOUT 路由
3. rule_engine 白名单同步扩展
4. 单测 + AGA 端到端验证 + diff 对比

Co-Authored-By: Claude <noreply@anthropic.com>

---

## #74 抽检4.0 + 评估框架 + 知识文档建设（2026-08-12）

**抽检4.0**：空间分区采样（`--physical-ratio 0.8`）生成 59 条，物理区 40 + 原理图区 19。预标 49 条 IS_CORRECT=1 + 10 条 IS_CORRECT=2。10 条不确定项集中在原理图区（5 MICRO CABLE 线 + 4 PBO 箱体 + 1 merge 残留）。产物：`data/output/inspection/v4/校对4.0.csv` + 待确认子集。

**知识文档**（`docs/captain/features/`）：
- `通信基建拓扑关系说明.md` 新增 §零「CAD 图纸功能区划分」——物理平面图/原理图/图例区/说明文字四大区域的判断标准与 GIS 处理策略
- `图例信息价值与再利用方案.md` ——图例不是垃圾，是设计师亲手写的分类答案。三层价值：空间排除→语义验证→属性补全（材料表→GIS 字段）。符号指纹工作流
- `转换质量评估框架.md` ——回答队友"正确率机制咋建立"。为什么做不了 F1（赛题约束非能力缺陷）+ 三项替代方案（抽检正确率/图层分布对照/设计检查通过率）+ 答辩标准表述

**队友 main 分支**：声称"严格按八大类区分，最可观的一版"。尚未拉取验证。

Co-Authored-By: Claude <noreply@anthropic.com>

---

## #75 校对4.0.1 人工复核 + v4 正确率基线（2026-08-14）

**抽检闭环**：`校对4.0.1.xlsx` 人工复核完成（黄=二次修改、灰=一次校对标1确认）。59 条全标注：46 定论全对 + 13 不确定 + 0 错 → 正确率 **46/46 = 100%**（95% CI 92.3%~100%）。分层：光缆 18/18、功能连接 9/9、箱体 19/19。

**关键发现**：13 条不确定（22%）全在原理区/图例——物理实体复用 6 + 纯逻辑示意 4 + 图例残留 2 + 文字几何误识别 1，物理区零错零不确定。印证并修正「空间分区一刀切」：原理区混着物理实体复用，纯按 Y 分界分不干净，须按「图元带不带物理属性」分（见 ISSUES 08-11 重大发现条目 + 校对4.0.1 复核修正）。

产物：`data/output/inspection/v4/校对4.0.1.csv` + `校对4.0.1_accuracy.json`。

Co-Authored-By: Claude <noreply@anthropic.com>

---

## #76 fix: ODF code_prefix 规则目标码 4103011→4303013（2026-08-14）

**问题**：develop 分支重跑 AGA 时，7 个 ODF 面（ODF01–ODF07）被错分为「箱体」（4103011），机房层空、`validation_errors` 从 3078 涨到 3218。根因是 `config/default_rules.json` 里 `code_prefix "ODF"` 规则目标码写错——ODF=光配线架，应进机房（4303013），不是箱体。该规则 `ext_code=7`（Polygon）挂在箱体（Point，ext_code=1）上，暴露复制粘贴漏改。

**修复**：`"ODF"` 前缀 `target_code` 4103011→4303013、`target_name`→"ODF/配线架"。6 路匹配短路优先级 code_prefix(0.85) > text(0.65)，此前 ODF 面拿 `instance_code="ODF01"` 撞上错规则，正确的 `text_pattern "ODF→4303013"` 被短路。

**验证**：重跑 AGA，机房 7/7 恢复、箱体 102→95、`validation_errors` 3218→3078，与 08-11 canonical 对齐；`pytest tests/ -q` 435 passed 零回归。

Co-Authored-By: Claude <noreply@anthropic.com>

---

## #77 更新 9 人团队配置与协作分工（2026-08-15）

- 明确现行团队为 **1 名队长 + 1 名技术负责人 + 2 名算法与开发 + 3 名 GIS 与数据 + 2 名移动人员**，合计 9 人。
- 新增 `docs/团队配置与协作分工.md`，统一记录职责边界、决策责任链、标准任务流程、移动人员调度规则以及代码/数据/文档协作门禁。
- README 与 HANDOFF 增加团队配置入口，明确归档的早期“6人3组”方案已经失效。
- 只更新组织与协作文档，不改变代码、规则、指标或正式数据产物。

---

## #78 电杆/吊线移出业务层——GIS 组长二次校对（2026-08-20）

**问题**：GIS 组长对印尼锁定样本二次校对发现——① 电杆（EXISTING/NEW POLE，167 个）被识别为技术点（4104011），但杆体无光纤无熔接分光器件，仅光设备经 SUPPORT_POLE 挂载；② sling wire 吊线（25 个）被识别为管道（4204011），但无光纤无管孔，属架空支撑附属构件，不参与 ORIGINE/EXTREMITE 拓扑。

**根因**：① `config/default_rules.json` 的 `layer_keyword_rules` 含 `"POLE"→4104011` 子串规则，把 "EXISTING POLE"/"NEW POLE" 图层误判技术点；② `config/default_config.yaml` 印尼 profile 的 `confirmed_layer_rules` 含 `"SLING WIRE"→4204011`，把吊线误判管道。

**修复**：删除 POLE keyword 规则 + SLING WIRE profile 规则。二者落到几何兜底「未分类点(4101000)/未分类线(4202012)」进复核队列，不再进八大业务层。同步修正 `tests/test_layer3_rule_engine.py::test_layer_keyword_rules_loaded`（POLE 断言由 `in` 改为 `not in`）。

**验证**：印尼 recover.dwg 重跑——PTECH 167→0、INFRASTRUCTURE 25(SLING)→9(纯承载设施)、复核队列 192=167+25 精确吻合；`pytest tests/ -q` 458 passed 零回归。**最终成品 `data/output/final/Indonesia` 待按正式参数重跑。**

Co-Authored-By: Claude <noreply@anthropic.com>

---

## #79 摩洛哥 ZPM 改由四条线四边形组装业务区域（2026-08-20）

**问题**：GIS 组长二次校对指出，摩洛哥 ZPM/ZNRO 原先用图框/图例框（BOEDER）推断——含图例框 vs 含图纸框不宜直接当服务区。最终图纸已无图例部分，仅剩物理区实体，真正业务边界是 "outline" 层四条线（10071200/10071201/100711FF/100711FE）围成的闭合四边形。

**根因**：`derive_service_zones` 只从显式语义（ZPM/ZNRO 图层）或 boundary_candidates（BOEDER/BORDER 框架）恢复服务区；"outline" 层的 LINE 实体是松散的开放线段，非闭合面，旧的 `polygon_of` 无法使用。

**修复**：`cad2gis/network_postprocessor.py` 新增 `_business_anchor_points`（收集 IMB/SITE/BOITE/PTECH/分光箱 质心作锚点）与 `_assemble_boundary_polygon`（`unary_union`+`polygonize` 组装闭合面，锚点覆盖数优先选面，无锚点时退化为最大面）；`derive_service_zones` 增 `boundary_layer` 参数，命中后产出 ZPM（`LABEL_SOURCE=PHYSICAL_BOUNDARY_QUADRILATERAL`、`SEMANTIC_STATUS=SOURCE_CONFIRMED`），ZNRO 置空并抑制框架推断。`config/default_config.yaml` 增 `service_boundary_layer: "outline"`；`pipeline.py` 透传该参数。统计块 `method`/`status` 同步反映物理边界命中。

**验证**：新增 2 单测（四边形→ZPM + 无锚点退化最大面）；AGA recover.dxf 重跑 ZPM=1/ZNRO=0/`physical_boundary=true`/`method=PHYSICAL_BOUNDARY_QUADRILATERAL`/`status=source_confirmed`，复核队列 0；`pytest tests/ -q` 460 passed 零回归。

Co-Authored-By: Claude <noreply@anthropic.com>
