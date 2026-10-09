# EJA02 分阶段辅助设计 MVP 实施计划

日期：2026-09-30

状态：实施完成（研究型MVP；未提交、未发布正式成果）

对应规格：`project/docs/superpowers/specs/2026-09-30-eja02-assisted-design-mvp-design.md`

执行方式：当前隔离工作树内联执行；测试驱动；不使用子智能体；不提交、不推送、不合并；不生成正式 GPKG、Shapefile、QGZ 或逐纤工作簿。

## 0. 实施约束

- 工作目录固定为 `C:\Users\ssss\.codex\worktrees\ftth-roadmap-docs\CAD2GIS`。
- `D:\挑战杯\2026年挑战杯\组委会提供资料` 只读；执行前后比较源 Shapefile 侧车文件摘要。
- 使用 `D:\挑战杯\2026年挑战杯\CAD2GIS\project\.venv\Scripts\python.exe`。
- 测试设置 `PYTHONUTF8=1`、`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`、`PYTHONPATH=project`。
- 保留工作树中现有未提交研究规则、文档和测试；不覆盖或清理无关修改。
- 每项功能先写失败测试，再写最小实现，再运行聚焦测试和相关回归。
- 遇到现有测试失败时先按 `systematic-debugging` 定位；不得为了绿色结果修改冻结历史真值。
- 完成声明前按 `verification-before-completion` 运行聚焦、子系统和全量验证。

## Task 1：冻结开发前基线与真实源摘要

**目标：** 在修改算法前记录当前工作树、测试基线和 EJA02 源资料摘要，证明后续开发没有改写赛方数据。

**只读检查：**

- `project/docs/superpowers/specs/2026-09-30-eja02-assisted-design-mvp-design.md`
- `project/config/engineering_evidence/morocco_templates.yaml`
- `project/config/engineering_rules/research/morocco_observed.yaml`
- EJA02 `Shape` 目录的八层 Shapefile 及侧车文件

**步骤：**

1. 记录 `git status --short`，保留现有修改清单。
2. 对 EJA02 `.shp/.shx/.dbf/.prj/.cpg` 生成排序后的 SHA-256 集合摘要，只写入忽略目录 `project/data/output/_tmp`。
3. 运行当前设计、规则、场勘场景聚焦测试，记录已知冻结清单失败。
4. 确认规格文档 `diff --check` 通过。

**验证命令：**

```powershell
python -m pytest project/tests/design project/tests/survey_scenarios -q
git diff --check
```

**停止条件：** 若出现除已知 `test_profile_refresh_uses_new_manifest_without_mutating_v31_history` 之外的基线失败，先调查，不进入任务二。

## Task 2：让场勘合成框架保留真实需求与真实场勘登记

**目标：** 现有合成器会重写 BUILDING_ACCESS 需求和道路登记；EJA02 必须保留源 IMB 的 804 户、地址、楼层和接入属性。

**修改：**

- `project/cad2gis/survey_scenarios/models.py`
- `project/cad2gis/survey_scenarios/synthesis_policy.py`
- `project/cad2gis/survey_scenarios/synthesis.py`
- `project/cad2gis/survey_scenarios/demand_synthesis.py`
- `project/cad2gis/survey_scenarios/survey_enrichment.py`
- `project/cad2gis/survey_scenarios/__init__.py`

**测试：**

- `project/tests/survey_scenarios/test_synthesis_policy.py`
- `project/tests/survey_scenarios/test_demand_synthesis.py`
- `project/tests/survey_scenarios/test_survey_enrichment.py`
- 新增 `project/tests/survey_scenarios/test_eja02_scenarios.py`

**步骤：**

1. 写失败测试：策略允许 `demand.strategy: PRESERVE_SOURCE`。
2. 写失败测试：策略允许 `survey_register: null`，表示保留源登记而不构造合成道路地址。
3. 写失败测试：`PRESERVE_SOURCE` 校验 `NB_LOC_RES + NB_LOC_PRO = NB_LOC_TOT`，不改值、不补零。
4. 写失败测试：未知、负数、非整数需求分别返回稳定错误码。
5. 最小实现需求保留策略和空登记策略。
6. 保持现有 `BUILDING_TIERS`、`HOMEPASS_FAT` 行为完全兼容。
7. 运行聚焦测试，随后运行全部 `survey_scenarios` 测试。

**预期：** EJA02 的 47 个 IMB 保持住宅 804、商业 0、总计 804，源地址和接入字段不被合成值覆盖。

## Task 3：增加只读 Shapefile 完整成果加载器

**目标：** EJA02 源成果是八层 Shapefile，不应为了运行测试先转换成正式 GPKG。

**修改：**

- `project/cad2gis/survey_scenarios/full_source.py`
- `project/cad2gis/survey_scenarios/__init__.py`

**测试：**

- `project/tests/survey_scenarios/test_full_source.py`
- `project/tests/survey_scenarios/test_eja02_scenarios.py`

**步骤：**

1. 写失败测试：`load_full_design_directory()` 要求八个规范图层且不接受符号链接逃逸。
2. 写失败测试：缺少 `.shp/.shx/.dbf/.prj`、图层重复、CRS不一致、数量不匹配时拒绝。
3. 写失败测试：加载前后源侧车摘要必须一致。
4. 写失败测试：逻辑摘要不包含开发者本机绝对路径。
5. 最小实现只读目录加载和确定性摘要；复用现有字段、编码和CRS校验逻辑，避免复制两套规则。
6. 使用合成 Shapefile 夹具验证跨目录移动后语义摘要稳定。
7. 使用本机 EJA02 目录运行一次只读集成检查，确认对象数：`1/108/122/47/155/169/1/1`。

**停止条件：** 加载过程源摘要变化立即停止；不自动修复或重写任何侧车文件。

## Task 4：实现 EJA02 三套反向场勘策略

**目标：** 形成可重复、无泄露的最小、现网复用、缺失冲突三类内存场景。

**新增：**

- `project/config/survey_scenarios/eja02_minimal.yaml`
- `project/config/survey_scenarios/eja02_reuse.yaml`
- `project/config/survey_scenarios/eja02_conflict.yaml`
- `project/tests/survey_scenarios/test_eja02_scenarios.py`

**修改：**

- `project/cad2gis/survey_scenarios/resource_synthesis.py`
- `project/cad2gis/survey_scenarios/synthesis.py`
- `project/cad2gis/survey_scenarios/validation.py`
- `project/cad2gis/survey_scenarios/synthesis_policy.py`
- `project/cad2gis/survey_scenarios/models.py`

**步骤：**

1. 写失败测试：最小场景公开 1 SITE、47 IMB，其余六层为空；隐藏侧保持完整计数。
2. 写失败测试：公开 `IMB.BPE_CODE` 全空，且候选证据、转换记录、摘要不出现真实 PBO/BPE 编码。
3. 写失败测试：公开需求合计 804，47 个 IMB 的 CODE 和几何与源事实一致。
4. 为资源规则增加 `SOURCE_RESOURCE_SUBSET`：从 `FILTER_SOURCE` 的 PTECH/INFRA 中按稳定策略选择明确的 `DEPLOYE` 地下资源。
5. 写失败测试：资源子集选择只使用类型、状态、显式端点和稳定排序；每个公开资源记录 `SYNTHETIC/TEST_ASSUMPTION` 选择依据。
6. 写失败测试：复用场景不能公开 BOITE、CABLE、ZPM、ZNRO 或具体服务关系。
7. 写失败测试：冲突场景确定性注入楼层/入口属性缺失、位置偏移、状态或容量冲突，同时保留原值证据。
8. 最小实现三套 YAML 和资源过滤器。
9. 不调用 `write_survey_scenario_package()`；本期只验证内存场景和策略摘要。
10. 更新场景策略严格性测试，使九套策略均能加载且 ID、种子互异。

**重要边界：** 复用场景公开的真实几何是受控测试输入，不代表这些设施在真实设计前已经存在；必须标为测试假设。

## Task 5：登记 EJA02 可执行派生规则和 MVP 配置

**目标：** 算法参数必须来自显式规则，不在 Python 中散落魔法数字。

**修改：**

- `project/config/engineering_rules/research/morocco_observed.yaml`
- `project/config/engineering_evidence/morocco_templates.yaml`
- `project/cad2gis/design/rule_registry.py`（仅在现有契约无法表达时）

**新增：**

- `project/config/design/eja02_mvp.yaml`
- `project/tests/design/test_eja02_rule_pack.py`

**步骤：**

1. 写失败测试：新增 `MRC-EJA02-PBO-PER-BUILDING-001` 为 `DERIVED_RULE + RESEARCH_VALIDATED`，依赖 PBO12 观察规则。
2. 参数只表达 `ceil(demand/capacity)` 和未确认业务单位，不包含真实 PBO 编码或建筑映射。
3. 登记完整成果中 BPE `CAPACITE=144` 的统计观察；若作为算法约束，单独建立研究规则并明确产品目录未确认。
4. `eja02_mvp.yaml` 登记三个聚合目标、可验证指标、测试假设、确定性种子和版本。
5. 聚合数量范围、分支目标和相对成本必须标为 `TEST_ONLY`，不能在 `RESEARCH` 模式静默启用。
6. 写失败测试：正式模式排除全部 EJA02 研究规则；研究模式只能执行研究规则；场景模式才能执行测试假设。
7. 写失败测试：德国运营商专属规则不进入 EJA02；跨国通用派生原则可进入。

## Task 6：实现阶段运行、决定和局部重算领域契约

**目标：** 先建立稳定的阶段状态和依赖模型，再实现具体规划器。

**新增：**

- `project/cad2gis/design/stages.py`
- `project/tests/design/test_stages.py`

**修改：**

- `project/cad2gis/design/__init__.py`

**步骤：**

1. 写失败测试并实现 `AssistedDesignStage` 固定顺序。
2. 写失败测试并实现不可变 `StageRun`、`StageDecision`、`StageDependency`、`StageReviewReport`、`RecomputePlan`。
3. 所有模型采用严格字段、严格枚举、时区感知时间和 JSON 安全序列化。
4. 业务摘要排除 `generated_at/decided_at`，相同输入产生相同阶段和候选 ID。
5. 依赖不存在、重复 ID、依赖图成环、非法决定转换时抛出稳定错误码。
6. 实现最小失效集合：上游输入变化只使后代失效。
7. 实现锁定保持、锁定冲突、拒绝候选同版本抑制和 `NEEDS_INFORMATION` 下游阻断。
8. 加入往返序列化和乱序输入摘要稳定测试。

**复用原则：** 候选内容继续使用现有 `CandidateObject`、`CandidateRelation`；不另建平行网络对象模型。

## Task 7：实现输入审计和需求标准化阶段

**新增：**

- `project/cad2gis/design/eja02_planner.py`
- `project/cad2gis/design/stage_review.py`
- `project/tests/design/test_eja02_input_audit.py`

**修改：**

- `project/cad2gis/design/readiness.py`
- `project/cad2gis/design/__init__.py`

**步骤：**

1. 写失败测试：只接受 `EJA02-MRJ02` 作用域和显式 `RESEARCH/SCENARIO` 执行上下文。
2. 写失败测试：根 SITE 缺失或不唯一、IMB 编码/几何缺失、需求非法、CRS未知时给出分级结果。
3. 写失败测试：`BPE_CODE` 非空、公开设计层非空、来源包含隐藏角色时返回 `HIDDEN_TRUTH_LEAK_DETECTED` 或 `ANSWER_FIELD_NOT_MASKED`，并阻止所有下游阶段。
4. 写失败测试：需求标准化生成 47 条记录，住宅804、商业0、总计804。
5. 写失败测试：未知需求保持未知，不补零；需求不守恒返回 `DEMAND_NOT_CONSERVED`。
6. 最小实现 `INPUT_AUDIT` 和 `DEMAND_NORMALIZATION` 阶段。
7. 审查报告记录规则引用、对象引用、字段引用、严重程度和修复建议。

## Task 8：实现单PM服务域和PBO规划

**新增：**

- `project/cad2gis/design/pbo_planning.py`
- `project/tests/design/test_pbo_planning.py`

**修改：**

- `project/cad2gis/design/eja02_planner.py`
- `project/cad2gis/design/stage_review.py`
- `project/cad2gis/design/__init__.py`

**步骤：**

1. 写失败测试：单 PM 服务域包含全部47栋，但不复制隐藏 ZPM 几何。
2. 写失败测试：`pbo_count = ceil(total_demand / 12)`。
3. 参数化验证10、14、16、18、20户分别产生1、2、2、2、2个PBO。
4. 写失败测试：EJA02产生93个PBO候选，分配需求合计804，总候选容量1116，逻辑余量312。
5. 写失败测试：每个PBO分配需求为正且不超过12；每栋需求恰好分完。
6. 稳定候选ID只依赖场景、建筑、逻辑序号和规则版本，不含真实PBO编码。
7. 没有入口/楼层点时使用建筑代表点，但设置 `logical_location_only=true`，禁止形成施工长度。
8. 多PBO同几何不得被去重。
9. 候选来源只允许公开 IMB、PM 和规则引用；测试中放置诱饵 `BPE_CODE`，确保算法不访问。
10. 每个PBO同步生成建筑服务候选关系，并运行需求、容量、重复和遗漏审查。

**第一里程碑：** 完成本任务后，系统已经能够用真实 EJA02 公开场勘安全地推导93个PBO候选。

## Task 9：实现BPE聚合多方案和逻辑树

**新增：**

- `project/cad2gis/design/aggregation.py`
- `project/cad2gis/design/logical_tree.py`
- `project/tests/design/test_aggregation.py`
- `project/tests/design/test_logical_tree.py`

**修改：**

- `project/cad2gis/design/eja02_planner.py`
- `project/cad2gis/design/stage_review.py`
- `project/cad2gis/design/scoring.py`

**步骤：**

1. 写失败测试：无承载时聚合器只生成逻辑 BPE，不生成井位或线路。
2. 写失败测试：每个PBO恰有一个BPE父节点，每个BPE恰有一个上游，所有需求可达PM。
3. 实现三种目标配置：`BALANCED_CAPACITY`、`FEWER_AGGREGATORS`、`CARRIER_AWARE`。
4. 所有数量范围、分支限制和权重从 `eja02_mvp.yaml` 与激活规则读取。
5. `CARRIER_AWARE` 缺少公开承载时返回 `UNVERIFIABLE`，不能退化成虚假零长度最优。
6. 实现确定性分组和稳定平局处理；同输入、规则、种子得到相同结果。
7. 写失败测试：根唯一、全可达、无环、无多父节点、无孤立需求。
8. 写失败测试：锁定 PBO-BPE 关系保留；约束冲突返回 `LOCK_CONFLICT`。
9. BPE候选数量与隐藏真实15的差异不作为运行硬错误。
10. 对每个方案输出负载、余量、最大分支、方差、假设和不可验证项。

## Task 10：实现接入方式、PTECH和承载路由门禁

**新增：**

- `project/cad2gis/design/access_planning.py`
- `project/tests/design/test_access_planning.py`
- `project/tests/design/test_eja02_routing.py`

**修改：**

- `project/cad2gis/design/eja02_planner.py`
- `project/cad2gis/design/network_graph.py`（仅补充通用能力）
- `project/cad2gis/design/readiness.py`
- `project/cad2gis/design/stage_review.py`

**步骤：**

1. 写失败测试：每个PBO生成独立楼内PTECH逻辑候选；93个PBO得到93个逻辑楼内点。
2. 同建筑多个PTECH可以几何重合，但保持不同身份和容量关系。
3. 最小场景无公开承载时，路由阶段返回 `ROUTABLE_CARRIER_MISSING`，不产生CABLE/INFRA几何。
4. 复用场景把公开PTECH和INFRA转换成承载图，保留来源、状态、类型和显式端点。
5. 相交但没有共同节点的线不自动连通；多候选捕捉返回待确认。
6. BPE仅能落在公开承载节点、显式PTECH或人工锁定位置；不得复制隐藏坐标。
7. 复用场景路由只沿公开承载；输出每段 `source_object_ids` 和 `support_ids`。
8. 无权属、禁入区、穿越和审批资料时始终 `construction_grade=false`。
9. 路由失败只阻断受影响分支并明确原因；不得让无路由建筑从覆盖统计中消失。

## Task 11：实现光缆需求、容量审查和阶段编排

**新增：**

- `project/cad2gis/design/cable_planning.py`
- `project/tests/design/test_cable_planning.py`
- `project/tests/design/test_eja02_planner.py`

**修改：**

- `project/cad2gis/design/eja02_planner.py`
- `project/cad2gis/design/stage_review.py`
- `project/cad2gis/design/constraints.py`
- `project/cad2gis/design/metrics.py`
- `project/cad2gis/design/scoring.py`
- `project/cad2gis/design/__init__.py`

**步骤：**

1. 从逻辑树计算每条上游边的需求容量，不先假定标准芯数。
2. 有激活的标准芯数规则时选择最小满足容量的规格；否则输出 `CAPACITY_RULE_MISSING` 和需求值。
3. 建筑服务关系形成 `RACCORDEMENT` 需求；设备树边形成分配光缆需求。
4. 检查容量沿树汇总、非负、上游不小于下游有效需求。
5. 编排十个阶段；任何硬阻断停止其后代，已完成阶段保持可审计。
6. 每阶段产生候选增量、审查报告和稳定摘要。
7. 生成至少三套聚合目标方案；只对通过硬约束且指标可验证的部分评分。
8. 不可验证指标不进入归一化分母；报告实际分母、权重和缺失项。
9. `FIBRE_DETAIL` 保持阻断；本期不生成逐纤、熔接、端口、分光或机架。

## Task 12：接入人工审查、锁定和局部重算

**新增：**

- `project/tests/design/test_eja02_review_recompute.py`

**修改：**

- `project/cad2gis/design/eja02_planner.py`
- `project/cad2gis/design/review.py`
- `project/cad2gis/design/session.py`
- `project/cad2gis/design/workspace.py`
- `project/cad2gis/design/versioning.py`（仅在现有版本守卫不足时）

**步骤：**

1. 先证明现有 `PersistentReviewSession` 能表达 REVIEWED、APPROVED、REJECTED、NEEDS_INFORMATION；只为 `LOCK` 和阶段依赖增加最小扩展。
2. 写失败测试：接受的上游候选可进入下游组合。
3. 写失败测试：拒绝候选在同一输入/规则版本中不再出现。
4. 写失败测试：锁定PBO、BPE、关系或位置在局部重算中保持字节级相同业务记录。
5. 写失败测试：锁定约束不可满足时停止并列出冲突，不自动解锁。
6. 输入需求变化只重算相关建筑PBO及其祖先聚合分支。
7. 规则版本变化使引用该规则的阶段及后代失效，不影响独立输入审计记录。
8. 过期场景不能创建设计版本；版本守卫包含阶段、规则、输入和决定摘要。
9. 不新增正式发布通道；继续使用现有批准后发布门禁。

## Task 13：实现隔离的隐藏真值评测

**新增：**

- `project/cad2gis/design/truth_evaluation.py`
- `project/tests/design/test_truth_evaluation.py`

**修改：**

- `project/cad2gis/survey_scenarios/evaluation.py`（复用通用指标时）
- `project/cad2gis/design/__init__.py`

**步骤：**

1. 写失败测试：候选未冻结或场景摘要不匹配时拒绝评测。
2. 评测API只接收冻结候选包和独立隐藏真值句柄，不接收规划器实例。
3. 禁止把真实对象编码、真实边或真实坐标写回候选包、运行摘要和阶段决定。
4. 实现聚合指标：PBO数量差、每栋PBO数一致率、BPE数量差、根树有效性、边匹配、拓扑编辑距离、可路由时的几何距离。
5. 将“与真值不同”和“违反工程硬约束”分开报告。
6. 运行一次本机 EJA02 隔离评测，确认运行候选推导93个PBO，但不以此自动批准方案。
7. 用文件访问守卫测试候选生成阶段没有读取隐藏层。

## Task 14：公共接口、只读结果和文档对齐

**修改：**

- `project/cad2gis/design/__init__.py`
- `project/docs/ARCHITECTURE.md`
- `project/docs/USER_GUIDE.md`
- `project/docs/architecture/FiberWeave统一产品与研发路线_20260929.md`
- `project/docs/architecture/四套摩洛哥FTTH场勘与完整设计逆向研究_20260929.md`
- `project/docs/progress/CHANGELOG.md`
- `project/docs/progress/HANDOFF.md`

**测试：**

- `project/tests/design/test_public_api.py`
- `project/tests/design/test_design_workflow_smoke.py`
- 新增 `project/tests/design/test_eja02_workflow_smoke.py`

**步骤：**

1. 只导出稳定模型和编排入口，不导出内部启发式函数。
2. 增加一个全内存端到端测试：场景 -> 审计 -> 需求 -> 93 PBO -> 多聚合方案 -> 逻辑树 -> 路由阻断/复用 -> 审查 -> 锁定 -> 局部重算。
3. 文档明确当前达到 P6 研究型辅助设计，不声称P7整网正式自动设计完成。
4. 明确最小场景没有施工路由，复用场景仍非施工批准。
5. 记录所有测试假设、缺失资料和替换入口。
6. 不更新正式数据基线，不写出 GPKG、Shapefile 或 QGZ。

## Task 15：最终验证与证据交付

**步骤：**

1. 运行新增 EJA02 聚焦测试。
2. 运行全部 `project/tests/design` 和 `project/tests/survey_scenarios`。
3. 运行全仓库测试，记录已知历史失败并确认没有新增失败。
4. 运行 `git diff --check`。
5. 重新计算 EJA02 源侧车集合摘要，与任务一比较。
6. 检查工作树中没有正式 GPKG、Shapefile、QGZ、光路表、机架表或接续表。
7. 检查没有提交、推送、合并或修改 `develop`。
8. 输出实现清单、测试证据、已知限制、研究规则引用和下一阶段建议。

**聚焦命令：**

```powershell
python -m pytest `
  project/tests/survey_scenarios/test_eja02_scenarios.py `
  project/tests/design/test_eja02_rule_pack.py `
  project/tests/design/test_stages.py `
  project/tests/design/test_eja02_input_audit.py `
  project/tests/design/test_pbo_planning.py `
  project/tests/design/test_aggregation.py `
  project/tests/design/test_logical_tree.py `
  project/tests/design/test_access_planning.py `
  project/tests/design/test_eja02_routing.py `
  project/tests/design/test_cable_planning.py `
  project/tests/design/test_eja02_planner.py `
  project/tests/design/test_eja02_review_recompute.py `
  project/tests/design/test_truth_evaluation.py `
  project/tests/design/test_eja02_workflow_smoke.py -q
```

**子系统命令：**

```powershell
python -m pytest project/tests/design project/tests/survey_scenarios -q
```

**全量命令：**

```powershell
python -m pytest project/tests -q
git diff --check
```

## 16. 里程碑与停止点

### M1：安全输入成立

完成任务一至四。能够用真实EJA02只读成果生成三套内存场景，需求守恒且无答案泄露。

### M2：确定性需求到PBO成立

完成任务五至八。公开场勘独立推导93个PBO候选，并给出完整容量与来源审查。

### M3：逻辑整网辅助成立

完成任务九至十一。形成多套BPE聚合和单PM逻辑树；最小场景正确停在承载缺失门。

### M4：人机协同闭环成立

完成任务十二。设计人员决定可锁定，局部变化只重算影响范围。

### M5：研究评测闭环成立

完成任务十三至十五。候选生成与隐藏真值隔离，完成量化评测和全量回归。

以下情况必须暂停实施并报告，而不是扩大假设：

- 真实 EJA02 统计与已确认基线不一致；
- `BPE_CODE` 或隐藏图层无法被可靠隔离；
- 为获得空间路由必须读取未公开完整设计线路；
- 现有候选/审查模型无法兼容且需要破坏性迁移；
- 新增测试暴露源资料被修改；
- 除已知冻结清单问题外出现大面积既有回归。
