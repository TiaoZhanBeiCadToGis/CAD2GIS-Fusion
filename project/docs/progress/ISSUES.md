# 当前问题与验收缺口

> 更新时间：2026-09-06。只列仍未解决或仍需外部确认的问题；历史项见 `CHANGELOG.md` 与 `archive/`。

## 2026-09-06 跨图纸字段收敛后的剩余边界

- **CABLE 的低置信默认已在 QGIS 可见**：QGZ 所用 Shapefile COMMENT 现在以紧凑标记 `INFERRED_DEFAULTS=REVIEWABLE` 标识存在可复核推断；完整字段级证据仍以 GPKG/JSON 为准。其他图层的长 COMMENT 仍可能触及254字符限制，属于后续统一审计摘要优化范围。
- **两国同步漏填已解决**：同一套后置收敛现在作用于最终对象集合。Morocco 的 CABLE `MODULO/TUBE_COUNT/TYPE_PROP` 与 INF `NOM/LONGUEUR/TYPE_LOG` 已补齐；Indonesia 同字段保持完整且严格语义指纹无退化。
- **12芯/管是可复核工程默认，不是源事实**：仅当正式光缆 `CAPACITE` 有严格证据、为正且可整除时启用，证据等级为 `PROFILE_DEFAULT`、置信度0.55。来源或人工给出的其他 MODULO 永远优先；不可整除、容量无严格证据或非光学对象保持空值/复核。
- **仍不能默认的器材/现场字段**：`DIAMETRE`、厂家精确 SKU、PTECH `EFFORT_APPUI`、BOITE `NB_CASSETTES_MAX`、逐对象邮编、无唯一关系的端点/承载方式仍需产品表、场勘或唯一拓扑证据。字段收敛不会为了“填满”而制造这些事实。
- **服务数量仍遵守业务证据**：Morocco 的 IMB 点不能自动等同一户，因此 ZPM/ZNRO `NB_PRISES` 不由楼栋个数直接猜测；Indonesia 已有门牌/服务区/FAT 唯一关系时才保留已验证的服务数。

## 2026-09-06 能力组合转换器后的剩余问题

- **双国回归已解决，未知图泛化仍需样本**：Indonesia 与 Morocco 已从原 DWG 通过能力组合重建，锁定字段/几何/QGIS 指纹均无退化。当前没有第三张未参与规则设计的完整电信 CAD，因此仍不能把“双国 0 差异”宣传为任意图纸准确率。
- **未知能力会保守跳过**：没有完整证据或没有 profile 授权的版式/设备/区域语义不会变成正式八层对象；其证据应进入报告，等获得新数据集后再增加 capability detector/adapter，而不是增加国家分支。

## 2026-09-06 多服务根 ZPM 与引用链

- **Indonesia 父 ZPM 已按服务树拆分**：先用 CABLE `REF_PM/ORIGINE/EXTREMITE/CABLE_AMONT`、IMB `BPE_CODE`、PTECH `CODE_PTC` 和 INF `CODE_INFRA` 解析实际 FDT 归属，再以唯一归属的 SITE/BOITE/IMB/路线节点为种子，在原父边界内生成 `FDT-01`、`FDT-02` 两个子 ZPM。两区不重叠、并集等于原父区；不是按国家名、左右方向或单纯最近距离硬切。
- **区域引用已形成通用传播链**：ZPM `CODE/REF_SRO/REF_PM` 指向实际 SITE 服务根；两区共同使用 `REF_NRO=NRO-IDN-GOR`、`REF_PLAQUE=IDN-GOR`。SITE、BOITE、CABLE、IMB、PTECH、INFRASTRUCTURE 的正式区域引用沿唯一拓扑关系回填；原值和人工值优先，跨根冲突保持未解析。
- **FAT/PBO 角色已统一，容量口径不混淆**：Indonesia `FAT` 与 Morocco `PBO` 都是末端服务设备，可用于 FDT 服务树和 ZPM 归属检查；但 FAT 的 `CAPACITE` 是用户/分光端口数，不能与上联光缆芯数直接做总量上限比较。
- **仍需人工看一处源边界异常**：有 1 个已由拓扑唯一归属 `FDT-01` 的 IMB 点位于原始父服务区外约 4 m。正式算法不扩张或伪造边界，只保留拓扑归属和源边界例外供复核。

## 2026-09-05 分级证据回填

- **标准字段与区域身份已同步发布到双国成品**：IMB 合计户数统一使用赛方字段 `NB_LOC_TOT`，字段登记同步恢复 `COMPLEMENT_NUM/CODE_VOIE/NUM_GESTIONNAIRE/NB_ETAGE/COL_MONTANTE/SOUS_SOL_COMMUN`。ZPM/ZNRO 可按经审核的项目 CODE 语法回填 `REF_PLAQUE/REF_NRO`；ZPM 只有在唯一 PM/SITE 对象关系成立时才填 `REF_SRO/REF_PM`。Morocco 本轮区域身份共回填 5 项，Indonesia 回填 4 项；不从 CODE 推断 `NB_PRISES`。
- **已解决“有证据但被门禁拦截”**：新增通用、profile 驱动的软字段推断器。DWG 项目地址按已审核的行政层级拆分；规划状态、源图层、块属性、精确共点、唯一服务关系和具名公共设施均可形成可复算字段证据。每个值保留等级、来源、规则、引用、置信度和范围；源/人工值仍优先，冲突仍拒绝自动覆盖。
- **Indonesia 已补齐**：BOITE/PTECH/IMB 的 `VILLE`，IMB 的行政层级、客户/楼栋类型、住宅/专业/合计户数及 `RACCORDEMENT`，CABLE 的 `TYPE_PROP`，118 根新杆的 `HAUTEUR_APPUI`，全部 PTECH 的低置信 `NATURE/TYPE_APPUI`，两个 SITE 的厂商、通用产品描述和精确共杆敷设方式，以及 ZPM/ZNRO 的服务数。SITE 共点支撑物是 `APPUI` 时，正式 `MODE_POSE` 使用该字段合法枚举 `AERIEN`。43 个含学校/住宅的 BOITE 服务集合现按“数字门牌计住宅、学校计占用纤芯”完成 `NB_LOGEMENT/NB_FIBRE_UTIL`。
- **仍保持空值的严格项**：CABLE `DIAMETRE` 没有匹配产品规格；49 根 Existing 杆没有源高度；全部杆的 `EFFORT_APPUI` 没有额定荷载证据；BOITE `NB_CASSETTES_MAX` 及对象级 BOITE/CABLE 网络引用仍无权威来源。`REF_BPE=FAT 16F`、`FDT 48F/72F` 是低等级通用描述，不是厂家 SKU。
- **自动化边界**：GPT/人工讨论用于发现并审核规则，不作为运行时答案库。正式重建由确定性程序重新读取 DWG/拓扑；下一张图只有再次满足相同证据链和 profile 授权才会自动填写，否则保持空值或复核。

## 2026-09-04 字段补全验收补充

- 方案与执行说明见 [通用字段补全与地址工具](../gis/20260904_通用字段补全与地址工具.md)。规则、离线测试已实施，最终包发布状态以 HANDOFF 的本轮验收记录为准。
- **Morocco 两条历史入缆引用待核验**：BPE05 (`100713D2`)、BPE07 (`100713EC`) 原有 CABLE_AMONT 保留，但新纳入 BOITE 字段门禁后，缺少唯一入缆/源接触账本支持，明确报 MISSING_EVIDENCE。不是本轮修改了 CABLE 端点，也不能沿用旧文档“所有字段0 invalid”描述新增门禁。其他44个箱体引用可通过正式末端或已有可定位的中段源接触证据核验。本轮不代替队友修这两条拓扑关系。
- **真实器材规格仍缺**：CABLE 直径、确切 SKU、杆额定荷载、盒内最大盘纤盒数及部分 INF 管孔组成不可由 logo/容量单独确定。FiberHome、G652、SM SIMPLE MODE、FAT 16F 和 FDT 48F/72F 是获批可复核辅助默认/通用描述，不是现场器材证明。
- **在线地址尚未实测**：Google/OSM 适配和副本空值回填已实现，默认离线；未调用外部服务，没有邮编准确率结论。印尼96218来自原DWG项目摘要，摩洛哥城市Agadir来自原DWG行政标题；两者不是逐设备场勘地址。
- **阶段后写入修复**：STATUT 在最终对象集合形成后重应用，避免中间对象替换丢失状态；已存在/人工状态保留且明文可补证据，不被规划默认降级覆盖。

## P0：正式验收前

1. **整图人工 ground truth 尚未冻结**：自动回归能证明数量、字段契约和指定关系稳定，不能替代逐对象人工正确率。Morocco/Indonesia 都需冻结源图哈希、输出/配置/代码指纹、对象清单、裁决和容差。此前本地 `work` 中的历史人工表已不作为仓库输入；即使找回也只能迁入 `data/output/inspection/` 作重新裁决种子，不能直接作为当前正式正确率分母。
2. **新图泛化样本不足**：至少再用一张未参与规则开发的图验证未知层、区域分区、拓扑优先级、能力组合和八层空层行为。
3. **Indonesia 109/111 尚未关闭**：当前锁定 DWG SHA-256 为 `557E...5557`，但仓库没有权威 Indonesia DXF，转换报告也未保存完整源 `doc.layers` 清单。必须提供绑定该 DWG 指纹的 DXF/等价导出后再做 109 与 111 层集合差异；不得从当前八层输出反推源图层数。
4. **正式 manifest 自描述元数据不完整**：Morocco/Indonesia 的 `converter.version`、`converter.rule_version` 为 `unversioned`，`converter.semantic_profile` 为空。本轮以 `1768c5e` 和配置 SHA-256 临时锁定；下一次重建须由 DEV-A 自动写入真实提交、规则和 profile，不得手工补写 final。

## P1：Morocco 仍待处理

1. **ZNRO 没有权威边界**：当前 ZNRO 与 ZPM 几何完全重合，状态为 `COINCIDENT_PROVISIONAL`。本轮仅用更宽、更深的 ZNRO 外轮廓实现“视觉上略大”，未改正式几何；真正扩大边界需运营商/GIS 边界证据。
2. **原理图有 3 组无实体线路证据**：BPE05、BPE07 对应的 144FO 主缆，以及 PBO342/PBO343 对应的 48FO 分配组，在当前 25 条实体 CABLE 中没有唯一对象。保留未解析记录，不自动新增线路。
3. **外部台账字段仍不完整**：标题栏参与方已可形成低等级项目默认，但地址、产品型号、权威资产产权台账等仍无来源；不应用项目名或邻近对象伪造严格值。

## P1：Indonesia 仍待处理

1. **DMPH 共点语义**：43 个 FAT/PTECH 共点不得被通用“PTECH 必须落在 INF”规则移动或误报。
2. **跨布局共享 HANDLE**：仍需扩充父树和 TOPOLOGY 正反样本，防止同一对象在多个视口重复归属。
3. **Homepass 关系尚未人工签字**：682 条均有源文字、唯一区域和唯一 FAT 关系，自动结构门禁已通过，但 `HUMAN_VERIFICATION_STATUS` 仍为 `NOT_VERIFIED`。需按 43 个服务区分层抽检，特别覆盖 11 个 profile 授权闭合区域、3 个具名学校和边界附近门牌。
4. **设备间 CABLE 仍需人工拓扑抽检**：自动门禁已把组装/定向复核层降为 0，并生成 43 条设备间逻辑 CABLE，但它们来自 16 条来源路线对象；其中 5 条物理树边被多个下游链路共享。需重点抽查分叉方向、共享干线表达和 43 个端点，不能把“机器可解析”写成“人工正确率 100%”。
5. **服务边界仍非运营商权威区划**：Indonesia 已按 `FDT-01/FDT-02` 两棵唯一拓扑树拆为两个设计 ZPM，但其外边界仍继承原 CAD 服务区，不应宣传为运营商权威规划边界；上述 1 个边界外 IMB 仍待人工复核。

## P2：工程技术债

1. 远程底图在弱网下仍会拖慢 QGIS 主线程绘制。
2. Shapefile 有 10 字符字段名和编码限制；完整审计以 GPKG 为准。
3. 字段证据账本与核心依赖失效已实现；尚缺 QGIS 表单侧的跨字段联动 UI、多人裁决工作流和跨八层完整状态机。
4. 大型 DWG 仍以全量重跑为主，缺少阶段缓存。
5. Indonesia 报告虽为 0 个结构/语义错误，但约 1.5 万条“CAD 无外部业务字段”和旧值域告警仍会把综合健康分压为 0；需把证据缺失、值域兼容与真正结构风险拆成独立指标，不能仅看单一总分。

## 本轮已解决（2026-09-03）

- **项目参与方改为 DWG 自动提取（2026-09-03）**：系统读取模型空间标题文字、块实例属性、纸空间嵌套标题块和 OLE/Logo 的可搜索回退文字，并以 `MASTER OF WORK/CLIENT/ENTREPRISE` 等栏位关系区分运营方与工程供应方。公司词典只负责名称规范化，词典外法人名称也可由角色栏邻域提取；多个无角色运营商候选不会任意选取。Morocco 自动得到 `INWI + FiberHome`，Indonesia 自动得到 `PT Eka Mas Republik (MyRepublic) + PT FiberHome Technologies Indonesia`，不依赖用户口头输入。运营方按低置信度项目默认填写适用层的 `PROPRIETAIRE/GESTIONNAIRE`，对象自有运营方证据优先；供应方写入 `COMMENT` 标记，其来源和置信度记录在独立证据项中，不覆盖原 COMMENT 证据。纯图片且无文字或多候选仍进入人工复核。
- **Morocco 严格字段证据迁移与纤芯证据闭环（2026-09-03）**：重建时把 159 个既有、可审计的严格字段迁入结构化账本（25 条 CABLE 的 `CODE/ORIGINE/EXTREMITE/TYPE_CABLE/CAPACITE` 和 34 条 INF `CODE`）；原理表回填的 25 组 `NB_FIBRE_UTIL/NB_FIBRE_DISP` 现以 `TOPOLOGY_STRICT` 记录表格文字 HANDLE 与唯一拓扑连接。正式 Morocco 字段证据门禁为 0 invalid。
- **Indonesia 项目参与方正式包已发布（2026-09-03）**：旧 980 要素包先归档到 `20260903_before_project_participants_publish_976ba02_Indonesia/`，再从原 DWG 用修复后的图例门禁完整重建。正式包仍为 980 要素（CABLE 43、INF 41），3 条 25 m `CABLE TYPE` 样线未进入业务层；系统自动得到 `PT Eka Mas Republik (MyRepublic) + PT FiberHome Technologies Indonesia`，296 个适用资产填产权/管理方、980 个要素保留供应方证据，字段证据门禁 0 invalid。

- **DMPH 末端失联的真实根因已消除**：旧共点修复发生在 CABLE finalizer 之前，后续重组会从原路线再次生成 CABLE，从而把短断口带回成品；旧验收又把复核层几何算作“已记录光缆”，没有要求 FAT 成为正式 CABLE 端点。现在同 HANDLE 的精确路线节点修复会覆盖该节点的全部来源分段，随后由完整有序父树证据从根向下收缩为设备间链路；43/43 FAT 均为正式 CABLE 精确端点，组装/定向复核层均为 0。
- **派生 INF 短于最终 CABLE 的时序问题已消除**：INF 曾在 FAT 最终挂杆前复制来源光缆，后续只移动 CABLE，留下 7 个总长约 20.08 m、最大约 5.05 m 的未包覆尾段。现在只同步具有派生状态、匹配来源 HANDLE 且经过旧精确节点的 INF，并保存修复前 WKT；Sling Wire、不同 HANDLE 和邻近交叉设施不动。41/41 INF 两端精确落在 PTECH，16 条派生 INF 覆盖 43/43 正式 CABLE，未覆盖长度 0 m。
- **修复保持弱图纸依赖**：核心逻辑不含 Indonesia、Gorontalo、对象编号、坐标或 HANDLE 常量；新组装路线仅由图纸 profile 显式开启，并要求同一来源 HANDLE、唯一 SITE 根、唯一且连续的父树/分支序号、连通无环物理树。任一证据不完整即拒绝正式化。Morocco profile 未启用，125 要素基线不变。
- **字段证据等级与门禁已落地**：CABLE 的 `CODE/ORIGINE/EXTREMITE/TYPE_CABLE/CAPACITE` 只接受源、唯一拓扑或人工确认；`MODULO/TUBE_COUNT/NB_FIBRE_UTIL/NB_FIBRE_DISP` 可用受控推断/default，但必须写完整证据链。源/人工值不会被依赖重算静默覆盖。
- **Gorontalo 状态推断已扩展到八层且不外泄**：源 `EXISTING→DEPLOYE`、`NEW/PROPOSED/PLANNED→EN PROJET`、明文施工中→`EN COURS DE DEPLOIEMENT`；只有本图 profile 授权的未标对象使用 `EN PROJET` default。
- **Indonesia INF CODE/NOM 已收口**：25 条 Sling 与 16 条派生设施均按稳定源键生成 `INF-IDN-GOR-xxxxxx`；Sling 仍无光学容量、束管或光学设备关系。INF 的 PTECH 物理端点与 `TYPE_LOG` 只在唯一拓扑关系时填写，歧义保留复核。
- **智能设计字段联动核心已记录并实现**：容量/MODULO/束管/纤芯状态、状态切换、端点/角色/CODE 引用可执行依赖重算或失效；QGIS 编辑表单的交互式联动留待后期智能设计阶段。
- **Indonesia 48C 束管冲突已裁决并保留审计链**：业务光缆源图层写 `FO Cable 48C_2T`，图例写 `FIBER 48C/4T`。项目负责人确认 Gorontalo 正式值采用 `MODULO=12/TUBE_COUNT=4`；原始2T、图例4T、计算值和人工裁决继续保存在 GPKG。跨图纸共享的只是“严格容量证据 + 可整除时采用12芯/管”的低等级默认，Gorontalo 的冲突裁决仍为更高优先级；容量不能被12整除时不强填。

## 本轮已解决（2026-09-01）

- Indonesia DMPH 第一版尾部短断口修复曾只移动唯一尾端；该历史实现随后被 CABLE 重组覆盖，现已由 2026-09-02 的“同 HANDLE 精确路线节点 + 正式端点门禁”替代。
- P056/P057 不是待修复的漏交叉：当前正式 CABLE 在 P056 保留 3 个 `13546` 分段端点，在 P057 保留 `13542/13546/13552` 三条源线共同端点。`FDT-ALL` 是纸空间布局证据，不作为覆盖模型空间物理证据的独立新业务线。
- 设计检查器已把 FDT/SRO SITE 纳入 CABLE 与 ZPM 合法服务根；PBO/FAT 按末端服务角色统一检查，同时保持各自容量语义，Morocco 原 7 条 FDT 端点假阳性已消除。

## 本轮已解决（2026-08-31）

- 2026-09-01：Indonesia 正式光缆从 CAD 碎线重组为 26 条双根可达资产，标准 `CODE/NOM/ORIGINE/EXTREMITE/TYPE_CABLE/REF_PM` 已填；当前证据只支持 26 条 Distribution，不制造 Transport/Raccordement。CODE 由下游设备 CODE 稳定派生，`REF_PM` 引用 FDT SITE。
- 2026-09-01：25 条 Sling Wire 已按确认工程语义移入 `INFRASTRUCTURE/AERIEN`，无容量、光学端点或虚构 CODE；三条 25 m 光缆图例样线通过通用图例区域算法排除。

- Indonesia QGIS 字段展示名已恢复为竞赛标准字段：八层 QML 与 QGZ 内嵌工程均不再使用 `Asset ID`、`From Asset`、`To Asset`、`Cable Role` 等替代别名；DBF/GPKG 字段名和值未改。构建器和双国回归门禁已同步修复，防止下次重建回归。
- 新图纸服务路线不再按国家名二选一：结构证据完整时自动选择 `terminal_pbo_building`、`homepass_fat_area` 或 `hybrid`，证据不足进入 `conservative`。
- Gorontalo 原始 DWG/DXF 已验证 682 条 `Home Number` 各自唯一落入 43 个服务区；设备完成光缆/电杆共点后，43 个区域与 43 个 FAT 构成唯一完整一一匹配，关系复核为 0。
- 679 个数字门牌按图纸批准前缀生成正式来源派生 CODE；3 个学校名称保留原文且不编造 CODE；682 条 `BPE_CODE` 均可解析到正式 FAT CODE。
- `FAT` 子类型不再被通用 profile 错改成 `PBO`；只有带明确 `CODE_SOURCE` 与确认状态的既有 CODE 才保留，无证据 CODE 仍会清除。
- 开放服务区多段线闭合保持全局禁用，只由 Gorontalo 图纸 profile 对已验证的源图层授权；区域面仅作为关系证据，不冒充 IMB 几何或 ZPM/ZNRO 边界。
- 密集 IMB QGZ 已按结构字段显示源短门牌/名称，不再因 Shapefile 缺少扩展 `DISPLAY_LABEL` 而回退到长资产 CODE；1:5000、1:1500、1:500 三档渲染均无标注碰撞。

## 本轮已解决（2026-08-30）

- CABLE：恢复确认规则 `0 Transport / 25 Distribution / 0 Raccordement`；25/25 条已回填 `NB_FIBRE_UTIL/NB_FIBRE_DISP`，两者之和均等于容量。
- BOITE/IMB：17/17 个与 IMB 精确共点且被 `IMB.BPE_CODE` 唯一引用的 PBO，已写入 `MODE_POSE=IMMEUBLE` 和 `FUNCTION_ROLE=BUILDING_ACCESS_BOX`。
- BOITE 图例：保留完整 `[0]` 标准目录，并参照 CABLE 改为父类—小分类结构。当前为 `PBO [37] → IMMEUBLE [17] / CHAMBRE [0] / FACADE [0] / APPUI [0] / NICHE [0] / Placement pending [20]`，`BPE [9]`，`FAT [0] → Pole-mounted [0] / Placement pending [0]`，`Unknown BOITE type [0]`。
- ZPM/ZNRO：提高填充可见度，ZNRO 使用更宽外轮廓；正式边界没有被虚构或移动。
- CAD 图例/图层状态：已支持唯一视觉签名或对象自身图层明文的状态证据；`Existing→DEPLOYE`，`Blockage→CONDITION_STATUS/COMMENT`，`Manhole INWI→OPERATOR_LABEL`。Indonesia 当前 49 个 `EXISTING POLE` 已回填，118 个 `NEW POLE` 保持空值；冲突签名和 `NEW` 仍不自动定值。
- Morocco 状态图例：源 DXF 已识别 1 个矢量图例区、33 个条目；`Manhole Existing`、`Cable Existing`、`GC Existing` 的状态规则均可解析。对应图层在图例区外没有物理几何，故当前成品不回填 `STATUT`；`Blockage` 仅作工况，`Manhole INWI` 仅保留运营商标签。
