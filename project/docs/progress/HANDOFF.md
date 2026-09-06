# 当前开发交接

> 状态日期：2026-09-06。本文替代旧 v4/v6、173/173、253/253、277/959 要素和旧 tests 口径。

## 2026-09-06 GIS 复核版本决定

- 当前正式图层/字段/拓扑/QGIS 复核锁定 DEV-A `1768c5e`：Morocco 125、Indonesia 981；集成锚点为 `41faa03`，指定交付校验通过。
- 智能设计输入继续使用 `aga-v31-provisional` 的 124 要素 PROVISIONAL 包。当前 Morocco 125 正式包不得静默替换；`e162c44` / 963 和 final99 仅作历史差异/审计。
- Indonesia 权威 DXF/完整源图层导出仍缺，109/111 未关闭。两个正式 manifest 的 converter/rule/profile 自描述元数据仍不完整，暂以提交和配置 SHA-256 锁定。
- 详细文件指纹、版本差异、GIS 计划修正和任务顺序见 [GIS 复核基线与前置资料清单](../gis/20260906_GIS复核基线与前置资料清单.md)。

## 智能设计分支补充（2026-09-05—09-06）

本轮仅向四条 `codex/feat-design-*` 任务分支集成，不推送 `develop/0-basic-environment`。智能设计技术能力已与 DEV-A `1768c5e` 前向合并；下文转换底座 Git 状态保留为 DEV-A 原交接记录。

本组已接收 DEV-A `1768c5e`，保留其证据化拓扑、能力组合转换和动态标签演进，同时保留本地候选审核、独立版本化候选包及人工/辅助配对指标。原 AGA v31 字段规则单独冻结，活动设计输入仍为 124 要素、ZNRO=0、PROVISIONAL；当前 Morocco 125 要素正式转换包不能静默替换它。QGIS 接入和本轮最终门禁见 [第四次集成复核](./智能设计阶段一TL第四次集成复核_20260904.md)，用户可见说明见 [本周成果](./本周用户可见成果概述_20260904.md)。

本次续行增加只读候选验收命令及可搬移的离线合成审核演示。内部一致 `ok=true` 不等于所有候选可接受，更不是 GIS 签字；严格检查使用 `--require-acceptable`。演示提供 A/B 两方案和相对空间样本，来源为手写 `SYNTHETIC_TEST`，始终 `NOT_PUBLISHED`。独立评审、最终门禁与本地产物位置见 [第五次集成复核](./智能设计阶段一TL第五次集成复核_20260905.md)，接收方按 [离线演示操作手册](../competition/智能设计演示操作手册.md) 构建、搬移、自检和启动 QGIS。它们仅完成 Task16/18 的组内技术子集，不表示真实全链路已完成。

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_design_delivery.py '<候选包目录>'
# 父目录须已存在，输出目录必须全新且不能位于 final。
python -B project/scripts/build_design_demo.py --output '<新演示目录>'
```

真实候选链/约束重校验、GIS 输入及事实签署、真实配对基线和 CAP 阶段验收仍待外组交接；审核技术能力不等于正式发布。现有 Morocco 转换报告与最终包的检查口径仍需 DEV-A/TL/GIS 联合确认，不能用机器门禁替代业务签字。

## 2026-09-06 CABLE 推断值审计标记（已发布 final）

- QGZ 读取 Shapefile，无法直接显示 GPKG 的 `FIELD_EVIDENCE_JSON`。现在最终收敛会按 CABLE 的实际证据等级判断，不再依赖某个旧规则名前缀；存在低置信规则推断/项目默认时，在 COMMENT 保留 `INFERRED_DEFAULTS=REVIEWABLE`。
- 标记不超过 Shapefile 254字符约束，不覆盖已有工程供应方和产品说明；完整来源、规则、置信度仍只在 GPKG/JSON 账本保存。
- 从原 DWG 重建并发布：Morocco 25/25 CABLE COMMENT 长度188，Indonesia 43/43长度214，均可在QGIS完整看到。相对归档 `20260906_before_reviewable_comment_fix_52dc46a/`，两国对象数、全部几何和除 COMMENT 外标准业务字段变化均为0。

## 2026-09-06 跨图纸字段后置收敛（已发布 final）

- 已新增统一的最终字段收敛层，执行位置在拓扑重组、多维分类和严格证据迁移之后。相同证据在 Morocco、Indonesia 或未来新图上走同一规则，不再要求某个国家 profile 重复声明同一字段默认。
- CABLE 的严格字段仍保持强门禁；只有光缆容量具备严格证据、为正数且能被12整除时，才以低置信、可覆写的 `PROFILE_DEFAULT` 写 `MODULO=12`，随后推导束管数。规划状态同时推导 `TYPE_PROP=CONSTRUCTION`；源值和人工裁决始终优先。
- 晚生成的 INFRASTRUCTURE 现在按正式 CODE、声明 CRS 和唯一承载光缆关系补齐 `NOM/LONGUEUR/TYPE_LOG`。无唯一角色、无 CRS 或有人工值时不强填；`TYPE/COMPOSITION/MODE_POSE` 仍需各自证据。
- Morocco 实际新增：25/25 CABLE 的 `MODULO/TUBE_COUNT/TYPE_PROP`，34/34 INF 的 `NOM/LONGUEUR/TYPE_LOG`。48芯为4管，144芯为12管。Indonesia 的43/43 CABLE、41/41 INF维持上一版完整结果，18条48芯仍为4管，未发生回退。
- 两国从原 DWG 重建到 `staging/cross_drawing_field_convergence_20260906/` 后，锁定严格字段、规范化几何和 QGIS 语义指纹均 `ok=true`；候选目录与发布后 final 均通过完整交付校验。全量测试为 `831 passed、63 warnings`。
- 覆盖前双国各68个文件已逐文件校验并归档到 `data/archive/final_snapshots/20260906_before_cross_drawing_field_convergence_0717823/`；当前两个 manifest 均为 `PUBLISHED`。锁定语义指纹完全一致，因此继续沿用历史基线，不伪造一个内容相同的新基线版本。当前尚未远程推送。

## 2026-09-06 能力组合转换器（已发布 final）

- 主流水线现先检测图纸具备的原子能力，再按依赖组合执行，不再选择一条“摩洛哥路线”或“印尼路线”。未知图纸证据完整即可复用对应算法；证据不足时只跳过相关能力并保留复核信息。
- 两张已验证图启用新旧策略硬核对：Indonesia 计划与旧逻辑均为 `homepass_fat_area`，Morocco 均为 `terminal_pbo_building`。任何不一致会在发布前中止。
- 已从两份原始 DWG 重建到 `project/data/output/staging/capability_composition_20260906/`。锁定基线比较结果为双国 `ok=true`：Indonesia 981、Morocco 125 的八层数量、严格字段、规范化几何和 QGIS 图例/标签/比例尺语义均无变化，两个 QGIS 工程均 0 invalid layer。
- 新增 `conversion_manifest.json` 契约 `1.0`，记录源文件摘要、CRS、八层数量、能力、策略、产物、未解析数量和 `STAGING/VALIDATED/PUBLISHED/REJECTED` 状态。HTTP 返回只增加字段，不移除旧字段，队友可据此适配插件/网站。
- 当前全量测试 `821 passed、63 warnings`；验证通过的双国 staging 已整体发布到 `final/Indonesia` 与 `final/Morocco`，manifest 状态为 `PUBLISHED`。覆盖前旧包分别完整归档至 `data/archive/final_snapshots/20260906_before_capability_composition_44e7626_Indonesia/`（67 文件）与 `20260906_before_capability_composition_44e7626_Morocco/`（69 文件）；发布后锁定字段、规范化几何和 QGIS 语义指纹仍为双国 `ok=true`。暂不远程推送。

## 2026-09-06 双 FDT 服务树拆区与区域引用传播

- Indonesia 原单一父 ZPM 已按正式拓扑拆为 `FDT-01`、`FDT-02` 两个子区。归属先由 CABLE/BOITE/IMB/PTECH/INF 的唯一服务关系确定，空间边界随后在父区内构造；不按左右位置或最近点先猜归属。
- 子区 `CODE/REF_SRO/REF_PM` 分别等于实际 FDT CODE，`REF_NRO=NRO-IDN-GOR`、`REF_PLAQUE=IDN-GOR`。`NB_PRISES` 分别为 477、202；两区无重叠，并集严格等于上级 ZNRO/原父边界。
- 区域引用已沿图关系传播至八层：SITE、BOITE、CABLE 的 NRO/板块引用，BOITE/CABLE 的 PM 引用，以及 IMB/PTECH/INFRASTRUCTURE 的板块引用均按唯一根回填；冲突不覆盖人工值、不强行选择。
- Morocco 使用同一通用模块；由于仅有一个可证实 SITE 服务根，保持 1 个 ZPM，不发生无意义拆分，但相关引用同步补齐。
- 设计检查器现将 `FDT/SRO/PM` 统一视为服务根，并将 `FAT/PBO` 统一视为末端服务角色；FAT 端口容量不再错误地与上联光纤芯数做总量比较。
- 已从两份原始 DWG 重建并发布 final：Indonesia 981、Morocco 125，设计检查均 0 错误；Indonesia 字段证据 0 invalid，Morocco 仅保留既有 BPE05/BPE07 两条 `CABLE_AMONT` 缺证据。正式交付验证、双 QGIS 图例重载和全量 `783 passed、63 warnings` 通过。
- 覆盖前快照已验证并保存为 `20260906_010210_before_fdt_zone_split_9464bf6_Morocco/`（69 文件）和 `20260906_010210_before_fdt_zone_split_9464bf6_Indonesia/`（67 文件）。新 staging 每国 67 文件均与 final 哈希一致；Morocco 原有两个历史额外文件未删除。当前未 commit/push。

## 2026-09-05 标准字段与区域身份双国发布

- IMB 合计户数统一为赛方 `NB_LOC_TOT`；字段来源登记恢复 `COMPLEMENT_NUM/CODE_VOIE/NUM_GESTIONNAIRE/NB_ETAGE/COL_MONTANTE/SOUS_SOL_COMMUN`，不再因内部别名导致有证据却无法回填。
- 新增通用、能力配置驱动的区域身份推断：项目画像审核 CODE 语法和 NRO 模板，引擎只在关系唯一时绑定实际 PM/SITE。Morocco ZPM/ZNRO 使用 `REF_PLAQUE=AGA-ALB`、`REF_NRO=UNF-NRO-AGA-ALB`，ZPM `REF_PM=AGA-ALB-TR2`；Indonesia 后续已于 2026-09-06 按两个 FDT 服务树拆区并解析 `REF_SRO/REF_PM`，不再沿用“单父区二选一”的旧状态。
- 主流水线不再用 `profile == indonesia` 一类国家名判断控制密集路由、FAT/PTECH 共点和候选输出，改由 semantic profile 声明能力。新图若呈现相同证据结构，可复用同一算法；没有能力授权时保持保守路径。
- 从原始 DWG 同轮重建 Morocco 125 / Indonesia 980 个要素。相对覆盖前 final，两国各层数量、全部几何以及 CABLE `CODE/NOM/ORIGINE/EXTREMITE/TYPE_CABLE/CAPACITE/LONGUEUR` 均零变化。Indonesia 682 个 IMB 的 `NB_LOC_TOT=1`；679 个数字门牌有正式 CODE，3 个具名学校继续只保留候选码。
- 验收：775 passed、63 warnings；`validate_current_deliveries.py` 与 QGIS 双项目计数图例校验通过。覆盖前旧包已逐文件 SHA-256 验证后归档到 `20260905_174725_before_canonical_zone_identity_Morocco_9464bf6/`（69 文件）和 `20260905_174725_before_canonical_zone_identity_Indonesia_9464bf6/`（67 文件）；发布的标准 67 文件/包与 staging 哈希一致。未删除 Morocco 的两个历史额外文件，未 commit/push。

## 2026-09-05 分级证据软字段正式发布

- 新增通用 `evidence_inference_enrichment`：只执行图纸 profile 明确批准的地址层级、规划属性、源图层参数、块属性、精确共点和唯一服务关系规则。GPT/人工用于规则发现与审核；正式转换不调用 GPT 生成这些值，所有结果进入 `FIELD_EVIDENCE_JSON`，冲突和缺证据仍停止。
- Indonesia 正式包仍为 980 要素，八层数量、全部几何、CABLE `CODE/ORIGINE/EXTREMITE/TYPE_CABLE/CAPACITE` 与上一版逐项一致。新增/补齐：892 个 `VILLE`、43 个 CABLE `TYPE_PROP=CONSTRUCTION`、118 个新杆高度 7、167 个 PTECH `NATURE=AUTRE/TYPE_APPUI=S`、682 个 IMB 行政/客户/户数/接入字段、43 个 BOITE 通用 `REF_BPE`、2 个 SITE 产品/共杆字段，以及 ZPM 679、ZNRO 682 个服务数。SITE 与 `APPUI` 精确共点时，支撑证据按 SITE 官方安装方式枚举写为 `MODE_POSE=AERIEN`，不混写物理支撑类型。
- 43 个 BOITE 的 `NB_LOGEMENT/NB_FIBRE_UTIL` 均已完成；3 个含学校区域按数字门牌计住宅，具名学校只增加占用纤芯。严格空值仍保留：CABLE 直径、49 根 Existing 杆高度、全部杆额定荷载、盒内最大盘纤盒数及权威网络引用。
- 验收：768 passed、63 warnings；正式双国交付验证和 QGIS 双项目图例重载通过；Indonesia 字段证据门禁 0 invalid。Shapefile 的 COMMENT 仍受 254 字符限制，完整证据以 GPKG/JSON 为准。
- 覆盖前旧 Indonesia 已归档到 `data/archive/final_snapshots/20260905_before_soft_field_inference_9464bf6_Indonesia/`（67 文件）。发布时两个无窗口 QGIS 残留进程锁住 16 个 SHP/DBF；旧文件先补齐归档，再发布 67 文件，并与 staging 逐文件 SHA-256 一致。SITE 值域收口前版本又完整归档到 `data/archive/final_snapshots/20260905_before_site_mode_domain_fix_Indonesia/`（67 文件）。

## 2026-09-04 本轮验收与正式包

已在当前分支实现并更新两套 final，未 commit/push。完整方案和边界见 [通用字段补全与地址工具](../gis/20260904_通用字段补全与地址工具.md)，执行记录见 [实施计划](../superpowers/plans/2026-09-04-shared-field-enrichment.md)。用户要求停止子智能体后，后续工作全部由主智能体完成。

- **Indonesia**：43个 BOITE 的 CABLE_AMONT、REF_PM、TYPE_STRUCTURE 完整；40个有完整户级集合的 NB_LOGEMENT/NB_FIBRE_UTIL 已填，3个包含学校的服务区仍空。43条 CABLE 的 CODE_INFRA、MODE_POSE、FABRIQUANT、TYPE_FIBRE、通用 REF_PRODUIT 已填，DIAMETRE 无适配规格仍空。41条 INF 均为有原图/载体支持的 AERIEN，25条吊线 COMPOSITION=SLING WIRE，其余管孔结构不猜。43个 BOITE 地址和96218项目邮编来自原DWG；VILLE不把省/县强当城市。
- **Morocco**：城市Agadir由原DWG行政标题提取，46个 BOITE 的粗略 ADRESSSE/VILLE 已填，邮编仍空。25条 CABLE 主载体完整；默认厂商/单模类型已填，实际直径及缺少敷设证据的 MODE_POSE 不猜。44/46个 BOITE 入缆引用可核验，原有46个引用值均保留；BPE05/BPE07仍缺充分证据。REF_PM没有确证项目引用仍空，楼栋点不计作住户。
- **STATUT 同步**：Morocco125个正式对象均 EN PROJET；Indonesia49个源 Existing 电杆 DEPLOYE，其余931个 EN PROJET。明确施工中才用 EN COURS DE DEPLOIEMENT；默认不覆写源/人工状态。
- **验收**：763 passed、63 warnings；两套结构回归、QGIS重载/计数图例、GPKG integrity_check 通过。125/980数量、严格字段和逐对象几何与旧final完全一致。新字段证据门禁为Indonesia0 invalid、Morocco2条上述历史BOITE引用；不能沿用旧文档“所有字段0 invalid”概括本轮。
- **归档**：`data/archive/final_snapshots/20260904_1632_before_shared_fields_Morocco_9464bf6/`（69文件）和 `20260904_1632_before_shared_fields_Indonesia_9464bf6/`（67文件），逐文件SHA256已核验。发布的67文件/包与staging逐文件一致，未删除旧有额外文件。未强关QGIS。
- **外部查询**：Google/OSM工具已提供，默认离线，真实GPKG测试只用隔离副本及虚构测试响应，未查询外网、未把测试值写入final；不能宣称实际邮编查询精度。

余项：两条历史入缆证据、3个学校服务区户数、精确器材规格、现场/在线地址核验、交互式智能设计联动UI。新图泛化仍需独立样本，不把两幅回归图当通用准确率。

## 已完成

- 核心系统保持通用模块 + 语义 profile 架构，没有为两张图纸复制专用流水线。
- 项目参与方由系统从 DWG 标题栏、纸空间块及 OLE/Logo 可搜索回退文字自动抽取，不依赖用户口头指定。角色采用项目级默认＋对象级覆盖：运营方低等级填写适用资产 `PROPRIETAIRE/GESTIONNAIRE`，对象自有运营方证据优先；FiberHome 等工程/供应单位写入 `COMMENT` 标记，并在 `FIELD_EVIDENCE_JSON` 的独立 `PROJECT_ENGINEERING_SUPPLIER` 项中保留来源与置信度，不覆盖原 COMMENT 证据。
- 2026-09-03 两套正式包均已按 DWG 自动参与方规则重建。Morocco 仍为 125 要素，自动得到 `INWI + FiberHome`，106 个适用资产填产权/管理方、125 个要素保留供应方证据；Indonesia 仍为 980 要素，自动得到 `PT Eka Mas Republik (MyRepublic) + PT FiberHome Technologies Indonesia`，296 个适用资产填产权/管理方、980 个要素保留供应方证据。两套严格字段门禁均为 0 invalid。Indonesia 发布前旧包已归档到 `20260903_before_project_participants_publish_976ba02_Indonesia/`；983 要素诊断包被明确拒绝，修复后 3 条图例样线均未进入正式业务层。
- 团队版摩洛哥思路已抽象为通用的 building/service resolver、图纸语义、树形拓扑、rooted delivery 和 QGIS 样式目录。
- FDT/Rack 全局映射为 SITE；Morocco 1 个 SITE 接 7 条光学 CABLE，并保留 7 个来源端点身份及 7 个源坐标；Indonesia 组装后的 2 个 SITE 各直接接 4 条正式 CABLE，各保留 3 个来源端点身份（HANDLE＋START/END），这 3 个身份共用 1 个源坐标。来源身份数、坐标去重数与正式连接数不可混用。2026-09-04 验证器逐项核对冻结身份清单、来源坐标/WKT 与 CABLE 来源关联，不再用交付几何替代缺失的来源证据。
- Indonesia DMPH 父树约束、跨视口 HANDLE 去污染、回走轨迹折叠、FAT/PTECH 共点、Sling Wire→INF/AERIEN 和双根 CABLE 定向/CODE 已落地。
- Indonesia 正式 CABLE 为 43 条 Distribution；全部填写标准 `CODE/NOM/ORIGINE/EXTREMITE/TYPE_CABLE/REF_PM`，CODE 按下游设备稳定派生，`REF_PM` 引用 FDT SITE。未发现可证实的 Transport 或 Raccordement，不按容量猜角色。
- 字段证据账本区分 `SOURCE_STRICT/TOPOLOGY_STRICT/HUMAN_CONFIRMED/RULE_INFERRED/PROFILE_DEFAULT`；严格 CABLE 字段禁止 default，所有受控推断均可在 GPKG 的 `FIELD_EVIDENCE_JSON` 追溯。
- Gorontalo 八层状态已启用：源 Existing/New 优先，其余授权对象才按规划图默认 `EN PROJET`。规划 CABLE 无占用台账时写 `已用=0、可用=容量`，并明确为 profile default。
- Gorontalo 单图经人工裁决采用 `MODULO=12`，束管数由可整除的容量计算；48C 正式写 4T。源图层 `48C_2T` 与图例 `48C/4T` 的竞争证据不会被覆盖，完整保存在 GPKG 审计字段中；该规则不作为全局默认。
- 25 条 Sling Wire 进入 INFRASTRUCTURE，另有 16 条派生承载设施；41 条均具有稳定 `INF-IDN-GOR-xxxxxx` CODE/NOM。Sling 不具有光学容量、束管或光学设备关系；INF 的 `ORIGINE/EXTREMITE` 表达 PTECH 物理端点。当前 41/41 INF 两端均精确落在 PTECH，CABLE 组装与定向复核层均为 0。
- 43/43 FAT 与 PTECH 精确共点，并与各自原图记录的光缆 HANDLE 精确相交；7 个来源路线尾端和 36 个来源路线内部节点执行了同 HANDLE 证据化共点。验收不再把复核几何当作正式连通替代品，还要求 43/43 FAT 是正式 CABLE 的精确 `ORIGINE/EXTREMITE` 端点。
- 16 条来源光学路线对象通过图纸画像授权的完整有序父树证据收缩为 43 条设备间逻辑 CABLE；算法只依赖同 HANDLE、唯一根、连续分支序号和无环物理树，不依赖国家名、坐标或特定 HANDLE。证据不完整时仍回到保守复核。
- 派生 INF 生成早于 FAT 最终挂杆，历史成品因此有 7 个最长约 5.05 m 的暴露光缆尾段。现按“派生状态 + 来源 CABLE HANDLE + 旧精确节点”同步 43 个 FAT 节点并保存修复前 WKT；25 条源绘 Sling 和不同 HANDLE 设施不动。正式验收为 16 条派生 INF 覆盖 43/43 CABLE、最大未覆盖 0 m。
- 服务关系策略按结构证据自动选择，不依赖国家名。Indonesia 682 条 Home Number 以源文字点生成 IMB，43 个区域与最终共点 FAT 做唯一完整匹配；679 个数字门牌按批准前缀生成 CODE，3 个具名学校不编造 CODE，682 个 BPE_CODE 均可解析。
- Morocco 17 个 IMB 均保留源 `Imm xx` 名称并落在服务 PBO 上；共享墙附近的 `Imm 08` 通过唯一完整标签—服务面匹配落到 `PBO-AGA-ALB-TR2-241`，精确共点。17 个唯一引用且精确共点的 PBO 按项目负责人确认写入 `MODE_POSE=IMMEUBLE` 与建筑接入角色；普通邻近或多候选不得反推。
- QGIS 点标注冲突采用 `IMB > SITE > BOITE > PTECH`，解决 BOITE 文字遮住 IMB；SITE 全部使用六边形，IMB 使用单一方形 `Building / premise`，全局地图钩子未改。
- Indonesia 密集 IMB 在 1:2500 以外隐藏文字、近景显示源门牌/名称；Shapefile 不含扩展 `DISPLAY_LABEL` 时由结构字段回退到 `NUMERO_VOIE/NOM_BATIMENT`，不会显示长资产 CODE。1:5000、1:1500、1:500 三档均为 0 标注碰撞。
- 摩洛哥的确认承载网按交汇节点拆成 34 条 INF link；这是 25 条 CABLE 的 node-to-node 网络表达，不是凭空识别出 34 条独立管道，逐段保留来源句柄且无证据的安装类型保持 NULL。
- 两套八层 QGIS 交付已生成；父图层和标准细分类均显示实际计数（包括 `[0]`），标签钩子与远程 OSM 解耦。
- 字段回填只使用 CAD、几何、项目配置和受控参考；无证据字段保持 NULL/candidate。
- 可再生的 staging、validation、标签截图、node_modules 和重复 work 收件箱已清理；唯一源资料迁入 `docs/gis/**/source/`。
- 旧进展说明移入 `docs/progress/archive/`，现行入口统一为 README/HANDOFF/ISSUES/RUNBOOK。

## 当前正式基线

| 数据集 | 总数 | SITE | BOITE | PTECH | IMB | CABLE | INF | ZPM | ZNRO |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Morocco | 125 | 1 | 46 | 0 | 17 | 25 | 34 | 1 | 1 |
| Indonesia | 981 | 2 | 43 | 167 | 682 | 43 | 41 | 2 | 1 |

验证入口：

```powershell
$env:PYTHONPATH = "$PWD\project"
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
```

本轮完成后的测试与正式成品校验结果见 `CHANGELOG.md` 最新条目。测试通过不等于 GIS 人工正确率。

## Git 同步状态

- 当前工作分支和远端目标均为 `develop/0-basic-environment`。
- 本轮以普通 merge commit 整合远端 DMPH 尾缆修复与本地 Indonesia 光缆交付实现，不使用 force push；最终同步状态以 `git rev-list --left-right --count HEAD...origin/develop/0-basic-environment` 为准。
- 本地无关的 CAD 工作副本、临时目录和 Morocco 预览/GPKG 不纳入提交；禁止使用 `git add -A`、`reset --hard` 或 force push。
- 覆盖前版本已归档到 `data/archive/final_snapshots/20260901_211425_Indonesia_219353c/`，合并前提交 `8323654` 的正式 Indonesia 又精确归档为 `data/archive/final_snapshots/20260901_before_remote_tail_merge_8323654.zip`。
- 2026-09-02 的 `MODULO=12` 成品覆盖前，上一版 Indonesia 已归档到 `data/archive/final_snapshots/20260902_before_modulo12_65e89eb_Indonesia/`。
- 本轮字段证据版覆盖前，上一版 Indonesia 已复制归档到 `data/archive/final_snapshots/20260902_before_field_evidence_d6b24b5_Indonesia/`；源目录未删除。
- 本轮 DMPH 正式端点修复覆盖前，上一版 Indonesia 已移动归档到 `data/archive/final_snapshots/20260902_before_dmph_endpoint_repair_e162c44_Indonesia/`；该目录仅作本地恢复，不提交远端。
- 本轮派生 INF 挂杆同步前，正式目录分别备份/保留在 `data/archive/final_snapshots/20260902_before_infrastructure_mount_sync_Indonesia/` 与 `data/archive/final_snapshots/20260902_locked_export_before_infrastructure_mount_sync_Indonesia/`；两份仅作本地恢复，不提交远端。
- 本轮 DWG 自动参与方正式发布前，旧 Indonesia 包已完整复制到 `data/archive/final_snapshots/20260903_before_project_participants_publish_976ba02_Indonesia/`。

完整同步与验收步骤见 [GIT_SYNC_GUIDE.md](./GIT_SYNC_GUIDE.md)。

## 下一步

1. 完成 GIS 组对 Morocco 17 个自动派生 IMB 服务关系、Indonesia 682 个 Homepass/FAT 关系和两国 ZPM/ZNRO 的人工复核；自动唯一匹配仍不等于人工签字。
2. 为新图纸建立不依赖项目名的回归样本，验证 `profile=auto` 与未知图层处理。
3. 将已实现的字段证据 JSON/依赖核心升级为稳定 DDL、QGIS 联动表单和多人裁决流程。
4. 评估 QGIS 远程瓦片在弱网和缓存清空时的交互延迟。
5. 后续提交继续按同步指南使用显式文件白名单，并在推送前后复核 `develop/0-basic-environment`。
