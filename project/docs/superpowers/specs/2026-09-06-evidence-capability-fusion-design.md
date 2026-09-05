# 新图纸证据能力融合架构设计（2026-09-06）

## 1. 目标

将现有转换器从“先判断图纸像 Morocco 还是 Indonesia，再走整套专用流程”升级为“先识别图纸具备的证据能力，再组合满足门禁的通用处理模块”。新图可以只具备楼栋关系、只具备 Homepass 服务区、同时具备两者，或具备此前未见过的设计表达。已知能力按证据执行；未知表达保留为审计/复核材料，等待新数据集到来后再迭代，不为了提高完整率强行套用旧图规则。

本设计以提交 `44e7626` 的 Indonesia 正式交付为不可退化黄金基线，同时保护 Morocco 固定回归样本。融合开发不得直接覆盖 `project/data/output/final`，只有候选结果通过全部门禁后才能归档旧包并原子发布。

转换器是上游。网站、QGIS 插件和后续智能设计模块通过版本化公开契约适配转换结果；核心算法不等待或依赖某一版下游界面，也不直接导入下游内部模块。

## 2. 非目标

- 不在缺少新样本时预设所有国家、运营商或 CAD 方言。
- 不把国家名、工程名、固定坐标、固定 HANDLE 或颜色写入通用业务算法。
- 不让 LLM 绕过严格字段证据门禁或直接修改正式交付值。
- 不在本阶段实现 QGIS 表单内的智能设计级联编辑。
- 不保证未知图纸一次运行即可获得与人工成品相同的完整度；未知结构应安全降级并输出可行动的缺证据说明。

## 3. 核心原则

1. **结构证据优先于国家标签**：国家/profile 只保存图纸局部词汇、批准参数和冲突裁决，不能决定整条流水线。
2. **能力独立组合**：楼栋、Homepass、FDT 根树、物理支撑、器材表、区域传播等能力分别检测、分别执行。
3. **门禁前置**：能力检测只形成声明；输入证据不完整时模块不得修改正式业务结果。
4. **确定性正式化**：正式结果由可复算程序产生。LLM 只可输出候选解释和建议 profile 补丁，默认进入复核。
5. **保留来源**：每个接受值保留等级、来源类型、规则、引用、置信度、适用范围和裁决状态。
6. **只增不破坏**：公开接口优先添加字段，不删除或改名；必须变化时提升契约主版本并提供兼容适配器。
7. **候选与正式分离**：staging/candidate 可变化，final 只接收已通过回归和发布门禁的结果。

## 4. 总体数据流

```text
DWG/DXF
  -> 原始证据清点与版面分区
  -> Evidence Capability Detector（只检测，不改正式对象）
  -> Capability Plan（选择、依赖排序、冲突和缺证据）
  -> 通用能力模块确定性执行
  -> 八层候选交付 + 证据账本 + 未解析清单
  -> 固定样本/通用契约/QGIS视觉门禁
  -> 版本化 Conversion Package
  -> 网站、QGIS插件、智能设计模块自行适配
```

## 5. 证据能力模型

每项能力使用统一声明，不直接暴露实现类：

| 项 | 含义 |
|---|---|
| `capability_id` | 稳定能力名称，不含国家或工程名 |
| `detector_version` | 检测规则版本 |
| `required_evidence` | 启动所需的完整证据集合 |
| `optional_evidence` | 只提高置信度、不决定启动的证据 |
| `dependencies` | 必须先完成的能力 |
| `conflicts_with` | 不能同时修改同一语义的能力 |
| `writes` | 可修改的图层、字段和几何范围 |
| `abstain_conditions` | 多候选、冲突、距离过大或证据缺失条件 |
| `profile_authorizations` | 必须经图纸 profile 明确批准的动作 |
| `quality_gates` | 执行后必须满足的不变量 |

首批能力注册表：

- `premise.terminal_building`：`Imm + 可构面建筑边界 + 末端 PBO`。
- `premise.homepass_area`：`Home Number + 服务区 + FAT`。
- `network.rooted_site`：FDT/Rack/SRO 到正式 CABLE 的唯一有根拓扑。
- `network.logical_cable_contraction`：有来源 HANDLE、连续分支次序、单根且无环时生成设备间逻辑 CABLE。
- `support.device_colocation`：BOITE 与 PTECH 的明确共位挂载关系。
- `support.carrier_derivation`：有工程证据时从来源路线派生 INFRASTRUCTURE。
- `legend.local_codebook`：图纸内图例/表格作为局部词汇和属性证据，不直接制造业务对象。
- `project.participants`：标题栏、属性、嵌套块和可搜索 Logo/OLE 回退文字。
- `field.soft_inference`：profile 授权的一般字段推断和默认。
- `zone.service_partition`：一个父 ZPM 内多个实际服务根的非重叠分区。
- `zone.reference_propagation`：沿唯一正式关系传播 `REF_PLAQUE/REF_NRO/REF_PM/REF_SRO`。

若 `premise.terminal_building` 与 `premise.homepass_area` 同时满足门禁，计划器同时执行两者，并仅用不可变来源 HANDLE 去重；这才是混合策略。任何一项不完整都不因“看起来像某国图纸”而补齐。

## 6. 未知设计特征处理

检测器无法解释的新图层、块、表格或符号进入 `unresolved_evidence`，记录来源 HANDLE、图层、几何类型、相邻文字、所在版面和候选含义。它们不进入八层正式业务几何，也不触发已有 profile 默认。

系统报告应明确区分：

- 已知能力且已通过门禁；
- 已知能力但证据不完整；
- 已知能力发生冲突；
- 未知图纸表达；
- 需要外部业务库；
- 需要人工确认后才能新增 profile 规则。

获得新数据集后，先用人工复核确认含义，再把规律编码为通用检测器或图纸局部 profile，并增加正例、反例和固定回归；不能把一次聊天判断作为运行时答案库。

## 7. Profile 的新职责

Profile 只保存以下图纸局部事实：

- 图层、块、标题栏和图例的局部词汇；
- 版面/详图/物理图区分规则；
- 已审核的 CODE 语法和区域身份模板；
- 经人工批准的材料默认和冲突裁决；
- 允许闭合开放服务区、收缩逻辑路线等高风险能力开关；
- 能力所需的图纸校准容差。

Profile 不再承担“Morocco pipeline”或“Indonesia pipeline”的角色。自动画像可以提出候选 profile，但未经证据门禁或人工批准不得启用会修改正式几何、严格字段或资产身份的规则。

## 8. 严格字段、一般字段与 LLM

`CABLE.CODE/ORIGINE/EXTREMITE/TYPE_CABLE/CAPACITE`、CRS、服务根身份和区域边界继续要求 CAD 明文、确定性拓扑或人工确认。一般字段可使用经批准的规则推断或默认，但必须保留证据等级和适用范围。

LLM 的允许用途：

- 解释未见过的图例、标题栏和字段缩写；
- 对未知表达提出候选能力与候选 profile 片段；
- 汇总冲突证据和推荐人工复核问题。

LLM 的输出不能直接创建正式对象、覆盖源/人工值、生成严格 CODE/容量/端点、改变 CRS，或将未知区域晋级为 ZPM/ZNRO。

## 9. 上游公开契约

转换器发布 `Conversion Package v1`，至少包含：

- `contract_version`；
- `conversion_run_id`、转换器提交号、规则版本和源文件 SHA-256；
- `source_crs/output_crs/crs_status`；
- 八层图层数量与缺层原因；
- `detected_capabilities`、`selected_capabilities`、拒绝原因和执行顺序；
- 正式 GPKG、QGZ、Shapefile、报告、预览和证据包的相对路径及 SHA-256；
- 质量门禁结果；
- 未解析问题及其责任类型；
- 字段证据、方向证据、几何历史和引用关系索引。

路径必须相对于包根目录或可解析，禁止把开发机绝对路径作为下游唯一入口。网站和插件可以展示额外字段，但不得依赖转换器内部 Python 类或具体模块文件。

现有 CLI/HTTP 响应中的字段默认保留；新增 `contract_version`、能力清单和 manifest 路径。若下游仍使用旧结构，由独立 adapter 将 v1 包转换成旧响应，不把旧界面要求写回核心算法。

## 10. Indonesia 黄金基线

提交 `44e7626` 的 `project/data/output/final/Indonesia` 是融合开发的固定基线。允许报告时间戳、内部证据排列等非业务内容变化；以下内容不得退化：

- 总计 981 个要素：SITE 2、BOITE 43、PTECH 167、IMB 682、CABLE 43、INFRASTRUCTURE 41、ZPM 2、ZNRO 1；
- 43/43 FAT 与对应 PTECH 精确共点；
- 43/43 FAT 是正式 CABLE 的精确端点并与记录来源路线一致；
- 43 条 CABLE 的严格字段、容量、方向、角色、服务根和来源证据不退化；
- 25 条 Sling Wire 保持 `INFRASTRUCTURE/AERIEN`，不获得光学容量或光缆端点语义；
- 16 条派生 INF 连续覆盖 43 条正式 CABLE，41 条 INF 两端引用 PTECH；
- 682 个 Homepass、679 个数字正式 CODE、3 个具名学校和 682 个 `BPE_CODE` 保持；
- 两个 ZPM 分别对应 FDT-01/FDT-02，互不重叠且并集等于上级 ZNRO；
- QGIS 八层、图例计数、图层顺序、比例尺标注策略和当前视觉效果不退化。

候选结果与基线逐对象比较，使用稳定 CODE 或不可变来源 HANDLE 对齐；二进制文件不要求字节完全一致，但正式属性、规范化几何摘要、拓扑不变量和渲染快照必须通过。

## 11. Morocco 固定回归

Morocco 继续验证楼栋/PBO路线、FDT多端口保留、单服务根 ZPM、源纤芯表和现有 QGIS 风格。通用化重构不得为了兼容 Indonesia 而改变其 125 个业务要素、既有严格字段、几何和服务关系。两幅固定图必须在同一次集成验收中重建，禁止只验证当前修改涉及的国家。

## 12. 测试与发布门禁

测试分四层：

1. 能力检测器正例、反例和冲突单元测试；
2. 混合图纸合成测试，验证两个 premise resolver 可共存且不重复对象；
3. Indonesia/Morocco 固定样本逐对象与拓扑回归；
4. Conversion Package、CLI、HTTP、QGIS 插件适配契约测试。

每次候选发布必须运行全量 pytest、`validate_current_deliveries.py`、正式交付完整性检查、QGIS 重载和关键比例尺截图比较。候选不满足任一硬门禁时保留 staging 和差异报告，`final` 不变。

正式发布流程：冻结旧 final 清单与哈希，复制候选到临时发布目录，复核完整性，原子替换 canonical final，再验证发布后哈希。旧包进入可恢复归档，不删除。

## 13. 分阶段实施

1. **基线冻结**：固化 `44e7626` 两国语义、几何、拓扑、样式和交付清单。
2. **行为不变重构**：建立能力声明、检测结果和计划器数据模型；现有 profile 通过兼容适配生成相同计划。
3. **移除国家分支**：逐项把预处理、服务关系、网络收缩、字段和区域中的国家名判断迁移为能力依赖或 profile 授权，每迁移一项立即双国回归。
4. **混合组合**：允许兼容能力同时执行，增加写集合冲突、依赖排序和 abstain 机制。
5. **公开契约**：输出 Conversion Package v1，并保持现有 CLI/HTTP 字段兼容。
6. **下游适配验证**：获得队友真实仓库/分支后，只针对公开契约编写 adapter 和契约测试，不整体合并旧转换器或旧 final。
7. **新样本迭代**：第三张真实图纸只做影子运行；人工确认新特征后再扩展能力库和 profile。

## 14. 完成标准

- 核心策略选择不读取国家名或工程名；
- Morocco、Indonesia 可由相同计划器生成各自能力计划；
- 合成混合样本能同时运行楼栋与 Homepass 路线；
- 未知图纸能生成完整诊断包且不制造业务对象；
- `44e7626` Indonesia 黄金基线和 Morocco 固定回归全部通过；
- Conversion Package v1 有版本、哈希、相对路径、能力、质量和未解析信息；
- 下游无需导入转换器内部模块即可完成上传、进度展示、结果下载和 QGIS 审核；
- 任何失败不会覆盖 canonical `final`。
