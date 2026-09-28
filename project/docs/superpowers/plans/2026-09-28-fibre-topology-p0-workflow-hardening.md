# 光纤拓扑 P0 真实设计工作流完善 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把现有 EJA01-MRJ01 光纤拓扑能力完善为可从网站创建、可在网站和 QGIS 一致复核、可识别局部共路线段并能通过正式发行包安装的只读工作流。

**Architecture:** 先升级共享 `cad2gis.fibre_topology` 的局部线段与双账查询，再让 FastAPI、React 和 QGIS 仅消费共享 DTO；最后重建并校验正式发行包。旧拓扑包保持只读兼容，所有新功能均不改写八层 GIS 或源 Excel。

**Tech Stack:** Python 3.12、GeoPandas/Shapely、FastAPI/Pydantic、PyQGIS/PyQt、React 19、Vite 8、Node test、pytest、PowerShell 发行脚本。

**Spec:** `project/docs/superpowers/specs/2026-09-28-fibre-topology-p0-workflow-hardening-design.md`

## Global Constraints

- P0 全部操作只读，禁止修改源 GIS、源 Excel 和正式熔接关系。
- 业务状态账和连接状态账分开统计，未知不得由容量差值推导为可用。
- 局部共路只表达显示和物理共敷关系，不合并 CABLE，也不自动建立纤芯连接。
- 网站和 QGIS 必须消费同一共享查询结果，界面层不得重新推断状态。
- 服务器不接受任意绝对路径；上传文件只能进入新建任务的受控目录。
- 兼容已有拓扑包；缺少局部 segment 数据时降级显示而不是加载失败。
- 支持并实测 QGIS 3.44.13。
- 不提交竞赛原始资料、临时任务目录、QGIS 测试 profile 或 `.superpowers/`。

## Review Focus

- 两条线只有点接触、短毛刺或轻微平行接近时不得误判为共路线段；Task 1 用几何边界测试固定。
- 逐纤记录不全或容量源字段互相矛盾时，两套账都保留未知和问题；Task 2 覆盖。
- 上传同名文件、错误工作簿角色、压缩包穿越路径和超限文件必须拒绝；Task 3 覆盖。
- QGIS 插件重复加载/卸载不能积累 action、信号或内存预览层；Task 6 覆盖。
- 正式 ZIP 即使能生成，也必须在缺少拓扑关键模块或前端路由时校验失败；Task 8 覆盖。

---

### Task 1: 局部线段级共路模型与几何构建

**Files:**
- Modify: `project/cad2gis/fibre_topology/models.py`
- Modify: `project/cad2gis/fibre_topology/graph.py`
- Modify: `project/cad2gis/fibre_topology/assembler.py`
- Modify: `project/cad2gis/fibre_topology/package.py`
- Modify: `project/tests/fibre_topology/test_models.py`
- Modify: `project/tests/fibre_topology/test_graph.py`
- Modify: `project/tests/fibre_topology/test_assembler.py`
- Modify: `project/tests/fibre_topology/test_package.py`

**Interfaces:**
- Produces: `CorridorSegment`、`CorridorSegmentMember`、`build_corridor_segments(dataset, *, minimum_length, snap_tolerance)`。
- Preserves: `TopologyDataset.corridor_members` 及现有 package/query 兼容性。

- [ ] **Step 1:** 写失败测试，固定完全重合、部分重合、点接触、无重合、五条先共路后分向和旧 package 缺少 segment 表的行为。
- [ ] **Step 2:** 运行 `project/.venv/Scripts/python.exe -m pytest project/tests/fibre_topology/test_models.py project/tests/fibre_topology/test_graph.py project/tests/fibre_topology/test_assembler.py project/tests/fibre_topology/test_package.py -q`，确认新增测试失败。
- [ ] **Step 3:** 增加不可变 segment 记录及 `TopologyDataset` 字段；用空间索引筛候选、Shapely 线交集构建稳定 segment，并从 segment 聚合兼容 corridor 摘要。
- [ ] **Step 4:** 将 segment 表写入 JSON/GeoPackage/manifest；加载旧 schema 时返回空 segment 并记录兼容提示。
- [ ] **Step 5:** 重跑聚焦测试并提交 `feat: model segment-level cable corridors`。

### Task 2: 双账容量、覆盖率与局部共路查询

**Files:**
- Modify: `project/cad2gis/fibre_topology/quality.py`
- Modify: `project/cad2gis/fibre_topology/query.py`
- Modify: `project/cad2gis/fibre_topology/__init__.py`
- Modify: `project/tests/fibre_topology/test_quality.py`
- Modify: `project/tests/fibre_topology/test_query.py`
- Modify: `project/tests/fibre_topology/test_eja01_mrj01_acceptance.py`

**Interfaces:**
- Produces: `ServiceLedger`、`ConnectionLedger`、`CapacityLedger`、`CorridorSegmentView`。
- Produces methods: `FibreTopologyQuery.capacity_ledger(cable_code)`、`corridor_segments(cable_code)`、`quality(filters)`。

- [ ] **Step 1:** 写失败测试，固定 1006 为业务账 122/22/0/0、连接账 144 SPLICED，0013 为 10/2/0/12，并验证两套账各自覆盖率。
- [ ] **Step 2:** 写质量过滤与 segment 查询测试，确认同一光缆可属于多个局部 segment 且返回里程顺序稳定。
- [ ] **Step 3:** 运行 quality/query/EJA01 聚焦测试，确认失败。
- [ ] **Step 4:** 实现双账 DTO、覆盖率、对账问题和 segment 查询；保留现有 `CapacitySummary` 字段以兼容旧 UI/API。
- [ ] **Step 5:** 运行聚焦测试并提交 `feat: expose dual fibre ledgers and corridor segments`。

### Task 3: 安全的拓扑项目创建与构建 API

**Files:**
- Modify: `project/services/conversion_api.py`
- Modify: `project/tests/test_fibre_topology_api.py`
- Create: `project/tests/fibre_topology/test_intake.py`

**Interfaces:**
- Produces: `POST /topology-projects`、`GET /jobs/{job_id}/topology/status`。
- Extends: quality API filter parameters and cable segment endpoint。

- [ ] **Step 1:** 写 multipart 创建测试，断言五类输入被保存到新任务目录并由服务端生成相对路径 manifest。
- [ ] **Step 2:** 写错误角色、缺文件、重复文件名、路径穿越压缩成员、大小限制和非拓扑任务状态测试。
- [ ] **Step 3:** 运行 API/intake 测试，确认失败。
- [ ] **Step 4:** 实现受控上传、角色预检、任务快照和构建状态；复用既有任务锁、目录安全与错误脱敏机制。
- [ ] **Step 5:** 增加 segment 与 quality 过滤端点，同时让结果页可根据 status 判断拓扑入口是否存在。
- [ ] **Step 6:** 运行 `test_fibre_topology_api.py`、`test_services_api.py`、安全相关测试并提交 `feat: add topology project intake workflow`。

### Task 4: 网站拓扑项目向导与入口资格

**Files:**
- Modify: `web/src/api.js`
- Modify: `web/src/App.jsx`
- Modify: `web/src/pages/StartPage.jsx`
- Modify: `web/src/pages/ResultPage.jsx`
- Create: `web/src/components/TopologyProjectWizard.jsx`
- Create: `web/src/components/TopologyProjectWizard.css`
- Create: `web/src/topologyProject.js`
- Create: `web/src/topologyProject.test.js`
- Modify: `web/package.json`

**Interfaces:**
- Consumes: Task 3 intake/status API。
- Produces: 选择五类资料、预检、构建、进入拓扑工作台的用户流程。

- [ ] **Step 1:** 写纯函数测试，固定文件角色校验、缺失提示、构建状态和拓扑入口资格。
- [ ] **Step 2:** 运行 `pnpm test`，确认新增测试失败。
- [ ] **Step 3:** 实现 API 客户端及向导；逐角色显示文件名、格式、错误和构建进度。
- [ ] **Step 4:** 修改结果页，仅在 status 为 READY 时显示拓扑入口，其他状态显示明确动作或原因。
- [ ] **Step 5:** 运行前端 test/lint/build 并提交 `feat: add web topology project wizard`。

### Task 5: 网站真实复核工作台

**Files:**
- Modify: `web/src/fibreTopology.js`
- Modify: `web/src/fibreTopology.test.js`
- Modify: `web/src/components/FibreTopologyWorkbench.jsx`
- Modify: `web/src/components/FibreTopologyWorkbench.css`
- Modify: `web/src/api.js`

**Interfaces:**
- Consumes: Task 2 双账/segment DTO 与 Task 3 过滤 API。
- Produces: 分层导航、焦点模式、双账、问题队列和局部共路展示。

- [ ] **Step 1:** 写失败测试，固定 PM→BPE→PBO 分层、焦点子图、双账标签、未知颜色和问题过滤。
- [ ] **Step 2:** 运行前端测试确认失败。
- [ ] **Step 3:** 将单文件工作台拆为 focused graph、capacity ledger、issue queue、evidence panel 等职责明确组件。
- [ ] **Step 4:** 实现 segment 选择与追踪高亮；证据展示文件/工作表/单元格并提供复制和受控下载。
- [ ] **Step 5:** 运行 test/lint/build，浏览器验证两个 PM、1006、0013、质量过滤和窄屏错误状态，提交 `feat: make topology workbench design-review ready`。

### Task 6: QGIS 主入口、地图双向联动与光路页签

**Files:**
- Modify: `project/qgis_plugin/tracenet_cad2gis/plugin.py`
- Modify: `project/qgis_plugin/cad2gis_design/plugin.py`
- Modify: `project/qgis_plugin/cad2gis_design/fibre_adapter.py`
- Modify: `project/qgis_plugin/cad2gis_design/fibre_dock.py`
- Modify: `project/tests/design/test_qgis_fibre_integration.py`
- Modify: `project/tests/test_qgis_plugin_adapter.py`

**Interfaces:**
- Produces: 主插件 `topology_action`、`show_topology()`、选择监听器、route tab、segment preview lifecycle。

- [ ] **Step 1:** 写主插件 action 生命周期测试，固定 init/unload 幂等和不依赖隐藏 `DesignReviewPlugin.initGui()`。
- [ ] **Step 2:** 写 session/Dock 行为测试，固定纤芯行追踪、route tab 数据、地图选择→对象、对象→feature id 和 segment 预览清理。
- [ ] **Step 3:** 运行 QGIS 适配器测试确认失败。
- [ ] **Step 4:** 在主插件直接注册拓扑 action；共享一次 engine bootstrap，但候选审核与拓扑 Dock 保持独立实例。
- [ ] **Step 5:** 实现地图监听、缩放闪烁、纤芯点击追踪、光路页签和按 segment 展开；关闭/unload 解除所有信号并只移除自建预览层。
- [ ] **Step 6:** 运行聚焦测试并提交 `feat: integrate fibre topology into QGIS workflow`。

### Task 7: EJA01 跨入口一致性与浏览器自动化

**Files:**
- Modify: `project/tests/fibre_topology/test_eja01_mrj01_acceptance.py`
- Create: `project/tests/test_fibre_topology_cross_entry.py`
- Create: `web/e2e/topology-workflow.spec.js`
- Modify: `web/package.json`
- Modify: `web/pnpm-lock.yaml`

**Interfaces:**
- Consumes: Tasks 1–6 全部公开接口。
- Produces: 固定对象的核心/API/QGIS/Web 一致性门禁。

- [ ] **Step 1:** 写 1006、0013、1002 的跨入口契约测试以及 JAD-MAR-0001 五条主缆局部共路验收。
- [ ] **Step 2:** 增加 Playwright 流程：创建项目、构建、切 PM、搜索、双账、问题过滤和逐纤追踪。
- [ ] **Step 3:** 运行新增测试，修复仅由契约差异暴露的问题，不在适配器复制业务规则。
- [ ] **Step 4:** 运行 Python 聚焦回归与网站 E2E，提交 `test: cover topology review workflow end to end`。

### Task 8: 正式发行包、QGIS 3.44 实机烟测与文档

**Files:**
- Modify: `project/scripts/check_release.py`
- Modify: `project/scripts/build_qgis_plugin.ps1`
- Modify: `project/tests/test_check_release.py`
- Modify: `project/docs/USER_GUIDE.md`
- Modify: `project/qgis_plugin/tracenet_cad2gis/README.md`
- Modify: `web/README.md`
- Rebuild: `releases/FiberWeave-QGIS.zip`
- Rebuild: `releases/FiberWeave-Web.zip`
- Rebuild: `releases/SHA256SUMS.txt`

**Interfaces:**
- Produces: 可安装发行物及可重复验收记录。

- [ ] **Step 1:** 写发行失败测试，缺少 `fibre_dock.py`、`fibre_adapter.py`、共享 topology 包、网站 topology 路由或向导标识时必须失败。
- [ ] **Step 2:** 修正 QGIS 打包清单和发行检查，确保源码与 ZIP 关键成员逐字节一致。
- [ ] **Step 3:** 更新用户指南，按“资料→构建→网站复核→QGIS 定位→证据→问题”的真实流程说明。
- [ ] **Step 4:** 运行全量 Python 测试、前端 test/lint/build、E2E 和 release check。
- [ ] **Step 5:** 在 QGIS 3.44.13 临时 profile 从正式 ZIP 安装烟测：菜单入口、加载真实包、地图双向选择、光路、segment 展开、关闭和卸载清理。
- [ ] **Step 6:** 重建两个正式 ZIP 和 SHA256SUMS，复跑发行校验并提交 `release: ship fibre topology review workflow`。

## Delivery Gates

- **Gate A — 数据可信：** Tasks 1–2；局部共路和双账由共享核心正确回答。
- **Gate B — 工作流可用：** Tasks 3–6；网站可创建，QGIS 可从正常菜单进入并与地图联动。
- **Gate C — 可交付：** Tasks 7–8；真实 EJA01 跨入口一致，正式 ZIP 可安装并通过自动/实机验收。

## Estimated Effort

- Gate A：2–3 小时。
- Gate B：3–5 小时。
- Gate C：1–2 小时；若真实 QGIS 或 EJA01 几何暴露兼容问题，增加半天缓冲。
- 总体：约 6–10 小时有效开发与验证时间，风险上限 1–2 个工作日。
