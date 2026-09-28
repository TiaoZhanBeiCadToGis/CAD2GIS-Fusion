# Morocco and Indonesia Survey Scenarios Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generate three reproducible pre-design survey scenarios for Morocco AGA and three for Indonesia Gorontalo, each delivered as GeoPackage, eight-layer Shapefile bundle and portable QGZ while keeping the complete design isolated as hidden truth.

**Architecture:** Extend the existing `cad2gis.survey_scenarios` package with a separate strict synthesis policy and a full-design source loader. A deterministic synthesizer projects public SITE/IMB facts, adds profile-specific demand, optionally adds evidence-safe partial resources, and applies controlled degradation without reading hidden design topology into public results. The existing atomic package writer is extended with a portable Shape/QGIS bundle and complete payload hashing.

**Tech Stack:** Python 3.11, dataclasses, PyYAML, GeoPandas, Pyogrio, Shapely, NumPy, pytest, QGIS project XML inside QGZ/ZIP.

**Spec:** `docs/superpowers/specs/2026-09-27-survey-scenario-generation-design.md`

## Global Constraints

- Public output contains the exact ordered business layers `SITE, BOITE, PTECH, IMB, CABLE, INFRASTRUCTURE, ZPM, ZNRO`.
- First-version deliverables are GPKG + eight Shapefile families + QML/QMD + portable QGZ; no DWG is generated.
- Design-time loaders may read only `input/`; `hidden_truth/` remains evaluator-only and all payloads are hash-verified.
- Every synthetic or degraded field has deterministic evidence and uses the policy's fixed non-negative integer random seed.
- Morocco synthetic reuse geometry may use only public SITE/IMB geometry; it may not copy hidden BOITE/CABLE/INFRASTRUCTURE topology.
- Indonesia reuse may retain only PTECH whose source status is explicitly `DEPLOYE`; planned PTECH remains hidden.
- `IMB.BPE_CODE`, service-device handles and design-side relation fields are null in all public scenarios.
- Demand must satisfy `NB_LOC_TOT = NB_LOC_RES + NB_LOC_PRO` for every public IMB and in aggregate.
- Existing Task 1 policy, package format compatibility and evaluator behavior must remain passing.
- Generated scenario payloads stay ignored under `project/data/output/scenarios/`; policies, baselines, tests and documentation are tracked.

## Review Focus

- An input GPKG with a missing or extra business layer must fail before synthesis; Task 2 pins `SYNTHESIS_LAYER_SET_INVALID`.
- A QGZ template containing an absolute business-layer datasource must be rejected rather than copied; Task 6 pins `QGIS_TEMPLATE_UNSAFE`.
- Morocco reuse must remain unchanged when hidden CABLE/INFRASTRUCTURE geometry changes but public SITE/IMB does not; Task 4 pins a no-leakage digest test.
- Indonesia PTECH with missing, mixed-case or planned status must not enter the reuse scenario; Task 4 pins exact normalized status filtering.
- Conflict/degradation transforms must never change aggregate demand, create duplicate CODE values or move points outside the configured limit; Task 5 pins all three invariants.

---

### Task 1: Strict synthesis policy contract

**Files:**
- Create: `project/cad2gis/survey_scenarios/synthesis_policy.py`
- Modify: `project/cad2gis/survey_scenarios/models.py`
- Modify: `project/cad2gis/survey_scenarios/__init__.py`
- Create: `project/tests/survey_scenarios/test_synthesis_policy.py`

**Interfaces:**
- Consumes: canonical business-layer order from `scripts.freeze_design_input.BUSINESS_LAYERS`.
- Produces: `ScenarioVariant`, `PremiseModel`, `DemandSynthesisRule`, `ResourceSynthesisRule`, `DegradationRule`, `SurveySynthesisPolicy`, and `load_survey_synthesis_policy(path: Path) -> SurveySynthesisPolicy`.

- [ ] **Step 1: Write failing strict-policy tests**

Add tests named `test_loads_minimal_building_access_policy`, `test_rejects_unknown_synthesis_key`, `test_rejects_negative_shift_limit`, `test_reuse_requires_resource_rule`, and `test_conflict_requires_degradation_rule`. Assert enum values, exact fields, seed, probabilities and stable `ScenarioError` codes.

- [ ] **Step 2: Run tests to verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_synthesis_policy.py -q`

Expected: FAIL because the synthesis policy module does not exist.

- [ ] **Step 3: Implement the immutable contract and strict YAML loader**

Use separate top-level keys from the Task 1 pair policy: `schema_version`, `policy_version`, `scenario_id`, `profile_id`, `variant`, `premise_model`, `random_seed`, `expected_full_counts`, `public_layer_actions`, `masked_fields`, `demand`, `resources`, `degradation`, and `output`. Reject duplicate, missing and unknown keys. Do not add country-name conditionals.

- [ ] **Step 4: Run tests to verify pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_synthesis_policy.py project/tests/survey_scenarios/test_models_policy.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios/test_synthesis_policy.py
git commit -m "feat: add strict survey synthesis policy"
```

### Task 2: Complete-design GPKG source loader

**Files:**
- Create: `project/cad2gis/survey_scenarios/full_source.py`
- Modify: `project/cad2gis/survey_scenarios/models.py`
- Modify: `project/cad2gis/survey_scenarios/__init__.py`
- Create: `project/tests/survey_scenarios/test_full_source.py`

**Interfaces:**
- Consumes: `SurveySynthesisPolicy` from Task 1.
- Produces: `FullDesignSource` and `load_full_design_source(gpkg: Path, policy: SurveySynthesisPolicy) -> FullDesignSource` with copied immutable layer mapping, SHA-256, CRS and inventory.

- [ ] **Step 1: Write failing loader tests**

Create an eight-layer fixture GPKG and assert exact counts, common CRS, digest and source immutability. Add tests for missing/extra layers (`SYNTHESIS_LAYER_SET_INVALID`), count mismatch (`SYNTHESIS_COUNT_MISMATCH`), mixed CRS (`SYNTHESIS_CRS_MISMATCH`) and an unreadable source (`SYNTHESIS_SOURCE_INVALID`).

- [ ] **Step 2: Run tests to verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_full_source.py -q`

Expected: FAIL because `load_full_design_source` is absent.

- [ ] **Step 3: Implement read-only loading and fingerprinting**

Load exactly the eight business layers with Pyogrio/GeoPandas, compare counts to policy, normalize CRS strings without reprojecting, copy frames, and fingerprint the GPKG before and after reading. Reject mutation during load.

- [ ] **Step 4: Run tests to verify pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_full_source.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios/test_full_source.py
git commit -m "feat: load complete design truth for synthesis"
```

### Task 3: Profile-specific premise and demand projection

**Files:**
- Create: `project/cad2gis/survey_scenarios/demand_synthesis.py`
- Create: `project/cad2gis/survey_scenarios/synthesis.py`
- Modify: `project/cad2gis/survey_scenarios/__init__.py`
- Create: `project/tests/survey_scenarios/test_demand_synthesis.py`
- Create: `project/tests/survey_scenarios/test_synthesis.py`

**Interfaces:**
- Consumes: `FullDesignSource`, `SurveySynthesisPolicy`.
- Produces: `synthesize_survey_scenario(source: FullDesignSource, policy: SurveySynthesisPolicy) -> ProjectedSurveyScenario`, `synthesize_building_access_demand(frame, policy)`, and `normalize_homepass_demand(frame, policy)`.

- [ ] **Step 1: Write failing building-access tests**

Assert ordered Morocco IMB rows receive deterministic residential tiers, sparse commercial demand, total demand, `TYPE_CLIENT`, `NB_ETAGE`, `COL_MONTANTE`, `SOUS_SOL`, `SOUS_SOL_COMMUN`, and `RACCORDEMENT`; every changed field emits `SYNTHETIC` evidence and the same seed produces the same result.

- [ ] **Step 2: Write failing Homepass tests**

Assert Indonesia rows retain valid source/derived `NB_LOC_*`, normalize public-institution demand, preserve source point geometry, null `BPE_CODE` and service relation fields, and never use FAT-area centroids as premise geometry.

- [ ] **Step 3: Write failing minimal-scenario tests**

Assert minimal scenarios expose SITE and IMB only, keep all eight schemas/CRS, copy complete layers only to `hidden_layers`, create CODE correspondences only for publicly retained objects, and emit no hidden BOITE/CABLE code in public evidence.

- [ ] **Step 4: Run tests to verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_demand_synthesis.py project/tests/survey_scenarios/test_synthesis.py -q`

Expected: FAIL because the synthesis functions are absent.

- [ ] **Step 5: Implement deterministic premise projection and evidence**

Use `premise_model`, not country name, to dispatch. Morocco uses policy-provided ordered demand tiers and periodic commercial allocation. Indonesia accepts only rows satisfying the demand identity and records retained values as `SOURCE`/`DERIVED`. Apply every configured mask before public evidence generation.

- [ ] **Step 6: Run tests to verify pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_demand_synthesis.py project/tests/survey_scenarios/test_synthesis.py -q`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios/test_demand_synthesis.py project/tests/survey_scenarios/test_synthesis.py
git commit -m "feat: synthesize profile-specific survey demand"
```

### Task 4: Evidence-safe partial existing resources

**Files:**
- Create: `project/cad2gis/survey_scenarios/resource_synthesis.py`
- Modify: `project/cad2gis/survey_scenarios/synthesis.py`
- Create: `project/tests/survey_scenarios/test_resource_synthesis.py`

**Interfaces:**
- Consumes: minimal public layers and `ResourceSynthesisRule`.
- Produces: `add_partial_resources(layers, policy) -> tuple[Mapping[str, GeoDataFrame], tuple[EvidenceRecord, ...], tuple[TransformationRecord, ...]]`.

- [ ] **Step 1: Write failing Morocco resource tests**

Assert a deterministic small trunk is generated only from public SITE/IMB coordinates, with synthetic PTECH/INFRASTRUCTURE codes in the scenario namespace, no BOITE/CABLE, bounded feature counts and `SYNTHETIC` evidence.

- [ ] **Step 2: Pin hidden-topology non-leakage**

Mutate hidden CABLE and INFRASTRUCTURE geometry while keeping SITE/IMB fixed; assert public Morocco resource geometry and semantic digest remain unchanged.

- [ ] **Step 3: Write failing Indonesia resource tests**

Assert only normalized exact `DEPLOYE` PTECH enters public output; `EN PROJET`, blank and unknown values remain hidden. Retained PTECH keeps source geometry/code and receives `SOURCE` evidence.

- [ ] **Step 4: Run tests to verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_resource_synthesis.py -q`

Expected: FAIL because the resource module is absent.

- [ ] **Step 5: Implement both generic resource strategies**

Dispatch by `resources.strategy` values `PUBLIC_GEOMETRY_TRUNK` and `SOURCE_STATUS_FILTER`. The public-geometry trunk uses deterministic angular anchor selection from SITE/IMB and fixed spacing; the status filter accepts only policy-listed source statuses.

- [ ] **Step 6: Run tests to verify pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_resource_synthesis.py project/tests/survey_scenarios/test_synthesis.py -q`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios/test_resource_synthesis.py
git commit -m "feat: add evidence-safe partial survey resources"
```

### Task 5: Controlled degradation and scenario validation

**Files:**
- Create: `project/cad2gis/survey_scenarios/transformations.py`
- Modify: `project/cad2gis/survey_scenarios/models.py`
- Modify: `project/cad2gis/survey_scenarios/synthesis.py`
- Modify: `project/cad2gis/survey_scenarios/validation.py`
- Create: `project/tests/survey_scenarios/test_transformations.py`
- Modify: `project/tests/survey_scenarios/test_validation.py`

**Interfaces:**
- Consumes: reuse public layers and `DegradationRule`.
- Produces: `TransformationRecord`, `apply_controlled_degradation(layers, policy)`, and validation of demand preservation, unique codes, maximum shift and evidence completeness.

- [ ] **Step 1: Write failing deterministic-degradation tests**

Assert configured proportions of non-key descriptive fields become null, selected IMB points move by at most `max_shift_m`, and alternate conflict values are recorded in `TransformationRecord` rather than overwriting accepted CODE or demand.

- [ ] **Step 2: Pin invariants and error codes**

Assert same seed yields identical rows/offsets; different seed changes selected rows; aggregate and row demand stay unchanged; CODE remains unique. Add validator tests for excessive shift, unrecorded synthetic value and demand mutation.

- [ ] **Step 3: Run tests to verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_transformations.py project/tests/survey_scenarios/test_validation.py -q`

Expected: FAIL because transformations are absent.

- [ ] **Step 4: Implement degradation and extend semantic digest**

Select rows with a local NumPy generator initialized from `random_seed`; transform only policy-listed nullable fields and geometries. Include sorted transformation records in the semantic digest and package validation.

- [ ] **Step 5: Run tests to verify pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_transformations.py project/tests/survey_scenarios/test_validation.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add project/cad2gis/survey_scenarios project/tests/survey_scenarios
git commit -m "feat: add reproducible survey degradation"
```

### Task 6: GPKG, Shapefile and portable QGZ package writer

**Files:**
- Create: `project/cad2gis/survey_scenarios/portable_qgis.py`
- Modify: `project/cad2gis/output_writer.py`
- Modify: `project/cad2gis/survey_scenarios/writers.py`
- Modify: `project/tests/survey_scenarios/test_writers.py`
- Create: `project/tests/survey_scenarios/test_portable_qgis.py`

**Interfaces:**
- Consumes: `ProjectedSurveyScenario`, style directory, portable QGZ template and scenario output contract.
- Produces: `write_template_geodataframes(layers, shape_dir) -> tuple[Path, ...]`, `write_portable_qgz(template, destination, project_title) -> Path`, and an extended `write_survey_scenario_package(..., style_dir: Path | None = None, qgz_template: Path | None = None)`.

- [ ] **Step 1: Write failing Shapefile bundle tests**

Assert all eight families contain `.shp/.shx/.dbf/.prj/.cpg`, preserve counts and official DBF aliases, and keep typed empty layers. With styles supplied, assert eight QML and eight QMD files are copied.

- [ ] **Step 2: Write failing QGZ portability tests**

Create a fixture QGZ containing relative `./<LAYER>.shp` datasources; assert the output archive is named for the scenario, contains a renamed QGS, has the new title and no absolute filesystem paths. Assert absolute business-layer datasource triggers `QGIS_TEMPLATE_UNSAFE`.

- [ ] **Step 3: Extend package-manifest tests**

Assert public and root manifests hash every Shape sidecar, QML/QMD and QGZ; public loading accepts optional presentation artifacts but still rejects hidden roles, unsafe references and tampering.

- [ ] **Step 4: Run tests to verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_portable_qgis.py project/tests/survey_scenarios/test_writers.py -q`

Expected: FAIL because portable output APIs are absent.

- [ ] **Step 5: Implement strict portable delivery**

Expose a GeoDataFrame-based strict template writer from `output_writer.py`. Validate source style sidecars, rewrite QGZ XML with `zipfile` and `xml.etree.ElementTree`, and keep atomic temporary-directory publication.

- [ ] **Step 6: Run tests to verify pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_portable_qgis.py project/tests/survey_scenarios/test_writers.py -q`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add project/cad2gis/output_writer.py project/cad2gis/survey_scenarios project/tests/survey_scenarios
git commit -m "feat: deliver portable survey GIS packages"
```

### Task 7: Synthesis CLI and six reviewed policies

**Files:**
- Modify: `project/scripts/survey_scenario.py`
- Modify: `project/tests/survey_scenarios/test_cli.py`
- Create: `project/config/survey_scenarios/morocco_aga_minimal.yaml`
- Create: `project/config/survey_scenarios/morocco_aga_reuse.yaml`
- Create: `project/config/survey_scenarios/morocco_aga_conflict.yaml`
- Create: `project/config/survey_scenarios/indonesia_gorontalo_minimal.yaml`
- Create: `project/config/survey_scenarios/indonesia_gorontalo_reuse.yaml`
- Create: `project/config/survey_scenarios/indonesia_gorontalo_conflict.yaml`

**Interfaces:**
- Consumes: Tasks 1–6 public APIs.
- Produces: CLI command `synthesize --full-gpkg PATH --policy YAML --style-dir DIR --qgz-template FILE --output-dir DIR` and six strict policies.

- [ ] **Step 1: Write failing CLI tests**

Assert `synthesize` creates all three formats and prints only scenario ID, semantic digest, counts and artifact names. Add stable JSON errors for count mismatch, missing style, unsafe QGZ and existing destination.

- [ ] **Step 2: Run tests to verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_cli.py -q`

Expected: FAIL because the subcommand is absent.

- [ ] **Step 3: Implement the CLI command**

Add `run_synthesize(...) -> dict[str, object]`; do not expose hidden-truth paths in stdout or error context.

- [ ] **Step 4: Add the six policies**

Use the exact scenario IDs from the spec. Morocco demand tiers and field distributions are explicit in YAML. Indonesia minimal preserves normalized Homepass demand. Reuse and conflict policies differ only through strict resource/degradation blocks and fixed seeds.

- [ ] **Step 5: Run tests to verify pass**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios/test_cli.py project/tests/survey_scenarios/test_synthesis_policy.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add project/scripts/survey_scenario.py project/config/survey_scenarios project/tests/survey_scenarios/test_cli.py
git commit -m "feat: add Morocco and Indonesia survey policies"
```

### Task 8: Build, inspect and baseline the six real scenarios

**Files:**
- Create: `project/config/baselines/morocco_indonesia_survey_scenarios.json`
- Create: `project/docs/architecture/摩洛哥与印尼场勘测试数据说明.md`
- Generated, ignored: `project/data/output/scenarios/morocco_aga/*`
- Generated, ignored: `project/data/output/scenarios/indonesia_gorontalo/*`
- Modify: `project/tests/survey_scenarios/test_cli.py`

**Interfaces:**
- Consumes: Morocco and Indonesia validated final GPKGs, Shape style folders and QGZ templates.
- Produces: six local scenario packages, a path-neutral tracked baseline and operator/GIS documentation.

- [ ] **Step 1: Add a real-policy baseline test**

Load all six tracked policies and assert IDs, variants, profile families, non-overlapping seeds and expected full counts. The test must not require ignored source data.

- [ ] **Step 2: Generate all six packages**

Run `survey_scenario.py synthesize` once per policy with the matching final GPKG, Shape style directory and QGZ. Write each package to its own scenario directory; do not overwrite an existing package.

- [ ] **Step 3: Verify real outputs programmatically**

For every package, reload public input, verify hashes, assert exact eight-layer GPKG and Shapefile sets, inspect QGZ relative datasources, validate demand identity, confirm masks, and prove no public evidence contains hidden BOITE/CABLE codes.

- [ ] **Step 4: Perform QGIS smoke checks**

Open each QGZ with the available QGIS acceptance runtime, assert zero invalid business layers, and record layer counts. Basemap network availability is not a pass condition.

- [ ] **Step 5: Write the compact baseline and documentation**

Store source logical names/hashes, scenario IDs, policy versions, public/full counts, demand totals, resource counts, transformation counts and semantic digests without host-specific paths. Document every synthetic field rule and the difference between source, derived, synthetic and unresolved facts.

- [ ] **Step 6: Run full regression and isolation gate**

Run:

```text
project/.venv/Scripts/python.exe -m pytest project/tests/survey_scenarios project/tests/design/test_input_package.py project/tests/design/test_test_pollution_gate.py -q
```

Expected: PASS with no test pollution.

- [ ] **Step 7: Run the previously blocked profile/frozen-input regression**

Run the focused profile and frozen-input tests that previously reported the stale `morocco_aga.yaml` manifest hash. Expected: PASS against the updated profile; if it still fails, stop and report the exact source/hash mismatch without changing frozen evidence.

- [ ] **Step 8: Commit tracked artifacts**

```bash
git add project/config/baselines/morocco_indonesia_survey_scenarios.json project/docs/architecture/摩洛哥与印尼场勘测试数据说明.md project/tests/survey_scenarios/test_cli.py
git commit -m "docs: baseline six survey test scenarios"
```

### Task 9: Final verification and branch review

**Files:**
- Modify only if verification reveals an in-scope defect.

**Interfaces:**
- Consumes: all preceding commits.
- Produces: clean branch, passing verification evidence and a review-ready change set.

- [ ] **Step 1: Run all scenario and affected delivery tests**

Run the Task 8 suite plus focused `output_writer`, QGIS project, profile and delivery-manifest tests.

- [ ] **Step 2: Check repository and generated-data boundaries**

Assert tracked files contain no absolute host paths, generated GIS payloads remain ignored, source final deliveries are hash-unchanged, and the working tree is clean.

- [ ] **Step 3: Inspect the branch diff**

Review every changed file against the spec, paying particular attention to truth leakage, public evidence, deterministic seeds, atomic writes and portable QGZ paths.

- [ ] **Step 4: Record final commit if needed**

Commit only verification-driven in-scope corrections, then rerun the affected test and the complete Task 8 suite.
