# HCA03 Dual-Track Assisted Design Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build deterministic HCA03 survey scenarios, two research-only incremental design options for the 39 public planned buildings, and a separate immutable reviewer for existing-design reference and coordinate anomalies.

**Architecture:** Keep public planning and full-design review in separate input contracts. Extend the deployed-network closure only for evidenced PBO-to-deployed-IMB mounting, implement a thin HCA03 planner over existing stage contracts, and emit repair deltas that can never mutate source layers.

**Tech Stack:** Python 3.11+, GeoPandas, Shapely, PyYAML, pytest, existing `cad2gis.survey_scenarios` and `cad2gis.design` contracts.

**Spec:** `project/docs/superpowers/specs/2026-10-10-hca03-dual-track-assisted-design.md`

## Global Constraints

- Public planning masks `IMB.BPE_CODE` for every building and never reads hidden layers or review results.
- The public target cohort is exactly the 39 `EN PROJET` buildings and 292 demand; the 16 `NR` identities remain hidden evaluation facts.
- Full-design review requires an explicit `EXISTING_DESIGN_REVIEW` role and never supplies inputs to candidate planning.
- Every repair is a candidate delta with `manual_approval_required=true`; source frames and files remain immutable.
- HCA03 observations and 1 m/10 m coordinate thresholds run only in explicit scenario mode.
- PBO8 is a research observation, not a confirmed product or formal engineering rule.
- No formal GPKG, Shapefile, QGZ, fibre workbook, source mutation, merge, push, or change to `develop`.
- Existing EJA02 and HCA02 behavior remains backward compatible.

## Review Focus

- A deployed PBO mounted directly on a planned IMB must not enter the reusable public network; Task 1 tests this.
- A non-empty `BPE_CODE`, hidden source role, malformed demand, or wrong cohort totals must block planning before option generation; Task 2 tests this.
- Installation relations and service relations must stay distinct in both design options; Task 2 tests this.
- String similarity or geometry proximity alone must never produce a unique repair; Task 3 tests contradictory and multi-candidate evidence.
- Review output must be stable under row reordering and must not mutate any source frame; Task 3 tests digests and source equality.

---

### Task 1: HCA03 survey scenarios and direct-building closure

**Files:**
- Modify: `project/cad2gis/survey_scenarios/resource_synthesis.py`
- Create: `project/config/survey_scenarios/hca03_minimal.yaml`
- Create: `project/config/survey_scenarios/hca03_reuse.yaml`
- Create: `project/config/survey_scenarios/hca03_conflict.yaml`
- Create: `project/tests/survey_scenarios/test_hca03_scenarios.py`

**Interfaces:**
- Consumes: `SOURCE_DEPLOYED_NETWORK_CLOSURE`, `SurveySynthesisPolicy`, `synthesize_survey_scenario(...)`.
- Produces: three loadable HCA03 policies and closure support for a deployed PBO whose `CODE_PTC` resolves to a deployed IMB.

- [ ] **Step 1: Write failing HCA03 scenario tests**

Assert 105 public IMB, 776 total demand, masked `BPE_CODE`, minimal empty network layers, exclusion of planned/in-progress resources, retention of a deployed direct-mounted PBO only when its host IMB is deployed, and deterministic conflict degradation.

- [ ] **Step 2: Run tests to verify RED**

Run: `python -m pytest project/tests/survey_scenarios/test_hca03_scenarios.py -q`

Expected: FAIL because HCA03 policies do not exist and direct-IMB BOITE closure is unsupported.

- [ ] **Step 3: Add policies and the smallest generic closure extension**

Allow `BOITE.CODE_PTC` to resolve to either a retained PTECH or a deployed IMB. Keep the deployed-IMB gate, upstream-cable closure, stable sorting, omission transformations, and HCA02 behavior unchanged.

- [ ] **Step 4: Run scenario regression tests**

Run: `python -m pytest project/tests/survey_scenarios/test_hca03_scenarios.py project/tests/survey_scenarios/test_hca02_scenarios.py project/tests/survey_scenarios/test_eja02_scenarios.py -q`

Expected: all tests pass.

- [ ] **Step 5: Commit**

Commit: `feat: 增加HCA03双轨场勘场景`

### Task 2: Public demand contract and two incremental options

**Files:**
- Create: `project/cad2gis/design/hca03_planner.py`
- Create: `project/cad2gis/design/hca03_incremental.py`
- Create: `project/config/design/hca03_mvp.yaml`
- Modify: `project/cad2gis/design/__init__.py`
- Create: `project/tests/design/test_hca03_incremental_planning.py`

**Interfaces:**
- Consumes: `ProjectedSurveyScenario`, `StageRun`, `StageReviewReport`, `CandidateObject`, `CandidateRelation`, HCA03 research rules.
- Produces: `Hca03PlannerInput.from_scenario(...)`, `Hca03Demand`, `Hca03DemandResult`, `audit_hca03_input(...)`, `normalize_hca03_demands(...)`, `Hca03DesignObjective`, `Hca03IncrementalOption`, and `plan_hca03_incremental_options(...)`.

- [ ] **Step 1: Write failing input and option tests**

Assert one PM, 105/776 total demand, 66/484 frozen demand, 39/292 target demand, and blocking of wrong project/mode, unmasked answers, hidden roles, invalid demand, or altered totals. Assert two deterministic options, 39 PBO8 candidates in each, 39 extra PTECH and vertical carriers only in `INDOOR_PTECH`, separate mount/service relations, complete target coverage, capacity compliance, frozen-resource immutability, and no hidden identifiers.

- [ ] **Step 2: Run tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca03_incremental_planning.py -q`

Expected: FAIL with missing HCA03 planning API.

- [ ] **Step 3: Implement immutable public input and demand audit**

Use `STATUT=DEPLOYE` and `STATUT=EN PROJET` as project-scoped cohort selectors. Preserve evidence, block unknown demand, and compute stable public digests without reading hidden layers.

- [ ] **Step 4: Implement two logical access options**

Generate `ceil(total_demand / 8)` PBO8 candidates at each target geometry. Direct attachment emits distinct mount and service relations; indoor-PTECH emits PTECH, vertical INFRASTRUCTURE, PBO-to-PTECH mount, PTECH-to-IMB access, and PBO-to-IMB service relations. Mark route, product, upstream capacity, and construction checks unverifiable.

- [ ] **Step 5: Run planner regression tests**

Run: `python -m pytest project/tests/design/test_hca03_incremental_planning.py project/tests/design/test_hca02_incremental_planning.py project/tests/design/test_eja02_planner.py -q`

Expected: all tests pass.

- [ ] **Step 6: Commit**

Commit: `feat: 生成HCA03两类增量接入候选`

### Task 3: Immutable existing-design anomaly reviewer

**Files:**
- Create: `project/cad2gis/design/hca03_review.py`
- Modify: `project/cad2gis/design/__init__.py`
- Create: `project/tests/design/test_hca03_anomaly_review.py`

**Interfaces:**
- Consumes: full eight-layer mappings under role `EXISTING_DESIGN_REVIEW` and `MRC-HCA03-ANOMALY-001`.
- Produces: `Hca03ReviewInput.from_layers(...)`, `Hca03AnomalyClass`, `Hca03RepairCandidate`, `Hca03CoordinateConflict`, `Hca03ReviewResult`, and `review_hca03_existing_design(...)`.

- [ ] **Step 1: Write failing reference-review tests**

Use a small real-geometry fixture to assert valid references need no change, `NR` is an unassigned marker, edit-distance-one plus unique compatible endpoint geometry yields `UNIQUE_SUPPORTED`, proximity-only and contradictory evidence remain `UNRESOLVED`, and equal supported candidates yield `MULTIPLE_CANDIDATES`.

- [ ] **Step 2: Run tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca03_anomaly_review.py -q`

Expected: FAIL with missing review API.

- [ ] **Step 3: Implement immutable reference findings and repair deltas**

Validate the explicit review role and HCA03 scenario context. Build per-layer code indexes, type-compatible reference contracts, normalized edit-distance candidates, and endpoint evidence. Emit candidates with original/candidate values and evidence; never expose a mutator or changed frame.

- [ ] **Step 4: Add coordinate-conflict tests and implementation**

Assert offsets at or below1m are counted but not findings, offsets above1m produce conflicts, offsets above10m receive high priority, missing/non-numeric coordinates remain unresolved, and neither geometry nor attributes are declared authoritative.

- [ ] **Step 5: Add determinism and immutability tests**

Shuffle every layer and verify stable candidate IDs, result digest and aggregate metrics. Compare canonical source frames before and after review.

- [ ] **Step 6: Run review and model regressions**

Run: `python -m pytest project/tests/design/test_hca03_anomaly_review.py project/tests/design/test_models.py project/tests/design/test_stage_review.py -q`

Expected: all tests pass.

- [ ] **Step 7: Commit**

Commit: `feat: 增加HCA03不可变异常修复候选`

### Task 4: Dual-track orchestration, real-source regression, and documentation

**Files:**
- Modify: `project/cad2gis/design/hca03_planner.py`
- Modify: `project/cad2gis/design/__init__.py`
- Create: `project/tests/design/test_hca03_workflow_smoke.py`
- Create: `project/tests/design/test_hca03_real_source_smoke.py`
- Modify: `project/docs/architecture/四套摩洛哥FTTH场勘与完整设计逆向研究_20260929.md`
- Modify: `project/docs/architecture/FiberWeave统一产品与研发路线_20260929.md`
- Modify: `project/docs/ARCHITECTURE.md`

**Interfaces:**
- Consumes: Task 1 scenarios, Task 2 options, Task 3 independent review result.
- Produces: `Hca03AssistedDesignResult`, `run_hca03_assisted_design(...)`, `Hca03DualTrackResult`, and `run_hca03_dual_track_research(...)`.

- [ ] **Step 1: Write failing orchestration tests**

Assert the planning-only entry point never accepts or reads review layers; the dual-track entry point runs each input independently, returns two options, never changes planning candidates when review rows or anomalies change, and always reports `construction_grade=false`.

- [ ] **Step 2: Run tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca03_workflow_smoke.py -q`

Expected: FAIL with missing orchestration API.

- [ ] **Step 3: Implement orchestration and summaries**

Wire input audit, demand normalization, option generation and independent review. Summaries expose demand conservation, coverage, object counts, unresolved engineering inputs, anomaly classes, coordinate conflicts, and zero source mutations without copying review identities into design options.

- [ ] **Step 4: Add the real HCA03 source regression**

Load the tracked HCA03 Shapefiles read-only. Assert 105/776, 66/484, 39/292, two 39-PBO options, 16 `NR`, 22 unresolved IMB box references, the known unique-supported code repairs, coordinate-conflict aggregates, deterministic digests, masked public answers, and unchanged source fingerprints.

- [ ] **Step 5: Update capability documentation**

Record source facts, rule derivations, test assumptions, implemented APIs, real-source metrics, and deferred formal route/fibre work. Correct the earlier wording that treated only the 16 `NR` buildings as the public incremental cohort.

- [ ] **Step 6: Run focused and full verification**

Run all HCA03, HCA02, EJA02, scenario, rule-authority and stage-contract tests; run the full repository suite excluding the one documented pre-existing frozen-manifest assertion; run Ruff on changed Python files.

Expected: focused suites pass; full suite has no new regression; any environmental or pre-existing failure is reported by exact name.

- [ ] **Step 7: Commit**

Commit: `feat: 完成HCA03双轨辅助设计MVP`
