# HCA02 Incremental Assisted Design Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build deterministic HCA02 survey scenarios and a research-only incremental planner for the 45 planned buildings while freezing deployed network facts and preventing hidden-design leakage.

**Architecture:** Add one deployed-network closure strategy to the existing survey synthesizer, then implement a thin HCA02 planner over the stable staged-design contracts. Keep EJA02 interfaces unchanged and isolate all HCA02 observations and scenario assumptions by project and execution mode.

**Tech Stack:** Python 3.11+, GeoPandas, Shapely, PyYAML, pytest, existing `cad2gis.survey_scenarios` and `cad2gis.design` contracts.

**Spec:** `project/docs/superpowers/specs/2026-10-10-hca02-incremental-assisted-design.md`

## Global Constraints

- `IMB.BPE_CODE` is masked for every public HCA02 building and is never read by candidate generation.
- Only `RESEARCH` or explicit `SCENARIO` execution may activate HCA02 rules.
- Deployed source objects are immutable; planned and in-progress network objects are hidden truth.
- PBO8 and 40 m villa Drop limits remain research/test rules, never formal engineering rules.
- Unknown demand, capacity, topology, product, road, ownership, approval, and fibre details remain unknown.
- No formal GPKG, Shapefile, QGZ, fibre workbook, source-data mutation, merge, or push.
- Existing EJA02 behavior and public API remain backward compatible.

## Review Focus

- A public network edge whose endpoint is filtered out must be omitted and recorded, not exposed as a dangling reusable resource; Task 1 tests this.
- A non-empty `BPE_CODE` or `HIDDEN_TRUTH` source role must block HCA02 planning before cohort selection; Task 2 tests this.
- An unknown demand in either deployed or planned cohorts must remain unknown and block candidate generation; Task 2 tests this.
- Villa clustering must be deterministic at equal distances and never exceed capacity 8 or the configured distance limit; Task 3 tests this.
- A reuse scenario with no root-connected carrier path must produce a reviewable gap and remain non-construction-grade; Task 4 tests this.

---

### Task 1: HCA02 survey scenarios and deployed-network closure

**Files:**
- Modify: `project/cad2gis/survey_scenarios/resource_synthesis.py`
- Create: `project/config/survey_scenarios/hca02_minimal.yaml`
- Create: `project/config/survey_scenarios/hca02_reuse.yaml`
- Create: `project/config/survey_scenarios/hca02_conflict.yaml`
- Create: `project/tests/survey_scenarios/test_hca02_scenarios.py`

**Interfaces:**
- Consumes: `ResourceSynthesisRule`, `ProjectedSurveyScenario`, `synthesize_survey_scenario(...)`.
- Produces: resource strategy `SOURCE_DEPLOYED_NETWORK_CLOSURE` and three loadable HCA02 policies.

- [x] **Step 1: Write failing scenario tests**

Add tests asserting 100 public IMB, 498 total demand, masked `BPE_CODE`, minimal empty design layers, deterministic reuse closure, exclusion of planned/in-progress resources, and recorded removal of deployed edges with unresolved endpoints.

- [x] **Step 2: Run tests to verify RED**

Run: `python -m pytest project/tests/survey_scenarios/test_hca02_scenarios.py -q`

Expected: FAIL because policies and `SOURCE_DEPLOYED_NETWORK_CLOSURE` do not exist.

- [x] **Step 3: Add policies and minimal closure implementation**

Implement `_source_deployed_network_closure(layers, policy)` and dispatch it from `add_partial_resources`. Filter public BOITE/PTECH/CABLE/INFRASTRUCTURE by accepted status, iteratively retain only explicit endpoint/reference closure, preserve SITE and IMB, and emit `RETAIN_SOURCE_RESOURCE_TEST_ASSUMPTION` or `OMIT_UNRESOLVED_RESOURCE_REFERENCE` transformations.

- [x] **Step 4: Run scenario tests to verify GREEN**

Run: `python -m pytest project/tests/survey_scenarios/test_hca02_scenarios.py project/tests/survey_scenarios/test_eja02_scenarios.py -q`

Expected: all tests pass.

- [x] **Step 5: Commit**

Commit: `feat: 增加HCA02场勘三场景`

### Task 2: HCA02 input audit and incremental demand contract

**Files:**
- Create: `project/cad2gis/design/hca02_planner.py`
- Modify: `project/cad2gis/design/__init__.py`
- Create: `project/tests/design/test_hca02_input_audit.py`

**Interfaces:**
- Consumes: `ProjectedSurveyScenario`, `StageRun`, `StageReviewReport`, `NormalizedDemand`-equivalent field semantics.
- Produces: `Hca02PlannerInput.from_scenario(...)`, `Hca02Demand`, `Hca02DemandResult`, `audit_hca02_input(...)`, and `normalize_hca02_incremental_demands(...)`.

- [x] **Step 1: Write failing audit and normalization tests**

Assert the valid baseline has one PM, 100 buildings, 498 total demand, 55 frozen/250 demand and 45 targets/248 demand. Assert formal mode, wrong project, non-empty `BPE_CODE`, hidden roles, unknown demand, invalid status partition, and altered totals block or remain unresolved as specified.

- [x] **Step 2: Run tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca02_input_audit.py -q`

Expected: FAIL with missing HCA02 planner API.

- [x] **Step 3: Implement immutable HCA02 input and demand stages**

Use `STATUT=EN PROJET` only as the HCA02 scenario cohort selector and `STATUT=DEPLOYE` as the frozen cohort. Preserve evidence references and create deterministic stage/candidate digests without reading hidden layers.

- [x] **Step 4: Run audit tests to verify GREEN**

Run: `python -m pytest project/tests/design/test_hca02_input_audit.py project/tests/design/test_eja02_input_audit.py -q`

Expected: all tests pass.

- [x] **Step 5: Commit**

Commit: `feat: 建立HCA02增量需求契约`

### Task 3: Mixed-building PBO and access candidates

**Files:**
- Create: `project/cad2gis/design/hca02_incremental.py`
- Create: `project/config/design/hca02_mvp.yaml`
- Modify: `project/cad2gis/design/__init__.py`
- Create: `project/tests/design/test_hca02_incremental_planning.py`

**Interfaces:**
- Consumes: `Hca02PlannerInput`, `Hca02DemandResult`, active HCA02 research rules, public deployed resources.
- Produces: `Hca02Objective`, `Hca02IncrementalOption`, `plan_hca02_incremental_options(...)` with BOITE/PTECH/INFRASTRUCTURE candidates and service relations.

- [x] **Step 1: Write failing collective and villa planning tests**

Assert 29 collective PBO8 candidates for the baseline, deterministic villa clustering, capacity and 40 m limits, no planned-source reuse, frozen-resource immutability, distinct `REUSE_FIRST`, `FEWER_NEW_DEVICES`, and `DISTANCE_BALANCED` summaries, and stable candidate IDs under shuffled input rows.

- [x] **Step 2: Run tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca02_incremental_planning.py -q`

Expected: FAIL with missing incremental planner API.

- [x] **Step 3: Implement deterministic mixed-access planning**

Create one or more PBO8 candidates per collective premise, capacity-limited deterministic villa clusters, associated logical PTECH/INFRA candidates, and explicit source/candidate relations. Rank public deployed anchors without treating geometry intersection as connectivity. Record unknown upstream BPE capacity as a finding rather than approving it.

- [x] **Step 4: Run planner tests to verify GREEN**

Run: `python -m pytest project/tests/design/test_hca02_incremental_planning.py project/tests/design/test_pbo_planning.py project/tests/design/test_eja02_planner.py -q`

Expected: all tests pass.

- [x] **Step 5: Commit**

Commit: `feat: 生成HCA02混合接入候选`

### Task 4: End-to-end workflow, review metrics, and documentation

**Files:**
- Modify: `project/cad2gis/design/hca02_planner.py`
- Modify: `project/cad2gis/design/__init__.py`
- Create: `project/tests/design/test_hca02_workflow_smoke.py`
- Modify: `project/docs/architecture/四套摩洛哥FTTH场勘与完整设计逆向研究_20260929.md`
- Modify: `project/docs/architecture/FiberWeave统一产品与研发路线_20260929.md`
- Modify: `project/docs/ARCHITECTURE.md`

**Interfaces:**
- Consumes: Task 1 scenarios, Task 2 normalized cohorts, Task 3 incremental options.
- Produces: `Hca02AssistedDesignResult`, `run_hca02_assisted_design(...)`, final option metrics and documented limitations.

- [x] **Step 1: Write failing workflow tests**

Assert minimal and reuse scenarios run deterministically, all 45 targets and 248 incremental demand are covered, total demand remains 498, deployed features are untouched, carrier gaps remain explicit, options are marked research-only/non-construction-grade, and public outputs contain no hidden IDs.

- [x] **Step 2: Run tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca02_workflow_smoke.py -q`

Expected: FAIL with missing workflow orchestration.

- [x] **Step 3: Implement orchestration and review summaries**

Wire audit, normalization and option planning. Stop on upstream blockers, report demand conservation, target coverage, device counts, distance metrics, carrier coverage/gaps, unknown capacity and construction-grade false.

- [x] **Step 4: Update capability documentation**

Record source facts, derived rules, test assumptions, shipped API, validation scope and deferred P7/P8 work without claiming formal design delivery.

- [x] **Step 5: Run focused and full verification**

Run focused HCA02, EJA02, scenario, stage and rule tests, then the full repository test suite and Ruff on changed Python files. Report every remaining failure by name and distinguish pre-existing/environmental failures.

Expected: focused suites pass; full-suite result contains no new HCA02 regression.

- [x] **Step 6: Commit**

Commit: `feat: 完成HCA02增量辅助设计MVP`
