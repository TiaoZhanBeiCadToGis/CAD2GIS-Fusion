# Cross-Drawing Field Convergence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make approved soft-field inference and post-topology field completion behave identically for Morocco, Indonesia, and future drawings with the same evidence, while preserving strict source/topology gates.

**Architecture:** Keep drawing profiles responsible only for source dialects and explicit human decisions. Add shared material defaults to the field-dependency contract, then run one idempotent convergence pass after all topology/carrier finalizers so late-created objects receive geometry, identity fallback, relation-derived roles, and evidence records. Validate the behavior with country-neutral unit tests and both locked deliveries.

**Tech Stack:** Python 3.11, dataclasses, Shapely, PyProj, YAML, pytest, GeoPackage/QGIS delivery scripts.

**Spec:** `project/docs/superpowers/specs/2026-09-04-shared-field-enrichment-design.md`

## Global Constraints

- Never overwrite `SOURCE_STRICT`, `HUMAN_CONFIRMED`, or nonempty unowned values with a default.
- CABLE `CODE`, `ORIGINE`, `EXTREMITE`, `TYPE_CABLE`, and `CAPACITE` retain strict source/topology gates.
- The shared module default is `MODULO=12` only for optical cables with a positive, divisible, strictly evidenced capacity and no conflicting module evidence.
- Generated values must include rule, evidence level, source references, confidence, scope, and decision status.
- Indonesia's reviewed 48C/4T result and strict semantic fingerprint must not change.
- Final publication is allowed only after both locked drawings pass tests, delivery validation, and semantic fingerprint checks.

---

### Task 1: Shared optical material and planning defaults

**Files:**
- Modify: `project/config/field_dependencies.yaml`
- Modify: `project/cad2gis/field_dependencies.py`
- Test: `project/tests/test_field_dependencies.py`

**Interfaces:**
- Consumes: `reconcile_cable_material_fields(features, contract=None)` and existing field evidence ledgers.
- Produces: audited `MODULO`, `TUBE_COUNT`, `TYPE_PROP`, `NB_FIBRE_UTIL`, and `NB_FIBRE_DISP` values for eligible optical cables.

- [ ] **Step 1: Write failing tests for the shared defaults**

```python
def test_reconcile_defaults_module_and_planned_property_for_optical_cable():
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "CAPACITE": 48, "STATUT": "EN PROJET", "TYPE_CABLE": "DISTRIBUTION",
    })
    attach_field_evidence(cable, _evidence(
        "CAPACITE", 48, "SOURCE_STRICT", "CAD_LAYER_48FO",
    ))
    reconcile_cable_material_fields([cable])
    assert cable.fixed_props["MODULO"] == 12
    assert cable.fixed_props["TUBE_COUNT"] == 4
    assert cable.fixed_props["TYPE_PROP"] == "CONSTRUCTION"
    assert evidence_for(cable, "MODULO").rule_id == "DEFAULT_12_FIBRES_PER_TUBE"

def test_reconcile_does_not_override_reviewed_module_or_default_non_optical_route():
    # A reviewed 6-fibre module stays 6; Sling Wire receives no optical defaults.
```

- [ ] **Step 2: Run the tests and verify RED**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_field_dependencies.py -q`

Expected: missing `MODULO`/`TYPE_PROP` assertions fail while existing dependency tests pass.

- [ ] **Step 3: Implement the contract-driven defaults**

Add the following contract entries and consume them inside `_reconcile_cable_materials` only when `is_optical_cable(feature)` is true:

```yaml
default_module:
  value: 12
  rule_id: DEFAULT_12_FIBRES_PER_TUBE
  confidence: 0.55
planned_property:
  field: TYPE_PROP
  value: CONSTRUCTION
  rule_id: PLANNED_CONSTRUCTION_PROPERTY
  confidence: 0.55
```

Attach `PROFILE_DEFAULT` evidence for default module/property and keep `TUBE_COUNT` as `RULE_INFERRED` from `CAPACITE` and `MODULO`. A non-divisible capacity remains unresolved; a source/manual module remains authoritative.

- [ ] **Step 4: Run focused tests and verify GREEN**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_field_dependencies.py project/tests/test_field_evidence.py -q`

Expected: all tests pass and the reviewed Gorontalo module evidence remains `HUMAN_CONFIRMED`.

### Task 2: Idempotent post-finalizer convergence

**Files:**
- Create: `project/cad2gis/final_field_convergence.py`
- Modify: `project/cad2gis/pipeline.py`
- Test: `project/tests/test_final_field_convergence.py`

**Interfaces:**
- Consumes: final `list[GISFeature]`, final geometry CRS, and existing relation/evidence properties.
- Produces: `converge_final_fields(features, geometry_epsg) -> dict[str, Any]` report with `filled`, `invalidated`, `by_field`, `conflicts`, and `unresolved`.

- [ ] **Step 1: Write failing tests for late-created infrastructure**

```python
def test_convergence_completes_late_infrastructure_from_formal_relations():
    cable = optical_cable(code="CDI-X-0001", role="DISTRIBUTION")
    infra = infrastructure(code="INF-X-0001", source_cable="CDI-X-0001")
    report = converge_final_fields([cable, infra], geometry_epsg=3857)
    assert infra.fixed_props["NOM"] == "INF-X-0001"
    assert infra.fixed_props["LONGUEUR"] == 10.0
    assert infra.fixed_props["TYPE_LOG"] == "DISTRIBUTION"
    assert report["by_field"] == {"NOM": 1, "LONGUEUR": 1, "TYPE_LOG": 1}

def test_convergence_is_idempotent_and_rejects_conflicting_carried_roles():
    # A second run produces no mutations; two different cable roles leave TYPE_LOG empty.
```

- [ ] **Step 2: Run the tests and verify RED**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_final_field_convergence.py -q`

Expected: import/function absence fails before production code exists.

- [ ] **Step 3: Implement the convergence module**

Implement country-neutral helpers that:

- calculate metric `LONGUEUR` from the declared CRS;
- set empty `NOM` from a unique formal `CODE`;
- resolve carried CABLE records through `SOURCE_CABLE` and `SOURCE_CABLE_HANDLES`/source handles;
- set `TYPE_LOG` only when all uniquely related formal cables have one nonempty role;
- use the shared `reconcile` barrier and `FINAL_CONVERGENCE_` evidence rules so reruns are stable and source/manual values win;
- invoke `reconcile_cable_material_fields` after topology has stopped replacing objects.

- [ ] **Step 4: Insert exactly one final convergence call**

Call `converge_final_fields` in pipeline stage 4b after rooted/multi-root infrastructure rebuilding and the existing topology/address/zone enrichers, but before refreshing field-fill reports and output serialization. Store its report as `final_field_convergence`.

- [ ] **Step 5: Run focused tests and verify GREEN**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_final_field_convergence.py project/tests/test_rooted_network_delivery.py project/tests/test_field_dependencies.py -q`

Expected: all tests pass; late infrastructure is completed without altering strict topology fields.

### Task 3: Cross-drawing regression and delivery rebuild

**Files:**
- Modify: `project/scripts/validate_current_deliveries.py`
- Modify: `project/tests/test_delivery_regression_contract.py`
- Modify: `project/docs/progress/CHANGELOG.md`
- Modify: `project/docs/progress/HANDOFF.md`
- Modify: `project/docs/progress/ISSUES.md`
- Generate: `project/data/output/staging/cross_drawing_field_convergence_20260906/{Indonesia,Morocco}`
- Publish after verification: `project/data/output/final/{Indonesia,Morocco}`

**Interfaces:**
- Consumes: the two locked source drawings and `project/config/baselines/delivery_44e7626.json`.
- Produces: verified dual-country deliveries, updated manifests/reports, and explicit field-fill assertions.

- [ ] **Step 1: Add a candidate-root delivery-validation test**

Refactor `validate_current_deliveries.py` so its package root is injectable and add a CLI `--candidate-root`. Keep the canonical `final` root as the default. Test that an explicit candidate root is used rather than silently validating the current published files.

- [ ] **Step 2: Verify the validation test fails before implementation**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_delivery_regression_contract.py -q`

Expected: the candidate-root entry point is absent or the supplied candidate path is ignored.

- [ ] **Step 3: Build both drawings into one staging run**

Run both fixed builders with their existing semantic profiles into `cross_drawing_field_convergence_20260906`. Do not write canonical final during construction.

- [ ] **Step 4: Verify staging**

Run:

```powershell
project/.venv/Scripts/python.exe project/scripts/validate_current_deliveries.py --candidate-root project/data/output/staging/cross_drawing_field_convergence_20260906
project/.venv/Scripts/python.exe -m pytest project/tests -q --basetemp project/data/output/_tmp/pytest_cross_drawing_field_convergence
```

Inspect the old and candidate fingerprints directly. Indonesia must compare equal to the locked baseline. Morocco's layer counts, geometry hashes, QGIS semantic hashes, and existing strict-field values must compare equal; only the approved newly populated soft fields may differ. Record these differences explicitly rather than weakening or bypassing the comparison.

- [ ] **Step 5: Archive and publish**

Hash-check the staging artifacts, archive the current canonical final under `project/data/archive/final_snapshots`, atomically promote both country directories, set manifests to `PUBLISHED`, and rerun delivery validation and full tests against canonical final. Generate a new semantic baseline revision from the verified published result and preserve `delivery_44e7626.json` as the historical pre-convergence baseline; do not rewrite or relax it.

- [ ] **Step 6: Record and commit the result**

Document exact before/after field counts, evidence rules, and the old/new fingerprint comparison in CHANGELOG/HANDOFF/ISSUES. Commit code, tests, new baseline contract, and both verified final deliveries as one reviewable implementation commit. Do not push without explicit user authorization.
