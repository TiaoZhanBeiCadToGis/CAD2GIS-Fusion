# 字段证据等级与 Indonesia INFRASTRUCTURE 收口设计

## 1. 状态与目标

- 状态：项目负责人于 2026-09-02 批准。
- 目标：让正式字段同时满足“拓扑和关键业务事实可靠”与“可解释推断/default 可交付”，不再把所有非源图明文值一律判空，也不允许没有审计链的合理猜测通过。
- 首个落地样本：Indonesia Gorontalo；证据框架是通用能力，项目事实与默认值必须留在图纸 profile 中。

本设计替代此前 Gorontalo `SLING WIRE` 进入 `INFRASTRUCTURE/AERIEN` 后保持 `CODE` 为空的临时规则。正式 INFRASTRUCTURE 是可引用的业务资产，必须具有稳定、唯一且可追溯的 CODE。

## 2. 方案选择

### 采用：字段级证据账本＋字段门禁

每个正式非空字段都有一条当前有效证据记录。记录包含证据等级、来源类型、规则、源对象引用、置信度、适用范围和裁决状态；验证器按“字段 × 允许等级”判断是否可交付。

此方案允许拓扑推导、项目规则和默认值通过，但不能仅凭“值看起来合理”通过。它复用现有 `FIELD_PROVENANCE`、字段变更事件、稳定键和 CODE manifest，不另建一套脱离流水线的旁路。

### 未采用的方案

1. 继续只接受 CAD 明文：会让 CODE、NOM、STATUT 和器材参数长期大面积为空，不能满足正式字段模型。
2. 直接批量填常量：短期完整率高，但无法区分事实、推断和默认值，也无法在用户后期修改一个字段时安全联动。

## 3. 证据等级

| 等级 | 含义 | 典型来源 | 是否可交付 |
|---|---|---|---|
| `SOURCE_STRICT` | CAD/外部台账直接给出且对象归属唯一 | 块属性、对象自有文字、表格、唯一图层/图例 | 是 |
| `TOPOLOGY_STRICT` | 由唯一、确定的图关系推导 | 唯一端点、唯一根树、唯一承载关系、稳定源对象集合 | 是 |
| `HUMAN_CONFIRMED` | 冲突或项目规则已经人工裁决 | 48C 的 2T/4T 裁决 | 是 |
| `RULE_INFERRED` | 由明确、可重复、项目适用的业务规则推断 | INF 继承唯一承载 CABLE 的角色 | 仅允许字段白名单 |
| `PROFILE_DEFAULT` | CAD 无值时采用已批准的图纸级默认值 | 规划图默认 `EN PROJET`、规划光缆默认未分配纤芯 | 仅允许字段白名单 |
| `UNRESOLVED` | 无证据、候选不唯一或冲突未裁决 | 多端点、多角色、产权候选未确认 | 否；正式值保持 NULL 或进入复核层 |

等级描述的是证据形成方式，不把推断伪装为源图事实。任何可交付记录必须同时具有：

- `field`、`value`、`evidence_level`；
- `source_type` 与稳定 `source_refs`；
- 非空 `rule_id`；
- `confidence`，范围为 0–1；
- `scope`，至少区分 `GLOBAL`、`DRAWING_PROFILE`、`OBJECT`；
- `decision_status=ACCEPTED`，人工裁决另写裁决时间和标识。

缺少上述任一项、来源超出字段 registry、规则越过 profile 范围或存在未裁决冲突时，即使值合理也不得通过。

## 4. 字段门禁

### 4.1 CABLE 严格字段

下列字段必须是 `SOURCE_STRICT`、`TOPOLOGY_STRICT` 或 `HUMAN_CONFIRMED`：

- `CODE`：源编号，或由有稳定源对象集合的拓扑资产生成并冻结在 manifest；
- `ORIGINE`、`EXTREMITE`：必须引用唯一存在的正式端点 CODE；
- `TYPE_CABLE`：必须来自源角色或唯一根树/上下游关系；
- `CAPACITE`：必须来自 CAD 图层、对象文字、块属性、材料表/图例或人工裁决，不得由颜色或线宽单独猜测。

严格字段不得使用 `PROFILE_DEFAULT`。不存在严格证据时进入复核，不用默认值填满。

### 4.2 CABLE 可推断/default 字段

以下字段允许 `RULE_INFERRED` 或 `PROFILE_DEFAULT`：

- `MODULO`：源图明文优先；Gorontalo 使用已批准的 `MODULO=12`，等级为 `HUMAN_CONFIRMED`；
- `TUBE_COUNT`：容量可整除时按 `CAPACITE / MODULO` 推导；不能整除时保持 NULL 并复核；
- `NB_FIBRE_UTIL`、`NB_FIBRE_DISP`：源分纤表或拓扑配纤优先。对 `STATUT=EN PROJET` 且没有纤芯分配证据的 Gorontalo 光缆，可采用“尚未分配”默认：已用 0、可用等于容量，等级为 `PROFILE_DEFAULT`；不得把该默认用于已部署光缆。

必须满足 `0 <= 已用 <= CAPACITE`、`0 <= 可用 <= CAPACITE`、`已用 + 可用 = CAPACITE`。若来源给出的两值不满足约束，保留原值为冲突证据，正式值进入复核。

## 5. Indonesia INFRASTRUCTURE 收口

### 5.1 CODE 与 NOM

当前 25 条 Sling Wire 和 16 条派生承载设施都生成正式 CODE：

```text
INF-IDN-GOR-000001
```

规则如下：

1. 每条 INF 必须具有非空稳定键。Sling Wire 使用源 HANDLE；派生设施使用排序后的源 CABLE HANDLE 集合及拓扑端点作为身份依据。
2. 初次编号按根树、逻辑角色、ORIGINE、EXTREMITE 和稳定键进行确定性排序；以后优先复用冻结 manifest，几何微调不得改变已有 CODE。
3. CODE 必须在 INFRASTRUCTURE 图层内唯一；没有稳定源身份的对象不得编号，而应进入复核层。
4. CAD 存在独立现场名称时保留为 `NOM`；否则 `NOM=CODE`，证据规则为 `FORMAL_CODE_FALLBACK`。

CODE 属于 `TOPOLOGY_STRICT`/项目派生身份，不宣称是 CAD 原始编号。完整来源保存在 GPKG 与报告中。

### 5.2 ORIGINE 与 EXTREMITE

- INF 端点只引用正式 PTECH CODE。
- 优先解析已有 HANDLE/CODE 引用；其次使用线端与唯一 PTECH 的精确接触或 profile 容差内唯一接触。
- 连续碎段只有在源 HANDLE 集合和网络分支一致时，才可组装为 PTECH-to-PTECH 设施。
- 多候选、无 PTECH 端点或跨树关系进入 `INFRASTRUCTURE_TOPOLOGY_REVIEW`；不得新造 PTECH 或用最近点强行补齐。

生成 CODE 不以端点字段完整为前提，但正式验收报告必须分别显示“已有稳定身份”和“端点是否严格闭合”，不能用 CODE 完整率掩盖拓扑缺口。

### 5.3 TYPE 与 TYPE_LOG

- `TYPE` 是物理敷设形态。Sling Wire 保持 `AERIEN`；已确认的派生地下承载设施保持 `SOUTERRAIN`。
- `TYPE_LOG` 是网络逻辑角色，与 CABLE 的 `TYPE_CABLE` 共用 `TRANSPORT / DISTRIBUTION / RACCORDEMENT` 值域，但不是光纤容量或物理类型。
- 派生设施从其唯一源 CABLE 资产继承角色；Sling Wire 仅在唯一承载关系或唯一根树路径能够确定角色时继承。
- 关系跨越多个角色或没有唯一 CABLE 时，`TYPE_LOG` 保持 NULL 并进入复核。

### 5.4 STATUT

状态证据按以下优先级执行：

1. 源对象/唯一图例明确 Existing：`DEPLOYE`，等级 `SOURCE_STRICT`；
2. 源对象明确施工中：`EN COURS DE DEPLOIEMENT`，等级 `SOURCE_STRICT`；
3. 图纸 profile 明确是规划设计图，且对象未标 Existing/施工中：`EN PROJET`，等级 `PROFILE_DEFAULT`。

第三条必须由 profile 显式启用，不能成为全球默认。对于 IMB，状态表示本次网络覆盖/接入规划状态，不表示房屋是否已建成。

#### 八图层适用矩阵

| 图层 | `STATUT` 描述的对象状态 | `DEPLOYE` 的有效证据 | `EN PROJET` 的有效证据/default | 重要例外 |
|---|---|---|---|---|
| SITE | NRO/PM/FDT 等站点设备 | 对象/图层/唯一图例明确 Existing、As-built 或已部署 | 明确 New/Proposed/Planned，或设计图 profile 默认 | 不能因站房建筑已存在就判断设备已部署 |
| BOITE | PBO/BPE/FAT 等盒体 | 设备对象明确 Existing/已部署 | 明确 New，或设计图 profile 默认 | 不从共点 PTECH/IMB 的状态无条件复制 |
| PTECH | 杆、井、支撑点 | `EXISTING POLE` 等对象级证据 | `NEW POLE` 等对象级证据；无状态时可用设计图 profile 默认 | Existing/New 明文优先于颜色和默认值 |
| IMB | 本次网络覆盖/接入状态 | 明确已覆盖/已接入 | 规划覆盖区内的设计对象，可用 profile 默认 | 不代表物理房屋是否已建成 |
| CABLE | 光缆部署状态 | `Cable Existing` 或等价对象证据 | 新设计光缆明文，或设计图 profile 默认 | 不由容量、颜色或角色单独判断 |
| INFRASTRUCTURE | 管道、吊线、杆路等承载设施 | `GC Existing` 或等价对象证据 | 新建设施明文；由规划光缆唯一派生的设施可继承；否则用 profile 默认 | 唯一承载关系才能继承 CABLE 状态 |
| ZPM | PM 服务区的规划/投产状态 | 权威台账或源图明确投产 | 设计覆盖区可用 profile 默认 | 不表示片区内全部房屋均已接入 |
| ZNRO | NRO 服务区的规划/投产状态 | 权威边界/台账明确投产 | 源图为规划边界且 profile 已授权 | 临时或推测边界不得借状态变成权威边界 |

状态解析优先级固定为：对象块属性/对象自有文字 > 对象图层明文 > 同图纸唯一图例签名 > 唯一上游对象继承 > 图纸 profile 默认。高优先级证据冲突时进入复核，低优先级规则不得覆盖冲突。

Gorontalo profile 应显式声明：

- 图纸用途为规划设计；
- 八图层中哪些图层允许缺省为 `EN PROJET`；
- `EXISTING`、`NEW`、施工中词汇的对象/图层映射；
- 颜色/线型只有在同图纸图例签名唯一且对象语义相同的情况下才能参与；
- 49 条 `EXISTING POLE` 保持 `DEPLOYE`，118 条 `NEW POLE` 写为 `EN PROJET`；默认规则不得覆盖这两类源证据。

### 5.5 产权方与管理方

`PROPRIETAIRE` 和 `GESTIONNAIRE` 是资产产权/运维主体，不等于 CAD 设计或设备供应单位。系统必须自行从 DWG 的标题栏 TEXT/MTEXT、块属性、纸空间嵌套块以及 OLE/Logo 旁保留的可搜索文字提取项目参与方，不能依赖用户口头指定公司。

角色判定采用“项目级默认＋对象级覆盖”：`MASTER OF WORK/CLIENT`、`ENTREPRISE/CONTRACTOR` 等栏位文字及其邻域关系优先；公司注册表只负责名称规范化和缺少明确栏位时的候选类别。唯一项目运营方可以低置信度 `RULE_INFERRED` 写入适用资产的 `PROPRIETAIRE/GESTIONNAIRE`；对象自身图层或块属性明确出现另一运营方时，以 `SOURCE_STRICT` 覆盖项目默认。已有源值或人工确认值不得覆盖。

FiberHome 作为工程/设备供应参与方，不写入产权方或管理方；标准八层没有专门参与方字段时写入 `COMMENT` 标记，并在 `FIELD_EVIDENCE_JSON` 的独立 `PROJECT_ENGINEERING_SUPPLIER` 项保存 DWG 来源引用和置信度，不能把新增备注当作对原 COMMENT 全文证据的替代。Gorontalo 标题栏的 PT Eka Mas Republik/MyRepublic 作为项目运营方候选，`RUMAH KABEL TELKOM` 只在实际业务对象自身携带该证据时作为对象级覆盖，不因图例孤立文字全图套用。不得复制 Morocco 的 `UNIFIBER` 示例值；纯图片 Logo 且无可搜索文字、角色冲突或多候选时进入人工复核。

## 6. 数据流与实现边界

1. CAD 语义分类、图例排除和 Sling Wire 重分类；
2. 光缆组装、根树定向和严格字段生成；
3. INF 拓扑收口，解析端点和唯一承载角色；
4. 稳定 CODE manifest 分配，随后执行 `NOM=CODE`；
5. 状态规则和可推断/default 字段回填；
6. 从 DWG 标题栏/纸空间/OLE 回退文字提取项目参与方，应用项目默认与对象覆盖；
7. 建立每字段当前证据记录并执行字段门禁；
8. 写出 GPKG、Shapefile、QGZ、字段报告和复核层。

现有 `FIELD_PROVENANCE` 继续兼容；新增结构化 `FIELD_EVIDENCE_JSON` 记录每个正式非空字段的当前证据。完整 JSON 以 GPKG 和报告为准，不要求塞入受 10 字符字段名和 254 字符文本限制的 Shapefile。

### 6.1 智能设计字段依赖矩阵

| 用户/源数据变更 | 必须重新计算或校验 | 自动处理 | 必须转人工复核的情况 |
|---|---|---|---|
| `CABLE.CAPACITE` | `MODULO`、`TUBE_COUNT`、`NB_FIBRE_UTIL`、`NB_FIBRE_DISP` | 保留仍适用的源/人工 MODULO；重算可整除的束管数；校验已用＋可用＝容量 | 新容量与人工 MODULO 不整除，或原配纤超过新容量 |
| `CABLE.MODULO` | `TUBE_COUNT` | 容量可整除时重算 | MODULO 非正整数、容量不可整除、与源图束管数冲突 |
| `CABLE.NB_FIBRE_UTIL` | `NB_FIBRE_DISP` | 在可用值为推导/default 时令其等于容量－已用 | 可用值是源值/人工确认值且出现冲突 |
| `CABLE.NB_FIBRE_DISP` | `NB_FIBRE_UTIL` | 在已用值为推导/default 时令其等于容量－可用 | 已用值是源值/人工确认值且出现冲突 |
| `CABLE.STATUT` | 规划态纤芯 default 的有效性 | 改为 `EN PROJET` 且无配纤证据时可应用规划默认 | 离开 `EN PROJET` 时，把规划默认标为 `STALE` 并清空正式值，不能假装为部署实况 |
| `CABLE.ORIGINE/EXTREMITE` | `TYPE_CABLE`、`CODE`、`NOM`、`REF_PM`、`CODE_INFRA`、相关 `BOITE.CABLE_AMONT` | 重新跑唯一端点、根树和承载关系；只自动改写原本为推导/default 的字段 | 新端点不唯一、跨根树、形成环、或将覆盖源/人工确认值 |
| 端点设备 `CODE` | 所有正式引用字段 | 按稳定对象关系更新引用，不依赖旧字符串做空间重匹配 | 新 CODE 重复、目标对象丢失或引用对象不唯一 |
| `CABLE.TYPE_CABLE` | CODE 角色前缀、关联 `INF.TYPE_LOG` | 类型来自严格拓扑且 CODE/TYPE_LOG 为推导值时同步更新 | 类型与源明文/人工裁决冲突 |
| `INF.TYPE` 或承载关系 | `CABLE.MODE_POSE`、`CABLE.CODE_INFRA` | 唯一承载关系下更新推导值 | 一缆多设施、多缆多角色或设施类型冲突 |
| `INF.ORIGINE/EXTREMITE` | `INF.TYPE_LOG`、CODE 排序身份、关联 CABLE | 保持已冻结 CODE；重算角色与引用 | 修改导致稳定身份对应到不同源设施时，禁止复用旧 CODE |
| `BOITE.CODE/PTECH.CODE/SITE.CODE/IMB.CODE` | CABLE 端点、BOITE/PTECH/IMB/区域引用 | 通过稳定键更新所有引用 | 重复 CODE 或稳定键缺失 |
| `IMB.BPE_CODE` 或 BOITE 服务关系 | `BOITE.MODE_POSE/FUNCTION_ROLE`、覆盖统计 | 唯一共点/唯一区域关系下更新推导值 | 多候选、服务区冲突或人工关系被修改 |

### 6.2 重算与失效规则

1. 每个字段保存 `value_origin`：`SOURCE`、`TOPOLOGY`、`HUMAN`、`INFERRED` 或 `DEFAULT`。
2. 上游字段变化时，`INFERRED/DEFAULT` 值允许自动重算；`SOURCE/HUMAN` 值不得静默覆盖，只能生成冲突并等待人工裁决。
3. 依赖条件不再成立时，旧证据改为 `decision_status=STALE`，正式值清空或回退到仍有效的更高等级证据。
4. 每次重算生成新的证据记录，保留旧值、旧证据、新值、触发字段和规则版本，形成可逆审计链。
5. 稳定 CODE manifest 与对象稳定键分离：普通属性或几何微调不改变 CODE；对象身份、目标图层或源对象集合改变时必须重新审核身份。
6. 批量修改使用同一依赖引擎逐对象计算，先生成影响预览，再提交事务；任一严格字段冲突不回滚无关对象，但冲突对象不得进入正式通过集。

当前转换阶段实现依赖图、证据失效和批量重算核心，不实现 QGIS 表单按钮或完整智能设计交互界面。未来 QGIS/网页设计器必须调用同一核心，不能另写一套字段联动逻辑。

## 7. 验证与回归

必须先写失败测试，再实现：

- 25 条 Sling Wire 和 16 条派生 INF 都获得唯一、稳定 CODE，重复构建不漂移；
- INF 无源名称时 `NOM=CODE`；
- 唯一 PTECH/CABLE 关系能生成端点和 `TYPE_LOG`，歧义关系不能通过；
- Existing、施工中、规划默认的优先级正确，默认规则不泄漏到未授权 profile；
- 八图层状态矩阵逐层通过；Gorontalo 的 49 条 Existing PTECH 与 118 条 New PTECH 不被 profile 默认覆盖；
- 五个 CABLE 严格字段拒绝 `PROFILE_DEFAULT`；
- MODULO、束管数、规划态已用/可用纤芯在完整证据账本下允许通过；
- 容量、MODULO、已用/可用纤芯、端点、角色和设备 CODE 变更会按依赖矩阵重算或标记旧证据失效；
- 任一非空正式字段缺少证据记录、置信度、规则或来源引用时门禁失败；
- 标题栏项目运营方可按低等级项目默认填写，工程供应方只写备注；对象自身 `TELKOM` 证据可覆盖项目默认，但孤立图例文字不得全图套用；
- Morocco 固定成品数量、拓扑、样式和字段不回归；
- 完整测试、`validate_current_deliveries.py`、PyQGIS 重载与最终图纸视觉检查全部通过。

重建正式 Indonesia 前，按现有规则把旧 `final/Indonesia` 归档到 `data/archive/final_snapshots/`，归档名包含时间和提交号；不得覆盖或删除历史成品证据。

## 8. 验收结果

完成后报告必须把以下指标分开，不用单一完整率代替真实性：

- 严格字段通过率；
- 推断/default 字段通过率及等级分布；
- 未解析字段和冲突数量；
- INF CODE 唯一性与跨版本稳定性；
- INF 端点闭合率和角色唯一率；
- 人工确认与尚未人工确认的对象数量。
