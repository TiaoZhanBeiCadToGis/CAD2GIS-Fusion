# Morocco and Indonesia Locked-Sample Regression Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert the GIS team's final Morocco and Indonesia review workbooks into versioned human ground truth and make every code update test against it.

**Architecture:** Keep immutable review workbooks as source evidence, compile only human-confirmed rows into JSONL manifests, and compare current GIS features by stable source identity. Run fast object-level checks on normal updates and full CAD-to-GIS rebuilds at release checkpoints.

**Tech Stack:** Python, pytest, openpyxl for runtime ingestion, GeoPandas/Shapely for GIS comparison, JSON/JSONL manifests, existing CAD2GIS CLI.

**Spec:** `project/docs/standards/摩洛哥八图层统一入库暂行标准_20260822.md`

## Global Constraints

- Never invent identifiers, CRS values, ZPM/ZNRO boundaries, cable roles or capacities.
- Human-verified truth must remain separate from automatic candidates.
- Do not overwrite the source review workbooks or `project/data/output/final`.
- Empty business layers are valid when the source contains no verified objects.
- Preserve source workbook, sheet, row, source handle and evidence for every compiled expectation.

---

### Task 1: Align Morocco delivery validation

**Files:**
- Modify: `project/scripts/validate_morocco_delivery.py`
- Create: `project/tests/test_validate_morocco_delivery.py`

- [ ] Write failing tests for source-backed IMB, optional ZNRO and a SITE-hosted Rack/FDT with preserved ports.
- [ ] Run the focused test and confirm it fails under the legacy BOITE/ZNRO assumptions.
- [ ] Implement evidence-based checks without weakening cable, PBO, CRS or layer checks.
- [ ] Run the focused and existing semantic tests.

### Task 2: Compile locked review workbooks

**Files:**
- Create: `project/cad2gis/regression_ground_truth.py`
- Create: `project/scripts/build_regression_ground_truth.py`
- Create: `project/tests/test_regression_ground_truth.py`
- Create: `project/data/ground_truth/morocco/v1/manifest.json`
- Create: `project/data/ground_truth/morocco/v1/objects.jsonl`
- Create: `project/data/ground_truth/indonesia/v1/manifest.json`
- Create: `project/data/ground_truth/indonesia/v1/objects.jsonl`

- [ ] Inspect both final second-review workbooks and document their exact status semantics.
- [ ] Write failing tests for confirmed-row selection, stable identity, provenance and conflicting duplicate rejection.
- [ ] Implement workbook adapters and canonical expectation records.
- [ ] Compile v1 manifests and reconcile imported/excluded/unresolved counts.

### Task 3: Compare current outputs with human truth

**Files:**
- Create: `project/cad2gis/regression_validator.py`
- Create: `project/config/regression_profiles.json`
- Create: `project/tests/test_regression_validator.py`

- [ ] Write failing tests for PASS, REGRESSION, IMPROVEMENT, UNREVIEWED, NOT_APPLICABLE and DATA_ERROR.
- [ ] Implement stable-key matching, typed field comparison and geometry/topology tolerances.
- [ ] Emit deterministic JSON and human-readable Markdown summaries.
- [ ] Verify candidates never count as human-confirmed accuracy.

### Task 4: Add fast and full regression commands

**Files:**
- Create: `project/scripts/run_regression_suite.py`
- Create: `project/tests/test_locked_samples_regression.py`
- Modify: `project/scripts/validate_current_deliveries.py`

- [ ] Write failing command-level tests for fast and full mode selection.
- [ ] Implement fast comparison against existing fixtures/current packages.
- [ ] Implement full Morocco and Indonesia CAD rebuild orchestration without overwriting final outputs.
- [ ] Integrate the fast locked-sample gate into the current-delivery validator.

### Task 5: Document ownership and operation

**Files:**
- Modify: `project/data/ground_truth/morocco/README.md`
- Modify: `project/data/ground_truth/indonesia/README.md`
- Modify: `project/docs/HANDOFF.md`
- Modify: `project/docs/ARCHITECTURE.md`
- Modify: `project/docs/BUSINESS_RULES.md`
- Modify: `project/docs/progress/CHANGELOG.md`

- [ ] Document source workbooks, versioning, confirmation rules and regeneration commands.
- [ ] Document fast/full execution, report interpretation and official-answer migration.
- [ ] Record unresolved CRS, ZNRO, SITE subtype and 144FO risks.

### Task 6: Final verification

- [ ] Run focused unit tests after each red-green cycle.
- [ ] Run the entire `project/tests` suite.
- [ ] Run fast locked-sample regression.
- [ ] Run the full two-country regression when both fixed CAD inputs are available.
- [ ] Run `project/scripts/validate_current_deliveries.py`.
- [ ] Report exact commands, exit codes, counts and unresolved risks.
