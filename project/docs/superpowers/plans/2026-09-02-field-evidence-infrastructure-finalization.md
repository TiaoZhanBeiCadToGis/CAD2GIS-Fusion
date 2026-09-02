# Field Evidence and Infrastructure Finalization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现字段级证据门禁、八图层 STATUT 推断、智能设计字段依赖核心，并为 Gorontalo 41 条 INFRASTRUCTURE 生成稳定 CODE/NOM、严格端点和逻辑角色。

**Architecture:** 在现有 `project_profile` 字段事件和稳定 CODE manifest 之上增加独立的证据账本与依赖引擎；状态推断、INF 收口分别作为可测试的 profile-driven finalizer 接入层 4b。所有项目事实留在 `gorontalo_dmph.yaml`，通用模块只执行显式配置，完整证据写入 GPKG/报告，Shapefile 保持赛方字段契约。

**Tech Stack:** Python 3.12、dataclasses、Shapely、PyYAML、GeoPandas、pytest、QGIS/PyQGIS。

**Spec:** `project/docs/superpowers/specs/2026-09-02-field-evidence-infrastructure-finalization-design.md`

## Global Constraints

- `CODE/ORIGINE/EXTREMITE/TYPE_CABLE/CAPACITE` 只接受源证据、唯一拓扑或人工确认，不接受 profile default。
- 推断/default 只有在等级、来源引用、规则、置信度、范围和裁决状态完整时才能通过。
- Gorontalo INF CODE 使用 `INF-IDN-GOR-{SEQ:06d}`，并通过稳定 manifest 跨版本冻结。
- `STATUT` default 必须由图纸 profile 显式启用；源 Existing/New/施工中证据优先。
- 不自动把 `TELKOM` 写入 `PROPRIETAIRE/GESTIONNAIRE`。
- 不制造 PTECH、CABLE、ZPM/ZNRO 边界或不存在的拓扑边。
- 旧 `final/Indonesia` 必须先归档，最终目录不使用版本后缀。

---

### Task 1: 字段证据账本与门禁

**Files:**
- Create: `project/cad2gis/field_evidence.py`
- Create: `project/config/field_evidence_policy.yaml`
- Create: `project/tests/test_field_evidence.py`
- Modify: `project/cad2gis/field_dependency_audit.py`

**Interfaces:**
- Produces: `FieldEvidence`, `attach_field_evidence(feature, evidence)`, `field_evidence_index(feature)`, `validate_field_evidence(features, policy)`。
- Consumes: `GISFeature`、正式字段 registry 和 profile 事件。

- [ ] **Step 1: 写证据等级和严格字段门禁失败测试**

```python
def test_strict_cable_field_rejects_profile_default():
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "CODE": "CDI-IDN-GOR-B01", "CAPACITE": 48,
    })
    attach_field_evidence(cable, FieldEvidence(
        field="CAPACITE", value=48, evidence_level="PROFILE_DEFAULT",
        source_type="PROJECT", rule_id="BAD_CAPACITY_DEFAULT",
        source_refs=("C1",), confidence=1.0, scope="DRAWING_PROFILE",
    ))
    report = validate_field_evidence([cable], POLICY)
    assert report["invalid"][0]["reason"] == "LEVEL_NOT_ALLOWED"


def test_inferred_field_passes_with_complete_trace():
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "MODULO": 12,
    })
    attach_field_evidence(cable, FieldEvidence(
        field="MODULO", value=12, evidence_level="HUMAN_CONFIRMED",
        source_type="MANUAL", rule_id="GORONTALO_MODULO_12",
        source_refs=("48C_2T", "FIBER_48C_4T"), confidence=1.0,
        scope="DRAWING_PROFILE",
    ))
    assert validate_field_evidence([cable], POLICY)["invalid"] == []
```

- [ ] **Step 2: 运行测试并确认因模块不存在而失败**

Run: `python -m pytest project/tests/test_field_evidence.py -q`

Expected: FAIL，`ModuleNotFoundError: cad2gis.field_evidence`。

- [ ] **Step 3: 实现不可变证据记录、JSON 序列化和政策校验**

```python
@dataclass(frozen=True)
class FieldEvidence:
    field: str
    value: Any
    evidence_level: str
    source_type: str
    rule_id: str
    source_refs: tuple[str, ...]
    confidence: float
    scope: str
    decision_status: str = "ACCEPTED"


def attach_field_evidence(feature: GISFeature, evidence: FieldEvidence) -> None:
    """Replace only the current accepted record for one formal field."""


def validate_field_evidence(
    features: Iterable[GISFeature], policy: Mapping[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    """Reject missing trace fields, stale decisions and disallowed levels."""
```

`field_evidence_policy.yaml` 明确列出 CABLE 严格字段、可推断/default 字段、INF 和 STATUT 的允许等级；不以 Python 隐含默认扩展范围。
`UNRESOLVED` 只能保留候选与冲突审计，任何正式非空字段使用该等级都必须被门禁拒绝。

- [ ] **Step 4: 运行证据测试并确认通过**

Run: `python -m pytest project/tests/test_field_evidence.py project/tests/test_field_dependency_audit.py -q`

Expected: PASS。

- [ ] **Step 5: 提交 Task 1**

```powershell
git add project/cad2gis/field_evidence.py project/cad2gis/field_dependency_audit.py project/config/field_evidence_policy.yaml project/tests/test_field_evidence.py
git commit -m "feat: add field evidence acceptance ledger"
```

---

### Task 2: 智能设计字段依赖与证据失效核心

**Files:**
- Create: `project/cad2gis/field_dependencies.py`
- Create: `project/config/field_dependencies.yaml`
- Create: `project/tests/test_field_dependencies.py`

**Interfaces:**
- Consumes: `FieldEvidence` 和稳定对象键。
- Produces: `apply_field_change(features, stable_key, field, value, evidence, contract) -> DependencyReport`、`reconcile_cable_material_fields(feature, config) -> list[FieldMutation]`。

- [ ] **Step 1: 写容量联动、状态失效和人工值保护测试**

```python
def test_capacity_change_recomputes_default_fibre_counts():
    cable = planned_cable(capacity=48, used=0, available=48)
    report = apply_field_change(
        [cable], stable_feature_key(cable), "CAPACITE", 24,
        strict_source_evidence("CAPACITE", 24, "CABLE_TABLE"), CONTRACT,
    )
    assert cable.fixed_props["TUBE_COUNT"] == 2
    assert cable.fixed_props["NB_FIBRE_UTIL"] == 0
    assert cable.fixed_props["NB_FIBRE_DISP"] == 24
    assert report.conflicts == []


def test_deployed_status_invalidates_planned_fibre_default():
    cable = planned_cable(capacity=48, used=0, available=48)
    apply_field_change(
        [cable], stable_feature_key(cable), "STATUT", "DEPLOYE",
        strict_source_evidence("STATUT", "DEPLOYE", "CABLE_EXISTING"), CONTRACT,
    )
    assert cable.fixed_props.get("NB_FIBRE_UTIL") is None
    assert evidence_for(cable, "NB_FIBRE_UTIL").decision_status == "STALE"


def test_dependency_never_overwrites_human_confirmed_value():
    cable = planned_cable(capacity=48, used=12, available=36, level="HUMAN_CONFIRMED")
    report = apply_field_change(
        [cable], stable_feature_key(cable), "CAPACITE", 24,
        strict_source_evidence("CAPACITE", 24, "CABLE_TABLE"), CONTRACT,
    )
    assert report.conflicts[0].field == "NB_FIBRE_DISP"
```

- [ ] **Step 2: 运行测试并确认因模块不存在而失败**

Run: `python -m pytest project/tests/test_field_dependencies.py -q`

Expected: FAIL，`ModuleNotFoundError: cad2gis.field_dependencies`。

- [ ] **Step 3: 实现依赖图、派生值重算和 STALE 证据链**

```python
@dataclass
class DependencyReport:
    mutations: list[FieldMutation]
    conflicts: list[FieldConflict]
    invalidated: list[FieldEvidence]


def apply_field_change(
    features: list[GISFeature], stable_key: str, field: str, value: Any,
    evidence: FieldEvidence, contract: Mapping[str, Any],
) -> DependencyReport:
    """Apply one change transaction and recalculate only derived/default dependents."""
```

实现容量、MODULO、束管、纤芯使用量、STATUT、端点、角色、CODE 引用的依赖边；源值和人工确认值只能产生冲突，不能自动覆盖。

- [ ] **Step 4: 运行依赖测试并确认通过**

Run: `python -m pytest project/tests/test_field_dependencies.py project/tests/test_field_evidence.py -q`

Expected: PASS。

- [ ] **Step 5: 提交 Task 2**

```powershell
git add project/cad2gis/field_dependencies.py project/config/field_dependencies.yaml project/tests/test_field_dependencies.py
git commit -m "feat: add auditable field dependency recalculation"
```

---

### Task 3: 八图层 STATUT 推断

**Files:**
- Create: `project/cad2gis/deployment_status.py`
- Create: `project/tests/test_deployment_status.py`
- Modify: `project/config/semantic_profiles/gorontalo_dmph.yaml`
- Modify: `project/config/field_source_registry.json`
- Modify: `project/config/multidimensional_classification.yaml`

**Interfaces:**
- Produces: `apply_deployment_status(features, config) -> StatusInferenceReport`，并附加字段证据。
- Consumes: `SOURCE_LAYER`、对象文字/图例状态、唯一上游关系和 profile `status_inference`。

- [ ] **Step 1: 写 Existing/New/default 优先级和 profile 隔离测试**

```python
def test_source_existing_and_new_override_design_default():
    existing = ptech("E1", "EXISTING POLE")
    new = ptech("N1", "NEW POLE")
    apply_deployment_status([existing, new], GORONTALO_STATUS)
    assert existing.fixed_props["STATUT"] == "DEPLOYE"
    assert new.fixed_props["STATUT"] == "EN PROJET"
    assert evidence_for(existing, "STATUT").evidence_level == "SOURCE_STRICT"


def test_design_default_does_not_leak_without_profile_authorization():
    cable = bare_cable("C1")
    apply_deployment_status([cable], {})
    assert cable.fixed_props.get("STATUT") is None
```

- [ ] **Step 2: 运行测试并确认因模块不存在而失败**

Run: `python -m pytest project/tests/test_deployment_status.py -q`

Expected: FAIL，`ModuleNotFoundError: cad2gis.deployment_status`。

- [ ] **Step 3: 实现八图层状态优先级并配置 Gorontalo**

```yaml
status_inference:
  enabled: true
  drawing_context: PLANNING_DESIGN
  design_default: EN PROJET
  default_layers: [SITE, BOITE, PTECH, IMB, CABLE, INFRASTRUCTURE, ZPM, ZNRO]
  source_terms:
    DEPLOYE: [EXISTING, EXIST, EKSISTING]
    EN_PROJET: [NEW, PROPOSED, PLANNED]
    EN_COURS_DE_DEPLOIEMENT: [UNDER_CONSTRUCTION, CONSTRUCTION_IN_PROGRESS]
```

对象证据优先于图层、唯一图例、上游继承和 default；冲突时不填正式状态并输出 review。

- [ ] **Step 4: 运行状态和既有图例测试**

Run: `python -m pytest project/tests/test_deployment_status.py project/tests/test_drawing_semantics.py project/tests/test_legend_recognizer.py -q`

Expected: PASS，且 Morocco Existing 规则不回归。

- [ ] **Step 5: 提交 Task 3**

```powershell
git add project/cad2gis/deployment_status.py project/config/semantic_profiles/gorontalo_dmph.yaml project/config/field_source_registry.json project/config/multidimensional_classification.yaml project/tests/test_deployment_status.py
git commit -m "feat: infer deployment status from scoped evidence"
```

---

### Task 4: Gorontalo INFRASTRUCTURE 身份、端点和角色收口

**Files:**
- Create: `project/cad2gis/infrastructure_delivery.py`
- Create: `project/tests/test_infrastructure_delivery.py`
- Modify: `project/cad2gis/project_profile.py`
- Modify: `project/cad2gis/pipeline.py`
- Modify: `project/config/semantic_profiles/gorontalo_dmph.yaml`
- Modify: `project/tests/test_project_profile.py`
- Modify: `project/tests/test_delivery_overrides.py`

**Interfaces:**
- Produces: `prepare_infrastructure_delivery(features, config, previous_manifest, review_features) -> InfrastructureReport`。
- Consumes: INF/PTECH/CABLE、稳定键、源 HANDLE 集合、根树、上一版 manifest。

- [ ] **Step 1: 写 INF CODE/NOM、稳定性、端点和角色测试**

```python
def test_sling_and_derived_infrastructure_receive_stable_codes_and_names():
    features = gorontalo_infrastructure_fixture()
    first = prepare_infrastructure_delivery(features, CONFIG, {}, [])
    codes = [f.fixed_props["CODE"] for f in infrastructure(features)]
    assert codes == ["INF-IDN-GOR-000001", "INF-IDN-GOR-000002"]
    assert [f.fixed_props["NOM"] for f in infrastructure(features)] == codes
    frozen = {row.stable_key: row for row in first.manifest}
    reordered = list(reversed(gorontalo_infrastructure_fixture()))
    prepare_infrastructure_delivery(reordered, CONFIG, frozen, [])
    assert code_by_source(reordered) == code_by_source(features)


def test_unique_ptech_and_cable_relation_fill_strict_endpoints_and_role():
    features = one_infrastructure_between_poles_with_distribution_cable()
    prepare_infrastructure_delivery(features, CONFIG, {}, [])
    infra = infrastructure(features)[0]
    assert (infra.fixed_props["ORIGINE"], infra.fixed_props["EXTREMITE"]) == ("P001", "P002")
    assert infra.fixed_props["TYPE_LOG"] == "DISTRIBUTION"
    assert evidence_for(infra, "ORIGINE").evidence_level == "TOPOLOGY_STRICT"
    assert evidence_for(infra, "TYPE_LOG").evidence_level == "RULE_INFERRED"


def test_ambiguous_endpoint_is_quarantined_without_inventing_ptech():
    reviews = []
    features = infrastructure_with_two_endpoint_candidates()
    prepare_infrastructure_delivery(features, CONFIG, {}, reviews)
    assert reviews[0].fixed_props["REVIEW_REASON"] == "AMBIGUOUS_PTECH_ENDPOINT"
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `python -m pytest project/tests/test_infrastructure_delivery.py project/tests/test_delivery_overrides.py -q`

Expected: FAIL；旧 Sling 测试仍要求无 CODE，证明新测试捕获到待修改行为。

- [ ] **Step 3: 实现 INF finalizer 并接入层 4b**

```python
def prepare_infrastructure_delivery(
    features: list[GISFeature], config: Mapping[str, Any],
    previous_manifest: Mapping[str, ManifestRecord],
    review_features: list[GISFeature],
) -> InfrastructureReport:
    """Resolve stable identity, PTECH endpoints and unique carried-cable role."""
```

profile 增加：

```yaml
infrastructure_delivery:
  enabled: true
  project_code: IDN-GOR
  code_prefix: INF
  code_template: "{PREFIX}-{PROJECT_CODE}-{SEQ}"
  sequence_width: 6
  endpoint_tolerance: 0.01
```

CODE 初始顺序采用根树、TYPE_LOG、ORIGINE、EXTREMITE、稳定键；已有 manifest 优先。Sling 和派生 INF 保留来源区别，不恢复任何光学容量字段。

- [ ] **Step 4: 更新旧行为测试并运行集成测试**

Run: `python -m pytest project/tests/test_infrastructure_delivery.py project/tests/test_project_profile.py project/tests/test_delivery_overrides.py project/tests/test_multi_root_cable_delivery.py -q`

Expected: PASS。

- [ ] **Step 5: 提交 Task 4**

```powershell
git add project/cad2gis/infrastructure_delivery.py project/cad2gis/project_profile.py project/cad2gis/pipeline.py project/config/semantic_profiles/gorontalo_dmph.yaml project/tests/test_infrastructure_delivery.py project/tests/test_project_profile.py project/tests/test_delivery_overrides.py
git commit -m "feat: finalize Gorontalo infrastructure assets"
```

---

### Task 5: 流水线证据门禁、规划光缆 default 和报告

**Files:**
- Modify: `project/cad2gis/project_profile.py`
- Modify: `project/cad2gis/pipeline.py`
- Modify: `project/cad2gis/report_writer.py`
- Modify: `project/cad2gis/multi_root_cable_delivery.py`
- Modify: `project/tests/test_multi_root_cable_delivery.py`
- Modify: `project/tests/test_delivery_regression_contract.py`
- Modify: `project/scripts/validate_current_deliveries.py`

**Interfaces:**
- Consumes: Tasks 1–4 的 evidence/status/INF reports。
- Produces: `FIELD_EVIDENCE_JSON`、按等级拆分的验收统计和严格字段失败清单。

- [ ] **Step 1: 写完整流水线失败测试**

```python
def test_planned_gorontalo_cable_defaults_are_accepted_and_audited():
    cable = finalized_distribution_cable(capacity=48, status="EN PROJET")
    report = finalize_and_validate_fields([cable], GORONTALO_PROFILE)
    assert cable.fixed_props["NB_FIBRE_UTIL"] == 0
    assert cable.fixed_props["NB_FIBRE_DISP"] == 48
    assert evidence_for(cable, "NB_FIBRE_DISP").evidence_level == "PROFILE_DEFAULT"
    assert report["strict_invalid"] == []


def test_non_empty_formal_field_without_evidence_fails_gate():
    cable = finalized_distribution_cable(capacity=48, status="EN PROJET")
    cable.fixed_props["FABRIQUANT"] = "UNKNOWN_VENDOR"
    report = finalize_and_validate_fields([cable], GORONTALO_PROFILE)
    assert report["invalid"][0]["field"] == "FABRIQUANT"
```

- [ ] **Step 2: 运行测试并确认缺少门禁整合而失败**

Run: `python -m pytest project/tests/test_multi_root_cable_delivery.py project/tests/test_delivery_regression_contract.py -q`

Expected: FAIL，规划 default 和完整 evidence report 尚不存在。

- [ ] **Step 3: 接入状态、default、依赖重算和证据门禁**

执行顺序固定为 CABLE/INF 严格收口 → STATUT → 规划态纤芯 default → 依赖一致性 → 证据门禁。更新 `validate_current_deliveries.py`：25 条 Sling 必须 CODE 非空且唯一，不再断言 CODE 为空；同时检查 41 条 INF 的 CODE/NOM、证据 JSON、状态等级和端点复核统计。

Gorontalo 成品状态回归必须显式断言：49 条 `EXISTING POLE` 为 `DEPLOYE/SOURCE_STRICT`，118 条 `NEW POLE` 为 `EN PROJET/SOURCE_STRICT`；八图层其余 profile default 记录不得覆盖这 167 条源证据。

- [ ] **Step 4: 运行聚焦门禁测试**

Run: `python -m pytest project/tests/test_field_evidence.py project/tests/test_field_dependencies.py project/tests/test_deployment_status.py project/tests/test_infrastructure_delivery.py project/tests/test_delivery_regression_contract.py project/tests/test_multi_root_cable_delivery.py -q`

Expected: PASS。

- [ ] **Step 5: 提交 Task 5**

```powershell
git add project/cad2gis/project_profile.py project/cad2gis/pipeline.py project/cad2gis/report_writer.py project/cad2gis/multi_root_cable_delivery.py project/scripts/validate_current_deliveries.py project/tests/test_multi_root_cable_delivery.py project/tests/test_delivery_regression_contract.py
git commit -m "feat: enforce evidence-graded delivery fields"
```

---

### Task 6: 文档、归档、重建和全量验收

**Files:**
- Modify: `skills/cad2gis-semantic-enrichment/SKILL.md`
- Modify: `skills/cad2gis-semantic-enrichment/references/methodology.md`
- Modify: `project/docs/gis/indonesia/README.md`
- Modify: `project/docs/gis/indonesia/05_CABLE拓扑定向与CODE生成实施方案.md`
- Modify: `project/docs/progress/ISSUES.md`
- Modify: `project/docs/progress/CHANGELOG.md`
- Modify: `project/docs/progress/HANDOFF.md`
- Modify: `project/docs/progress/RUNBOOK.md`
- Regenerate: `project/data/output/final/Indonesia/**`
- Archive: `project/data/archive/final_snapshots/20260902_before_field_evidence_d6b24b5_Indonesia/**`

**Interfaces:**
- Consumes: 完成的流水线与固定 Gorontalo/Morocco 样本。
- Produces: 归档快照、正式双国成品、可复现报告和团队交接记录。

- [ ] **Step 1: 更新方法论文档，删除 Sling CODE 必须为空的旧规则**

文档必须明确：Sling 没有光学容量和光学端点，但作为正式 INF 具有项目派生 CODE；推断/default 的通过依赖完整证据等级，而不是语言上声称“合理”。同步记录智能设计字段依赖矩阵与当前仅实现核心、不含 QGIS 表单 UI 的边界。

- [ ] **Step 2: 归档当前 Indonesia final**

先解析仓库根、源目录和目标归档目录的绝对路径，确认源为 `project/data/output/final/Indonesia`、目标位于 `project/data/archive/final_snapshots/`，然后使用仓库既有归档脚本/PowerShell `Copy-Item -LiteralPath -Recurse` 创建快照；不得删除源目录。

- [ ] **Step 3: 从原 DWG 全量重建 Indonesia**

Run: `python project/scripts/build_template_delivery.py "project/data/cad_input/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg" project/data/output/final/Indonesia --profile indonesia --project-name Gorontalo_Indonesia --semantic-profile project/config/semantic_profiles/gorontalo_dmph.yaml`

Expected: 构建退出 0，正式 CABLE=26、INFRASTRUCTURE=41，复核层保留未解析拓扑对象。

- [ ] **Step 4: 运行完整自动验证**

Run: `python -m pytest project/tests -q`

Expected: 0 failed。

Run: `python project/scripts/validate_current_deliveries.py`

Expected: exit 0；Morocco 和 Indonesia 双国校验通过。

- [ ] **Step 5: PyQGIS 和视觉验收**

重载两个固定 QGZ，确认 0 个失效业务层；检查 Indonesia INF 图例、CODE/NOM 表单、状态分类、CABLE 角色/容量，以及 Morocco 样式/标注无回归。记录命令、QGIS 版本、对象计数和截图路径。

- [ ] **Step 6: 更新进度记录并提交最终成果**

```powershell
git add skills/cad2gis-semantic-enrichment project/config project/cad2gis project/scripts project/tests project/docs project/data/output/final/Indonesia project/data/archive/final_snapshots
git commit -m "feat: deliver evidence-graded Indonesia infrastructure"
```

- [ ] **Step 7: 非强制推送并核对远程一致性**

Run: `git fetch --prune origin`

Expected: 本地相对远程不存在落后提交；若远程前进则停止推送并先检查冲突。

Run: `git push origin develop/0-basic-environment`

Expected: push 成功；`git rev-list --left-right --count HEAD...origin/develop/0-basic-environment` 输出 `0 0`。
