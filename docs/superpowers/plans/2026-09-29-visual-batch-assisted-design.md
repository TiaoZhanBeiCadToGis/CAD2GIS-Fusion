# Visual Batch Assisted Design Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在网页地图上显示／隐藏实验性入户线，框选后一次批量生成独立、可追溯的实验设计图纸。

**Architecture:** 从冻结的 `DesignInputPackage` 生成独立 `Scenario`，优先尝试既有证据路径，失败时只给出显式低证据的概念直线。实验场景与草案保存在 `design/experimental`，不进入正式 `scenarios`、`versions` 或八图层；网页地图和批量确认消费专用 API。

**Tech Stack:** Python、GeoPandas、Shapely、FastAPI、React 19、SVG、Node 内置测试；本地 QGIS 可用时增加便携 QGZ。

**Spec:** `docs/superpowers/specs/2026-09-29-visual-batch-assisted-design-design.md`

## Global Constraints

- 开发分支固定为 `codex/spike-task1-design-validation`；开发前回溯标签 `codex/pre-visual-batch-design-20260929` 指向 `c083df4`。
- 不修改原 CAD→GIS GPKG/SHP/QGZ、正式八图层、正式 `ReviewService` 硬约束或既有冻结资料。
- 不虚构业务 CODE、容量、线缆角色、CRS、ZPM/ZNRO 边界；自动建议不等于人工核实。
- 实验草案状态恒为 `EXPERIMENTAL / NOT_ENGINEERING_APPROVED`，与正式 `APPROVED` 分离。
- 赛题一完整图不得作为场勘图生成输入；仅以哈希锁定的只读样本做验证。
- 每项功能先写失败测试、确认失败、实现、确认通过，再用本机预设 Git ID 提交。

## Review Focus

- IMB 的 `BPE_CODE` 命中多个 BOITE：不选择最近点，报告多义；Task 1 测试覆盖。
- 候选的 LineString 只有零长度或非有限坐标：不进入地图或草案；Task 1/3 测试覆盖。
- 两人同时提交同一场景：过期修订拒绝整个批次，既有草案不受影响；Task 3 测试覆盖。
- 隐藏建议线后已有框选消失：保持选择集合，但禁止不可见状态下新框选；Task 5 浏览器检查覆盖。
- 不可信 CRS 的数据加载在线底图：禁用在线底图与米制长度，仅显示相对坐标；Task 2/5 测试覆盖。

---

## File Structure

- `project/cad2gis/design/experimental.py`：纯候选生成与证据／风险规则，复用 `EvidenceNetworkGraph`。
- `project/cad2gis/design/experimental_store.py`：实验场景、地图负载、草案原子写入与校验。
- `project/cad2gis/design/workspace.py`：冻结输入和实验服务的薄适配；不扩展正式版本方法。
- `project/services/conversion_api.py`：实验专用生成、地图、预检和草案接口。
- `web/src/components/experimentalSelection.js`：纯矩形线段相交与选择集合运算。
- `web/src/components/ExperimentalDesignMap.jsx`：SVG 背景、叠加、缩放／平移与框选。
- `web/src/components/ExperimentalDesignPanel.jsx`：生成、批量风险确认、草案链接。
- `web/src/components/DesignWorkbench.jsx`、`web/src/api.js`、`web/src/Experience.css`：接入既有工作台。
- `project/scripts/build_experimental_qgis.py`：若 PyQGIS 可用，生成并重新打开独立草案 QGZ。

### Task 1: Evidence-separated candidate generator

**Files:** Create `project/cad2gis/design/experimental.py`; test `project/tests/design/test_experimental_candidates.py`.

**Interfaces:** `build_experimental_completion_scenario(package: DesignInputPackage, inventory: GapInventory, profile: Mapping[str, Any]) -> Scenario`。`scenario.metadata["experimental"]` 为真；每个建议有真实 IMB 与端点引用、`route_basis`、`risk_flags`、`source_gpkg_sha256`，`code=None`，状态保持 `CANDIDATE`。

- [ ] **Step 1: Write failing tests.** `test_unique_bpe_yields_provisional_line` 断言一条线指向唯一实际 BOITE；`test_only_site_yields_high_risk_concept_line` 断言场勘式输入只指向唯一实际 SITE、标记 `GEOMETRY_ONLY`；`test_missing_or_ambiguous_endpoint_reports_blocker` 断言无路由且不猜最近对象；`test_invalid_or_zero_length_geometry_is_not_a_candidate`；`test_supported_carrier_precedes_straight_fallback` 断言复用 `EvidenceNetworkGraph.shortest_supported_route` 的有证据路径。
- [ ] **Step 2: Verify red.** Run `python -m pytest project/tests/design/test_experimental_candidates.py -q`; expected import/function failures, not fixture errors.
- [ ] **Step 3: Implement the interface.** 由冻结清单与源 GPKG 摘要形成稳定场景 ID；仅将可验证的现有对象作为端点；复用有证据线路失败时生成直线和 `CARRIER_UNVERIFIED` 风险。缺入户线只表示设计机会，不能产出“已断网”事实。
- [ ] **Step 4: Verify green.** Run Task 1 tests and `python -m pytest project/tests/design/test_drop_routing.py project/tests/design/test_network_graph.py -q`.
- [ ] **Step 5: Commit.** `git add project/cad2gis/design/experimental.py project/tests/design/test_experimental_candidates.py` then `git commit -m "feat(design): generate isolated experimental drop proposals"`.

### Task 2: Frozen scenario and map payload

**Files:** Create `project/cad2gis/design/experimental_store.py`; modify `project/cad2gis/design/workspace.py`, `project/services/conversion_api.py`, `web/src/api.js`; test `project/tests/design/test_experimental_workspace.py`.

**Interfaces:** `DesignWorkspace.generate_experimental_scenario() -> Scenario`; `DesignWorkspace.experimental_map(scenario_id: str) -> dict[str, Any]`。API：`POST /jobs/{job_id}/design/experimental/scenarios` 返回场景摘要；`GET /jobs/{job_id}/design/experimental/scenarios/{scenario_id}/map` 返回 `context`、`proposals` 两个 GeoJSON FeatureCollection 及 `spatial_status`、`source_gpkg_sha256`。前端同名封装 `generateExperimentalScenario`、`getExperimentalMap`。

- [ ] **Step 1: Write failing tests.** `test_generate_is_idempotent_and_source_unchanged`；`test_map_contains_only_context_and_proposals`；`test_relative_space_never_claims_real_basemap_or_meters`；`test_stale_source_and_unsafe_scenario_id_rejected`；`test_api_rejects_arbitrary_client_geometry`。
- [ ] **Step 2: Verify red.** Run `python -m pytest project/tests/design/test_experimental_workspace.py -q`; expected missing methods/endpoints.
- [ ] **Step 3: Implement the interfaces.** 在 `design/experimental/scenarios` 用现有 `write_candidate_package` 不可变写入；读取时重验包、场景 ID 与冻结输入哈希；地图只序列化源图层必要几何和候选线，坐标不被猜测投影。
- [ ] **Step 4: Verify green.** Run Task 2 tests and `python -m pytest project/tests/design/test_design_workspace.py -q`.
- [ ] **Step 5: Commit.** Stage only Task 2 files; `git commit -m "feat(design): expose frozen experimental scenarios and map"`.

### Task 3: Atomic batch draft and independent drawing export

**Files:** Modify `project/cad2gis/design/experimental_store.py`, `project/cad2gis/design/workspace.py`, `project/services/conversion_api.py`, `web/src/api.js`; create `project/scripts/build_experimental_qgis.py`; test `project/tests/design/test_experimental_drafts.py`.

**Interfaces:** `DesignWorkspace.preview_experimental_draft(scenario_id: str, selected_candidate_ids: Sequence[str]) -> dict[str, Any]` returns risk/count/revision without writing. `DesignWorkspace.create_experimental_draft(scenario_id: str, selected_candidate_ids: Sequence[str], *, actor: str, reason: str, expected_source_sha256: str, expected_revision: int) -> dict[str, Any]` returns immutable draft manifest and file paths. API：`POST /jobs/{job_id}/design/experimental/drafts/preview` and `POST /jobs/{job_id}/design/experimental/drafts`，仅接收场景 ID、候选 ID 数组、复核人、依据、输入哈希和预检修订。

- [ ] **Step 1: Write failing tests.** `test_draft_contains_only_selected_lines_and_audit_fields` 断言 GeoJSON、GPKG 与清单一致；`test_empty_duplicate_cross_scenario_ids_fail_atomically`；`test_changed_source_rejects_batch_without_partial_dir`；`test_formal_source_hash_and_eight_layers_unchanged`；`test_qgz_failure_is_reported_without_false_file_claim`；`test_concurrent_stale_batch_is_rejected`。
- [ ] **Step 2: Verify red.** Run `python -m pytest project/tests/design/test_experimental_drafts.py -q`; expected missing interface failures.
- [ ] **Step 3: Implement the interfaces.** 预检与提交共享同一校验器；在任务锁内重验输入、草案修订与选中集合，写临时目录后原子重命名并递增修订。`proposals.geojson` 与 `proposals.gpkg` 均为独立建议层；可用 PyQGIS 时在草案中复制一份哈希相同的源 GPKG，调用脚本构建且重开使用相对路径的 `proposal.qgz`，单独报告其失败。正式审查日志和正式版本不变，用户提交前可清空／取消选择，提交后只可另建不可变草案。
- [ ] **Step 4: Verify green.** Run Task 3 tests and `python -m pytest project/tests/design/test_design_versioning.py project/tests/design/test_review.py -q`.
- [ ] **Step 5: Commit.** Stage only Task 3 files; `git commit -m "feat(design): create atomic experimental batch drafts"`.

### Task 4: Map rectangle selection unit

**Files:** Create `web/src/components/experimentalSelection.js`, `web/src/components/experimentalSelection.test.mjs`, `web/src/components/ExperimentalDesignMap.jsx`; modify `web/src/Experience.css`.

**Interfaces:** `selectCandidatesInRect(features, rect, previousIds, mode)` returns a sorted candidate-ID array, with `mode` one of `replace|add|subtract` and segment/rectangle intersection in source coordinates. `<ExperimentalDesignMap context={...} proposals={...} visible={...} selectedIds={...} onSelectionChange={...} spatialStatus={...} />` emits selections only in selection mode.

- [ ] **Step 1: Write failing tests.** `test_crossing_line_selected_even_if_endpoints_outside`、`test_add_and_subtract_multiple_boxes`、`test_invalid_geometry_is_ignored`、`test_world_coordinate_rectangle_is_zoom_invariant`；这些均为纯几何函数测试。隐藏叠加与平移不误选由 Task 5 浏览器检查覆盖。
- [ ] **Step 2: Verify red.** Run `node --test web/src/components/experimentalSelection.test.mjs`; expected missing module/function failures.
- [ ] **Step 3: Implement the interfaces.** SVG 分层显示背景与虚线建议，提供显示开关、缩放、平移、框选模式及显著选中态；无可信 CRS 时不叠加在线底图。纯几何函数不读取 DOM。
- [ ] **Step 4: Verify green.** Run Node tests plus `pnpm --dir web lint` and `pnpm --dir web build`.
- [ ] **Step 5: Commit.** Stage only Task 4 files; `git commit -m "feat(web): add visual batch selection map"`.

### Task 5: Workbench integration, Task 1 validation and end-to-end checks

**Files:** Create `web/src/components/ExperimentalDesignPanel.jsx`, `project/scripts/validate_task1_experimental_design.py`; modify `web/src/components/DesignWorkbench.jsx`, `web/src/Experience.css`, `web/src/api.js`; test `project/tests/design/test_task1_experimental_validation.py` and add browser interaction checks.

**Interfaces:** `<ExperimentalDesignPanel jobId={jobId} />` owns scenario fetch, selection, risk-preview confirmation and immutable draft link. `validate_task1_experimental_design.py` takes `--survey-dir`, `--complete-dir`, `--survey-archive` and `--complete-archive`; it verifies the documented archive SHA-256 and reports extracted input counts, proposed lines, endpoint/risk classes without changing the archives or relying on a RAR extractor in PATH.

- [ ] **Step 1: Write failing tests.** `test_survey_archive_never_uses_complete_features`；`test_complete_archive_uses_51_unique_bpe_references`；browser check selects two crossing lines in one rectangle, hides/shows overlay without clearing selection, pans without changing selection, submits one batch, verifies only chosen lines in new draft and keyboard-only alternative.
- [ ] **Step 2: Verify red.** Run `python -m pytest project/tests/design/test_task1_experimental_validation.py -q` and targeted browser checks; expected missing script/UI behavior.
- [ ] **Step 3: Implement the interfaces.** 面板在原正式候选列表之外出现，旧流程不改；风险确认一次完成，输入哈希或修订冲突时刷新并保留仍匹配的选择但要求重新确认。验证脚本只读加载给定的已解包目录、单独核对原始档案哈希；完整包绝不参与场勘生成。
- [ ] **Step 4: Verify green.** Run Task 5 tests, Node tests, `pnpm --dir web lint`, `pnpm --dir web build`, `python -m pytest project/tests/design project/tests/ai_design project/tests/review -q`, `python project/scripts/validate_current_deliveries.py` and PyQGIS QGZ 重开检查。记录已知冻结清单 SHA 基线失败，不修改证据以“造绿”。
- [ ] **Step 5: Commit.** Stage only Task 5 files; `git commit -m "feat(web): integrate experimental visual design workflow"`.

## Final branch gate

核对回溯标签仍指向 `c083df4`，`git diff --check` 与 `git status` 正常；复核正式八图层语义指纹、原成果哈希、实验草案清单和浏览器用户路径。复查所有新增文件与提交，再决定是否推送。此前 GitHub TLS 握手曾失败，推送失败须报告为“仅本地可回溯”，不可声称远程已备份。
