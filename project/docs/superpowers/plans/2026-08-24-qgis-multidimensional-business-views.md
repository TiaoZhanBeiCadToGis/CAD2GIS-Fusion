# QGIS Multidimensional Business Views Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the flat technical legends with evidence-safe eight-layer business, network, capacity, and audit views while preserving every Morocco v25 object, geometry, and business fact.

**Architecture:** Keep semantic truth in `multidimensional_classification.yaml`, move all presentation decisions into a declarative QGIS legend catalog, and use one pure-Python renderer builder for portable QML/QGZ generation. PyQGIS project generation consumes the same catalog so portable and live-project styles cannot drift.

**Tech Stack:** Python 3.12, PyYAML, `xml.etree.ElementTree`, PyQGIS when available, pytest, GeoPandas/Pyogrio, GeoPackage/QML/QGZ.

**Spec:** `project/docs/superpowers/specs/2026-08-24-qgis-multidimensional-business-views-design.md`

**Execution status:** Completed in the shared workspace on 2026-08-24; v26 passed the delivery gates and full regression suite. Checkbox steps below preserve the original execution recipe.

## Global Constraints

- Only Morocco is in scope; Indonesia files and rules remain unchanged.
- Do not overwrite `project/data/output/final/Morocco` or the v25 candidate.
- Do not change object identity, geometry, CODE, topology, or source-backed business attributes.
- Do not infer `TYPE_CABLE` from `CAPACITE`.
- Do not fill `INFRASTRUCTURE.TYPE` merely because INF carries CABLE.
- PTECH and ZNRO may remain empty while their complete style catalogs exist.
- The eight official business layers remain SITE, BOITE, PTECH, IMB, CABLE, INFRASTRUCTURE, ZPM, and ZNRO.
- No new dependency or virtual environment is required.
- The shared worktree contains user changes; do not create broad commits or include unrelated files.

---

## File Structure

- Create `project/config/qgis/telecom_legend_catalog.yaml`: declarative eight-layer symbols, order, view definitions, exact capacity palette, and empty-category policy.
- Create `project/cad2gis/qgis_style_catalog.py`: catalog loader/validator and portable XML renderer builders with no PyQGIS dependency.
- Modify `project/scripts/prepare_morocco_qgis_delivery.py`: replace SITE/CABLE/INF/ZPM hard-coded rules and add PTECH/ZNRO catalog rules and named styles/view metadata.
- Modify `project/scripts/build_qgis_project.py`: consume the catalog for live PyQGIS styling while preserving BOITE footprint and point-layer geometry logic.
- Modify `project/scripts/validate_morocco_delivery.py`: assert role-first CABLE, exact capacities, simplified INF, visible ZPM, zero-feature catalogs, and relative eight-layer sources.
- Modify `project/tests/test_qgis_project_contract.py`: renderer unit and integration contracts.
- Modify `project/tests/test_validate_morocco_delivery.py`: delivery gate contracts.
- Modify `project/docs/standards/八图层多维分类与智能设计字段标准草案_20260823.md`: record the approved presentation architecture without changing the BOITE-specific draft.

---

### Task 1: Declare and Validate the Eight-Layer Legend Catalog

**Files:**
- Create: `project/config/qgis/telecom_legend_catalog.yaml`
- Create: `project/cad2gis/qgis_style_catalog.py`
- Test: `project/tests/test_qgis_project_contract.py`

**Interfaces:**
- Produces: `load_legend_catalog(path: Path | None = None) -> dict[str, object]`
- Produces: `validate_legend_catalog(catalog: Mapping[str, object]) -> None`
- Produces constants: `EXPECTED_LAYERS`, `CAPACITY_VALUES`, `CABLE_ROLES`
- Consumes: no QGIS runtime; only PyYAML and standard-library types.

- [ ] **Step 1: Write failing catalog contract tests**

Add tests that require all eight layers, both `business_network` and `capacity_audit` views, exact capacities `(1, 4, 8, 12, 16, 24, 48, 64, 72, 96, 144, 288)`, and static PTECH/ZNRO categories even with zero features:

```python
from cad2gis.qgis_style_catalog import load_legend_catalog, validate_legend_catalog


def test_legend_catalog_declares_all_layers_views_and_exact_capacities():
    catalog = load_legend_catalog()
    validate_legend_catalog(catalog)
    assert set(catalog["layers"]) == {
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    }
    assert set(catalog["views"]) == {"business_network", "capacity_audit"}
    assert tuple(catalog["layers"]["CABLE"]["capacities"]) == (
        1, 4, 8, 12, 16, 24, 48, 64, 72, 96, 144, 288,
    )
    assert len(catalog["layers"]["PTECH"]["categories"]) == 6
    assert len(catalog["layers"]["ZNRO"]["categories"]) == 3
```

- [ ] **Step 2: Run the focused test and verify RED**

Run from `project`:

```powershell
& '.venv\Scripts\python.exe' -m pytest tests/test_qgis_project_contract.py::test_legend_catalog_declares_all_layers_views_and_exact_capacities -q
```

Expected: import failure because `cad2gis.qgis_style_catalog` does not exist.

- [ ] **Step 3: Add the declarative catalog**

Declare:

- CABLE roles `TRANSPORT`, `DISTRIBUTION`, `RACCORDEMENT`, unknown with deep-blue/green/magenta/gray.
- Exact capacity palette and bounded widths.
- INF formal types plus `CONFIRMED_CARRIER_TYPE_PENDING` and unknown; no duplicated “Internal environment” legend entries.
- ZPM business area plus evidence border styles.
- PTECH APPUI/POTEAU, CHAMBRE, ANCRAGE FACADE, IMMEUBLE, AUTRE, INCONNU.
- ZNRO service area, candidate, unresolved categories.
- Existing SITE/BOITE/IMB presentation declarations without changing their approved meanings.

- [ ] **Step 4: Implement strict loading and validation**

Implement catalog loading relative to the package repository root. Validation raises `ValueError` for missing layers/views, duplicate capacity values, missing unknown fallbacks, unsupported colors, or missing PTECH/ZNRO zero-feature categories.

- [ ] **Step 5: Run the catalog tests and verify GREEN**

Run:

```powershell
& '.venv\Scripts\python.exe' -m pytest tests/test_qgis_project_contract.py -q
```

Expected: catalog tests pass; existing hard-coded renderer tests may still fail only after they are updated in later tasks.

---

### Task 2: Build Portable Business and Capacity Renderers

**Files:**
- Modify: `project/cad2gis/qgis_style_catalog.py`
- Modify: `project/scripts/prepare_morocco_qgis_delivery.py`
- Test: `project/tests/test_qgis_project_contract.py`

**Interfaces:**
- Consumes: `load_legend_catalog()` from Task 1.
- Produces: `build_portable_renderer(layer: str, view: str, source_renderer: ET.Element) -> ET.Element`
- Produces: `renderer_rule_labels(renderer: ET.Element) -> list[str]` for validation/tests.
- Preserves: `_patch_boite_multidimensional_renderer()` behavior for the approved BOITE view.

- [ ] **Step 1: Replace old expected labels with failing business-view tests**

Require CABLE top-level role groups, exact capacity child labels, no range labels, simplified INF, visible ZPM identity, and static PTECH/ZNRO rules:

```python
def test_portable_business_renderers_use_role_first_exact_capacity_and_zero_feature_catalogs():
    cable = build_renderer("CABLE", "business_network")
    labels = renderer_rule_labels(cable)
    assert {"Transport", "Distribution", "Raccordement", "Unknown cable role"} <= set(labels)
    assert {"144 FO", "48 FO"} <= set(labels)
    assert not any(token in " ".join(labels).lower() for token in ("high capacity", "medium capacity", "access capacity"))

    infra = build_renderer("INFRASTRUCTURE", "business_network")
    infra_labels = renderer_rule_labels(infra)
    assert "Confirmed carrier — installation type pending" in infra_labels
    assert not any(label.startswith("Internal ") for label in infra_labels)

    assert "ZPM / PM service area" in renderer_rule_labels(build_renderer("ZPM", "business_network"))
    assert "Chambre" in renderer_rule_labels(build_renderer("PTECH", "business_network"))
    assert "ZNRO / NRO service area" in renderer_rule_labels(build_renderer("ZNRO", "business_network"))
```

- [ ] **Step 2: Run and verify RED**

Run:

```powershell
& '.venv\Scripts\python.exe' -m pytest tests/test_qgis_project_contract.py -q
```

Expected: failures showing old `Transport / high capacity`, duplicated INF categories, and missing PTECH/ZNRO rule renderers.

- [ ] **Step 3: Implement role-first nested CABLE renderer**

Generate parent rules for `TYPE_CABLE`, child rules for exact `CAPACITE`, plus an “Other capacity” child that preserves and displays directory-external values. Use role colors and capacity widths in `business_network`; never compute a role from capacity.

- [ ] **Step 4: Implement capacity-audit CABLE renderer**

Generate exact-capacity top-level rules using the frozen palette. Use the role only as secondary line style/filter detail. The renderer must include a visible unknown-capacity fallback and contain no interval filters such as `>=72`.

- [ ] **Step 5: Implement INF, ZPM, PTECH, and ZNRO renderers**

- INF: formal TYPE categories; confirmed carrier fallback when TYPE is null and `FACILITY_ROLE='CARRIER'`; visible blue-gray wide translucent line; unknown last.
- ZPM: one business-area identity with blue 15%–20% fill, 1.2–1.5 outline, and status-driven border styles.
- PTECH: six static point categories even for empty data.
- ZNRO: three static polygon categories even for empty data.

- [ ] **Step 6: Route portable delivery generation through the catalog**

Replace `_patch_layer_multidimensional_renderer()` hard-coded SITE/CABLE/INF/ZPM construction with a compatibility wrapper calling `build_portable_renderer`. Add PTECH and ZNRO to the catalog-driven list. Keep BOITE footprint reconstruction and relative GPKG paths intact.

- [ ] **Step 7: Run renderer tests and verify GREEN**

Run:

```powershell
& '.venv\Scripts\python.exe' -m pytest tests/test_qgis_project_contract.py -q
```

Expected: all renderer contracts pass.

---

### Task 3: Make Live PyQGIS Generation Consume the Same Catalog

**Files:**
- Modify: `project/scripts/build_qgis_project.py`
- Modify: `project/cad2gis/qgis_style_catalog.py`
- Test: `project/tests/test_qgis_project_contract.py`

**Interfaces:**
- Consumes: normalized catalog entries from `load_legend_catalog()`.
- Produces: `catalog_style_spec(layer: str, view: str) -> dict[str, object]` suitable for PyQGIS symbol creation.
- Preserves: BOITE footprint geometry generator; SITE/IMB point geometries; layer ordering and basemaps.

- [ ] **Step 1: Add failing source-contract tests**

Require `build_qgis_project.py` to import the catalog module, eliminate capacity range labels/threshold classification, keep exact `CAPACITE`, and retain BOITE/point invariants.

- [ ] **Step 2: Run and verify RED**

Run:

```powershell
& '.venv\Scripts\python.exe' -m pytest tests/test_qgis_project_contract.py -q
```

Expected: failure because live project styling still embeds range expressions and local colors.

- [ ] **Step 3: Replace duplicated style constants with catalog reads**

Build PyQGIS categorized/rule-based symbols from normalized catalog values. Preserve `_mixed_boite_style()` until BOITE can be migrated without changing its accepted appearance; its colors may be read from the catalog while its footprint geometry generator remains local.

- [ ] **Step 4: Add named-view metadata without duplicating layers**

Create `Business / Network View` as default and `Capacity / Audit View` as an alternate named style or map theme over the same business layer IDs. If the available PyQGIS API cannot serialize multiple named styles reliably, store both QML files and register the default business view; report the alternate QML path instead of silently duplicating a CABLE layer.

- [ ] **Step 5: Run contract tests and syntax compilation**

Run:

```powershell
& '.venv\Scripts\python.exe' -m pytest tests/test_qgis_project_contract.py -q
& '.venv\Scripts\python.exe' -m py_compile cad2gis/qgis_style_catalog.py scripts/build_qgis_project.py scripts/prepare_morocco_qgis_delivery.py
```

Expected: all pass with no syntax errors.

---

### Task 4: Extend Delivery Gates for Business Views

**Files:**
- Modify: `project/scripts/validate_morocco_delivery.py`
- Modify: `project/tests/test_validate_morocco_delivery.py`

**Interfaces:**
- Consumes: QGZ XML and the legend catalog.
- Produces: `validate_qgz_business_views(xml: str) -> dict[str, bool]` merged into `validate_qgz_contract()`.

- [ ] **Step 1: Write failing delivery-gate tests**

Require:

```python
assert checks["qgz_cable_role_first"]
assert checks["qgz_cable_exact_capacity"]
assert checks["qgz_no_capacity_buckets"]
assert checks["qgz_infrastructure_business_categories"]
assert checks["qgz_zpm_visible_business_area"]
assert checks["qgz_empty_layer_style_catalogs"]
```

The negative fixture must fail when `Transport / high capacity`, `Internal underground environment`, or absolute datasource paths appear.

- [ ] **Step 2: Run and verify RED**

Run:

```powershell
& '.venv\Scripts\python.exe' -m pytest tests/test_validate_morocco_delivery.py -q
```

Expected: missing business-view checks or old marker failures.

- [ ] **Step 3: Implement catalog-aware validation**

Parse QGZ XML labels/filters/symbol properties. Check exact capacities, role filters, absence of bucket labels, simplified INF, visible ZPM opacity/outline, PTECH/ZNRO static labels, eight relative GPKG data sources, and the absence of `Asset ID` aliases.

- [ ] **Step 4: Preserve data-fact gates**

Keep all existing SITE, BOITE, IMB, CABLE, INF, ZPM, PTECH, and ZNRO semantic checks. Add explicit AGA assertions that role/capacity combinations remain `TRANSPORT/144=7` and `DISTRIBUTION/48=18` only in the fixed regression delivery validator, not as a universal classifier rule.

- [ ] **Step 5: Run validator tests and verify GREEN**

Run:

```powershell
& '.venv\Scripts\python.exe' -m pytest tests/test_validate_morocco_delivery.py -q
```

Expected: all tests pass.

---

### Task 5: Generate and Compare the Isolated Morocco Candidate

**Files:**
- Generate: `project/data/output/regression/morocco_full_20260824_business_views_v26/`
- Modify: `project/docs/standards/八图层多维分类与智能设计字段标准草案_20260823.md`

**Interfaces:**
- Consumes: unchanged v25 GeoPackage as business data unless the existing delivery command requires a deterministic rebuild.
- Produces: v26 GPKG, eight Shape families, QML/QMD, business QGZ, capacity/audit style or view, and validation JSON.

- [ ] **Step 1: Update the standard’s implementation status**

Record the approved distinction between business primary classification, secondary visual dimensions, and audit evidence. Add the Golden cross-tab conclusion: capacity is correlated with role but never a deterministic role rule.

- [ ] **Step 2: Build v26 in an isolated directory**

Use the existing deterministic Morocco pipeline and frozen code manifest, changing only the output directory to `morocco_full_20260824_business_views_v26`. Then run `prepare_morocco_qgis_delivery.py` with the v26 Shape directory and GPKG.

- [ ] **Step 3: Validate v26**

Run `validate_morocco_delivery.py` against the v26 GPKG and QGZ and write `validation.json` inside the v26 root. Require every check to pass.

- [ ] **Step 4: Compare v25 and v26 data identity**

For each of the eight layers, compare:

- feature count;
- sorted HANDLE and CODE identity sets where present;
- geometry WKB hashes;
- CABLE `TYPE_CABLE`/`CAPACITE` pairs;
- INF `TYPE`/`FACILITY_ROLE` pairs.

Require exact equality. Any business-data difference stops the task and is reported rather than accepted as a style side effect.

- [ ] **Step 5: Inspect generated XML artifacts**

Confirm QGZ contains eight relative GPKG sources, role-first exact-capacity labels, capacity-view metadata/style, simplified INF labels, visible ZPM symbols, and PTECH/ZNRO zero-feature catalogs.

---

### Task 6: Final Regression and Handoff

**Files:**
- Test: all files under `project/tests/`
- Report: v26 `validation.json` and final task response

**Interfaces:**
- Consumes: all previous tasks.
- Produces: evidence-backed delivery status and unresolved-risk list.

- [ ] **Step 1: Run focused tests**

```powershell
& '.venv\Scripts\python.exe' -m pytest tests/test_qgis_project_contract.py tests/test_validate_morocco_delivery.py -q --basetemp 'data/output/_tmp/pytest_business_views_v26_focused'
```

Expected: all focused tests pass.

- [ ] **Step 2: Run full tests**

```powershell
& '.venv\Scripts\python.exe' -m pytest -q --basetemp 'data/output/_tmp/pytest_business_views_v26_full'
```

Expected: all tests pass; existing dependency deprecation and synthetic no-CRS warnings may remain but no failures are allowed.

- [ ] **Step 3: Report exact commands and artifacts**

Report the pipeline, QGZ generation, validation, comparison, focused-test, and full-test commands with exit codes and counts. Link the QGZ, GPKG, capacity/audit style or view, validation JSON, catalog, design spec, and this plan.

- [ ] **Step 4: Report unresolved risks without claiming visual verification**

State that live QGIS/PyQGIS reload and human visual review remain required if unavailable in the execution environment. Preserve the ZPM HANDLE traceability issue and deferred IMB/BOITE basemap-position issue. Do not replace `final/Morocco` until GIS review approves v26.
