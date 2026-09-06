# Indonesia CABLE Topology and CODE Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把印尼 Gorontalo 图纸中的历史 CABLE 图例线剔出业务数据，将 Sling Wire 归入 INFRASTRUCTURE，并依据两个已确认 FDT 根、真实光缆几何和下游设备 CODE，生成可追溯的 CABLE 端点、角色、CODE 与 NOM。

**Architecture:** 保持现有通用流水线，不创建 `indonesia_*` 一次性分支。图纸特例只写入 `gorontalo_dmph.yaml`；通用实现分为“配置驱动的类别覆盖”“图例区业务门禁”“多根光缆组装与定向”“项目字段回填”四层。摩洛哥继续走现有单根 `rooted_delivery`，印尼走新 `cable_delivery.strategy=multi_root_downstream_code`，两条路径互不改号。

**Tech Stack:** Python 3.12、Shapely、GeoPandas/Fiona、PyYAML、pytest、QGIS Python/QML/QGZ、PowerShell、Git。

**Spec:** `project/docs/gis/indonesia/05_CABLE拓扑定向与CODE生成实施方案.md`

## Global Constraints

- 不得依据容量、颜色、线宽、长度或 HANDLE 猜测 CABLE 角色和 CODE。
- `4B64`、`4B65`、`4B67` 仅作为真实图纸回归锚点；生产规则必须依据空间分区和图例证据排除对象，禁止硬编码 HANDLE。
- 仅处理 `gorontalo_dmph.yaml` 明确授权的 Sling Wire 类别覆盖和多根编号策略；默认配置不能带国家、项目或图纸事实。
- 两个根绑定必须分别为 `DMPH-1.010 ↔ FDT-01`、`DMPH-2.011 ↔ FDT-02`，不得跨根合并或连续编号。
- CABLE 角色只允许 `TRANSPORT`、`DISTRIBUTION`、`RACCORDEMENT`；没有真实末端入户光缆时不得制造 `RACCORDEMENT`。
- `ORIGINE`、`EXTREMITE`、`TYPE_CABLE` 等必须保留并直接显示标准字段名；正式 QML/QGZ 不得再保存 `From Asset`、`To Asset`、`Cable Role` 等非空字段 alias。
- 现有 Morocco 正式成果及 `CDI-AGA-ALB-TR2-0001…0025` 编号保持不变。
- 当前工作树已有未提交 QGIS 图例层级改动：`project/cad2gis/qgis_style_catalog.py`、`project/scripts/build_qgis_project.py`、`project/tests/test_qgis_style_catalog.py`。执行时先审阅并续接，禁止覆盖或丢弃。
- 每次 pytest 使用仓库内临时目录，避免 Windows 用户临时目录权限问题：`--basetemp project/data/output/_tmp/pytest_<task>`。
- 任何正式 `final` 覆盖前先构建到 `project/data/output/_tmp/` 并验证；正式旧版先归档，QGIS 占用文件时不得强制覆盖。

---

## Task 1: Lock the drawing-scoped configuration contract

**Files:**

- Modify: `project/config/semantic_profiles/gorontalo_dmph.yaml`
- Modify: `project/tests/test_config_overlays.py`
- Test: `project/tests/test_config_overlays.py`

- [ ] **Step 1: Add a failing profile-contract test**

Add assertions to `test_gorontalo_profile_enables_validated_homepass_area_contract`:

```python
class_override = delivery["class_overrides"]["SLING_WIRE"]
assert class_override == {
    "from_layer": "CABLE",
    "target_layer": "INFRASTRUCTURE",
    "target_standard_code": "4204011",
    "target_type": "AERIEN",
    "topology_role": "PHYSICAL_SUPPORT",
}

cable_delivery = delivery["cable_delivery"]
assert cable_delivery["strategy"] == "multi_root_downstream_code"
assert cable_delivery["project_code"] == "IDN-GOR"
assert cable_delivery["root_bindings"] == {
    "DMPH-1.010": "FDT-01",
    "DMPH-2.011": "FDT-02",
}
assert cable_delivery["role_prefixes"] == {
    "TRANSPORT": "CTR",
    "DISTRIBUTION": "CDI",
    "RACCORDEMENT": "CDR",
}
```

- [ ] **Step 2: Run the focused test and confirm RED**

Run:

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_config_overlays.py -q `
  --basetemp project/data/output/_tmp/pytest_cable_config
```

Expected: failure because the approved keys are absent.

- [ ] **Step 3: Add only drawing-scoped evidence to the Gorontalo overlay**

Append under `telecom_delivery`:

```yaml
  class_overrides:
    SLING_WIRE:
      from_layer: CABLE
      target_layer: INFRASTRUCTURE
      target_standard_code: "4204011"
      target_type: AERIEN
      topology_role: PHYSICAL_SUPPORT
  cable_delivery:
    strategy: multi_root_downstream_code
    project_code: IDN-GOR
    root_bindings:
      DMPH-1.010: FDT-01
      DMPH-2.011: FDT-02
    role_prefixes:
      TRANSPORT: CTR
      DISTRIBUTION: CDI
      RACCORDEMENT: CDR
```

Do not add these keys to `default_config.yaml` except neutral empty defaults if configuration loading requires them.

- [ ] **Step 4: Run the test and confirm GREEN**

Run the same pytest command. Expected: all tests pass.

- [ ] **Step 5: Commit the configuration contract**

```powershell
$env:GIT_CONFIG_GLOBAL='NUL'
$env:GIT_CONFIG_NOSYSTEM='1'
git add project/config/semantic_profiles/gorontalo_dmph.yaml project/tests/test_config_overlays.py
git commit -m "test: lock Gorontalo cable delivery profile"
```

---

## Task 2: Implement profile-driven Sling Wire reclassification

**Files:**

- Create: `project/cad2gis/delivery_overrides.py`
- Create: `project/tests/test_delivery_overrides.py`
- Modify: `project/cad2gis/pipeline.py`
- Modify: `project/tests/test_layer5c_topology.py`
- Modify: `project/scripts/validate_current_deliveries.py`

- [ ] **Step 1: Add failing unit tests for category override**

Create tests for this public interface:

```python
def apply_delivery_class_overrides(
    features: list[GISFeature],
    overrides: Mapping[str, Mapping[str, Any]],
) -> dict[str, int]:
    """Apply only explicitly configured semantic-class overrides in place."""
    raise NotImplementedError("implemented in Step 3")
```

Required assertions:

```python
assert sling.standard_code == "4204011"
assert sling.layer == "INFRASTRUCTURE"
assert sling.feature_type == "INFRASTRUCTURE"
assert sling.fixed_props["TYPE"] == "AERIEN"
assert sling.fixed_props["SOURCE_SUBTYPE"] == "SLING_WIRE"
assert sling.fixed_props["TOPOLOGY_ROLE"] == "PHYSICAL_SUPPORT"
assert "TYPE_CABLE" not in sling.fixed_props
assert "CAPACITE" not in sling.fixed_props
assert "NB_FIBRE_U" not in sling.fixed_props
assert "NB_FIBRE_D" not in sling.fixed_props
assert "ORIGINE" not in sling.fixed_props
assert "EXTREMITE" not in sling.fixed_props
assert ordinary_optical.standard_code == "4203011"
```

Also test that an empty override mapping is a no-op and that source layer/HANDLE/provenance are preserved.

- [ ] **Step 2: Run the new tests and confirm RED**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_delivery_overrides.py -q `
  --basetemp project/data/output/_tmp/pytest_delivery_overrides
```

Expected: import failure because the module does not exist.

- [ ] **Step 3: Implement the minimal generic override**

Use a semantic key derived from `TYPE_CABLE`, `SOURCE_SUBTYPE`, `FACILITY_SUBTYPE`, or source mapping evidence. Do not inspect country, filename, project code, HANDLE, color, or coordinates.

The implementation must:

```python
props.setdefault("ORIGINAL_STANDARD_CODE", str(feature.standard_code))
props.setdefault("ORIGINAL_BUSINESS_LAYER", feature.layer)
props.setdefault("SOURCE_SUBTYPE", semantic_key)
feature.standard_code = rule["target_standard_code"]
feature.layer = rule["target_layer"]
feature.feature_type = rule["target_layer"]
props["TYPE"] = rule["target_type"]
props["TOPOLOGY_ROLE"] = rule["topology_role"]
props["CLASSIFICATION_SOURCE"] = "SEMANTIC_PROFILE_CLASS_OVERRIDE"
```

Remove CABLE-only formal fields, while preserving source evidence in explicitly named provenance fields. Return counts by semantic key and target layer.

- [ ] **Step 4: Integrate before business-layer cleanup**

In `CAD2GISPipeline._stage3f_network_finalize`, call the helper after identifier/tree normalization and before `clean_business_features`:

```python
override_stats = apply_delivery_class_overrides(
    ctx.gis_features,
    settings.get("class_overrides", {}) or {},
)
ctx.stats["delivery_class_overrides"] = override_stats
```

- [ ] **Step 5: Add a topology regression for non-optical CABLE**

In `test_layer5c_topology.py`, add a case where a legacy CABLE still has `TYPE_CABLE=SLING_WIRE` and touches coded BOITE/IMB. Assert no `ORIGINE` or `EXTREMITE` is assigned.

Update `link_endpoints_to_devices` to skip CABLE records when either:

```python
TOPOLOGY_ROLE in {"NON_ROUTING_SUPPORT", "NON_OPTICAL_SUPPORT", "NON_OPTICAL_ROUTE"}
```

or:

```python
TYPE_CABLE in {"SLING_WIRE", "DROP_DUCT", "FEEDER_CABLE_ROUTE"}
```

Keep INFRASTRUCTURE endpoint linking restricted to uniquely resolved PTECH endpoints.

- [ ] **Step 6: Update delivery validation to the new layer contract**

Replace the old assertion that searches non-optical types inside CABLE with assertions that:

- CABLE contains none of the three non-optical source types;
- Gorontalo INFRASTRUCTURE contains 25 `SOURCE_SUBTYPE=SLING_WIRE` records;
- Sling Wire has `TYPE=AERIEN`, no fibre capacity/usage, and no BOITE/IMB endpoint references;
- a unique formal PTECH endpoint may be retained, but unresolved endpoints remain NULL.

- [ ] **Step 7: Run focused tests**

```powershell
project/.venv/Scripts/python.exe -m pytest `
  project/tests/test_delivery_overrides.py `
  project/tests/test_layer5c_topology.py -q `
  --basetemp project/data/output/_tmp/pytest_delivery_overrides_green
```

Expected: all pass.

- [ ] **Step 8: Commit the class override and endpoint guard**

```powershell
git add project/cad2gis/delivery_overrides.py project/cad2gis/pipeline.py `
  project/tests/test_delivery_overrides.py project/tests/test_layer5c_topology.py `
  project/scripts/validate_current_deliveries.py
git commit -m "feat: classify Sling Wire as infrastructure"
```

---

## Task 3: Enforce a spatial legend-to-business gate

**Files:**

- Modify: `project/cad2gis/network_postprocessor.py`
- Modify: `project/cad2gis/pipeline.py`
- Modify: `project/tests/test_network_postprocessor.py`
- Modify: `project/tests/test_spatial_zone.py`

- [ ] **Step 1: Add failing tests based on spatial role, not HANDLE**

Create three synthetic short optical samples with arbitrary handles, valid capacity labels, and `spatial_role=LEGEND`, plus one physical optical route with `spatial_role=PHYSICAL`.

Expected result after the business gate:

```python
assert [feature.handle for feature in kept] == ["PHYSICAL-ROUTE"]
assert {feature.handle for feature in rejected} == {"X1", "X2", "X3"}
assert all(item.fixed_props["REVIEW_REASON"] == "NON_PHYSICAL_DRAWING_REGION" for item in rejected)
```

Also assert a physical feature is not rejected merely because its length/capacity equals a legend sample.

- [ ] **Step 2: Run the focused tests and confirm RED**

```powershell
project/.venv/Scripts/python.exe -m pytest `
  project/tests/test_network_postprocessor.py `
  project/tests/test_spatial_zone.py -q `
  --basetemp project/data/output/_tmp/pytest_spatial_gate
```

Expected: failure because `clean_business_features` currently checks only standard code and relation role.

- [ ] **Step 3: Extend the business cleanup interface**

Change the function to retain rejected evidence:

```python
def clean_business_features(
    features: Iterable[GISFeature],
    *,
    review_features: Optional[List[GISFeature]] = None,
) -> List[GISFeature]:
    """Keep physical eight-layer assets and preserve rejected evidence."""
    raise NotImplementedError("implemented in Step 3")
```

Reject business candidates whose provenance carries a non-physical drawing role such as `LEGEND`, `MATERIAL_TABLE`, `TITLE_BLOCK`, or `SCHEMATIC`, unless an explicit upstream evidence rule has already promoted the object and recorded that rule. Copy rejected features to review with source HANDLE, source geometry and `REVIEW_REASON=NON_PHYSICAL_DRAWING_REGION`.

- [ ] **Step 4: Pass the review layer from the pipeline**

```python
ctx.gis_features = clean_business_features(
    ctx.gis_features,
    review_features=ctx.review_features,
)
```

Add stats for rejected counts and drawing roles. Do not hardcode `4B64/4B65/4B67`.

- [ ] **Step 5: Run focused tests and confirm GREEN**

Run the same focused pytest command. Expected: all pass.

- [ ] **Step 6: Commit the spatial gate**

```powershell
git add project/cad2gis/network_postprocessor.py project/cad2gis/pipeline.py `
  project/tests/test_network_postprocessor.py project/tests/test_spatial_zone.py
git commit -m "fix: exclude legend geometry from business delivery"
```

---

## Task 4: Assemble physical optical fragments into device-to-device assets

**Files:**

- Create: `project/cad2gis/multi_root_cable_delivery.py`
- Create: `project/tests/test_multi_root_cable_delivery.py`
- Modify: `project/cad2gis/pipeline.py`

- [ ] **Step 1: Define the assembly API and add failing tests**

Public interface:

```python
def assemble_optical_device_links(
    features: List[GISFeature],
    *,
    contact_tolerance: float,
    review_features: Optional[List[GISFeature]] = None,
) -> Dict[str, Any]:
    """Replace physical optical fragments with evidence-backed device links."""
```

Cover these cases:

1. two contiguous fragments between one SITE and one BOITE merge into one CABLE;
2. contributing handles and source WKT are preserved deterministically;
3. a BOITE in the middle nodes the route into two device-to-device CABLE assets;
4. an unresolved bare branch junction is placed in review and not silently converted to a device;
5. parallel paths with identical endpoint devices but no source distinction remain review candidates;
6. fragments from different topology roots/frameworks never merge;
7. Sling Wire and legend-role records are ignored;
8. capacity values are preserved only when all merged fragments agree; conflict becomes review evidence.

Example assertions:

```python
assert assembled.fixed_props["SOURCE_CABLE_HANDLES"] == '["A", "B"]'
assert assembled.fixed_props["ASSEMBLY_RULE_ID"] == "DEVICE_TO_DEVICE_PATH_V1"
assert assembled.fixed_props["ORIGINE_HANDLE"] == root.handle
assert assembled.fixed_props["EXTREMITE_HANDLE"] == fat.handle
assert assembled.geometry.coords[0] == root.geometry.coords[0]
```

- [ ] **Step 2: Run the new tests and confirm RED**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_multi_root_cable_delivery.py -q `
  --basetemp project/data/output/_tmp/pytest_cable_assembly
```

- [ ] **Step 3: Implement evidence-bounded graph assembly**

Implementation rules:

- select only optical CABLE via a shared `is_optical_cable` predicate;
- use source endpoints plus uniquely contacting SITE/BOITE/IMB points as graph nodes;
- use `SOURCE_HANDLE`, topology root/framework IDs, source geometry order and stable geometry keys for deterministic traversal;
- merge only degree-2 non-device transit nodes;
- split at every uniquely contacting formal device;
- preserve `SOURCE_CABLE_HANDLES`, `SOURCE_CABLE_WKTS`, source layers and capacity provenance;
- do not assign role or CODE in this step;
- do not create a synthetic device at a geometric junction;
- send ambiguous components to review without discarding source geometry.

Extract the optical predicate from `rooted_network_delivery.py` into a neutral shared helper if reuse avoids duplicate rule sets; keep the old rooted finalizer behavior unchanged.

- [ ] **Step 4: Integrate assembly in `_stage3f_network_finalize`**

Run it after FDT promotion/root-port convergence and after legend/class cleanup, but before generic topology linking and final project fields. Gate it only by:

```python
cable_delivery.get("strategy") == "multi_root_downstream_code"
```

Store the report at `ctx.stats["multi_root_cable_assembly"]`.

- [ ] **Step 5: Run focused and adjacent topology tests**

```powershell
project/.venv/Scripts/python.exe -m pytest `
  project/tests/test_multi_root_cable_delivery.py `
  project/tests/test_rooted_network_delivery.py `
  project/tests/test_network_postprocessor.py -q `
  --basetemp project/data/output/_tmp/pytest_cable_assembly_green
```

Expected: all pass; old Morocco rooted tests retain exact expected numbering and roles.

- [ ] **Step 6: Commit the assembler**

```powershell
git add project/cad2gis/multi_root_cable_delivery.py `
  project/tests/test_multi_root_cable_delivery.py project/cad2gis/pipeline.py `
  project/cad2gis/rooted_network_delivery.py
git commit -m "feat: assemble optical CAD fragments into cable assets"
```

---

## Task 5: Orient each root tree and derive standard roles and CODE values

**Files:**

- Modify: `project/cad2gis/multi_root_cable_delivery.py`
- Modify: `project/tests/test_multi_root_cable_delivery.py`
- Modify: `project/cad2gis/project_profile.py`
- Modify: `project/tests/test_project_profile.py`

- [ ] **Step 1: Add failing role and CODE tests**

Public interface:

```python
def finalize_multi_root_cable_fields(
    features: List[GISFeature],
    config: Mapping[str, Any],
) -> Dict[str, Any]:
    """Orient and name accepted optical assets from configured roots."""
    raise NotImplementedError("implemented in Step 3")
```

Required cases:

- two configured roots are found by explicit `root_bindings` and traversed independently;
- direction is root-to-leaf even when source geometry is reversed;
- `SITE(FDT) → BOITE(FAT)` becomes `DISTRIBUTION`;
- `BOITE → BOITE` remains `DISTRIBUTION`;
- `BOITE → IMB` becomes `RACCORDEMENT` only when that physical optical asset exists;
- `NRO/OLT SITE → FDT SITE` becomes `TRANSPORT` only with a real asset;
- a downstream device `CODE=IDN-GOR-DMPH-1.010.A01` produces `CDI-IDN-GOR-DMPH-1.010.A01` without duplicating `IDN-GOR`;
- a downstream `CODE=BAT-000000417` produces `CDR-IDN-GOR-BAT-000000417`;
- existing explicit source CABLE CODE wins;
- missing/ambiguous downstream CODE yields review status, not a fabricated sequence;
- parallel incoming CABLE assets to the same downstream device yield review unless source evidence distinguishes them;
- `NOM` is copied from confirmed `CODE` only if NOM is empty;
- dots pass `CODE_VALUE_RE`;
- display order is deterministic by role, root, depth, branch, downstream natural order, stable key.

- [ ] **Step 2: Run tests and confirm RED**

```powershell
project/.venv/Scripts/python.exe -m pytest `
  project/tests/test_multi_root_cable_delivery.py `
  project/tests/test_project_profile.py -q `
  --basetemp project/data/output/_tmp/pytest_cable_code
```

- [ ] **Step 3: Implement orientation and code derivation**

Use this derivation rule:

```python
def _derived_code(prefix: str, project_code: str, downstream_code: str) -> str:
    if downstream_code == project_code or downstream_code.startswith(project_code + "-"):
        return f"{prefix}-{downstream_code}"
    return f"{prefix}-{project_code}-{downstream_code}"
```

For every accepted CABLE write:

```python
props["ORIGINE"] = upstream_code
props["EXTREMITE"] = downstream_code
props["TYPE_CABLE"] = role
props["CODE"] = derived_or_source_code
props["CODE_SOURCE"] = "DOWNSTREAM_TOPOLOGY_V1"  # unless source CODE wins
props["CODE_STATUS"] = "CONFIRMED"
props["REF_PM"] = root_tree_code
props["NOM"] = props.get("NOM") or props["CODE"]
feature.instance_id = props["CODE"]
```

Record `ROOT_BINDING`, `TREE_DEPTH`, `BRANCH_ORDER`, `DISPLAY_ORDER`, and evidence source. Never write `From Asset`, `To Asset`, or `Cable Role` as physical fields.

- [ ] **Step 4: Integrate with project-profile precedence**

Extend `apply_project_profile` with a neutral optional argument:

```python
cable_delivery_config: Optional[Dict[str, Any]] = None
```

Call `finalize_multi_root_cable_fields` before generic CODE reservation/assignment so confirmed topology-derived codes become reserved existing codes. Keep the existing `rooted_delivery_config` path byte-for-byte behavior-compatible.

Update `_stage4b_project_field_fill` to pass `settings.get("cable_delivery", {})`.

- [ ] **Step 5: Run focused tests and confirm GREEN**

Run the same test command. Expected: all pass.

- [ ] **Step 6: Run Morocco protection tests explicitly**

```powershell
project/.venv/Scripts/python.exe -m pytest `
  project/tests/test_rooted_network_delivery.py `
  project/tests/test_project_profile.py -q `
  --basetemp project/data/output/_tmp/pytest_morocco_code_guard
```

Expected: all old rooted delivery assertions pass unchanged.

- [ ] **Step 7: Commit role/CODE finalization**

```powershell
git add project/cad2gis/multi_root_cable_delivery.py `
  project/tests/test_multi_root_cable_delivery.py `
  project/cad2gis/project_profile.py project/tests/test_project_profile.py `
  project/cad2gis/pipeline.py
git commit -m "feat: derive multi-root cable roles and codes"
```

---

## Task 6: Lock the real Gorontalo regression contract

**Files:**

- Modify: `project/tests/test_delivery_regression_contract.py`
- Modify: `project/scripts/validate_current_deliveries.py`
- Modify: `project/config/delivery_regression_contract.json`
- Test: `project/tests/test_delivery_regression_contract.py`

- [ ] **Step 1: Add failing evidence invariants before changing canonical output**

Add contract checks for:

```text
Indonesia CABLE legend samples = 0 in formal CABLE
Indonesia CABLE non-optical source types = 0
Indonesia INFRASTRUCTURE Sling Wire = 25
Indonesia CABLE CODE non-null = all accepted physical optical cable assets
Indonesia CABLE ORIGINE/EXTREMITE non-null = all accepted assets
Indonesia CABLE roles = evidence-observed subset of TRANSPORT/DISTRIBUTION/RACCORDEMENT
Indonesia root bindings = exactly DMPH-1.010/FDT-01 and DMPH-2.011/FDT-02
Morocco CABLE CODE set = unchanged frozen set
```

Do not freeze an Indonesian final CABLE asset count until the new assembler has run and its review rejects have been inspected. Do not force the old count 44 or the pre-assembly estimate 16.

- [ ] **Step 2: Run against current canonical output and confirm RED**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_delivery_regression_contract.py -q `
  --basetemp project/data/output/_tmp/pytest_delivery_contract_red
```

Expected: the old final still contains 25 Sling Wire and three legend samples in CABLE, so the new assertions fail.

- [ ] **Step 3: Extend the validator without laundering unknown fields**

Assert used/available fibres remain NULL unless independently evidenced. Continue allowing NULL for manufacturer, product, fibre type, diameter, status, owner, manager, authoritative zones and CRS. Validation must reject fields populated merely from CODE, capacity, geometry length or nearby labels.

- [ ] **Step 4: Commit the RED contract separately**

```powershell
git add project/tests/test_delivery_regression_contract.py `
  project/scripts/validate_current_deliveries.py `
  project/config/delivery_regression_contract.json
git commit -m "test: define Indonesia cable delivery invariants"
```

It is acceptable for this checkpoint to be RED only if the next task immediately rebuilds and updates observed counts. If repository policy forbids a red commit, keep the changes unstaged until Task 8 and commit them together after GREEN.

---

## Task 7: Present CABLE by role with observed subcategories in QGIS

**Files:**

- Modify carefully: `project/cad2gis/qgis_style_catalog.py`
- Modify carefully: `project/scripts/build_qgis_project.py`
- Modify carefully: `project/tests/test_qgis_style_catalog.py`
- Modify: `project/tests/test_delivery_regression_contract.py`

- [ ] **Step 1: Review the existing uncommitted QGIS hierarchy changes**

Before editing, inspect:

```powershell
$env:GIT_CONFIG_GLOBAL='NUL'
$env:GIT_CONFIG_NOSYSTEM='1'
git diff -- project/cad2gis/qgis_style_catalog.py `
  project/scripts/build_qgis_project.py `
  project/tests/test_qgis_style_catalog.py
```

Preserve useful local work and update it incrementally. Do not use checkout/reset.

- [ ] **Step 2: Add/adjust failing hierarchy tests**

Required UI structure:

```text
CABLE [N]
  Transport [observed count]
    <only observed capacity/source subtypes>
  Distribution [observed count]
    <only observed capacity/source subtypes>
  Raccordement [observed count]
    <only observed capacity/source subtypes>
  Unknown cable role [observed count]
```

Zero-count top-level roles may remain visible for schema clarity, but zero-count capacity/type children must not flood the legend. Sling Wire must appear under INFRASTRUCTURE/Aerial support, not CABLE. Physical field names and QGIS 表单显示名均保持 `ORIGINE`、`EXTREMITE`、`TYPE_CABLE`；正式成果中 `From Asset`、`To Asset`、`Cable Role` 等旧 alias 必须为空或不存在。

- [ ] **Step 3: Run QGIS-style tests and confirm RED**

```powershell
project/.venv/Scripts/python.exe -m pytest `
  project/tests/test_qgis_style_catalog.py -q `
  --basetemp project/data/output/_tmp/pytest_qgis_cable_legend
```

- [ ] **Step 4: Implement the minimal role-first renderer**

Reuse the current local hierarchy implementation where correct. Generate observed child categories from data, ensure counts are computed from the same filter expressions used by the renderer, and keep the three standard role parents ordered `Transport → Distribution → Raccordement → Unknown`.

- [ ] **Step 5: Confirm GREEN and inspect generated QML text**

Run the focused tests. Also inspect generated QML/QGZ XML to confirm:

```text
ORIGINE and EXTREMITE are field names
From Asset, To Asset and Cable Role do not occur as non-empty aliases
SLING_WIRE is absent from CABLE renderer rules
```

- [ ] **Step 6: Commit only the intended QGIS files**

```powershell
git add project/cad2gis/qgis_style_catalog.py `
  project/scripts/build_qgis_project.py `
  project/tests/test_qgis_style_catalog.py
git commit -m "fix: organize cable legend by transport role"
```

---

## Task 8: Build to temporary output and inspect evidence before promotion

**Files:**

- Regenerate: `project/data/output/_tmp/Indonesia_cable_topology_candidate/`
- Modify after inspection: `project/config/delivery_regression_contract.json`
- Modify after inspection: `project/tests/test_delivery_regression_contract.py`
- Modify after inspection: `project/scripts/validate_current_deliveries.py`

- [ ] **Step 1: Record the current worktree and canonical checksums**

```powershell
$env:GIT_CONFIG_GLOBAL='NUL'
$env:GIT_CONFIG_NOSYSTEM='1'
git status --short
Get-FileHash project/data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz
Get-FileHash project/data/output/final/Morocco/Shape/AGA_Morocco.qgz
```

Keep the output in the execution log. Do not stage unrelated CAD files, previews, `.tmp`, `acad.err`, regression directories or user-owned outputs.

- [ ] **Step 2: Build the approved drawing to a temporary candidate directory**

```powershell
project/.venv/Scripts/python.exe project/scripts/build_template_delivery.py `
  "project/data/cad_input/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg" `
  "project/data/output/_tmp/Indonesia_cable_topology_candidate" `
  --profile indonesia `
  --semantic-profile "project/config/semantic_profiles/gorontalo_dmph.yaml" `
  --project-name Gorontalo_Indonesia
```

Expected: no formal final directory is modified.

- [ ] **Step 3: Inspect the candidate report and GeoPackage**

Record, do not assume:

- counts of physical CABLE assets after fragment assembly;
- counts by root and role;
- list of rejected ambiguous components and reasons;
- count of CABLE with confirmed CODE, ORIGINE, EXTREMITE, REF_PM, NOM;
- all contributing source handles and WKT provenance;
- absence of source handles `4B64`, `4B65`, `4B67` from formal CABLE;
- 25 Sling Wire in INFRASTRUCTURE and zero in CABLE;
- used/available fibre fields remain NULL unless new independent evidence exists;
- two root components remain disjoint.

If an invariant fails, return to the owning task and fix the algorithm/test. Do not edit the contract to bless an unexplained result.

- [ ] **Step 4: Freeze only observed, explained counts**

Update the regression contract with the accepted final counts and role distribution. Include invariant checks rather than only totals.

- [ ] **Step 5: Run focused validators against the candidate**

If `validate_current_deliveries.py` only accepts canonical paths, add a read-only `--output-root` argument with a default preserving current behavior, and test it.

```powershell
project/.venv/Scripts/python.exe project/scripts/validate_current_deliveries.py `
  --output-root project/data/output/_tmp/Indonesia_cable_topology_candidate
```

Expected: Indonesia candidate checks pass. Morocco is either read from canonical unchanged output or supplied as a second explicit root; document which behavior the script implements.

- [ ] **Step 6: Run the full suite**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests -q `
  --basetemp project/data/output/_tmp/pytest_indonesia_cable_full
```

Expected: zero failures. Report skipped tests explicitly; investigate any new skip rather than treating it as pass.

- [ ] **Step 7: Commit validated regression expectations**

```powershell
git add project/config/delivery_regression_contract.json `
  project/tests/test_delivery_regression_contract.py `
  project/scripts/validate_current_deliveries.py
git commit -m "test: lock validated Indonesia cable topology"
```

---

## Task 9: Update the durable methodology and operator documentation

**Files:**

- Modify: `skills/cad2gis-semantic-enrichment/SKILL.md`
- Modify: `skills/cad2gis-semantic-enrichment/references/methodology.md`
- Modify: `project/docs/gis/indonesia/01_三份资料使用说明与问题清单.md`
- Modify: `project/docs/gis/indonesia/02_图层语义确认与映射建议.md`
- Modify: `project/docs/gis/indonesia/03_人工复核与开发交接清单.md`
- Modify: `project/docs/gis/indonesia/README.md`
- Modify: `project/docs/gis/README.md`
- Modify: `project/docs/progress/CHANGELOG.md`
- Modify: `project/docs/progress/HANDOFF.md`
- Modify: `project/docs/progress/ISSUES.md`

- [ ] **Step 1: Add methodology guardrails**

Document the reusable rules:

- region partition precedes business extraction;
- source line fragments are not automatically business cable objects;
- multi-root traversal is config-driven;
- downstream-device CODE derivation and ambiguity quarantine;
- non-optical supports belong in INFRASTRUCTURE when source/project evidence says so;
- used/available fibre cannot be inferred from total capacity;
- formal QGIS output must show standard physical field names and clear legacy non-empty aliases.

Keep Gorontalo root names and handles in the project-specific Indonesia document, not in generic skill prose.

- [ ] **Step 2: Refresh the installed user skill copy**

```powershell
powershell -ExecutionPolicy Bypass -File project/scripts/install_codex_skill.ps1
```

Then compare the repository skill and installed copy or use the install script's verification output.

- [ ] **Step 3: Update project status documents with measured results**

Move resolved items out of `ISSUES.md`, record remaining ambiguity counts, exact test result, candidate/final artifact path and commit IDs. Do not claim 100% human accuracy.

- [ ] **Step 4: Run documentation/config checks**

```powershell
git diff --check -- `
  skills/cad2gis-semantic-enrichment `
  project/docs/gis `
  project/docs/progress
```

- [ ] **Step 5: Commit documentation and skill changes**

```powershell
git add skills/cad2gis-semantic-enrichment `
  project/docs/gis/indonesia project/docs/gis/README.md `
  project/docs/progress/CHANGELOG.md project/docs/progress/HANDOFF.md `
  project/docs/progress/ISSUES.md
git commit -m "docs: record multi-root cable delivery method"
```

---

## Task 10: Archive the previous final, promote the verified build, and verify again

**Files:**

- Archive existing: `project/data/output/final/Indonesia/`
- Promote candidate: `project/data/output/_tmp/Indonesia_cable_topology_candidate/`
- Regenerate/verify: `project/data/output/final/Indonesia/`

- [ ] **Step 1: Confirm the repository's existing final archive target**

```powershell
Get-Item project/data/archive/final_snapshots
Get-Content project/docs/progress/RUNBOOK.md | Select-Object -First 30
```

Use the documented target `project/data/archive/final_snapshots/<时间>_Indonesia_<基线提交>/` or an equivalent same-name ZIP. Do not store the recoverable final snapshot under `_tmp`.

- [ ] **Step 2: Verify QGIS is not holding the Indonesia final**

Check for QGIS processes and file locks. Do not terminate QGIS automatically. If locked, report the exact files and wait for the user to close QGIS.

- [ ] **Step 3: Archive before overwrite**

Resolve and display the exact absolute source and archive target. Copy/move only the existing Indonesia final into a timestamped/versioned archive beneath the confirmed archive directory. Verify the archive contains the old QGZ, GPKG, Shape, QML/QMD, reports and preview before promoting the candidate.

- [ ] **Step 4: Promote the verified candidate**

Use a single PowerShell process and literal paths for all move/copy operations. Do not recursively delete a computed path. Preserve the candidate until final validation succeeds when disk space allows.

- [ ] **Step 5: Validate canonical Indonesia and unchanged Morocco**

```powershell
project/.venv/Scripts/python.exe project/scripts/validate_current_deliveries.py
project/.venv/Scripts/python.exe -m pytest project/tests/test_delivery_regression_contract.py -q `
  --basetemp project/data/output/_tmp/pytest_final_delivery_contract
```

Expected: both countries pass; Morocco QGZ checksum and frozen CABLE CODE set remain unchanged.

- [ ] **Step 6: Perform QGIS visual QA**

Open/reload the portable Indonesia QGZ and verify:

- CABLE legend is role-first, with only observed child categories;
- Sling Wire appears under INFRASTRUCTURE;
- attribute table physical columns are `CODE`, `NOM`, `ORIGINE`, `EXTREMITE`, `TYPE_CABLE`;
- `From Asset`、`To Asset`、`Cable Role` 等旧 alias 不再显示；
- two FDT-rooted trees are visually disjoint;
- rejected ambiguous geometry is visible only in review output;
- existing dense IMB labeling remains readable and unchanged.

- [ ] **Step 7: Run final repository verification**

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests -q `
  --basetemp project/data/output/_tmp/pytest_final_full
git diff --check
$env:GIT_CONFIG_GLOBAL='NUL'
$env:GIT_CONFIG_NOSYSTEM='1'
git status --short
```

Expected: zero failures, no whitespace errors, and only intentional tracked changes/artifacts. List all remaining untracked user files without deleting them.

- [ ] **Step 8: Commit final status metadata only if changed**

```powershell
git add project/docs/progress/CHANGELOG.md `
  project/docs/progress/HANDOFF.md project/docs/progress/ISSUES.md
git commit -m "chore: finalize Indonesia cable delivery"
```

Do not stage generated outputs unless repository policy already tracks those exact artifact classes.

- [ ] **Step 9: Push only after checking branch and commit authorship**

```powershell
$env:GIT_CONFIG_GLOBAL='NUL'
$env:GIT_CONFIG_NOSYSTEM='1'
git branch --show-current
git log -n 10 --format="%h %an <%ae> %s"
git status --short
```

Confirm the active branch is `develop/0-basic-environment`, commits use the project owner's approved identity, and no unrelated changes are staged. Then push the reviewed commits to the matching remote branch using the repository's documented sync procedure; do not `pull` over the dirty worktree.

---

## Completion Evidence

The implementation is complete only when all of the following are recorded in `CHANGELOG.md` and the final handoff:

- exact final Indonesia eight-layer counts and CABLE role counts;
- exact count of assembled CABLE assets and quarantined ambiguous components;
- zero legend-sample geometry in formal CABLE;
- 25 Sling Wire records in INFRASTRUCTURE and zero in CABLE;
- every accepted physical CABLE has standard `CODE`, `NOM`, `ORIGINE`, `EXTREMITE`, `TYPE_CABLE`, and root evidence;
- no fabricated used/available fibre values;
- both configured roots are present and remain separate;
- Morocco frozen CABLE codes and canonical artifact checksum remain unchanged;
- focused tests, full test count, delivery validator, QGIS XML checks and visual QA results;
- archive path of the superseded Indonesia final and path of the promoted final;
- commit IDs and remote push result.
