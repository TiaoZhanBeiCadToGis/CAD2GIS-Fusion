# Task 1 Survey Baseline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a reproducible Task 1 “survey-before-design” benchmark package that keeps the official full design as isolated hidden truth, masks design-result leakage, validates demand invariants, and evaluates completed eight-layer results.

**Architecture:** Add a focused `cad2gis.survey_scenarios` package beside the existing assisted-design package. It reads the paired Task 1 Shapefile bundles without modifying them, applies a reviewed projection policy, writes separate public-input and hidden-truth boundaries atomically, and exposes an evaluator that compares a completed eight-layer result only after design execution. This first plan implements the Task 1 baseline only; Morocco synthetic IMB generation and Indonesia Homepass/FAT generation will use the stable contracts in separate plans.

**Tech Stack:** Python 3.12, dataclasses/enums, GeoPandas, Pyogrio, Shapely, PyYAML, pytest, GeoPackage, JSON/JSONL.

**Spec:** `docs/superpowers/specs/2026-09-27-survey-scenario-generation-design.md`

## Global Constraints

- Treat the organizer-provided Task 1 source directory as read-only source evidence; resolve its location from the local workspace configuration rather than storing a host-specific absolute path.
- Keep the eight business layers exactly `SITE`, `BOITE`, `PTECH`, `IMB`, `CABLE`, `INFRASTRUCTURE`, `ZPM`, and `ZNRO`.
- Use only `SOURCE`, `HUMAN_CONFIRMED`, `DERIVED`, `SYNTHETIC`, and `UNRESOLVED` as fact-status values.
- Do not invent a CRS; reject a survey/full CRS mismatch and retain `UNKNOWN` or relative-space status when evidence is absent.
- Use `project/data/output/scenarios/` for generated packages because repository rules already exclude generated output there; commit only code, tests, configuration, documentation, and compact baseline summaries.
- Never overwrite a scenario package, source Shapefile, source GeoPackage, frozen design input, or existing output directory.
- Keep public input references below the package's `input/` directory; a public loader must reject `..`, absolute paths, symlinks, and references to `hidden_truth/`.
- `IMB.NB_LOC_TOT` must equal `IMB.NB_LOC_RES + IMB.NB_LOC_PRO` for every row.
- The strict Task 1 baseline masks `IMB.BPE_CODE`; GIS may later promote it only through a reviewed policy revision that declares it known pre-design evidence.
- This baseline uses no LLM inference; every exposed fact comes from the paired source, a reviewed deterministic policy, or an explicit unresolved state.
- Do not add dependencies beyond `project/requirements.txt`.

## Review Focus

1. The official survey already contains non-empty `IMB.BPE_CODE`; the strict public package must contain 51 null values and list the field in `masked_fields`.
2. Survey and full bundles with matching schemas but different CRS must fail instead of being silently reprojected.
3. A missing business layer, duplicate non-empty `CODE`, or wrong configured count must stop package construction with a stable error code.
4. Empty layers must survive the GeoPackage write/read round trip with their original schema and CRS.
5. A public manifest that references `../hidden_truth`, an absolute path, or a symlink must be rejected before any file is read.

---

## File Structure

New production modules:

- `project/cad2gis/survey_scenarios/models.py` — immutable policies, evidence records, source-pair inventory, projected scenario, validation and benchmark report contracts.
- `project/cad2gis/survey_scenarios/policy.py` — strict YAML parsing and policy validation.
- `project/cad2gis/survey_scenarios/sources.py` — read-only eight-layer Shapefile bundle loading, hashing and survey/full inventory.
- `project/cad2gis/survey_scenarios/projection.py` — Task 1 public-layer projection, masking and object correspondence.
- `project/cad2gis/survey_scenarios/validation.py` — demand, CRS, code uniqueness, leakage and evidence completeness checks.
- `project/cad2gis/survey_scenarios/writers.py` — atomic package writer plus isolated public and evaluator loaders.
- `project/cad2gis/survey_scenarios/evaluation.py` — hard checks and soft comparison metrics for a completed eight-layer result.
- `project/cad2gis/survey_scenarios/__init__.py` — stable public API only.
- `project/scripts/survey_scenario.py` — `inspect`, `build`, and `evaluate` command-line entry points.

Tracked configuration and documentation:

- `project/config/survey_scenarios/task1_jad_marjane_minimal.yaml` — reviewed Task 1 counts, layer actions, demand rule and mask policy.
- `project/config/baselines/task1_survey_scenario.json` — compact accepted counts, source digests and semantic digest; no host paths.
- `project/docs/architecture/赛题一场勘逆向基准说明.md` — operator and GIS-review instructions.

Tests and fixtures:

- `project/tests/survey_scenarios/conftest.py`
- `project/tests/survey_scenarios/test_models_policy.py`
- `project/tests/survey_scenarios/test_sources.py`
- `project/tests/survey_scenarios/test_projection.py`
- `project/tests/survey_scenarios/test_validation.py`
- `project/tests/survey_scenarios/test_writers.py`
- `project/tests/survey_scenarios/test_evaluation.py`
- `project/tests/survey_scenarios/test_cli.py`

## Task 1: Domain contracts and strict policy loader

**Files:**

- Create: `project/cad2gis/survey_scenarios/models.py`
- Create: `project/cad2gis/survey_scenarios/policy.py`
- Create: `project/cad2gis/survey_scenarios/__init__.py`
- Create: `project/tests/survey_scenarios/test_models_policy.py`

**Interfaces:**

- Consumes: `BUSINESS_LAYERS` from `scripts.freeze_design_input`.
- Produces: `FactStatus`, `LayerAction`, `FieldAction`, `FieldRule`, `DemandRule`, `CapacityRule`, `SurveyScenarioPolicy`, `ScenarioError`, and `load_survey_scenario_policy(path: Path) -> SurveyScenarioPolicy`.

Use these public model fields:

```python
@dataclass(frozen=True)
class FieldRule:
    action: FieldAction
    status: FactStatus
    reason: str

@dataclass(frozen=True)
class DemandRule:
    residential_field: str
    business_field: str
    total_field: str
    expected_residential: int
    expected_business: int
    expected_total: int

@dataclass(frozen=True)
class CapacityRule:
    layer: str
    capacity_field: str
    allocation_fields: tuple[str, ...]

@dataclass(frozen=True)
class SurveyScenarioPolicy:
    schema_version: str
    policy_version: str
    scenario_id: str
    profile_id: str
    business_layers: tuple[str, ...]
    random_seed: int
    expected_survey_counts: Mapping[str, int]
    expected_full_counts: Mapping[str, int]
    layer_actions: Mapping[str, LayerAction]
    field_rules: Mapping[str, FieldRule]
    demand_rule: DemandRule
    capacity_rules: tuple[CapacityRule, ...]
```

- [ ] **Step 1: Write failing tests for the exact enums and valid policy**

```python
def test_policy_loads_strict_task1_contract(tmp_path):
    policy = load_survey_scenario_policy(write_policy(tmp_path))
    assert policy.business_layers == BUSINESS_LAYERS
    assert policy.layer_actions["SITE"] is LayerAction.COPY_SURVEY
    assert policy.layer_actions["IMB"] is LayerAction.COPY_SURVEY
    assert policy.field_rules["IMB.BPE_CODE"].action is FieldAction.MASK_NULL
    assert policy.demand_rule.total_field == "NB_LOC_TOT"
    assert policy.random_seed == 0
```

- [ ] **Step 2: Write failing tests for unknown keys, missing layers, invalid statuses, duplicate YAML keys, and non-integer seed**

Each case must raise `ScenarioError` with one of `POLICY_UNKNOWN_KEY`, `POLICY_LAYER_SET_INVALID`, `POLICY_VALUE_INVALID`, `POLICY_DUPLICATE_KEY`, or `POLICY_SEED_INVALID`.

- [ ] **Step 3: Run the policy tests and confirm they fail before implementation**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_models_policy.py -q`

Expected: FAIL because `cad2gis.survey_scenarios` does not exist.

- [ ] **Step 4: Implement the immutable contracts and strict YAML loader**

Use these exact enum values:

```python
class FactStatus(str, Enum):
    SOURCE = "SOURCE"
    HUMAN_CONFIRMED = "HUMAN_CONFIRMED"
    DERIVED = "DERIVED"
    SYNTHETIC = "SYNTHETIC"
    UNRESOLVED = "UNRESOLVED"

class LayerAction(str, Enum):
    COPY_SURVEY = "COPY_SURVEY"
    EMPTY_SURVEY_SCHEMA = "EMPTY_SURVEY_SCHEMA"

class FieldAction(str, Enum):
    KEEP = "KEEP"
    MASK_NULL = "MASK_NULL"
```

`ScenarioError` must expose `.code` and `.context`; the YAML loader must reject duplicate keys and any keys not declared by the schema.

- [ ] **Step 5: Run the tests and confirm they pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_models_policy.py -q`

Expected: PASS.

- [ ] **Step 6: Commit the contracts**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios/test_models_policy.py
git commit -m "feat: define survey scenario policy contracts"
```

## Task 2: Read-only Task 1 source-pair inventory

**Files:**

- Create: `project/cad2gis/survey_scenarios/sources.py`
- Create: `project/tests/survey_scenarios/conftest.py`
- Create: `project/tests/survey_scenarios/test_sources.py`

**Interfaces:**

- Consumes: `SurveyScenarioPolicy` from Task 1.
- Produces: `SourceFileFingerprint`, `LayerInventory`, `SourcePairInventory`, `SurveySourcePair`, `load_source_pair(survey_dir: Path, full_dir: Path, policy: SurveyScenarioPolicy) -> SurveySourcePair`, and `inventory_source_pair(pair: SurveySourcePair) -> SourcePairInventory`.

`SourcePairInventory` exposes `survey_counts`, `full_counts`, `fields`, `crs`, `shared_codes`, and logical-path `fingerprints`. `SurveySourcePair` exposes detached `survey_layers`, detached `full_layers`, the inventory, and pre-read sidecar hashes used by the immutability gate.

- [ ] **Step 1: Add a synthetic paired eight-layer Shapefile fixture**

The fixture must have one survey SITE, two survey IMBs, empty remaining survey layers, and a full side containing one additional PM plus non-empty BOITE/PTECH/CABLE/INFRASTRUCTURE/ZPM/ZNRO. It must use `EPSG:4326` and preserve the real Task 1 field names needed by later tests.

- [ ] **Step 2: Write the failing happy-path inventory test**

```python
def test_inventory_reports_counts_fields_crs_and_shared_codes(source_pair, policy):
    pair = load_source_pair(source_pair.survey, source_pair.full, policy)
    inventory = inventory_source_pair(pair)
    assert inventory.survey_counts["SITE"] == 1
    assert inventory.survey_counts["IMB"] == 2
    assert inventory.full_counts["SITE"] == 2
    assert inventory.shared_codes["IMB"] == 2
    assert inventory.crs == "EPSG:4326"
```

- [ ] **Step 3: Write failing source-boundary tests**

Cover all of the following with stable codes: missing layer (`SOURCE_LAYER_MISSING`), duplicate non-empty `CODE` (`SOURCE_CODE_DUPLICATE`), wrong configured count (`SOURCE_COUNT_MISMATCH`), CRS mismatch (`SOURCE_CRS_MISMATCH`), schema mismatch (`SOURCE_SCHEMA_MISMATCH`), and a symlinked source layer (`SOURCE_PATH_UNSAFE`).

- [ ] **Step 4: Run source tests and confirm they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_sources.py -q`

Expected: FAIL because source loading is not implemented.

- [ ] **Step 5: Implement read-only loading, sidecar hashing and inventory**

Read `.shp`, `.shx`, `.dbf`, `.prj`, and optional `.cpg` as one logical layer identity. Hash every existing sidecar, deep-copy loaded GeoDataFrames, require the exact eight-layer set, and perform no reprojection or writes.

- [ ] **Step 6: Run source tests and confirm they pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_sources.py -q`

Expected: PASS.

- [ ] **Step 7: Commit the source-pair reader**

```bash
git add project/cad2gis/survey_scenarios/sources.py project/tests/survey_scenarios/conftest.py project/tests/survey_scenarios/test_sources.py
git commit -m "feat: inventory paired survey and full sources"
```

## Task 3: Strict baseline projection, masking and provenance

**Files:**

- Modify: `project/cad2gis/survey_scenarios/models.py`
- Create: `project/cad2gis/survey_scenarios/projection.py`
- Create: `project/tests/survey_scenarios/test_projection.py`
- Modify: `project/cad2gis/survey_scenarios/__init__.py`

**Interfaces:**

- Consumes: `SurveySourcePair` and `SurveyScenarioPolicy` from Tasks 1–2.
- Produces: `EvidenceRecord`, `ObjectCorrespondence`, `ProjectedSurveyScenario`, and `project_source_pair(pair: SurveySourcePair, policy: SurveyScenarioPolicy) -> ProjectedSurveyScenario`.

Use these boundary fields: `EvidenceRecord(layer, object_code, field, status, source_ref, rule_id, visibility)`, `ObjectCorrespondence(layer, public_code, truth_code, match_basis)`, and `ProjectedSurveyScenario(scenario_id, profile_id, random_seed, public_layers, hidden_layers, evidence, correspondences, masked_fields, source_fingerprints, semantic_digest)`.

- [ ] **Step 1: Write the failing strict-baseline projection test**

```python
def test_projection_keeps_survey_facts_and_masks_bpe_code(pair, policy):
    scenario = project_source_pair(pair, policy)
    assert len(scenario.public_layers["SITE"]) == 1
    assert len(scenario.public_layers["IMB"]) == 2
    assert all(
        scenario.public_layers[name].empty
        for name in BUSINESS_LAYERS
        if name not in {"SITE", "IMB"}
    )
    assert scenario.public_layers["IMB"]["BPE_CODE"].isna().all()
    assert scenario.masked_fields == ("IMB.BPE_CODE",)
    assert scenario.hidden_layers["IMB"]["BPE_CODE"].notna().all()
```

- [ ] **Step 2: Write failing provenance and correspondence tests**

Assert that every non-null public field has a `SOURCE` evidence record bound to a source file and object code; `IMB.BPE_CODE` has a hidden-only record and a masking rule; shared IMB and NRO codes appear in `ObjectCorrespondence`; no evidence record uses `SYNTHETIC` in the Task 1 baseline.

- [ ] **Step 3: Write the failing immutability and determinism test**

Hash the source sidecars before and after two calls, assert they are unchanged, and assert both projections have the same `semantic_digest` for seed `0`.

- [ ] **Step 4: Run projection tests and confirm they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_projection.py -q`

Expected: FAIL because projection is not implemented.

- [ ] **Step 5: Implement `project_source_pair`**

`COPY_SURVEY` deep-copies all survey rows. `EMPTY_SURVEY_SCHEMA` returns a zero-row GeoDataFrame with the survey layer's columns, geometry name and CRS. `MASK_NULL` changes only the public copy. Calculate `semantic_digest` from canonicalized policy, public records, provenance and source fingerprints; exclude timestamps and absolute host paths.

- [ ] **Step 6: Run projection tests and confirm they pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_projection.py -q`

Expected: PASS.

- [ ] **Step 7: Commit the projector**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios/test_projection.py
git commit -m "feat: project strict task1 survey baseline"
```

## Task 4: Scenario validation and leakage gate

**Files:**

- Create: `project/cad2gis/survey_scenarios/validation.py`
- Create: `project/tests/survey_scenarios/test_validation.py`
- Modify: `project/cad2gis/survey_scenarios/__init__.py`

**Interfaces:**

- Consumes: `ProjectedSurveyScenario` and `SurveyScenarioPolicy`.
- Produces: `ValidationIssue`, `ScenarioValidationReport`, `validate_projected_scenario(scenario: ProjectedSurveyScenario, policy: SurveyScenarioPolicy) -> ScenarioValidationReport`, and `require_valid_scenario(scenario: ProjectedSurveyScenario, policy: SurveyScenarioPolicy) -> ScenarioValidationReport`.

`ValidationIssue` exposes `code`, `message`, `layer`, `object_code`, and JSON-safe `context`. `ScenarioValidationReport` exposes `ok`, `errors`, `warnings`, `public_counts`, `demand_totals`, `masked_fields`, and `semantic_digest`.

- [ ] **Step 1: Write the failing valid-baseline test**

```python
def test_valid_baseline_passes_demand_and_leakage_checks(projected, policy):
    report = validate_projected_scenario(projected, policy)
    assert report.ok is True
    assert report.demand_totals == {"residential": 3, "business": 1, "total": 4}
    assert report.masked_fields == ["IMB.BPE_CODE"]
    assert report.errors == []
```

- [ ] **Step 2: Add failing invariant tests**

Test row-level demand imbalance (`DEMAND_BALANCE_FAILED`), negative or non-integral demand (`DEMAND_VALUE_INVALID`), duplicate public `CODE` (`PUBLIC_CODE_DUPLICATE`), non-null masked field (`DESIGN_LEAKAGE_DETECTED`), changed CRS (`PUBLIC_CRS_CHANGED`), missing evidence (`PUBLIC_EVIDENCE_MISSING`), and missing layer (`PUBLIC_LAYER_SET_INVALID`).

- [ ] **Step 3: Run validation tests and confirm they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_validation.py -q`

Expected: FAIL because validation is not implemented.

- [ ] **Step 4: Implement validation without repairing data**

Return all independent issues in one report. `require_valid_scenario` raises `ScenarioError("SCENARIO_VALIDATION_FAILED", issues=...)`; it must not fill, coerce, reproject or deduplicate source values.

- [ ] **Step 5: Run validation tests and confirm they pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_validation.py -q`

Expected: PASS.

- [ ] **Step 6: Commit the validation gate**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios/test_validation.py
git commit -m "feat: validate survey scenario invariants"
```

## Task 5: Atomic package writer and isolated loaders

**Files:**

- Create: `project/cad2gis/survey_scenarios/writers.py`
- Create: `project/tests/survey_scenarios/test_writers.py`
- Modify: `project/cad2gis/survey_scenarios/__init__.py`

**Interfaces:**

- Consumes: a validated `ProjectedSurveyScenario`.
- Produces: `SurveyScenarioPackage`, `PublicSurveyInput`, `EvaluationTruth`, `write_survey_scenario_package(scenario: ProjectedSurveyScenario, policy: SurveyScenarioPolicy, output_dir: Path) -> dict[str, object]`, `load_public_survey_input(input_manifest: Path) -> PublicSurveyInput`, and `load_evaluation_truth(package_root: Path) -> EvaluationTruth`.

`PublicSurveyInput` exposes only `scenario_id`, `profile_id`, `layers`, `evidence`, `semantic_digest`, and its public manifest. `EvaluationTruth` exposes `layers`, `correspondences`, and the verified root manifest; neither type exposes mutable source frames.

- [ ] **Step 1: Write the failing package-layout and round-trip test**

```python
def test_writer_separates_public_input_and_hidden_truth(tmp_path, projected, policy):
    root = tmp_path / "scenario"
    manifest = write_survey_scenario_package(projected, policy, root)
    public = load_public_survey_input(root / "input" / "manifest.json")
    truth = load_evaluation_truth(root)
    assert set(public.layers) == set(BUSINESS_LAYERS)
    assert public.layers["IMB"]["BPE_CODE"].isna().all()
    assert truth.layers["BOITE"].empty is False
    assert manifest["semantic_digest"] == projected.semantic_digest
```

- [ ] **Step 2: Write the failing empty-layer schema/CRS round-trip test**

Assert that all six empty public layers retain exactly the fixture's survey columns and `EPSG:4326` after writing and loading `input/survey_input.gpkg`.

- [ ] **Step 3: Write failing safety and integrity tests**

Cover existing destination (`PACKAGE_EXISTS`), source mutation during write (`SOURCE_CHANGED_DURING_WRITE`), payload hash mismatch (`PACKAGE_HASH_MISMATCH`), absolute public reference (`PUBLIC_REFERENCE_UNSAFE`), `../hidden_truth` traversal (`PUBLIC_REFERENCE_UNSAFE`), symlinked payload (`PUBLIC_REFERENCE_UNSAFE`), and a public manifest containing a hidden-truth file role (`PUBLIC_TRUTH_LEAKAGE`).

- [ ] **Step 4: Run writer tests and confirm they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_writers.py -q`

Expected: FAIL because writers are not implemented.

- [ ] **Step 5: Implement atomic writes and fixed package files**

Write exactly:

```text
input/survey_input.gpkg
input/evidence.jsonl
input/manifest.json
hidden_truth/full_design.gpkg
hidden_truth/object_correspondence.json
manifest.json
expected_checks.json
README.md
```

Use a sibling temporary directory and one final rename. The root manifest binds every payload by SHA-256 and byte size. `input/manifest.json` names only the two files below `input/`. Use Pyogrio for all eight GeoPackage layers, including empty layers.

- [ ] **Step 6: Run writer tests and confirm they pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_writers.py -q`

Expected: PASS.

- [ ] **Step 7: Commit package isolation**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios/test_writers.py
git commit -m "feat: write isolated survey scenario packages"
```

## Task 6: Hidden-truth benchmark evaluator

**Files:**

- Create: `project/cad2gis/survey_scenarios/evaluation.py`
- Create: `project/tests/survey_scenarios/test_evaluation.py`
- Modify: `project/cad2gis/survey_scenarios/__init__.py`

**Interfaces:**

- Consumes: a package root from Task 5 and a completed eight-layer result GeoPackage.
- Produces: `LayerComparison`, `BenchmarkReport`, and `evaluate_completed_design(result_gpkg: Path, package_root: Path) -> BenchmarkReport`.

`LayerComparison` exposes truth/result counts plus code precision, recall and F1. `BenchmarkReport` exposes `eligible`, `hard_failures`, `warnings`, `layers`, `metrics`, `scenario_id`, `semantic_digest`, and `limitations`.

- [ ] **Step 1: Write the failing perfect-result test**

```python
def test_full_truth_copy_scores_perfectly(package_root, truth_result_gpkg):
    report = evaluate_completed_design(truth_result_gpkg, package_root)
    assert report.hard_failures == []
    assert report.metrics["demand_coverage"] == 1.0
    assert report.metrics["service_assignment_match"] == 1.0
    assert all(item.code_f1 == 1.0 for item in report.layers.values())
```

- [ ] **Step 2: Write failing hard-check tests**

Test missing business layer, duplicate code, demand balance failure, `IMB.BPE_CODE` referencing a missing BOITE, CABLE endpoint referencing neither SITE nor BOITE, CRS mismatch, and a declared CABLE capacity rule where `NB_FIBRE_U + NB_FIBRE_D > CAPACITE`. Each condition must appear in `hard_failures` and make `eligible=False`.

- [ ] **Step 3: Write the failing multiple-valid-design test**

Create a result whose object codes and geometry differ from truth but whose demand is fully served and hard constraints pass. Assert `eligible=True`, `demand_coverage=1.0`, and a non-perfect soft `code_f1`; exact geometric equality must not be a hard requirement.

- [ ] **Step 4: Run evaluator tests and confirm they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_evaluation.py -q`

Expected: FAIL because the evaluator is not implemented.

- [ ] **Step 5: Implement hard checks and soft metrics**

Compute per-layer code precision/recall/F1, demand coverage, IMB-to-BOITE assignment match, object-count ratios, and unresolved-reference counts. Read hidden truth only through `load_evaluation_truth`; do not expose truth frames or truth paths in the public result.

- [ ] **Step 6: Run evaluator tests and confirm they pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_evaluation.py -q`

Expected: PASS.

- [ ] **Step 7: Commit the benchmark evaluator**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios/test_evaluation.py
git commit -m "feat: evaluate completed designs against hidden truth"
```

## Task 7: Inspect, build and evaluate CLI

**Files:**

- Create: `project/scripts/survey_scenario.py`
- Create: `project/tests/survey_scenarios/test_cli.py`

**Interfaces:**

- Consumes: the public API from Tasks 1–6.
- Produces: `run_inspect(...) -> dict[str, object]`, `run_build(...) -> dict[str, object]`, `run_evaluate(...) -> dict[str, object]`, and `main(argv: list[str] | None = None) -> int`.

- [ ] **Step 1: Write failing `inspect` and `build` CLI tests**

Invoke `main([...])` against the synthetic fixture. `inspect` must write a JSON inventory containing counts, fields, CRS and source hashes. `build` must create the fixed package layout and print a compact JSON summary containing `scenario_id`, `semantic_digest`, `public_counts`, and `masked_fields`.

- [ ] **Step 2: Write the failing `evaluate` CLI test**

Point `evaluate` at the fixture's truth-copy result and assert exit code `0`, `eligible=true`, and no truth path in stdout or the optional report JSON.

- [ ] **Step 3: Write failing CLI safety tests**

Assert non-zero exit and stable error JSON for an existing output directory, invalid policy, missing source directory, validation failure, and an evaluation result stored inside `hidden_truth/`.

- [ ] **Step 4: Run CLI tests and confirm they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_cli.py -q`

Expected: FAIL because the CLI does not exist.

- [ ] **Step 5: Implement the three subcommands**

Use these forms without any hard-coded host path:

```text
survey_scenario.py inspect --survey-dir PATH --full-dir PATH --policy YAML --output JSON
survey_scenario.py build --survey-dir PATH --full-dir PATH --policy YAML --output-dir DIR
survey_scenario.py evaluate --package DIR --result-gpkg GPKG --output JSON
```

All JSON output uses UTF-8, `ensure_ascii=False`, sorted keys, finite numbers only, and atomic file replacement.

- [ ] **Step 6: Run CLI tests and confirm they pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_cli.py -q`

Expected: PASS.

- [ ] **Step 7: Commit the CLI**

```bash
git add project/scripts/survey_scenario.py project/tests/survey_scenarios/test_cli.py
git commit -m "feat: add survey scenario command line workflow"
```

## Task 8: Task 1 reviewed policy, real-data acceptance and handoff document

**Files:**

- Create: `project/config/survey_scenarios/task1_jad_marjane_minimal.yaml`
- Create: `project/config/baselines/task1_survey_scenario.json`
- Create: `project/docs/architecture/赛题一场勘逆向基准说明.md`
- Modify: `project/tests/survey_scenarios/test_models_policy.py`
- Modify: `project/tests/survey_scenarios/test_cli.py`

**Interfaces:**

- Consumes: all Tasks 1–7 and the official Task 1 paired directories supplied at runtime.
- Produces: one reviewed strict-minimal policy, one compact real-data baseline record, one local generated package under `project/data/output/scenarios/task1_jad_marjane/minimal_v1/`, and operator/GIS-review instructions.

- [ ] **Step 1: Add the failing repository-policy test**

```python
def test_repository_task1_policy_matches_observed_pair():
    policy = load_survey_scenario_policy(
        PROJECT_ROOT / "config/survey_scenarios/task1_jad_marjane_minimal.yaml"
    )
    assert policy.expected_survey_counts == {
        "SITE": 1, "IMB": 51, "BOITE": 0, "PTECH": 0,
        "CABLE": 0, "INFRASTRUCTURE": 0, "ZPM": 0, "ZNRO": 0,
    }
    assert policy.expected_full_counts == {
        "SITE": 3, "IMB": 51, "BOITE": 118, "PTECH": 141,
        "CABLE": 120, "INFRASTRUCTURE": 193, "ZPM": 2, "ZNRO": 1,
    }
    assert policy.field_rules["IMB.BPE_CODE"].action is FieldAction.MASK_NULL
```

- [ ] **Step 2: Create the reviewed Task 1 policy**

Set `scenario_id: task1_jad_marjane_minimal_v1`, `profile_id: task1_building_access`, `random_seed: 0`, `COPY_SURVEY` for SITE and IMB, `EMPTY_SURVEY_SCHEMA` for the other six layers, and the exact demand fields `NB_LOC_RES`, `NB_LOC_PRO`, and `NB_LOC_TOT`. Record expected total demand 982 residential, 36 business, and 1018 total. Mark `IMB.BPE_CODE` as `MASK_NULL` with status `UNRESOLVED` pending GIS confirmation of whether it was truly known before design. Declare one evidence-backed capacity rule for CABLE: `NB_FIBRE_U + NB_FIBRE_D <= CAPACITE`; do not infer an additional BOITE capacity formula.

- [ ] **Step 3: Run the repository-policy tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_models_policy.py project/tests/survey_scenarios/test_cli.py -q`

Expected: PASS.

- [ ] **Step 4: Run `inspect` against the official Task 1 pair**

Use the official `场勘设计图/.../Shape` and `完整设计图/.../Shape` directories as CLI arguments. Write the temporary inventory below `project/data/output/scenarios/_inspection/`, then verify counts, `EPSG:4326`, 51 shared IMB codes and one shared NRO code.

- [ ] **Step 5: Build the local strict-minimal package twice in separate temporary output directories**

Assert both runs have the same `semantic_digest`, all source sidecar hashes remain unchanged, both public packages contain 1 SITE and 51 IMB, and all 51 public `BPE_CODE` values are null. Keep only `project/data/output/scenarios/task1_jad_marjane/minimal_v1/`; remove temporary outputs only after resolving their absolute paths under `project/data/output/scenarios/`.

- [ ] **Step 6: Record the compact accepted baseline**

Write `project/config/baselines/task1_survey_scenario.json` with schema version, scenario/profile IDs, source logical names and SHA-256 digests, public/full counts, demand totals, masked fields, semantic digest, policy version, and `gis_review_status: PENDING`. Do not include `D:\...` paths or copy GIS payloads into Git.

- [ ] **Step 7: Write the GIS/operator handoff document**

Document the three CLI commands, package boundaries, observed Task 1 counts, the `BPE_CODE` review question, how GIS changes `PENDING` to `HUMAN_CONFIRMED`, and why generated output is not a formal engineering delivery.

- [ ] **Step 8: Run the focused suite and the existing design-input regression tests**

Run:

```text
project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios project/tests/design/test_input_package.py project/tests/design/test_test_pollution_gate.py -q
```

Expected: PASS with no source or tracked-fixture mutation.

- [ ] **Step 9: Run the test-isolation gate twice**

Run `project/scripts/verify_test_isolation.py` around the focused pytest command, protecting `project/config/active_learning_feedback.jsonl`, the official policy, and the compact baseline. Expected report: `ok: true`, `runs_completed: 2`.

- [ ] **Step 10: Commit the Task 1 baseline artifacts**

```bash
git add project/config/survey_scenarios/task1_jad_marjane_minimal.yaml project/config/baselines/task1_survey_scenario.json project/docs/architecture/赛题一场勘逆向基准说明.md project/tests/survey_scenarios
git commit -m "docs: establish task1 survey benchmark baseline"
```

## Completion Gate

Before declaring this plan complete:

- Run the full focused command from Task 8 and retain its exact pass count.
- Confirm `git status --short` shows no official Task 1 file and no generated `project/data/output/scenarios/` payload staged or tracked.
- Confirm the public loader cannot discover any hidden-truth filename or path.
- Confirm the original survey and full source hashes match the pre-run inventory.
- Confirm the real package's public IMB demand totals are 982 residential, 36 business and 1018 total.
- Request GIS review specifically for `IMB.BPE_CODE`; do not change `gis_review_status` from `PENDING` without recorded confirmation.
- Only after this baseline is accepted, write separate implementation plans for Morocco building-demand synthesis and Indonesia Homepass/FAT synthesis.
