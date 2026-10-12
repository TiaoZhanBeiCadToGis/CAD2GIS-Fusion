# Unified Assisted Design Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Provide one safe, deterministic entry point for EJA02, HCA02, and HCA03 assisted-design workflows without rewriting their verified project-specific algorithms.

**Architecture:** Add an immutable unified request/result contract and an explicit adapter registry. Each adapter delegates to an existing project runner and normalizes only stage runs, capability status, option count, and hard blockers; native results remain available for known downstream code but are excluded from serialized summaries.

**Tech Stack:** Python 3.11+, dataclasses, enums, existing `ProjectedSurveyScenario`, `StageRun`, pytest, Ruff.

**Spec:** `project/docs/superpowers/specs/2026-10-11-unified-assisted-design-pipeline.md`

## Global Constraints

- Runtime input is a public `ProjectedSurveyScenario`; hidden-truth roles and unmasked `IMB.BPE_CODE` remain blocking.
- Research and scenario rules never run as formal engineering rules.
- No source layer mutation, formal publication, or construction-grade claim.
- Same input, rules, and `generated_at` produce the same business summary.
- No formal GPKG, Shapefile, or QGZ generation in this plan.

## Review Focus

- A scenario with empty `BPE_CODE` but no mask declaration remains blocked in the normalized result.
- A caller cannot request unsupported detailed design and receive a silent base-mode fallback.
- Multiple option branches cannot make stage summaries order-dependent.
- Native result objects or GeoDataFrames never enter `to_record()`.
- Stage runs whose input digest differs from the public scenario digest fail closed.

---

### Task 1: Immutable contracts and explicit adapter registry

**Files:**
- Create: `project/cad2gis/design/unified_pipeline.py`
- Modify: `project/cad2gis/design/__init__.py`
- Test: `project/tests/design/test_unified_pipeline.py`

**Interfaces:**
- Consumes: `ProjectedSurveyScenario`, `StageRun`, `StageContractError`.
- Produces: `UnifiedDetailLevel`, `UnifiedCapabilityStatus`, `UnifiedDesignRequest`, `UnifiedStageSummary`, `UnifiedAssistedDesignResult`, `supported_design_projects()`.

- [ ] **Step 1: Write failing contract tests**

Assert immutable request validation, stable supported-project order, strict detail-level parsing, timezone enforcement, and a JSON-safe result record that excludes native objects.

- [ ] **Step 2: Run contract tests and verify missing-symbol failures**

Run: `python -m pytest tests/design/test_unified_pipeline.py -q`

Expected: collection failure because unified symbols do not exist.

- [ ] **Step 3: Implement minimal contracts and registry metadata**

Create enum/dataclass contracts, explicit project metadata, validation helpers, and exports. Do not call project runners yet.

- [ ] **Step 4: Run contract tests**

Run: `python -m pytest tests/design/test_unified_pipeline.py -q`

Expected: PASS for contract tests.

- [ ] **Step 5: Commit**

Commit message: `feat: add unified assisted-design contracts`

### Task 2: Project adapters and stage normalization

**Files:**
- Modify: `project/cad2gis/design/unified_pipeline.py`
- Test: `project/tests/design/test_unified_pipeline.py`

**Interfaces:**
- Consumes: Task 1 request/result contracts and existing `run_eja02_assisted_design`, `run_hca02_assisted_design`, `run_hca03_assisted_design`, `run_hca03_detailed_assisted_design`.
- Produces: `run_unified_assisted_design(request: UnifiedDesignRequest) -> UnifiedAssistedDesignResult`.

- [ ] **Step 1: Write failing adapter parity tests**

Use existing small scenario fixtures to assert each adapter preserves public digest, option count, blocker union, and deterministic stage summaries. Assert HCA03 detailed mode reaches detailed stages while EJA02/HCA02 reject it.

- [ ] **Step 2: Run adapter tests and verify expected missing behavior**

Run: `python -m pytest tests/design/test_unified_pipeline.py -q`

Expected: FAIL because the unified runner is not implemented.

- [ ] **Step 3: Implement explicit adapters and collectors**

Implement one adapter per project, explicit stage-run extraction for each native result shape, digest/scope validation, capability-state derivation, blocker union, and JSON-safe summary creation.

- [ ] **Step 4: Run adapter and project workflow tests**

Run: `python -m pytest tests/design/test_unified_pipeline.py tests/design/test_eja02_workflow_smoke.py tests/design/test_hca02_workflow_smoke.py tests/design/test_hca03_detailed_workflow.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

Commit message: `feat: unify Morocco assisted-design execution`

### Task 3: Safety regression and operator documentation

**Files:**
- Modify: `project/tests/design/test_unified_pipeline.py`
- Modify: `project/docs/USER_GUIDE.md`
- Modify: `project/docs/ARCHITECTURE.md`
- Modify: `project/docs/progress/CHANGELOG.md`
- Modify: `project/docs/progress/HANDOFF.md`

**Interfaces:**
- Consumes: Task 2 unified runner.
- Produces: documented API and regression evidence for safe integration.

- [ ] **Step 1: Write failing safety tests**

Assert missing mask declaration, nonempty `BPE_CODE`, hidden-truth roles, unknown projects, input-digest mismatch, unsupported detail levels, and repeated-run determinism.

- [ ] **Step 2: Run safety tests and verify failures identify uncovered behavior**

Run: `python -m pytest tests/design/test_unified_pipeline.py -q`

Expected: at least one new test fails until safety normalization is complete.

- [ ] **Step 3: Complete safety handling and document the unified entry point**

Document supported projects, capability-state meanings, the separation from hidden-truth evaluation, and the fact that no result is construction-grade.

- [ ] **Step 4: Run focused and full changed-area verification**

Run: `python -m pytest tests/design tests/survey_scenarios/test_eja02_scenarios.py tests/survey_scenarios/test_hca02_scenarios.py tests/survey_scenarios/test_hca03_scenarios.py -q`

Expected: PASS apart from explicitly documented pre-existing repository failures outside the changed area.

Run: `python -m ruff check --no-cache cad2gis/design/unified_pipeline.py tests/design/test_unified_pipeline.py`

Expected: `All checks passed!`

- [ ] **Step 5: Commit**

Commit message: `docs: document unified assisted-design workflow`
