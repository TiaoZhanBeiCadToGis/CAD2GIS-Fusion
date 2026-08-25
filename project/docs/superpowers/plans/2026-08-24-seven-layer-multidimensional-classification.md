# Seven-Layer Multidimensional Classification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend the evidence-gated multidimensional classification architecture from BOITE to SITE, PTECH, IMB, CABLE, INFRASTRUCTURE, ZPM and ZNRO, and prove it on the isolated Morocco AGA sample without inventing empty-layer objects or altering identity/geometry.

**Architecture:** Keep one versioned YAML contract as the machine-readable source of domains and evidence gates. A generic dispatcher applies small layer-specific classifiers after final CODE assignment; formal fields are written only from SOURCE/DERIVED/STANDARDIZED/VERIFIED evidence, while uncertain values go to candidate or null-reason fields. QGIS styles and delivery validation consume the same dimensions, with UNKNOWN/empty layers remaining visible and valid.

**Tech Stack:** Python 3, dataclass-based `GISFeature`, PyYAML, GeoPandas/Pyogrio, QGIS QML/QGZ XML, pytest.

**Spec:** `project/docs/standards/八图层多维分类与智能设计字段标准草案_20260823.md`

## Global Constraints

- Morocco only; Indonesia classification remains disabled.
- Preserve CODE, HANDLE, feature count and geometry for all eight layers.
- Empty PTECH and ZNRO layers remain empty; never manufacture objects.
- Do not change the deferred IMB/BOITE symbol, geometry or georeferencing issue recorded in `project/docs/progress/ISSUES.md`.
- Do not infer SITE=NRO/PM/OLT, underground installation, customer type, demand, capacity, status or ZNRO boundary without source evidence.
- Generate an isolated v25 candidate; do not overwrite v24 or `data/output/final/Morocco`.
- No dependency installation, commit, merge or push.

---

### Task 1: Contract and generic dispatcher

**Files:**
- Modify: `project/config/multidimensional_classification.yaml`
- Modify: `project/cad2gis/multidimensional_classifier.py`
- Test: `project/tests/test_multidimensional_classifier.py`

**Interfaces:**
- Consumes: `list[GISFeature]`, parsed contract dictionary.
- Produces: `classify_multidimensional(features, contract) -> dict[str, object]` and one report entry per configured layer.

- [ ] Add failing tests that require all eight layer contracts, formal/extension domains, Morocco AGA evidence gates, empty-layer preservation and unchanged CODE/geometry.
- [ ] Run `python -m pytest tests/test_multidimensional_classifier.py -q` and confirm failures are caused by the missing seven-layer dispatcher/rules.
- [ ] Expand the YAML contract to version `TELECOM-MULTIDIM-2.0.0` with explicit domains, evidence rules and forbidden inferences for all eight layers.
- [ ] Implement `classify_multidimensional`; retain `classify_boites` as the BOITE-specific unit called by the dispatcher.
- [ ] Run the classifier tests and confirm they pass.

### Task 2: Evidence-gated seven-layer behavior

**Files:**
- Modify: `project/cad2gis/multidimensional_classifier.py`
- Test: `project/tests/test_multidimensional_classifier.py`

**Interfaces:**
- Produces layer reports and fields:
  - SITE: `SITE_ROLE=ROOT`, role evidence, port source count; formal TYPE stays NULL.
  - PTECH/ZNRO: zero objects preserved and reported.
  - IMB: `TYPE_BATIMENT=IMMEUBLE` only for uniquely owned `Imm/Immeuble` source labels; unsupported customer/demand/access fields stay NULL.
  - CABLE: validate topology-derived TRANSPORT/DISTRIBUTION and source-backed capacity; add evidence status without inventing RACCORDEMENT or MODE_POSE.
  - INFRASTRUCTURE: `FACILITY_ROLE=CARRIER`, derivation/evidence fields; formal TYPE/TYPE_LOG stay NULL when installation/facility evidence is absent.
  - ZPM: `BOUNDARY_STATUS=GIS_VERIFIED` only for the confirmed AGA four-handle boundary and valid SITE reference.

- [ ] Add one failing test per layer plus tests rejecting unsupported formal values.
- [ ] Run focused tests and verify the expected failures.
- [ ] Implement minimal evidence-gated classifiers and stable report counts.
- [ ] Run focused tests and verify all pass.

### Task 3: Pipeline integration and validation gates

**Files:**
- Modify: `project/cad2gis/pipeline.py`
- Modify: `project/scripts/validate_morocco_delivery.py`
- Test: `project/tests/test_pipeline_e2e.py`
- Test: `project/tests/test_validate_morocco_delivery.py`

**Interfaces:**
- Pipeline stage 4c calls `classify_multidimensional` after CODE assignment.
- Validator reports layer-domain, evidence, empty-layer and identity/geometry gates.

- [ ] Add failing Morocco/Indonesia pipeline tests and validator tests for all seven layer policies.
- [ ] Run the tests and confirm missing dispatcher/gates cause the failures.
- [ ] Integrate the dispatcher and add validation checks without changing object filtering.
- [ ] Run the pipeline and validator tests and confirm they pass.

### Task 4: QGIS multidimensional expression contract

**Files:**
- Modify: `project/scripts/build_qgis_project.py`
- Modify: `project/scripts/prepare_morocco_qgis_delivery.py`
- Test: `project/tests/test_qgis_project_contract.py`

**Interfaces:**
- SITE uses equipment/role styling while retaining UNKNOWN.
- CABLE combines role color with capacity width; MODE_POSE/STATUT remain separate dimensions.
- INFRASTRUCTURE distinguishes confirmed generic carrier from evidenced facility/environment and remains translucent above CABLE.
- ZPM boundary style reflects `BOUNDARY_STATUS`.
- Empty PTECH/ZNRO renderer definitions remain valid.
- IMB renderer is not changed in this task.

- [ ] Add failing source/QML contract tests for each renderer and UNKNOWN visibility.
- [ ] Run tests and verify expected failures.
- [ ] Implement builder and portable-QML patches from the same field contract.
- [ ] Run QGIS contract tests and confirm they pass.

### Task 5: Isolated Morocco v25 delivery and regression proof

**Files:**
- Create: `project/data/output/regression/morocco_full_20260824_multidim_v25/`
- Create: validation and object-comparison reports under that directory.

**Interfaces:**
- Input: AGA source DWG, current field-fill profile, frozen v24 code manifest.
- Output: GPKG, eight Shapefile families, QML/QMD, portable QGZ, reports and audit files.

- [ ] Run the Morocco pipeline into the v25 directory with the v24 manifest.
- [ ] Compare v24/v25 counts and sorted `(CODE, WKB)` tuples for all eight layers; require exact equality.
- [ ] Validate formal domains, evidence gates, references, CRS, portable QGZ and empty PTECH/ZNRO layers.
- [ ] Run focused classification/pipeline/QGIS/validator tests.
- [ ] Run the full pytest suite with an explicit `--basetemp` directory.
- [ ] Report commands, results and unresolved risk that live PyQGIS visual reload is unavailable locally.
