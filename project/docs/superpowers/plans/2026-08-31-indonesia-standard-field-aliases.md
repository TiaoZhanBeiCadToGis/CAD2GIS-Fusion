# Indonesia Standard Field Alias Repair Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ensure every Morocco and Indonesia business-layer QML/QGZ displays the canonical competition field names without English replacement aliases.

**Architecture:** Treat field aliases as a presentation-state invariant of the QGIS builder. Clear every non-empty field alias on each loaded business layer before attribute-table configuration and before QML/QGZ serialization; then verify both sidecar QML and embedded QGZ project XML for both canonical deliveries.

**Tech Stack:** Python 3.10+, PyQGIS, pytest, XML/ZIP standard libraries.

**Spec:** Approved in the current Codex task: preserve actual DBF/GPKG fields and values, remove only QGIS display aliases, cover both countries, rebuild only Indonesia final.

## Global Constraints

- Do not rename DBF/GPKG fields or change business values.
- Do not change legends, classification, topology, CRS, identifiers, capacities, or layer counts.
- The delivery tree remains the eight business layers.
- Archive the existing Indonesia final before replacement.
- Verify QML and embedded QGZ XML for Morocco and Indonesia.

---

### Task 1: Add a two-country regression contract

**Files:**
- Modify: `project/tests/test_delivery_regression_contract.py`

**Interfaces:**
- Consumes: canonical QML/QGZ files under `project/data/output/final/<country>/Shape`.
- Produces: regression assertions that reject every non-empty business-field alias.

- [x] **Step 1: Extend the existing Morocco-only alias test to parameterize Morocco and Indonesia, and inspect both QML and the `.qgs` member inside QGZ.**
- [x] **Step 2: Run the focused test and verify RED because Indonesia contains `Asset ID`, `From Asset`, and `To Asset`.**

### Task 2: Clear inherited aliases in the QGIS builder

**Files:**
- Modify: `project/scripts/build_qgis_project.py`
- Test: `project/tests/test_delivery_regression_contract.py`

**Interfaces:**
- Consumes: `QgsVectorLayer` loaded from a Shapefile that may automatically inherit an existing sidecar QML.
- Produces: a layer with empty display aliases while retaining canonical field names and values.

- [x] **Step 1: Add a focused helper that calls `setFieldAlias(index, "")` for each field with a non-empty alias.**
- [x] **Step 2: Call the helper before attribute-table configuration and before saving QML/QGZ.**
- [x] **Step 3: Run focused non-PyQGIS tests and verify GREEN after regenerated fixtures are available.**

### Task 3: Archive and rebuild Indonesia final

**Files:**
- Archive: `project/data/archive/final_snapshots/<timestamp>_Indonesia_<commit>.zip`
- Regenerate: `project/data/output/final/Indonesia/**`

**Interfaces:**
- Consumes: canonical Indonesia GPKG/Shapefile business data and the fixed QGIS builder.
- Produces: an updated Indonesia QGIS presentation package with unchanged business data and standard field display names.

- [x] **Step 1: Create and verify a readable archive of the current Indonesia final.**
- [x] **Step 2: Rebuild only the Indonesia QML/QGZ presentation from the existing canonical GPKG/Shapefiles.**
- [x] **Step 3: Restore the builder-touched GPKG from the verified archive and confirm its SHA-256 is unchanged.**

### Task 4: Verify and deliver

**Files:**
- Modify if needed: `project/docs/progress/CHANGELOG.md`
- Modify if needed: `project/docs/progress/ISSUES.md`

**Interfaces:**
- Consumes: rebuilt canonical final packages and the complete test suite.
- Produces: verified commit on `develop/0-basic-environment` and synchronized origin branch.

- [x] **Step 1: Run the two-country QML/QGZ alias regression.**
- [x] **Step 2: Run `project/scripts/validate_current_deliveries.py`.**
- [x] **Step 3: Run the complete pytest suite.**
- [ ] **Step 4: Inspect the staged diff, commit as `刘欣澜 <17338767697@163.com>`, push, and verify 0/0 ahead/behind.**
