# Survey Field Enrichment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the existing Morocco and Indonesia scenario IMB layers into evidence-labelled, field-complete survey registers and publish matching GIS, CSV and context artifacts for smart-design input.

**Architecture:** Extend the strict synthesis policy with a generic survey-register rule, then enrich IMB attributes by premise model without exposing hidden design relations. Building-access demand is derived from source building footprints and spatial frontage; Homepass context is derived from source attributes and nearest public SITE. The package writer exports the enriched GIS plus two CSV tables and a machine-readable survey context.

**Tech Stack:** Python 3.12, dataclasses, PyYAML, GeoPandas, Shapely, pandas, pytest.

**Spec:** `docs/superpowers/specs/2026-09-27-survey-scenario-generation-design.md`, especially sections 3, 4, 8, 9 and the approved 2026-09-28 field-enrichment decision recorded in this plan.

## Global Constraints

- `BPE_CODE`, service-device handles and target BOITE/CABLE/ZPM/ZNRO relations remain masked from every public input.
- A non-null field is not considered complete unless its evidence status is `SOURCE`, `DERIVED` or `SYNTHETIC`; fake `0`/`NA` placeholders are forbidden.
- Morocco uses its source building-footprint WKT and public SITE/IMB geometry only; hidden CABLE/BOITE topology may not affect public attributes.
- Indonesia preserves Homepass demand and source administrative facts and derives survey districts only from public SITE/IMB geometry.
- All generated values are deterministic for the same input, policy and random seed.
- The package remains GPKG + eight Shapefile families + portable QGZ and additionally contains `imb_survey_register.csv`, `demand_register.csv` and `survey_context.json`.

## Review Focus

- Invalid/missing building footprint WKT must fall back deterministically without reading hidden topology.
- Null/not-applicable fields must remain distinguishable from unresolved fields in the context artifact.
- CSV values and row counts must match the public GPKG exactly, including UTF-8 text.
- Conflict scenarios may blank configured descriptive fields, but must preserve demand identity and masked relation fields.
- Homepass nearest-SITE grouping must be stable in geographic CRS and must not copy any service-area answer field.

---

### Task 1: Strict survey-register policy contract

**Files:**
- Modify: `project/cad2gis/survey_scenarios/synthesis_policy.py`
- Modify: `project/cad2gis/survey_scenarios/models.py`
- Modify: `project/cad2gis/survey_scenarios/__init__.py`
- Modify: `project/tests/survey_scenarios/test_synthesis_policy.py`

**Interfaces:**
- Produces: immutable `SurveyRegisterRule` with strategy, fixed fields, frontage labels, district labels, applicable fields and unresolved fields.
- Consumed by: Task 2 enrichment and Task 4 six policies.

- [ ] Write failing strict-loader tests for valid rules, unknown keys, overlapping applicable/unresolved fields and missing strategy-specific labels.
- [ ] Run the focused policy tests and confirm the expected failures.
- [ ] Implement the minimal strict dataclass and YAML parsing.
- [ ] Run policy and legacy policy tests to green.
- [ ] Commit `feat: add survey register policy`.

### Task 2: Evidence-labelled IMB field enrichment

**Files:**
- Create: `project/cad2gis/survey_scenarios/survey_enrichment.py`
- Modify: `project/cad2gis/survey_scenarios/demand_synthesis.py`
- Modify: `project/cad2gis/survey_scenarios/synthesis.py`
- Create: `project/tests/survey_scenarios/test_survey_enrichment.py`
- Modify: `project/tests/survey_scenarios/test_demand_synthesis.py`

**Interfaces:**
- Produces: `enrich_survey_register(imb, sites, policy) -> (GeoDataFrame, evidence)`.
- Building strategy uses source footprint area for demand tiers and nearest bounding-box frontage for address groups.
- Homepass strategy preserves demand and assigns district by nearest public SITE.

- [ ] Write failing Morocco tests for footprint-based demand, administrative/address completion, deterministic frontage numbering and masked `BPE_CODE`.
- [ ] Write failing Indonesia tests for preserved Homepass demand, two SITE-derived districts, dwelling structure defaults and no service-relation leakage.
- [ ] Run focused tests and confirm failures are caused by missing enrichment.
- [ ] Implement the two premise strategies and integrate them before controlled degradation.
- [ ] Run synthesis, demand, transformation and validation tests to green.
- [ ] Commit `feat: enrich survey IMB registers`.

### Task 3: Multi-source public table delivery

**Files:**
- Modify: `project/cad2gis/survey_scenarios/writers.py`
- Modify: `project/tests/survey_scenarios/test_writers.py`
- Modify: `project/tests/survey_scenarios/test_cli.py`

**Interfaces:**
- Produces public roles `PUBLIC_IMB_REGISTER`, `PUBLIC_DEMAND_REGISTER`, `PUBLIC_SURVEY_CONTEXT`.
- CSV tables are derived only from `scenario.public_layers['IMB']`; context records applicability, unresolved fields, masks and rule identity.

- [ ] Write failing package tests for exact files, UTF-8 BOM CSV readability, GPKG/CSV row parity, demand identity and manifest hashes.
- [ ] Run focused writer tests and confirm missing-artifact failures.
- [ ] Implement atomic table/context writing and public-manifest loading compatibility.
- [ ] Run writer, portable-QGIS and CLI tests to green.
- [ ] Commit `feat: publish survey register sidecars`.

### Task 4: Six reviewed policies, real package regeneration and documentation

**Files:**
- Modify: `project/config/survey_scenarios/morocco_aga_*.yaml`
- Modify: `project/config/survey_scenarios/indonesia_gorontalo_*.yaml`
- Modify: `project/config/baselines/morocco_indonesia_survey_scenarios.json`
- Modify: `project/docs/architecture/摩洛哥与印尼场勘测试数据说明.md`
- Modify: `project/tests/survey_scenarios/test_cli.py`
- Generated, ignored: `project/data/output/scenarios/morocco_aga/*`
- Generated, ignored: `project/data/output/scenarios/indonesia_gorontalo/*`

**Interfaces:**
- Morocco fixed context: `SOUSS-MASSA`, `AGADIR IDA-OUTANANE`, `AGADIR`, `AL BARAKA`; four explicitly synthetic surveyed frontage labels.
- Indonesia source context is preserved; district labels are `DUSUN MENARA` and `PUSAT HUTABOHU`, derived by nearest public FDT/SITE.

- [ ] Add failing tracked-policy/baseline assertions for register rules and public sidecars.
- [ ] Update all six policies and documentation.
- [ ] Regenerate six packages atomically, preserving the previous local packages in a dated archive until verification completes.
- [ ] Verify layer counts, field completeness, demand balance, masks, hashes, QGZ relative paths and deterministic semantic digests.
- [ ] Commit `docs: baseline enriched survey scenarios`.

### Task 5: Whole-branch verification

**Files:**
- Modify only for verification-driven in-scope corrections.

**Interfaces:**
- Produces a review-ready branch based on `codex/task1-survey-baseline`.

- [ ] Run all `tests/survey_scenarios` plus affected output-writer/profile tests with a writable temporary directory.
- [ ] Check generated outputs and tracked files for absolute paths and answer leakage.
- [ ] Build a whole-branch review package and perform one fresh review.
- [ ] Apply at most one TDD fix pass for Critical/Important findings and rerun the full suite.

