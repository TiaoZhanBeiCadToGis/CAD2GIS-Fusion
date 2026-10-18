# 本机 MCP 工具链 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 本机 agent 通过真实 MCP stdio 调用现有检查、CAD 转换、QGIS 打包和规则审查，并读取可追溯成果与对象证据。

**Architecture:** 协议适配层仅处理 Schema、资源和结果；独立任务服务持久化状态并串行调度隔离 worker；worker 调用既有 application/intake/review。生成工件存入新任务目录，保留源图和现有正式成果。G0 1.0 当前为 MOCK_ONLY，能力响应明确报告，不伪造真实 provider。

**Tech Stack:** Python 3.13、Pydantic 2、官方 MCP SDK 2.3.0、Windows Job Objects/POSIX process groups、pytest；现有 AutoCAD 2026、QGIS 3.44.13。

**Spec:** `docs/superpowers/specs/2026-10-18-local-mcp-toolchain-design.md`

## Global Constraints

- 使用用户指定的当前 `codex/feat-mcp-toolchain` 分支和当前检出目录，不另建 worktree。
- 基线包含实时远端 `develop@aa0a92b`，同步提交 `f94c83b`；开始前已完成真实 fetch 和对象下载。
- 不改变现有基础 requirements 和冻结 G0 schemas/catalog/fixtures；新增 MCP 依赖放 `project/requirements-mcp.txt`，锁定 `mcp==2.3.0` 和 `mcp-types==2.3.0`。
- 首版九个 `cad2gis_` 工具、stdio；无本地模型要求、无远程服务、无设计审批或正式成果覆盖。
- 队列最多 16 个非终态任务；默认 INSPECT/CONVERT/REVIEW 超时 600/1800/600 秒；事件默认 50、上限 200；文本默认 16 KiB、上限 64 KiB。
- 证据缺失与失败保持真实；任务成功、质量门与 QGIS 包验证分开表达。
- 环境、缓存、临时文件及测试输出沿用 D 盘配置；原未跟踪比赛文档保持不动。
- 用户已明确要求整理计划后直接在本会话执行，计划不再增加批准停顿。

## Review Focus

- 源图或工件在提交后发生变化：摘要不符即报错，不能复用旧检查结论；Task 1/3/4 加相应文件变更测试。
- 取消与成功、超时、退出竞争：终态不能倒退，AutoCAD/QGIS 自有子进程必须结束；Task 2 加真实进程树与竞争测试。
- 文本包含中文或大文件：字节分页不丢失 UTF-8 内容，二进制不作为整块模型输入；Task 1 加边界与 MIME 测试。
- G0 mock 目录和任意同名 CODE：不能冒充生产 provider，也不能选中错误对象；Task 4/5 加 mock 隔离与重复 CODE 测试。
- MCP 客户端断开或机器重启：保留中断证据、关闭自有进程，释放目录锁，不能根据旧 PID 杀进程；Task 2/5 加退出与重启测试。

---

### Task 1: 契约、配置和可信工件存储

**Files:** Create `project/cad2gis/mcp/{__init__,contracts,storage}.py`; create `project/tests/mcp/{__init__,test_storage}.py`; create `project/requirements-mcp.txt`.

**Interfaces:** Produces `McpSettings(input_roots: tuple[Path,...], state_root: Path, timeouts: dict | None = None, queue_limit: int = 16)`; `ToolError(code, message, retryable=False, required_information=None)`; `resolve_input(settings, raw_path) -> Path`; `file_digest(path) -> str`; `atomic_json(path, data)`; `register_artifacts(output_dir) -> list[dict]`; `read_artifact(output_dir, record, offset=0, limit=16384) -> dict`.

- [ ] Write tests: reject missing/unsupported/outside-root input and escaping links; reject invalid limits; detect altered artifacts; return binary metadata; reconstruct Chinese text from byte pages.
- [ ] Run `.venv/Scripts/python.exe -m pytest project/tests/mcp/test_storage.py -q` and observe missing implementation failure.
- [ ] Implement strict typed requests, configuration, hashing and atomic writes; do not import SDK from core package. Persist only registered artifacts, use valid UTF-8 page boundaries and bounded text responses.
- [ ] Install pinned optional SDK using local pre-existing dependency constraints, verify `pip check`; run storage tests (PASS).
- [ ] Commit `feat(mcp): add local contracts and verified artifact storage`.

### Task 2: 持久任务、队列与自有进程管理

**Files:** Create `project/cad2gis/mcp/{processes,jobs}.py`; test `project/tests/mcp/test_jobs.py` and fixture worker utility.

**Interfaces:** Consumes Task 1. Produces `JobManager(settings, worker_command=None)` context manager; `submit(kind, request, request_key=None) -> dict`; `get(job_id, after_event=0, limit=50) -> dict`; `cancel(job_id) -> dict`; `close()`; worker receives one stdin JSON request and emits JSON-line progress/result/error.

- [ ] Write tests for queued/running/terminal persistence, same-key dedup/conflict, queue limit, directory lock, restart-to-INTERRUPTED, cancellation, timeout and terminal races. Use a controlled real subprocess utility for process-boundary cases.
- [ ] Observe failure with targeted `pytest project/tests/mcp/test_jobs.py -q`.
- [ ] Implement one scheduler thread, atomic records, exclusive root lock and worker-owned process trees. On Windows assign Job Object before releasing stdin handshake; kill only that Job Object. Drain output before publishing terminal state; worker failure without a result is not success.
- [ ] Run storage/jobs tests and real child cancellation (PASS).
- [ ] Commit `feat(mcp): persist isolated jobs with cancellation and recovery`.

### Task 3: 真实检查、转换与 QGIS 成果

**Files:** Create `project/cad2gis/mcp/{operations,delivery}.py`, `project/services/mcp_worker.py`; modify `project/cad2gis/intake.py` only for optional cache root; test `project/tests/mcp/test_operations.py`.

**Interfaces:** Consumes jobs worker contract. Produces `prepare_request(settings, kind, arguments) -> dict`; `run_operation(kind, request, output_dir, progress) -> dict`; worker main routes operation, captures domain stdout to stderr and reserves stdout for JSON-line events.

- [ ] Write tests for hash-bound inspection, actual DXF conversion, parity with `application.convert`, missing host dependency, source changes, QGIS failure vs partial artifacts and output publication state. Test compatibility of existing intake callers.
- [ ] Observe missing-operation failures; implement INSPECT/CONVERT with core `ConversionRequest(enable_llm=False)` and registered profile ids; keep runtime requests explicit and source hashes checked before/after operation.
- [ ] Add QGIS packaging after shared conversion using existing native project builder; validate full eight-layer package before updating package-level manifest status. Do not rerun conversion for packaging.
- [ ] Run operations, application, intake, QGIS-package focused tests (PASS).
- [ ] Commit `feat(mcp): run shared CAD conversion and QGIS delivery workers`.

### Task 4: 独立审查与证据查询

**Files:** Create `project/cad2gis/mcp/evidence.py`; extend operations; test `project/tests/mcp/test_evidence.py`.

**Interfaces:** Produces `snapshot_conversion(source_output, source_artifacts, target_output)`; `review_findings(output_dir, filters) -> dict`; `feature_evidence(output_dir, layer, selectors) -> dict`. REVIEW requests carry parent job id and immutable artifact metadata.

- [ ] Write tests for verified regular-copy review snapshot, immutable original output, real `ReviewWorkspace` review, paged filters, missing/ambiguous CODE, HANDLE and task-bound feature ids; source and artifact corruption must fail explicitly.
- [ ] Observe RED, implement REVIEW and read-only queries using actual GPKG/report fields. Preserve rule states and evidence grades; do not call human-decision methods.
- [ ] Run all MCP focused tests plus existing review workspace tests (PASS).
- [ ] Commit `feat(mcp): expose isolated rule reviews and object evidence`.

### Task 5: 九工具 stdio 服务与三资源

**Files:** Create `project/cad2gis/mcp/{service,protocol}.py`, `project/services/mcp_server.py`; test `project/tests/mcp/test_stdio.py`; update optional dependency list if required by SDK metadata.

**Interfaces:** Produces `LocalToolchain(settings)` and `create_server(toolchain)`; stdio CLI requires explicit `--input-root` (repeatable), `--state-root`, accepts `--transport stdio`. Registers exactly the nine spec tools and three JSON resources.

- [ ] Write SDK-client real-stdio tests: list/call/strict validation, no stdout noise, inspect/convert/review/read/evidence flow, cancellation, resource reads and disconnect cleanup. Verify G0 provenance remains MOCK_ONLY and none of its forbidden write commands are exposed.
- [ ] Observe RED, implement typed SDK tool registration and shared envelope; SDK error results retain structured business codes. Use the installed pinned SDK interfaces, not main-branch assumptions.
- [ ] Run SDK subprocess integration tests and full MCP focused suite (PASS).
- [ ] Commit `feat(mcp): serve local conversion tools over stdio`.

### Task 6: 本机接入、真实样例与最终回归

**Files:** Create `project/docs/MCP_LOCAL_GUIDE.md`, `project/scripts/smoke_local_mcp.py`; update `project/docs/README.md`, root README, spec/plan progress; add smoke test coverage to `project/tests/mcp/test_stdio.py` where needed.

**Interfaces:** Smoke runner uses real SDK client and stdio server, accepts input/state/output options; does not require a model or modify agent global settings.

- [ ] Add failing tests for the smoke runner's success/failure exit contract, implement a repeatable DXF protocol smoke and provide absolute-path generic client JSON configuration. Document D-drive environment and real host limitations.
- [ ] Run actual Morocco and Indonesia DWG through MCP with `delivery=qgis_project`, inspect successful manifests/QGZ, and compare source/formal-output hashes before/after.
- [ ] Run `.venv/Scripts/python.exe -m pytest project/tests -q` on the synchronized baseline plus implementation; run `project/scripts/check_g0_contracts.py`, `pip check`, `git diff --check`. Keep outputs under D-drive plan workspace/cache.
- [ ] Request one fresh whole-branch code review; fix significant findings with RED/GREEN tests, rerun affected checks and full regression when fixes warrant it.
- [ ] Commit `docs(mcp): document local setup and verified agent tool workflows`, plus separately scoped review fixes if needed. Retain current branch; do not merge to shared develop or push without a request.

## 验证记录

网络、远端 HEAD、依赖安装版本、每步 RED/GREEN、提交号和需要裁定的接口调整写入本计划执行 ledger；最终用户交接文档只报告实际完成的协议客户端验证，不把它称为某个真实模型 agent 已完成演示。
