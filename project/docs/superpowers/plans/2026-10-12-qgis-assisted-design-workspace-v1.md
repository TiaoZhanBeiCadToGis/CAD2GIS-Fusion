# FiberWeave QGIS 智能设计工作区 V1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付可安装的 `FiberWeave-QGIS-1.1.0-preview.zip`，让设计人员以 EJA02-MRJ02 为首个真实样本完成候选方案比较、地图与证据联动、审核决定恢复和不可变草案生成。

**Architecture:** 保留现有统一摩洛哥算法、候选冻结、工程证据和评分为唯一业务核心，新增一个可移植、摘要绑定的智能设计工作区包。QGIS 通过纯 Python 适配器调用共享审核命令层，源事实始终只读，所有决定进入追加式日志，草案进入新版本目录。

**Tech Stack:** Python 3.11、GeoPandas/Shapely/PyProj、SQLite/GeoPackage、PyYAML、PyQGIS 3.44/PyQt、pytest、PowerShell 发行脚本。

**Spec:** `project/docs/superpowers/specs/2026-10-12-qgis-assisted-design-workspace-v1-design.md`

## Global Constraints

- 所有输出保持 `publication_status=NOT_PUBLISHED` 和 `construction_grade=false`。
- 原始场勘、源 GeoPackage、隐藏真值和既有设计版本均不可原地修改。
- `IMB.BPE_CODE` 等设计结果字段不能进入公开规划输入。
- 领域 JSON 和摘要是业务权威；GeoPackage 仅是空间交换与显示载体。
- 未知几何不得补画成可施工路由；逻辑分配线必须标记 `LOGICAL_ASSOCIATION`。
- V1 面向 Windows 与 QGIS 3.44.x，本地单人工作流，不增加在线多人协同。
- 主插件预览版本为 `1.1.0-preview`，旧候选审核与只读拓扑入口保留为兼容入口。
- 本计划采用 Native 执行，由当前主代理逐任务实现，不使用子智能体。
- 每个任务遵循先失败测试、再最小实现、再验证和提交的顺序。

## Review Focus

- 审核日志已提交但状态缓存或清单更新时进程异常：Task 3 必须证明重开后以日志为权威恢复并修复派生状态。
- Windows 下 GeoPackage 或日志句柄未关闭导致无法原子替换：Task 2、3、4 必须在替换/重命名前显式关闭句柄。
- 不同方案复用相同候选 ID：Task 3、5 必须以 `(workspace_id, option_key, candidate_id)` 定位，禁止跨方案串写。
- 候选无几何、CRS 未知或相对坐标：Task 1、2、5、6 必须保留文字审核，同时禁止地图叠加和猜测路由。
- QGIS 有未保存操作时关闭、重载或卸载：Task 5、6 必须保留旧会话和宿主资源，直到用户明确保存或放弃。

---

## Round 1：工作区桥接与持久化

### Task 1: 统一候选转工作区领域模型

**Files:**
- Create: `project/cad2gis/design/engineering_scoring.py`
- Create: `project/cad2gis/design/engineering_workspace_adapter.py`
- Create: `project/config/design/eja02_candidate_scoring_v1.yaml`
- Modify: `project/cad2gis/design/__init__.py`
- Test: `project/tests/design/test_engineering_workspace_adapter.py`

**Interfaces:**
- Consumes: `UnifiedAssistedDesignResult`, `freeze_unified_option`, `freeze_candidate_engineering_snapshot`, `evaluate_candidate_engineering`, `rank_candidate_scorecards`。
- Produces: `load_candidate_scoring_policy(path: Path) -> CandidateScoringPolicy`、`EngineeringOptionArtifacts`、`build_engineering_options(result: UnifiedAssistedDesignResult, policy: CandidateScoringPolicy) -> tuple[EngineeringOptionArtifacts, ...]`、`build_engineering_scenario(result: UnifiedAssistedDesignResult, artifacts: EngineeringOptionArtifacts) -> Scenario`。

- [ ] **Step 1: 编写评分策略加载失败测试**

  覆盖重复指标、非有限权重、项目/层级/分配范围不匹配和未知归一化方向；断言返回稳定的 `StageContractError`，并验证 EJA02 策略固定使用四个 0–1 指标：`DEMAND_COVERAGE_RATIO=0.35`、`ROOT_REACHABLE_BOX_RATIO=0.30`、`ROUTE_BOX_COVERAGE_RATIO=0.20`、`BOX_REUSE_RATIO=0.15`。

- [ ] **Step 2: 运行策略测试并确认失败**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace_adapter.py -k scoring -q`
  Expected: FAIL，因为 `engineering_scoring` 尚不存在。

- [ ] **Step 3: 实现 `load_candidate_scoring_policy` 和研究测试策略配置**

  YAML 必须包含 `authority=RESEARCH_TEST_POLICY`、`rule_refs` 和明确的项目/层级/范围；加载器只负责结构化解析并调用现有不可变策略模型，不另写评分算法。

- [ ] **Step 4: 编写候选桥接失败测试**

  使用现有合成统一结果夹具断言：所有可冻结方案均生成一个 `EngineeringOptionArtifacts`；排名不依赖输入顺序；方案中的建筑—盒体关系数与冻结分配数一致；盒体、路由和分配保持稳定 ID；缺失路由几何只产生 `GEOMETRY_UNAVAILABLE`，不会产生候选线；同名候选跨方案仍保持方案隔离。

- [ ] **Step 5: 运行桥接测试并确认失败**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace_adapter.py -k 'bridge or geometry or option' -q`
  Expected: FAIL，因为 `EngineeringOptionArtifacts` 和桥接函数尚不存在。

- [ ] **Step 6: 实现工作区领域桥接**

  `EngineeringOptionArtifacts` 固定包含 `candidate_package`、`engineering_snapshot`、`scorecard` 和 `scenario`。场景将盒体/路由映射为 `CandidateObject`，建筑分配映射为 `CandidateRelation`；只复用原生候选几何，逻辑分配本身不冒充物理路由。硬失败和 `hard_unverifiable` 必须进入候选约束，确保后续审核层无法绕过。

- [ ] **Step 7: 运行测试并提交**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace_adapter.py project/tests/design/test_candidate_evaluation.py project/tests/design/test_unified_pipeline.py -q`
  Expected: PASS。

  Commit: `feat: bridge unified candidates into engineering workspace records`

### Task 2: 可移植工作区写入、加载和空间交叉校验

**Files:**
- Create: `project/cad2gis/design/engineering_workspace.py`
- Create: `project/cad2gis/design/engineering_workspace_gpkg.py`
- Modify: `project/cad2gis/design/__init__.py`
- Test: `project/tests/design/test_engineering_workspace.py`

**Interfaces:**
- Consumes: Task 1 的 `EngineeringOptionArtifacts` 和 `Scenario`。
- Produces: `WorkspaceState`、`EngineeringWorkspaceError(code, context)`、`EngineeringWorkspacePackage`、`write_engineering_workspace(result, options, source_gpkg, output_dir, *, output_crs, generated_at) -> EngineeringWorkspacePackage`、`load_engineering_workspace(path, *, writable=False) -> EngineeringWorkspacePackage`。

- [ ] **Step 1: 编写工作区往返和目录契约测试**

  断言生成规格中规定的目录；清单仅使用相对路径；不可变文件具有 SHA-256/size；相同业务输入在不同时刻生成相同业务摘要；源 GPKG 写入前后摘要不变；输出目录已存在、符号链接或位于源文件内部时拒绝写入。

- [ ] **Step 2: 编写 GeoPackage 交叉校验测试**

  断言 `candidate_boxes`、`candidate_routes`、`candidate_assignments`、`candidate_issues` 四层存在；稳定 ID、`option_key`、来源 ID、证据状态、审核状态和记录摘要与 JSON 一致。篡改任一 JSON、GPKG 行、CRS 或清单指纹后，`load_engineering_workspace` 必须返回带 `WorkspaceState.BLOCKED` 的稳定错误码且不改变已加载对象。

- [ ] **Step 3: 运行工作区测试并确认失败**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace.py -q`
  Expected: FAIL，因为工作区写入器和加载器尚不存在。

- [ ] **Step 4: 实现受控目录与不可变文件写入**

  使用同卷临时目录完成全部写入、校验和显式句柄关闭，再将目录原子重命名到新目标。清单的不可变文件集合不得包含会在审核中变化的 `review_journal.jsonl`、`review_state.json` 和 `workspace_state` 缓存。

- [ ] **Step 5: 实现严格 GeoPackage 写入与只读校验**

  复用现有 `writers.py` 的 ISO WKB、显式 CRS 和 SQLite 只读连接模式。建筑—盒体直线仅在双方有可靠点位时写入 `candidate_assignments`，并固定 `geometry_role=LOGICAL_ASSOCIATION`；它不能进入 `candidate_routes` 或路由长度指标。

- [ ] **Step 6: 实现加载兼容和无几何边界**

  `1.x` 未知次版本只读打开并返回兼容警告；未知主版本拒绝；CRS 未知或相对空间保留文字记录但设置 `map_allowed=false`；所有路径执行逃逸和链接检查。

- [ ] **Step 7: 运行测试并提交 Round 1 数据契约**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace.py project/tests/design/test_engineering_workspace_adapter.py project/tests/design/test_writers.py -q`
  Expected: PASS，且测试临时目录可以在进程内立即删除，证明无残留句柄。

  Commit: `feat: persist validated engineering workspace packages`

## Round 2：QGIS 方案比较与地图联动

### Task 3: 追加式审核命令和崩溃恢复

**Files:**
- Create: `project/cad2gis/design/engineering_workspace_review.py`
- Modify: `project/cad2gis/design/__init__.py`
- Test: `project/tests/design/test_engineering_workspace_review.py`

**Interfaces:**
- Consumes: Task 2 的 `EngineeringWorkspacePackage`，复用 `ReviewService`、`QgisReviewRequest` 和 `interprocess_lock`。
- Produces: `EngineeringReviewPreview`、`EngineeringReviewSession.open(path) -> EngineeringReviewSession`、`select_option(option_key)`、`preview_decision(...)`、`apply_decision(preview)`、`undo_decision(...)`、`save_review_state()`、`summary()`。

- [ ] **Step 1: 编写审核生命周期测试**

  覆盖选择方案、接受、拒绝、待补资料、撤销和显式保存状态；断言预览不写盘、应用只新增一条逻辑事件、撤销写补偿事件不删除历史、空操作者/理由拒绝、硬失败和 `hard_unverifiable` 不能接受，并验证 `GENERATED → IN_REVIEW → REVIEWED` 由日志确定性计算。

- [ ] **Step 2: 编写并发、范围和恢复测试**

  覆盖陈旧修订号、日志被外部修改、候选包摘要变化、同候选 ID 跨方案、重复 apply、日志有效但 `review_state.json`/清单状态过期。最后一种必须以日志重放恢复，派生状态允许在可写模式下修复。

- [ ] **Step 3: 运行测试并确认失败**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace_review.py -q`
  Expected: FAIL，因为审核会话尚不存在。

- [ ] **Step 4: 实现作用域绑定的命令会话**

  所有定位键固定为 `(workspace_id, option_key, candidate_id)`。`EngineeringReviewPreview` 绑定 session UUID、工作区身份摘要和期望修订号；重载后旧预览不可应用。

- [ ] **Step 5: 实现日志权威与派生缓存修复**

  每次提交在锁内校验不可变工作区和日志前缀，生成完整新 JSONL 临时文件、刷盘、关闭并原子替换；随后更新 `review_state.json` 和清单状态缓存。打开时始终重放日志，缓存不一致只产生可修复警告，不能丢失已提交决定。

- [ ] **Step 6: 运行测试并提交**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace_review.py project/tests/design/test_design_session.py project/tests/design/test_review.py -q`
  Expected: PASS。

  Commit: `feat: add recoverable engineering workspace review commands`

### Task 4: 不可变草案版本

**Files:**
- Create: `project/cad2gis/design/engineering_workspace_versioning.py`
- Modify: `project/cad2gis/design/__init__.py`
- Test: `project/tests/design/test_engineering_workspace_versioning.py`

**Interfaces:**
- Consumes: Task 3 的当前审核会话和工作区身份摘要。
- Produces: `EngineeringDraftVersion`、`create_engineering_draft(session, selected_candidate_ids, *, actor) -> EngineeringDraftVersion`、`load_engineering_draft(path) -> EngineeringDraftVersion`。

- [ ] **Step 1: 编写版本准入测试**

  断言仅已接受、当前证据摘要匹配且无硬阻断的候选可以入选；拒绝、待补资料、未审核、跨方案 ID、空操作者和过期评分均被拒绝。

- [ ] **Step 2: 编写不可变与源数据保护测试**

  断言版本目录使用内容摘要生成唯一 `version_id`，重复相同内容返回同一已验证版本，不同内容产生新目录；创建后工作区派生状态为 `DRAFT_VERSIONED`；既有版本、源 GPKG、候选 GPKG 和审核日志均不被改写。

- [ ] **Step 3: 运行测试并确认失败**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace_versioning.py -q`
  Expected: FAIL，因为新版本模块尚不存在。

- [ ] **Step 4: 实现草案清单和候选子集导出**

  每个版本包含 `version_manifest.json`、`approved_candidates.json` 和只含已接受候选的 `draft_preview.gpkg`。写入新 staging 目录，完成摘要和交叉校验后再原子重命名；所有输出保持非施工级标记。

- [ ] **Step 5: 运行测试并提交**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace_versioning.py project/tests/design/test_design_versioning.py -q`
  Expected: PASS。

  Commit: `feat: create immutable engineering draft versions`

### Task 5: 无 QGIS 依赖的工作台会话适配器

**Files:**
- Create: `project/qgis_plugin/cad2gis_design/engineering_adapter.py`
- Test: `project/tests/design/test_qgis_engineering_adapter.py`

**Interfaces:**
- Consumes: Task 2–4 的加载、审核和版本接口。
- Produces: `EngineeringWorkspaceSession`，包括 `load`、`overview`、`options`、`select_option`、`candidates`、`select_candidate`、`payload`、`layer_specs`、`preview_action`、`apply_action`、`undo`、`create_draft`、`close`。

- [ ] **Step 1: 编写会话视图模型测试**

  断言概览、方案比较、候选列表、证据分类、评分不可用说明、当前状态和图层规格都来自共享工作区；候选主键含 `option_key`；源图层规格只创建一次，方案切换只变化候选过滤条件。

- [ ] **Step 2: 编写安全重载与地图许可测试**

  损坏新包、用户取消放弃或存在未保存预览时，旧包、旧选择和图层规格保持不变。CRS 未知、相对空间和 `GEOMETRY_UNAVAILABLE` 返回文字详情但 `map_allowed=false`。

- [ ] **Step 3: 运行测试并确认失败**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_qgis_engineering_adapter.py -q`
  Expected: FAIL，因为适配器尚不存在。

- [ ] **Step 4: 实现会话适配器**

  适配器不得导入 `qgis` 或 PyQt；所有突变委托 Task 3、4，所有展示记录返回深拷贝。自由修改操作不出现在新工作台动作集合中。

- [ ] **Step 5: 运行测试并提交**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_qgis_engineering_adapter.py project/tests/design/test_qgis_adapter.py -q`
  Expected: PASS。

  Commit: `feat: expose engineering workspace session to QGIS`

### Task 6: QGIS 智能设计 Dock 与地图双向联动

**Files:**
- Create: `project/qgis_plugin/cad2gis_design/engineering_dock.py`
- Modify: `project/qgis_plugin/cad2gis_design/plugin.py`
- Modify: `project/qgis_plugin/tracenet_cad2gis/plugin.py`
- Modify: `project/qgis_plugin/cad2gis_design/metadata.txt`
- Test: `project/tests/design/test_qgis_engineering_integration.py`
- Modify: `project/scripts/smoke_design_qgis.py`

**Interfaces:**
- Consumes: Task 5 的 `EngineeringWorkspaceSession` 和 `layer_specs()`。
- Produces: `EngineeringWorkspaceDock(QDockWidget)`、`DesignReviewPlugin.run_engineering()`、主插件菜单动作“FiberWeave 智能设计工作台（预览）”。

- [ ] **Step 1: 编写插件生命周期和界面状态测试**

  使用现有 QGIS stub 模式验证新动作只注册一次；Dock 含项目概览、方案比较、地图与对象、证据与审查、版本与导出五个页签；横幅始终显示 `NOT_PUBLISHED`、非施工级和源场勘只读。

- [ ] **Step 2: 编写地图联动和清理测试**

  断言源事实层只加载一次且设为只读，切换方案使用 `option_key` 子集过滤；列表选择触发缩放/闪烁，地图选择回填稳定 ID；关闭和卸载清除插件创建的图层、信号和监听，但不移除用户图层。

- [ ] **Step 3: 编写取消关闭测试**

  存在未保存预览时，用户取消关闭必须保留 Dock、动作、选择和宿主资源；确认放弃后才清理。旧候选审核与光纤拓扑动作继续可用，并标注“兼容入口”。

- [ ] **Step 4: 运行测试并确认失败**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_qgis_engineering_integration.py -q`
  Expected: FAIL，因为 Dock 和菜单入口尚不存在。

- [ ] **Step 5: 实现 Dock、分组图层和审核交互**

  QGIS 只调用适配器：先显示影响预览，再经确认应用；硬阻断的接受按钮禁用；创建草案后提供打开目录按钮。候选关联线使用独立样式和“逻辑关系”图层名，避免被误认成施工路由。

- [ ] **Step 6: 扩展 QGIS 烟测脚本**

  添加安装后打开工作区、切换方案、选择候选、预览决定、取消/确认、关闭清理的自动步骤；真实写入测试仍使用合成包。

- [ ] **Step 7: 运行测试并提交 Round 2**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_qgis_engineering_integration.py project/tests/design/test_qgis_review_integration.py project/tests/design/test_qgis_fibre_integration.py project/tests/test_qgis_plugin_adapter.py -q`
  Expected: PASS。

  Commit: `feat: add QGIS engineering design workbench`

## Round 3：真实 EJA02 验收与可测试插件发布

### Task 7: EJA02 工作区生成命令与真实验收包

**Files:**
- Create: `project/scripts/build_engineering_workspace.py`
- Test: `project/tests/design/test_engineering_workspace_cli.py`
- Create: `project/docs/gis/FiberWeave_QGIS智能设计工作台试用说明_20261012.md`

**Interfaces:**
- Consumes: 场勘/完整成果配对读取、Task 1 的策略与候选桥接、Task 2 的工作区写入。
- Produces: CLI `build_engineering_workspace.py`，接收 `--project-id --survey-dir --full-dir --scenario-policy --config-root --scoring-policy --source-gpkg --output-dir --generated-at`，标准输出机器可读摘要。

- [ ] **Step 1: 编写 CLI 合成端到端测试**

  断言固定时间下生成至少两套可比较方案；输出摘要包含工作区 ID、方案数、排名和文件位置；失败时输出稳定错误码且不留下半成品目录。

- [ ] **Step 2: 运行测试并确认失败**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace_cli.py -q`
  Expected: FAIL，因为 CLI 尚不存在。

- [ ] **Step 3: 实现 CLI 和输入隔离**

  CLI 必须使用公开投影后的场勘场景运行统一算法；完整设计目录只允许参与已有的源对配对/遮蔽流程，不能把 BOITE、CABLE 或 `IMB.BPE_CODE` 注入规划输入。生成时间必须显式传入，便于重现摘要。

- [ ] **Step 4: 生成本地 EJA02-MRJ02 验收工作区**

  使用赛题本地资料生成忽略目录下的真实验收包；核验 47 个 IMB、804 户、至少两方案、同一评分策略、源 GPKG 前后哈希一致。真实包不提交仓库，只记录可复现命令和业务摘要。

- [ ] **Step 5: 编写非技术试用说明**

  文档包含安装 ZIP、打开 EJA02 工作区、比较方案、地图选择、查看证据、接受/待补资料/撤销、保存重开、创建草案和问题反馈模板，并突出非施工级边界。

- [ ] **Step 6: 运行测试并提交**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_engineering_workspace_cli.py project/tests/design/test_eja02_workflow_smoke.py -q`
  Expected: PASS。

  Commit: `feat: build reproducible EJA02 engineering workspaces`

### Task 8: 预览版发行、实机烟测和全量回归

**Files:**
- Modify: `project/qgis_plugin/tracenet_cad2gis/metadata.txt`
- Modify: `project/qgis_plugin/cad2gis_design/metadata.txt`
- Modify: `project/scripts/build_qgis_plugin.ps1`
- Modify: `project/scripts/check_release.py`
- Modify: `project/tests/test_check_release.py`
- Modify: `project/docs/progress/CHANGELOG.md`
- Modify: `project/docs/progress/HANDOFF.md`

**Interfaces:**
- Consumes: Task 1–7 的完整工作区与 QGIS 工作台。
- Produces: `project/dist/qgis-plugin/FiberWeave-QGIS-1.1.0-preview.zip` 和对应发行校验结果。

- [ ] **Step 1: 编写发行成员和版本门禁测试**

  发行检查必须要求 `engineering_dock.py`、`engineering_adapter.py`、共享工作区四个模块、EJA02 策略和菜单标识存在；插件元数据必须为 `1.1.0-preview` 且 `experimental=True`。缺任一成员、版本错误或界面标识缺失均失败。

- [ ] **Step 2: 运行发行测试并确认失败**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_check_release.py -q`
  Expected: FAIL，因为发行脚本尚未包含新能力。

- [ ] **Step 3: 更新插件打包和发行检查**

  为 `build_qgis_plugin.ps1` 增加显式产物名参数，稳定发行默认行为不变；本分支使用 `FiberWeave-QGIS-1.1.0-preview.zip`。确保嵌入的共享核心与源码来自同一提交。

- [ ] **Step 4: 运行分层回归**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design project/tests/fibre_topology project/tests/test_qgis_plugin_adapter.py project/tests/test_check_release.py -q`
  Expected: PASS。

- [ ] **Step 5: 构建并校验预览 ZIP**

  Run: `powershell -ExecutionPolicy Bypass -File project/scripts/build_qgis_plugin.ps1 -ProductZipName FiberWeave-QGIS-1.1.0-preview.zip`
  Expected: ZIP 构建成功，发行检查无缺失能力。

- [ ] **Step 6: 在 QGIS 3.44.x 完成 EJA02 实机烟测**

  按规格第 7 节逐项执行：安装、打开工作区、两方案比较、IMB—盒体定位、接受、待补资料、撤销、保存重开、生成草案、源哈希复核。记录 QGIS 版本、插件版本和每项结果；任何失败返回对应任务修复，不降低验收标准。

- [ ] **Step 7: 运行全量回归**

  Run: `project/.venv/Scripts/python.exe -m pytest project/tests -q`
  Expected: 0 failures；已有显式 skip 可以保留并在交付说明中列出。

- [ ] **Step 8: 更新交接记录并提交 Round 3**

  记录产物绝对路径、SHA-256、测试总数、实机烟测结果、已知限制和后续 HCA02/HCA03 工作入口。

  Commit: `release: build FiberWeave QGIS 1.1.0 preview`

## Round 4 后续边界

HCA02 未分配建筑、HCA03 异常引用/编码修复和用户试用反馈属于预览版之后的下一份规格与计划。Task 1、2 的项目适配接口必须允许增加它们，但本计划不在收到真实插件试用反馈前猜测界面修改，也不把 Round 4 作为首个 ZIP 的阻塞条件。

## Milestone Gates

- **Round 1 gate:** Task 1–2 完成，工作区数据契约冻结，提交针对数据完整性的阶段报告。
- **Round 2 gate:** Task 3–6 完成，生成内部开发 ZIP，提交界面和地图联动的阶段报告。
- **Round 3 gate:** Task 7–8 完成，交付用户可安装的预览 ZIP、EJA02 本地工作区和试用说明。
- 每个 gate 都运行其列出的测试；出现真实资料歧义、安全边界变化或源数据泄露风险时才暂停询问用户。
