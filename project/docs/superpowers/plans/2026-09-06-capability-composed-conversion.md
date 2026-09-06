# Capability-Composed CAD2GIS Conversion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace country-selected conversion paths with evidence-detected capability composition while preserving the `44e7626` Indonesia and Morocco delivery semantics and publishing a stable converter contract for later website/plugin adaptation.

**Architecture:** Add a two-pass capability report around the existing pipeline, build a dependency-ordered strategy plan, and wrap already verified algorithms instead of rewriting them. Run the new planner in shadow mode first, migrate each country dispatch only after semantic equivalence is proven, and prevent `final` publication unless the locked delivery fingerprints and QGIS gates pass.

**Tech Stack:** Python 3.10+, dataclasses/enums, GeoPandas/Shapely/Pyogrio, YAML/JSON configuration, pytest, QGIS/PyQGIS validation, FastAPI additive response adapter.

**Spec:** `project/docs/superpowers/specs/2026-09-06-capability-composed-conversion-design.md`

## Global Constraints

- Execute inline in the current session; the project owner explicitly prohibited subagent execution.
- Treat commit `44e7626a34eea45385849b64691d935fa6cdc2aa` as the locked Indonesia/Morocco semantic baseline.
- Never overwrite `project/data/output/final/Indonesia` or `project/data/output/final/Morocco` during development; all rebuilt deliveries go to `project/data/output/staging/capability_composition_20260906/`.
- Do not invent identifiers, CRS values, capacities, cable roles, ZPM/ZNRO boundaries, or strict topology fields.
- Keep the eight formal business layers unchanged: `SITE`, `BOITE`, `PTECH`, `IMB`, `CABLE`, `INFRASTRUCTURE`, `ZPM`, `ZNRO`.
- Country/drawing profiles may define dialect, evidence parameters, approved defaults, and capability authorization; they may not select a complete country pipeline.
- Unknown design features remain evidence/review items and do not become formal business geometry.
- Website and QGIS plugin implementation are outside this plan; they will adapt to the versioned public manifest.
- Preserve the current CLI and HTTP response fields; public contract additions are additive.
- Keep remote history readable: complete all task-level test checkpoints locally, then create one coherent implementation commit and one push after final verification.

---

### Task 1: Lock semantic delivery fingerprints before refactoring

**Files:**
- Create: `project/cad2gis/delivery_fingerprint.py`
- Create: `project/scripts/compare_delivery_baseline.py`
- Create: `project/config/baselines/delivery_44e7626.json`
- Create: `project/tests/test_delivery_fingerprint.py`
- Modify: `project/config/delivery_regression_contract.json`

**Interfaces:**
- Produces: `build_delivery_fingerprint(gpkg: Path, qgz: Path, contract: Mapping[str, Any]) -> dict[str, Any]`
- Produces: `compare_delivery_fingerprints(reference: Mapping[str, Any], candidate: Mapping[str, Any]) -> FingerprintComparison`
- Produces: `FingerprintComparison.ok: bool`, `.errors: tuple[str, ...]`, `.allowed_differences: tuple[str, ...]`
- Consumes: existing per-country layer counts and invariants from `delivery_regression_contract.json`

- [ ] **Step 1: Write failing unit tests for stable semantic hashing**

```python
def test_row_order_and_container_timestamps_do_not_change_semantic_hash():
    first = fingerprint_frame(frame.iloc[[1, 0]], key_fields=("CODE",))
    second = fingerprint_frame(frame.iloc[[0, 1]], key_fields=("CODE",))
    assert first == second


def test_changed_strict_field_is_a_hard_regression():
    comparison = compare_delivery_fingerprints(
        {"layers": {"CABLE": {"strict_fields_sha256": "A"}}},
        {"layers": {"CABLE": {"strict_fields_sha256": "B"}}},
    )
    assert not comparison.ok
    assert "CABLE.strict_fields_sha256" in comparison.errors[0]
```

- [ ] **Step 2: Run the focused test and verify the new module is missing**

Run:

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_delivery_fingerprint.py -q
```

Expected: collection/import failure for `cad2gis.delivery_fingerprint`.

- [ ] **Step 3: Implement canonical field and geometry fingerprints**

Implement immutable result and canonicalization in `delivery_fingerprint.py`:

```python
@dataclass(frozen=True)
class FingerprintComparison:
    ok: bool
    errors: tuple[str, ...] = ()
    allowed_differences: tuple[str, ...] = ()


STRICT_FIELDS = {
    "CABLE": ("CODE", "NOM", "ORIGINE", "EXTREMITE", "TYPE_CABLE",
              "CAPACITE", "LONGUEUR", "REF_PM", "CODE_INFRA"),
    "BOITE": ("CODE", "TYPE", "CAPACITE", "CABLE_AMONT", "REF_PM"),
    "PTECH": ("CODE", "TYPE", "CODE_PTC"),
    "IMB": ("CODE", "NOM", "BPE_CODE", "NB_LOC_TOT"),
    "SITE": ("CODE", "TYPE", "REF_NRO", "REF_PLAQUE"),
    "INFRASTRUCTURE": ("CODE", "TYPE", "ORIGINE", "EXTREMITE"),
    "ZPM": ("CODE", "REF_PM", "REF_SRO", "REF_NRO", "REF_PLAQUE"),
    "ZNRO": ("CODE", "REF_NRO", "REF_PLAQUE"),
}
```

Canonical rows must sort by stable `CODE`, then source handle/`ORIGINAL_ID`; canonical geometry must normalize coordinate order before WKB hashing. QGZ checking must unzip `project.qgs`, compare layer tree, aliases, renderer categories, label expressions and scale thresholds, and ignore ZIP timestamps.

- [ ] **Step 4: Add a CLI that reads the baseline JSON and compares a candidate directory**

Required command:

```powershell
project/.venv/Scripts/python.exe project/scripts/compare_delivery_baseline.py `
  --baseline project/config/baselines/delivery_44e7626.json `
  --candidate-root project/data/output/staging/capability_composition_20260906
```

Exit code is `0` only when both countries have no hard regression; print one JSON object with `ok`, `countries`, `errors`, and `allowed_differences`.

- [ ] **Step 5: Generate and verify the locked baseline file from the current final**

The baseline JSON must record the exact full revision, country, source GPKG/QGZ paths, eight layer counts, per-layer strict-field hash, normalized-geometry hash and QGIS semantic hash. The generation command must refuse a dirty tracked `final` directory and refuse a revision other than `44e7626a34eea45385849b64691d935fa6cdc2aa`.

Expected Indonesia counts: `2/43/167/682/43/41/2/1`, total `981`.

Expected Morocco counts: `1/46/0/17/25/34/1/1`, total `125`.

- [ ] **Step 6: Run focused tests and the current delivery validator**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_delivery_fingerprint.py project/tests/test_delivery_regression_contract.py -q
project/.venv/Scripts/python.exe project/scripts/validate_current_deliveries.py
```

Expected: tests pass; both current final packages satisfy their existing contracts.

---

### Task 2: Define phase-aware capability contracts

**Files:**
- Create: `project/cad2gis/capability_model.py`
- Create: `project/cad2gis/capability_detection.py`
- Create: `project/tests/test_capability_detection.py`
- Modify: `project/config/default_config.yaml`
- Modify: `project/config/semantic_profiles/aga_alb_tr2.yaml`
- Modify: `project/config/semantic_profiles/gorontalo_dmph.yaml`

**Interfaces:**
- Produces: `CapabilityName`, `CapabilityPhase`, `CapabilityStatus`
- Produces: `CapabilityFinding`, `CapabilityReport`
- Produces: `detect_source_capabilities(primitives, annotations, config) -> CapabilityReport`
- Produces: `detect_delivery_capabilities(features, source_report, config) -> CapabilityReport`
- Consumes: source primitives/annotations after region partition and formal GIS features after network finalization

- [ ] **Step 1: Write failing tests for complete, partial, conflicting and absent evidence**

```python
def test_homepass_capability_requires_labels_areas_and_unique_fats():
    report = detect_source_capabilities(primitives, annotations, config)
    finding = report.require(CapabilityName.HOMEPASS_AREA_SERVICE)
    assert finding.status is CapabilityStatus.AVAILABLE
    assert set(finding.evidence_refs) == {"TEXT:H1", "AREA:A1", "BOITE:F1"}


def test_unknown_layer_does_not_become_business_capability():
    report = detect_source_capabilities([unknown_line], [], config)
    assert report.require(CapabilityName.CARRIER_NETWORK).status is CapabilityStatus.ABSENT
```

- [ ] **Step 2: Run the tests and verify they fail on missing capability types**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_capability_detection.py -q
```

Expected: import failure for `cad2gis.capability_model`.

- [ ] **Step 3: Implement immutable capability types**

```python
class CapabilityStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    PARTIAL = "PARTIAL"
    CONFLICTING = "CONFLICTING"
    ABSENT = "ABSENT"


class CapabilityPhase(str, Enum):
    SOURCE = "SOURCE"
    DELIVERY = "DELIVERY"


class CapabilityName(str, Enum):
    TERMINAL_BUILDING_SERVICE = "terminal_building_service"
    HOMEPASS_AREA_SERVICE = "homepass_area_service"
    ROOTED_OPTICAL_NETWORK = "rooted_optical_network"
    SUPPORT_COLOCATION = "support_colocation"
    CARRIER_NETWORK = "carrier_network"
    LEGEND_CODEBOOK = "legend_codebook"
    PROJECT_PARTICIPANTS = "project_participants"
    SERVICE_ZONE_HIERARCHY = "service_zone_hierarchy"
    ADDRESS_CONTEXT = "address_context"
    SCHEMATIC_FIBRE_ALLOCATION = "schematic_fibre_allocation"
    MULTIDIMENSIONAL_CLASSIFICATION = "multidimensional_classification"


@dataclass(frozen=True)
class CapabilityFinding:
    name: CapabilityName
    phase: CapabilityPhase
    status: CapabilityStatus
    reason_codes: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    settings: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CapabilityReport:
    findings: tuple[CapabilityFinding, ...]

    def require(self, name: CapabilityName) -> CapabilityFinding:
        matches = tuple(item for item in self.findings if item.name is name)
        if len(matches) != 1:
            raise ValueError(f"Expected one finding for {name.value}, got {len(matches)}")
        return matches[0]

    def merged_with(self, other: "CapabilityReport") -> "CapabilityReport":
        return merge_capability_reports(self, other)
```

`CapabilityReport.merged_with()` must reject duplicate capability findings with incompatible phases and retain all conflict references.

- [ ] **Step 4: Move authorization from country identity to profile capability settings**

Add a `capabilities:` mapping to each semantic profile. For Gorontalo, authorize the currently evidenced Homepass, rooted multi-tree, support colocation, carrier derivation, source layout-table and service-zone behavior. For AGA, authorize building/PBO, rooted single-tree, schematic fibre allocation, multidimensional classification and zone behavior. Keep drawing-local layer names, tolerances and human decisions inside the same profile.

`default_config.yaml` must define every capability as disabled or auto-detected without assigning a country.

- [ ] **Step 5: Verify profile names are not detector inputs**

Add a test that applies Gorontalo capability settings to an anonymous synthetic drawing and obtains the same capability report; apply the profile name without its evidence and obtain `PARTIAL` or `ABSENT`, never `AVAILABLE`.

- [ ] **Step 6: Run focused tests**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_capability_detection.py project/tests/test_service_strategy.py -q
```

Expected: all pass.

---

### Task 3: Build a dependency-ordered strategy planner in shadow mode

**Files:**
- Create: `project/cad2gis/capability_plan.py`
- Create: `project/tests/test_capability_plan.py`
- Modify: `project/cad2gis/service_strategy.py:25-295`
- Modify: `project/cad2gis/pipeline.py:342-1455`
- Modify: `project/cad2gis/report_writer.py`

**Interfaces:**
- Consumes: `CapabilityReport`
- Produces: `StrategyStep`, `StrategyPlan`
- Produces: `build_strategy_plan(report: CapabilityReport) -> StrategyPlan`
- Produces: `StrategyPlan.to_dict() -> dict[str, Any]`
- Produces: `StrategyPlan.executor_settings(step_id: str) -> Mapping[str, Any]`
- Stores: `ctx.stats["capabilities"]` and `ctx.stats["strategy_plan"]`

- [ ] **Step 1: Write failing dependency and conflict tests**

```python
def test_zone_hierarchy_runs_after_network_and_service_relationships():
    plan = build_strategy_plan(available_report())
    order = [step.step_id for step in plan.enabled_steps]
    assert order.index("rooted_optical_network") < order.index("service_zone_hierarchy")
    assert order.index("homepass_area_service") < order.index("service_zone_hierarchy")


def test_conflicting_support_colocation_blocks_dependents_only():
    plan = build_strategy_plan(report_with_support_conflict())
    assert plan.step("support_colocation").enabled is False
    assert plan.step("project_participants").enabled is True
```

- [ ] **Step 2: Run and verify planner import failure**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_capability_plan.py -q
```

- [ ] **Step 3: Implement the explicit dependency graph**

```python
DEPENDENCIES = {
    "legend_codebook": (),
    "project_participants": (),
    "address_context": (),
    "support_colocation": (),
    "rooted_optical_network": ("support_colocation",),
    "carrier_network": ("support_colocation", "rooted_optical_network"),
    "terminal_building_service": ("rooted_optical_network",),
    "homepass_area_service": ("support_colocation", "rooted_optical_network"),
    "service_zone_hierarchy": (
        "rooted_optical_network",
        "terminal_building_service|homepass_area_service",
    ),
}
```

The planner must topologically sort enabled steps, detect cycles, preserve disabled/blocked reasons, and select `terminal_pbo_building`, `homepass_fat_area`, `hybrid`, or `conservative` solely from complete service evidence.

`StrategyPlan.executor_settings(step_id)` returns the immutable `settings` mapping from the capability finding attached to the named enabled step and raises `KeyError` for an unknown or disabled step. Executors therefore receive only their declared settings and cannot inspect a country name.

- [ ] **Step 4: Integrate shadow reporting without changing execution**

At source phase, store the source report. After network finalization, merge the delivery report and build the plan. Continue invoking existing pipeline functions exactly as before, but compare the old selected service strategy with the planned strategy. A mismatch becomes a hard test failure for the two locked profiles and a report warning for an unknown profile.

- [ ] **Step 5: Add report serialization**

The HTML/JSON report must show every capability state, evidence refs, enabled steps, skipped reasons and dependency blocks. It must not label `AVAILABLE` as human verified.

- [ ] **Step 6: Run focused and pipeline tests**

```powershell
project/.venv/Scripts/python.exe -m pytest `
  project/tests/test_capability_plan.py `
  project/tests/test_service_strategy.py `
  project/tests/test_service_strategy_pipeline.py `
  project/tests/test_pipeline_e2e.py -q
```

Expected: all pass and existing pipeline outputs remain unchanged.

---

### Task 4: Replace country dispatch with capability-controlled adapters

**Files:**
- Modify: `project/cad2gis/preprocessor.py:766-927,1243-1265`
- Modify: `project/cad2gis/semantic_mapper.py:507-538`
- Modify: `project/cad2gis/network_postprocessor.py:2016-2065`
- Modify: `project/cad2gis/pipeline.py:948-1001,1239-1455`
- Modify: `project/cad2gis/service_strategy.py`
- Create: `project/tests/test_no_country_pipeline_dispatch.py`
- Modify: `project/tests/test_layer2_preprocessor.py`
- Modify: `project/tests/test_layer3_semantic_mapper.py`
- Modify: `project/tests/test_service_strategy_pipeline.py`

**Interfaces:**
- Consumes: `StrategyPlan` and `CapabilityFinding.settings`
- Produces: the same `GISFeature` collection and evidence events as the current verified modules
- Preserves: current public `Pipeline.run()` signature

- [ ] **Step 1: Write a failing guard against country-selected core execution**

```python
CORE_DISPATCH_FILES = (
    "pipeline.py", "network_postprocessor.py", "semantic_mapper.py",
    "service_strategy.py",
)


def test_core_execution_does_not_branch_on_country_profile_name():
    forbidden = re.compile(r"profile\s*[!=]=\s*['\"](?:morocco|indonesia)['\"]", re.I)
    for name in CORE_DISPATCH_FILES:
        text = (CAD2GIS_DIR / name).read_text(encoding="utf-8")
        assert not forbidden.search(text), name
```

Preprocessor dialect detection may read configured layout rules, but no business executor may be selected by a country string.

- [ ] **Step 2: Run the guard and record the current failing locations**

Expected failures include Morocco-only multidimensional/fibre stages and Indonesia-only support semantics.

- [ ] **Step 3: Generalize layout-table marking**

Replace `_mark_indonesia_layout_tables()` with `_mark_profile_layout_tables(prims, table_rules, keep_legend)` where `table_rules` is supplied by profile configuration. Replace hard-coded Indonesia layer sets with configured exact/pattern rules and preserve the same Gorontalo evidence codes.

- [ ] **Step 4: Generalize support semantic filling**

Replace `_fill_profile_support_attributes()` with:

```python
def _matches_support_rule(
    prim: CADPrimitive, rule: Mapping[str, Any],
) -> bool:
    layers = {str(value).strip().upper() for value in rule.get("source_layers", ())}
    return bool(rule.get("authorized")) and str(prim.layer).strip().upper() in layers


def _fill_capability_support_attributes(
    result: SemanticResult,
    prim: CADPrimitive,
    support_rules: Sequence[Mapping[str, Any]],
) -> None:
    for rule in support_rules:
        if not _matches_support_rule(prim, rule):
            continue
        if result.standard_code != str(rule["standard_code"]):
            continue
        for field_name, value in dict(rule.get("attributes", {})).items():
            result.attributes.setdefault(str(field_name), value)
        result.evidence.append(Evidence(
            "capability_support_semantics",
            str(prim.layer),
            str(rule["rule_id"]),
            (prim.handle,),
        ))
        return
```

Each rule must match source layer/block semantics and capability authorization. Gorontalo `SLING WIRE` remains `INFRASTRUCTURE/AERIEN`; other drawings receive no Sling decision without matching evidence/profile authorization.

- [ ] **Step 5: Replace Morocco-only stage dispatch**

Invoke multidimensional classification only when `MULTIDIMENSIONAL_CLASSIFICATION=AVAILABLE`; invoke schematic fibre allocation only when `SCHEMATIC_FIBRE_ALLOCATION=AVAILABLE`. Preserve the AGA profile settings that make both available.

- [ ] **Step 6: Replace Indonesia boolean behavior in network postprocessing**

Change `drawing_profile: str = "morocco"` to an explicit immutable settings object containing only required capability flags and tolerances. Existing callers pass `StrategyPlan.executor_settings("rooted_optical_network")`.

- [ ] **Step 7: Switch service resolution to the planner**

`resolve_service_relationships()` consumes the planner decision and continues calling the existing building and Homepass resolvers. Do not rewrite either resolver. Hybrid de-duplication remains keyed by immutable source HANDLE.

- [ ] **Step 8: Run focused tests and semantic baseline comparison on staging**

```powershell
project/.venv/Scripts/python.exe -m pytest `
  project/tests/test_no_country_pipeline_dispatch.py `
  project/tests/test_layer2_preprocessor.py `
  project/tests/test_layer3_semantic_mapper.py `
  project/tests/test_service_strategy_pipeline.py -q
```

Build both locked drawings into staging, then run `compare_delivery_baseline.py`. Expected: no hard semantic or QGIS regression. The current `final` directories remain untouched.

---

### Task 5: Publish a versioned converter manifest without coupling the UI

**Files:**
- Create: `project/cad2gis/conversion_manifest.py`
- Create: `project/tests/test_conversion_manifest.py`
- Modify: `project/cad2gis/pipeline.py:1471-1535,1573-1615`
- Modify: `project/scripts/build_template_delivery.py`
- Modify: `project/services/conversion_api.py`
- Modify: `project/docs/progress/RUNBOOK.md`

**Interfaces:**
- Produces: `build_conversion_manifest(ctx: PipelineContext, artifacts: Mapping[str, Path]) -> dict[str, Any]`
- Produces: `write_conversion_manifest(path: Path, payload: Mapping[str, Any]) -> Path`
- Produces: `conversion_manifest.json` with `contract_version="1.0"`
- Preserves: all existing `/convert` response keys and `/files/{job_id}/{filename}` behavior

- [ ] **Step 1: Write failing schema and compatibility tests**

```python
def test_manifest_has_stable_top_level_contract():
    manifest = build_conversion_manifest(ctx, artifacts)
    assert manifest["contract_version"] == "1.0"
    assert set(manifest["layer_counts"]) == set(BUSINESS_LAYERS)
    assert manifest["capabilities"]["homepass_area_service"]["status"] == "AVAILABLE"
    assert manifest["publication_status"] == "STAGING"


def test_http_response_keeps_legacy_keys_and_adds_manifest(
    tmp_path, fake_context,
):
    input_dxf = tmp_path / "input.dxf"
    input_dxf.write_text("0\nEOF\n", encoding="ascii")
    with patch("services.conversion_api.Pipeline.run", return_value=fake_context):
        response = _run_pipeline(
            str(input_dxf), "manifest-contract-job", "gpkg", False,
        )
    assert LEGACY_RESPONSE_KEYS <= response.keys()
    assert response["conversion_manifest"].endswith("conversion_manifest.json")
```

- [ ] **Step 2: Run and verify missing manifest module failure**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_conversion_manifest.py project/tests/test_services_api.py -q
```

- [ ] **Step 3: Implement strict JSON serialization**

The manifest must contain `contract_version`, `conversion_run_id`, source path/name/hash, converter/rule/profile versions, CRS state, eight layer counts and absence reasons, capability report, strategy plan, artifact-relative paths, quality gate result, unresolved items/count and publication status. Reject absolute artifact paths in the public manifest.

- [ ] **Step 4: Write the manifest after reports and artifacts are known**

The template builder writes a staging manifest with `STAGING`, validates the delivery, then rewrites it as `VALIDATED`. Only the explicit publication routine may write `PUBLISHED`; failed checks write `REJECTED` without modifying `final`.

- [ ] **Step 5: Add the manifest path to the HTTP response**

Do not rename or remove `job_id`, `output_format`, `output_dir`, `primary_output`, `output_files`, `report_html`, `report_json`, `download_base`, or `health`. Add `contract_version`, `conversion_manifest`, `capabilities`, `strategy_plan`, and `publication_status`.

- [ ] **Step 6: Run API and manifest tests**

Expected: old API tests and new additive contract tests pass.

---

### Task 6: Prove hybrid composition and conservative behavior

**Files:**
- Create: `project/tests/fixtures/capability_composition.py`
- Create: `project/tests/test_capability_composition.py`
- Modify: `project/tests/test_service_strategy.py`
- Modify: `project/tests/test_field_evidence.py`

**Interfaces:**
- Consumes: public capability detection, planner and executor interfaces
- Produces: synthetic hybrid and unknown-dialect regression coverage

- [ ] **Step 1: Build an in-memory hybrid fixture**

The fixture contains one valid `Imm + building boundary + PBO` structure and one valid `Home Number + service area + FAT` structure connected to one formal rooted optical graph. Every source primitive has a unique immutable HANDLE. It contains one unrelated unknown line and no country/profile name.

- [ ] **Step 2: Write the hybrid acceptance test**

```python
def test_anonymous_hybrid_drawing_runs_both_service_resolvers_without_duplicates():
    result = run_capability_fixture(hybrid_fixture())
    assert result.strategy_plan.service_strategy == "hybrid"
    assert result.imbs_by_source_handle == {"IMM-TEXT", "HOME-TEXT"}
    assert result.formal_duplicate_handles == set()
    assert result.unknown_business_features == 0
```

- [ ] **Step 3: Write conservative and conflict tests**

Cover missing FAT, overlapping ambiguous service areas, two candidate PBOs, conflicting root ownership and an unknown legend row. Assert no invented IMB relation, CODE, capacity, boundary or topology; assert evidence and review diagnostics remain present.

- [ ] **Step 4: Test profile defaults do not leak**

An anonymous 48-core cable without the Gorontalo approved conflict rule must not inherit `MODULO=12` or `TUBE_COUNT=4`. An anonymous `SLING WIRE` row without matching engineering evidence must not automatically become formal INFRASTRUCTURE.

- [ ] **Step 5: Run composition and evidence tests**

```powershell
project/.venv/Scripts/python.exe -m pytest `
  project/tests/test_capability_composition.py `
  project/tests/test_service_strategy.py `
  project/tests/test_field_evidence.py -q
```

Expected: all pass.

---

### Task 7: Run full dual-country shadow release and create one implementation commit

**Files:**
- Modify: `README.md`
- Modify: `project/docs/progress/CHANGELOG.md`
- Modify: `project/docs/progress/HANDOFF.md`
- Modify: `project/docs/progress/ISSUES.md`
- Modify: `skills/cad2gis-semantic-enrichment/references/methodology.md`
- Do not modify: `project/data/output/final/Indonesia/**`
- Do not modify: `project/data/output/final/Morocco/**`

**Interfaces:**
- Consumes: all preceding modules and tests
- Produces: validated staging packages, reports, manifests and one readable implementation commit

- [ ] **Step 1: Run the full Python test suite**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests -q `
  --basetemp project/data/output/_tmp/pytest-capability-composition
```

Expected: all tests pass; warning count may be reported but no failure/error is allowed.

- [ ] **Step 2: Rebuild Indonesia and Morocco into the fixed staging root**

Use the same locked DWG inputs, semantic profiles, project names and CRS parameters that produced `44e7626`. Do not use `project/data/output/final` as any command output.

- [ ] **Step 3: Compare both staging deliveries with the semantic baseline**

```powershell
project/.venv/Scripts/python.exe project/scripts/compare_delivery_baseline.py `
  --baseline project/config/baselines/delivery_44e7626.json `
  --candidate-root project/data/output/staging/capability_composition_20260906
```

Expected: `ok=true`, no hard errors. Allowed differences are limited to report timestamps, staging paths and non-semantic evidence ordering.

- [ ] **Step 4: Run formal delivery, evidence and QGIS checks**

```powershell
project/.venv/Scripts/python.exe project/scripts/validate_current_deliveries.py
```

Run the repository QGIS project reload/count/legend validation against the staging QGZ files and compare rendered Indonesia overview/detail snapshots with the locked baseline. Expected: zero invalid business layers, exact layer counts, no label regression, no renderer/alias/scale regression.

- [ ] **Step 5: Verify current final is byte-for-byte untouched**

Compare the Git working tree and current final SHA-256 inventory with `HEAD`. Expected: no tracked change under either final directory.

- [ ] **Step 6: Update documentation with measured results**

Record the actual passing test count, capability decisions for both drawings, semantic comparison result, manifest contract version, staging locations and the statement that no `final` was overwritten. Update the repository skill methodology so future rule changes must use the capability planner and locked regression gate.

- [ ] **Step 7: Inspect the exact staged scope**

Stage only source, configuration, tests and documentation named by this plan. Exclude `.tmp`, regression output, staging packages, CAD working copies, previews produced only for comparison, archives and local caches.

Run:

```powershell
git diff --cached --check
git diff --cached --stat
git status --short
```

Expected: no source whitespace error and no final binary change.

- [ ] **Step 8: Create one coherent implementation commit**

```powershell
git commit -m "feat: compose CAD conversion from evidence capabilities"
```

Do not push until the project owner receives the verification summary and authorizes the single remote push.
