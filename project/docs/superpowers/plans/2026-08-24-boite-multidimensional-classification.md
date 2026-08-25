# BOITE Multidimensional Classification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不改变摩洛哥八层对象数量和几何的前提下，把 BOITE 的混合模板值拆分为设备本体、安装方式、生命周期和功能角色，并让 QGIS 使用这些独立维度表达。

**Architecture:** 新建独立、配置驱动的 BOITE 二次分类器，在 AGA 项目字段回填和拓扑最终化之后运行。Shapefile 继续遵守正式模板字段，GeoPackage 保留扩展分类、原值和逐字段证据；QGIS 规则以 TYPE 为基础符号、MODE_POSE 为颜色、STATUT 为外框、CAPACITE 为大小。

**Tech Stack:** Python 3.11、PyYAML、Shapely、GeoPandas/Pyogrio、PyQGIS/QML、pytest。

**Spec:** `project/docs/standards/八图层多维分类与智能设计字段标准草案_20260823.md`；BOITE 细则见 `project/docs/standards/BOITE多维分类与QGIS表达标准草案_20260823.md`。

## Global Constraints

- 本批只修改摩洛哥 BOITE 分类与样式，不修改印尼规则和成果。
- 不新增第九个正式业务图层，不改变对象几何、CODE、HANDLE 或对象数量。
- SOURCE、DERIVED、STANDARDIZED、INFERRED、VERIFIED 必须可区分。
- 仅颜色、容量、几何和最近距离不得单独产生正式分类。
- 无证据值保持 NULL；`AUTRE` 不得代替未知。
- 正式 Shapefile 不擅自扩展赛方 DDL；开发字段保留在 GPKG 和审计输出。
- 现有 BOITE 专项草案不得删除或缩减。

---

### Task 1: Machine-readable BOITE classification contract

**Files:**
- Create: `project/config/multidimensional_classification.yaml`
- Create: `project/cad2gis/multidimensional_classifier.py`
- Create: `project/tests/test_multidimensional_classifier.py`

**Interfaces:**
- Produces: `load_classification_contract(path: Path) -> dict`
- Produces: `classify_boites(features: list[GISFeature], contract: dict) -> dict[str, object]`

- [ ] **Step 1: Write failing contract tests**

  Verify explicit aliases split `PBO_IMMEUBLE`, `PBO_FACADE` and `PBO EN ATT`; malformed domains fail closed; plain `PBO/BPE` values remain unchanged.

- [ ] **Step 2: Run RED test**

  Run: `& '.venv\Scripts\python.exe' -m pytest tests/test_multidimensional_classifier.py -q`

  Expected: import or assertion failure because the classifier does not exist.

- [ ] **Step 3: Implement minimal contract and normalization**

  Preserve `RAW_TYPE`, populate only explicit mapped dimensions, write `CLASSIFICATION_RULE_VERSION` and JSON `CLASSIFICATION_EVIDENCE`, and never overwrite a conflicting non-empty formal value.

- [ ] **Step 4: Run GREEN test**

  Run the same focused command; expected all tests pass.

### Task 2: Evidence-gated BOITE functional classification

**Files:**
- Modify: `project/cad2gis/multidimensional_classifier.py`
- Modify: `project/tests/test_multidimensional_classifier.py`

**Interfaces:**
- Consumes valid `IMB.BPE_CODE`, IMB semantic/review status and BOITE CODE.
- Produces `FUNCTION_ROLE`, `FUNCTION_ROLE_CANDIDATE`, `MODE_POSE_CANDIDATE`, evidence and NULL reasons.

- [ ] **Step 1: Write failing service-relation tests**

  Human-verified IMB→BOITE writes `FUNCTION_ROLE=BUILDING_ACCESS_BOX`; automatic candidate writes only candidate fields; missing/ambiguous references do not classify.

- [ ] **Step 2: Run RED test**

  Expected assertions fail because functional classification is absent.

- [ ] **Step 3: Implement evidence gates**

  Use exact CODE references only. Never infer BPE branch/pass-through role from type or capacity alone.

- [ ] **Step 4: Run GREEN test**

  Expected all focused tests pass.

### Task 3: Pipeline integration without identity or geometry mutation

**Files:**
- Modify: `project/cad2gis/pipeline.py`
- Modify: `project/config/default_config.yaml`
- Modify: `project/tests/test_pipeline_e2e.py`

**Interfaces:**
- Call classifier after project-profile/AGA finalization and before output.
- Store report in `ctx.stats['multidimensional_classification']`.

- [ ] **Step 1: Write failing integration test**

  Assert feature count, geometry WKB, CODE and HANDLE are identical before/after classification while BOITE fields and report are present.

- [ ] **Step 2: Run RED test**

  Expected classification report missing.

- [ ] **Step 3: Integrate the classifier**

  Enable only for Morocco; configuration path defaults to `config/multidimensional_classification.yaml`.

- [ ] **Step 4: Run GREEN tests**

  Run classifier and pipeline-focused tests.

### Task 4: BOITE multi-variable QGIS renderer

**Files:**
- Modify: `project/scripts/build_qgis_project.py`
- Modify: `project/scripts/prepare_morocco_qgis_delivery.py`
- Modify: `project/tests/test_qgis_project_contract.py`

**Interfaces:**
- Base symbol shape: `TYPE`.
- Fill: `MODE_POSE` with explicit UNKNOWN.
- Outline: `STATUT`.
- Size: `CAPACITE` in bounded categories.

- [ ] **Step 1: Write failing renderer contract tests**

  Assert rules contain TYPE guards, UNKNOWN/Else, formal French pose values and no `UNDERGROUND/AERIAL/BUILDING` formal filters.

- [ ] **Step 2: Run RED test**

  Expected current renderer fails the multidimensional contract.

- [ ] **Step 3: Implement renderer source and QML/QGZ synchronization**

  Ensure one base rule match per BOITE and keep FDT footprint geometry-generator behavior intact.

- [ ] **Step 4: Run GREEN test**

  Validate both standalone QML and embedded QGZ renderer XML.

### Task 5: AGA isolated candidate and regression gates

**Files:**
- Modify: `project/scripts/validate_morocco_delivery.py`
- Modify: `project/tests/test_validate_morocco_delivery.py`
- Generate: `project/data/output/regression/morocco_full_20260824_boite_multidim_v24/`

**Interfaces:**
- Adds classification-domain, mixed-TYPE, status-separation and identity/geometry stability checks.

- [ ] **Step 1: Write failing validator tests**

  Reject combined TYPE values, invalid domains, audit status inside STATUT and missing UNKNOWN QGIS rule.

- [ ] **Step 2: Implement minimal validation**

  Report hard errors separately from reasonable NULL and pending evidence.

- [ ] **Step 3: Rebuild AGA v24 in an isolated directory**

  Use v23 manifest and the confirmed project profile. Do not overwrite `final` or v23.

- [ ] **Step 4: Verify invariants**

  Expected counts equal v23: BOITE 46, CABLE 25, IMB 17, INFRASTRUCTURE 34, PTECH 0, SITE 1, ZNRO 0, ZPM 1. Imm08 remains exactly colocated with PB241.

- [ ] **Step 5: Run full regression**

  Run: `& '.venv\Scripts\python.exe' -m pytest -q --basetemp '.tmp/pytest-boite-multidim-v24'`

  Run the Morocco delivery validator and static QGZ path/style checks; run PyQGIS reload if a callable QGIS runtime is available.

## Self-review

- Spec coverage: first-batch machine rules, BOITE split dimensions, evidence gates, storage compatibility, QGIS expression and AGA regression are each mapped to a task.
- Scope exclusions: other seven layers remain documented but unimplemented in this batch; Indonesia and `final` remain unchanged.
- Type consistency: classifier consumes and mutates `list[GISFeature]` fields only; the report remains JSON-serializable.
- Placeholder scan: no implementation placeholder or undefined interface remains.
