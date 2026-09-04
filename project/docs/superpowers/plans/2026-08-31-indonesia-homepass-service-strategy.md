# Indonesia-like Homepass Service Strategy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement an evidence-routed `Homepass → FAT area → FAT/BOITE` resolver, integrate it without country-name coupling, and validate both canonical Indonesia and Morocco deliveries.

**Architecture:** Keep `drawing_profile` responsible for CAD dialect/layout handling and introduce a separate `service_resolution_strategy`. A focused Homepass resolver constructs configured FAT evidence polygons, performs unique area-to-BOITE matching, emits source-anchored IMB points, and sends ambiguous relations to review. A strategy orchestrator selects Morocco-like, Indonesia-like, hybrid, or conservative behavior from drawing evidence or an explicit drawing-scoped override.

**Tech Stack:** Python 3, Shapely 2.x, ezdxf through the existing parser, pytest, GeoPandas/pyogrio for verification, existing QGIS delivery scripts.

**Spec:** `project/docs/gis/indonesia/04_Homepass_FAT服务关系策略规格.md`

## Global Constraints

- Preserve source HANDLE, layer, original text, boundary geometry and matching candidates.
- Never invent CRS, capacity, building geometry, BOITE identity or official CODE.
- The Gorontalo open-polyline permission and 8.0 m tolerance are drawing-scoped semantic-profile evidence, not global Indonesia defaults.
- `Base Map` remains layout evidence and never becomes an IMB footprint.
- Automatic acceptance remains algorithmic candidate evidence, not human-verified accuracy.
- Preserve the user's existing dirty worktree; do not reset, discard, stage or commit unrelated changes.
- Because the worktree already contains user-owned edits, replace commit steps with targeted `git diff --check -- <paths>` checkpoints.
- Follow strict red-green-refactor: no production implementation before the corresponding failing test is observed.
- Canonical final directories remain `project/data/output/final/Indonesia` and `project/data/output/final/Morocco`.

---

### Task 1: Generic unique-complete relation matching

**Files:**
- Create: `project/cad2gis/relation_matching.py`
- Modify: `project/cad2gis/building_service_resolver.py`
- Create: `project/tests/test_relation_matching.py`
- Test: `project/tests/test_building_service_resolver.py`

**Interfaces:**
- Consumes: a mapping of arbitrary left node IDs to candidate right node sets, plus the set of available right nodes.
- Produces: `unique_complete_matching(candidate_rights, available_rights) -> Optional[Dict[Hashable, Hashable]]`.
- Later tasks use the same function for FAT-area-to-BOITE assignment.

- [ ] **Step 1: Write failing tests for unique and ambiguous complete matchings**

```python
from cad2gis.relation_matching import unique_complete_matching


def test_returns_only_complete_matching_when_it_is_unique():
    assert unique_complete_matching(
        {"A": {1, 2}, "B": {2}}, {1, 2}
    ) == {"A": 1, "B": 2}


def test_rejects_second_complete_matching():
    assert unique_complete_matching(
        {"A": {1, 2}, "B": {1, 2}}, {1, 2}
    ) is None


def test_rejects_partial_matching():
    assert unique_complete_matching({"A": {1}}, {1, 2}) is None
```

- [ ] **Step 2: Run the new test and verify RED**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_relation_matching.py -q`

Expected: collection fails with `ModuleNotFoundError: cad2gis.relation_matching`.

- [ ] **Step 3: Implement the generic augmenting-path matcher**

Create a dependency-free helper equivalent to the current building resolver algorithm: normalize candidates, require equal partitions and full right-node coverage, find one complete matching, then forbid each selected edge in turn and reject the result if any second complete matching exists.

```python
def unique_complete_matching(candidate_rights, available_rights):
    if not candidate_rights or len(candidate_rights) != len(available_rights):
        return None
    normalized = {
        left: set(rights) & set(available_rights)
        for left, rights in candidate_rights.items()
    }
    if any(not rights for rights in normalized.values()):
        return None
    # augmenting-path matching + selected-edge exclusion uniqueness test
```

- [ ] **Step 4: Run the matcher tests and verify GREEN**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_relation_matching.py -q`

Expected: 3 tests pass.

- [ ] **Step 5: Refactor the Morocco resolver to import the shared helper**

Replace `_unique_complete_face_matching(...)` calls with `unique_complete_matching(...)`; remove the duplicated private implementation without changing its public resolver contract.

- [ ] **Step 6: Verify the Morocco resolver regression**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_building_service_resolver.py project/tests/test_relation_matching.py -q`

Expected: all tests pass and `Imm 08` unique shared-wall behavior remains protected.

- [ ] **Step 7: Check only this task's diff**

Run: `git diff --check -- project/cad2gis/relation_matching.py project/cad2gis/building_service_resolver.py project/tests/test_relation_matching.py`

Expected: no whitespace errors.

---

### Task 2: Closed-area Homepass resolver

**Files:**
- Create: `project/cad2gis/homepass_service_resolver.py`
- Create: `project/tests/test_homepass_service_resolver.py`

**Interfaces:**
- Consumes: business features, raw annotations, evidence primitives, source metadata and drawing-scoped settings.
- Produces:

```python
def derive_homepass_service_imbs(
    features,
    annotations,
    area_primitives,
    source_file,
    source_crs,
    *,
    review_features=None,
    homepass_layers=("Home Number",),
    area_layers=("FAT AREA FDT 1",),
    service_boite_types=("FAT",),
    area_boite_tolerance=8.0,
    allow_ordered_open_area_closure=False,
    code_prefix="",
) -> dict:
    ...
```

- [ ] **Step 1: Write a failing closed-area behavior test**

Build two non-overlapping source polygons, four `Home Number` TEXT points and two FAT `GISFeature` points. Assert:

```python
stats = derive_homepass_service_imbs(
    features, annotations, areas, "sample.dxf", 3857,
    review_features=reviews,
    area_boite_tolerance=0.5,
    code_prefix="IDN-TST-BAT",
)
assert stats["matched_homepasses"] == 4
assert stats["service_areas"] == 2
assert stats["unique_area_boite_assignments"] == 2
assert stats["added"] == 4
assert stats["review"] == 0
assert [item.fixed_props["CODE"] for item in imbs] == [
    "IDN-TST-BAT-000000001",
    "IDN-TST-BAT-000000002",
    "IDN-TST-BAT-000000003",
    "IDN-TST-BAT-000000004",
]
assert {item.fixed_props["BPE_CODE"] for item in imbs} == {"FAT-A", "FAT-B"}
assert all(item.geometry.equals(source_text_point[item.fixed_props["SOURCE_HANDLE"]]) for item in imbs)
```

- [ ] **Step 2: Run the focused test and verify RED**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_homepass_service_resolver.py::test_closed_fat_areas_create_source_anchored_imbs -q`

Expected: collection fails because `homepass_service_resolver` does not exist.

- [ ] **Step 3: Implement exact-layer selection and valid polygon construction**

Only configured layers participate. Preserve area HANDLE, original closed flag and polygon WKT. Do not use `Base Map`, buffer-built hulls or nearest unconfigured text.

- [ ] **Step 4: Implement unique area-to-BOITE matching**

Build candidate edges with `polygon.distance(boite.geometry) <= area_boite_tolerance`, call `unique_complete_matching`, and use only the returned relation. If no complete unique relation exists, accept only locally unique pairs whose BOITE is claimed by one area.

- [ ] **Step 5: Implement source-anchored IMB creation**

For a unique numeric label, construct `CODE = f"{code_prefix}-{number:09d}"` only when `code_prefix` is non-empty. Set `ORIGINAL_ID` and `SOURCE_PREMISE_LABEL` to the raw text, set `NOM_BATIMENT` to CODE when CODE exists, write `NUMERO_VOIE`, preserve source/area/BOITE evidence, and set `BPE_CODE` only from a real BOITE.CODE.

- [ ] **Step 6: Run the focused resolver test and verify GREEN**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_homepass_service_resolver.py::test_closed_fat_areas_create_source_anchored_imbs -q`

Expected: the test passes.

- [ ] **Step 7: Check this task's diff**

Run: `git diff --check -- project/cad2gis/homepass_service_resolver.py project/tests/test_homepass_service_resolver.py`

Expected: no whitespace errors.

---

### Task 3: Open-area, duplicate-label and unresolved-relation safeguards

**Files:**
- Modify: `project/cad2gis/homepass_service_resolver.py`
- Modify: `project/tests/test_homepass_service_resolver.py`

**Interfaces:**
- Extends the Task 2 resolver without changing its signature.
- Adds review reasons `OPEN_AREA_CLOSURE_NOT_AUTHORIZED`, `INVALID_ORDERED_AREA_POLYGON`, `HOME_LABEL_OUTSIDE_SERVICE_AREA`, `AMBIGUOUS_HOME_LABEL_AREA`, `AMBIGUOUS_AREA_BOITE_RELATION`, and `DUPLICATE_HOME_LABEL`.

- [ ] **Step 1: Write a failing test for drawing-scoped open-polyline closure**

Create a valid open LWPOLYLINE whose ordered vertices describe a rectangle. First call with closure disabled and assert no formal area relation plus a review reason. Call a fresh fixture with closure enabled and assert the label receives `AREA_CLOSURE_EVIDENCE="ORDERED_SOURCE_POLYLINE_PROFILE_CONFIRMED"`.

- [ ] **Step 2: Run the open-area test and verify RED**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_homepass_service_resolver.py::test_open_area_requires_drawing_scoped_authorization -q`

Expected: failure because the safeguard behavior is missing.

- [ ] **Step 3: Implement ordered closure only for POLYLINE/LWPOLYLINE evidence**

Require at least three ordered coordinates, a valid positive-area Polygon, the explicit boolean setting, and unique Homepass membership across the constructed area set. Store both the original `is_closed` value and closure evidence.

- [ ] **Step 4: Write failing tests for ambiguous FAT matching and duplicate labels**

```python
assert all("BPE_CODE" not in item.fixed_props for item in ambiguous_imbs)
assert {item.fixed_props["REVIEW_REASON"] for item in reviews} >= {
    "AMBIGUOUS_AREA_BOITE_RELATION"
}
assert all("CODE" not in item.fixed_props for item in duplicate_label_imbs)
assert all(item.fixed_props["CODE_STATUS"] == "UNCONFIRMED_CANDIDATE" for item in duplicate_label_imbs)
```

- [ ] **Step 5: Run the new safeguards and verify RED**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_homepass_service_resolver.py -q`

Expected: the new ambiguity/duplicate tests fail for the intended missing behavior.

- [ ] **Step 6: Implement review-only relation behavior**

Always preserve explicit Homepass premise identity as an IMB point, but omit `BPE_CODE` and formal duplicate CODE when the relation or identifier is ambiguous. Add a review point with full candidate area/BOITE HANDLE lists. Non-numeric source names retain `NOM_BATIMENT=raw_text` and receive no invented CODE.

- [ ] **Step 7: Run all resolver tests and verify GREEN**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_homepass_service_resolver.py project/tests/test_relation_matching.py project/tests/test_building_service_resolver.py -q`

Expected: all tests pass.

- [ ] **Step 8: Check this task's diff**

Run: `git diff --check -- project/cad2gis/homepass_service_resolver.py project/tests/test_homepass_service_resolver.py`

Expected: no whitespace errors.

---

### Task 4: Evidence-based strategy selector and orchestrator

**Files:**
- Create: `project/cad2gis/service_strategy.py`
- Create: `project/tests/test_service_strategy.py`

**Interfaces:**
- Produces `detect_service_strategy(...) -> Dict[str, Any]` with keys `selected`, `configured`, `evidence`, and `reason`.
- Produces `resolve_service_relationships(...) -> Dict[str, Any]`; later the pipeline calls only this orchestrator.
- Strategy values: `terminal_pbo_building`, `homepass_fat_area`, `hybrid`, `conservative`.

- [ ] **Step 1: Write failing selector tests for all four routes**

Use real `CADPrimitive` and `GISFeature` fixtures:

```python
assert detect_service_strategy(homepass_fixture, configured="auto")["selected"] == "homepass_fat_area"
assert detect_service_strategy(building_fixture, configured="auto")["selected"] == "terminal_pbo_building"
assert detect_service_strategy(hybrid_fixture, configured="auto")["selected"] == "hybrid"
assert detect_service_strategy(empty_fixture, configured="auto")["selected"] == "conservative"
```

Assert the decision follows configured exact layers and BOITE types, never `drawing_profile`, filename or country string.

- [ ] **Step 2: Run selector tests and verify RED**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_service_strategy.py -q`

Expected: collection fails because `service_strategy` does not exist.

- [ ] **Step 3: Implement evidence inventory and explicit override validation**

Count configured Homepass annotations, FAT-area primitives, FAT BOITEs, IMM labels, building-boundary lines and service PBOs. Reject unknown override values with `ValueError`; preserve the override source in the returned report.

- [ ] **Step 4: Implement the orchestration boundary**

`homepass_fat_area` calls only `derive_homepass_service_imbs`; `terminal_pbo_building` calls only `derive_building_service_imbs`; `hybrid` calls both and de-duplicates on source HANDLE/formal CODE; `conservative` changes no formal features and returns evidence counts.

- [ ] **Step 5: Run strategy tests and verify GREEN**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_service_strategy.py project/tests/test_homepass_service_resolver.py project/tests/test_building_service_resolver.py -q`

Expected: all tests pass.

- [ ] **Step 6: Check this task's diff**

Run: `git diff --check -- project/cad2gis/service_strategy.py project/tests/test_service_strategy.py`

Expected: no whitespace errors.

---

### Task 5: Pipeline and drawing-scoped configuration integration

**Files:**
- Modify: `project/cad2gis/pipeline.py`
- Modify: `project/config/default_config.yaml`
- Modify: `project/config/semantic_profiles/gorontalo_dmph.yaml`
- Create: `project/tests/test_service_strategy_pipeline.py`
- Modify: `project/tests/test_delivery_regression_contract.py`

**Interfaces:**
- Pipeline stats add `telecom_delivery.service_relationships` and keep `added_immeubles`/`immeubles` backward-compatible.
- Default settings define evidence layer/type names but leave open closure false and CODE prefix empty.
- Gorontalo semantic profile explicitly sets:

```yaml
telecom_delivery:
  service_resolution_strategy: homepass_fat_area
  homepass_annotation_layers: ["Home Number"]
  homepass_area_layers: ["FAT AREA FDT 1"]
  homepass_service_boite_types: ["FAT"]
  homepass_area_boite_tolerance: 8.0
  homepass_allow_ordered_open_area_closure: true
  homepass_code_prefix: "IDN-GOR-BAT"
```

- [ ] **Step 1: Write a failing orchestration/pipeline-boundary test**

Construct a small `PipelineContext`-equivalent fixture or call `resolve_service_relationships` through the network-finalization boundary. Assert the selected strategy and resolver stats are stored while `drawing_profile` remains unchanged.

- [ ] **Step 2: Run the integration test and verify RED**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_service_strategy_pipeline.py -q`

Expected: failure because the pipeline does not yet call the orchestrator.

- [ ] **Step 3: Replace the unconditional building-resolver block with the strategy orchestrator**

Keep existing topology/FDT preparation order. Pass the unique root geometry when available, but do not require a drawing-specific project code merely to select a structurally supported strategy. Preserve the legacy `immeubles` stats as the selected resolver's result.

- [ ] **Step 4: Add safe defaults and Gorontalo-specific evidence settings**

Defaults must not authorize ordered closure or generate a CODE prefix. Only `gorontalo_dmph.yaml` authorizes the eleven open source polylines and the 8.0 m matching tolerance.

- [ ] **Step 5: Run focused pipeline and configuration tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_service_strategy_pipeline.py project/tests/test_delivery_regression_contract.py project/tests/test_building_service_resolver.py project/tests/test_network_postprocessor.py -q`

Expected: all tests pass.

- [ ] **Step 6: Check this task's diff**

Run: `git diff --check -- project/cad2gis/pipeline.py project/config/default_config.yaml project/config/semantic_profiles/gorontalo_dmph.yaml project/tests/test_service_strategy_pipeline.py project/tests/test_delivery_regression_contract.py`

Expected: no whitespace errors.

---

### Task 6: Locked-drawing regression, canonical delivery and documentation

**Files:**
- Modify: `project/config/delivery_regression_contract.json`
- Modify: `project/scripts/validate_current_deliveries.py`
- Modify: `project/docs/gis/indonesia/README.md`
- Modify: `project/docs/gis/indonesia/02_图层语义确认与映射建议.md`
- Modify: `project/docs/gis/indonesia/03_人工复核与开发交接清单.md`
- Modify: `project/docs/progress/ISSUES.md`
- Modify: `project/docs/progress/CHANGELOG.md`
- Regenerate: `project/data/output/final/Indonesia/**`
- Verify without semantic changes: `project/data/output/final/Morocco/**`

**Interfaces:**
- Indonesia regression contract changes IMB from 0 to 682 and total business features from 277 to 959 if no unrelated layer count changes.
- Validator checks 43 FAT service areas, 682 source-linked IMBs, unique area assignment, unique BOITE relation, 679 source-number-derived formal CODEs, three named-source records without invented CODE, and valid `BPE_CODE` references.
- Morocco contract remains 17 IMBs and 125 total features unless the existing dirty worktree already changed that verified baseline; any difference must be explained from fresh output rather than silently accepted.

- [ ] **Step 1: Add failing locked-drawing assertions before rebuilding**

Update validator/test expectations to the approved behavior and run them against the old Indonesia output.

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_delivery_regression_contract.py -q`

Expected: RED because the old canonical output still has IMB=0.

- [ ] **Step 2: Run the Indonesia template build with the drawing-specific semantic profile**

```powershell
project/.venv/Scripts/python.exe project/scripts/build_template_delivery.py `
  "project/data/cad_input/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg" `
  "project/data/output/final/Indonesia" `
  --profile indonesia `
  --semantic-profile "project/config/semantic_profiles/gorontalo_dmph.yaml" `
  --project-name Gorontalo_Indonesia
```

Expected: canonical GeoPackage, eight Shapefile families, QML/QMD, QGZ, review GPKG, reports and preview are regenerated in place.

- [ ] **Step 3: Inspect locked-drawing evidence metrics**

Verify from the generated report/GPKG:

```text
service_areas = 43
matched_homepasses = 682
unique_homepass_area_assignments = 682
unique_area_boite_assignments = 43
IMB = 682
```

Also confirm every `BPE_CODE` resolves to one of the 43 formal BOITE.CODE values and no IMB geometry was taken from `Base Map`.

- [ ] **Step 4: Update the regression contract and validator to the observed evidence-bounded result**

Do not change unrelated counts merely to make validation pass. If a count differs, inspect the generated report and code path first.

- [ ] **Step 5: Run focused delivery validation**

Run: `project/.venv/Scripts/python.exe project/scripts/validate_current_deliveries.py`

Expected: both canonical country packages pass, including Indonesia Homepass/FAT and Morocco building/PBO invariants.

- [ ] **Step 6: Run the full Python test suite**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests -q`

Expected: zero failures; any skipped tests are reported explicitly.

- [ ] **Step 7: Perform QGIS reload and visual checks**

Open/reload both portable QGZ projects using the existing QGIS validation path. Check dense Indonesia IMB rendering at overview and neighborhood scales, label collision behavior, FAT/BOITE visibility, and Morocco's 17 IMBs. Do not interpret online basemap delay as a local rendering failure.

- [ ] **Step 8: Update living documentation and issue status**

Replace the obsolete “IMB=0 / Home Number never creates business geometry” statement with the approved evidence contract. Record that area polygons are relationship evidence only, automatic results are not human ground truth, and three named premises have no invented official CODE.

- [ ] **Step 9: Run final diff and artifact checks**

Run:

```powershell
git diff --check -- project/cad2gis project/config project/tests project/scripts project/docs
project/.venv/Scripts/python.exe project/scripts/validate_current_deliveries.py
project/.venv/Scripts/python.exe -m pytest project/tests -q
```

Expected: no diff whitespace errors, both delivery validations pass, and the full suite has zero failures.
