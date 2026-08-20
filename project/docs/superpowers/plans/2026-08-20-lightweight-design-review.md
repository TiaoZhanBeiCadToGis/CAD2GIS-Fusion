# 子赛题三轻量智能审查系统 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建同时支持标准八层 GPKG 与 PushPK 原生 QGIS 工程的可解释轻量审查系统，并输出 JSON、review GPKG 和 HTML。

**Architecture:** 两个只读适配器把不同输入转换为统一 `ReviewDataset`；注册式确定性规则引擎执行已确认规则；独立输出器生成审查成果，不修改八层正式数据和 PushPK 源数据。现有 `DesignChecker` 继续服务八层内部检查，新子包负责跨数据源和施工审查。

**Tech Stack:** Python 3.12、dataclasses、GeoPandas、Shapely、Pyogrio/Fiona、PyYAML、FastAPI、pytest。

**Spec:** `project/docs/superpowers/specs/2026-08-20-lightweight-design-review-design.md`

## Global Constraints

- 首版目标为 20 条规则，至少 16 条达到 `CONFIRMED+enabled` 才能报告目标规则覆盖率达到 80%。
- 任何 CODE、CRS、阈值、净距、容量公式和区域含义都必须有来源，不得猜填。
- LLM 不得决定 `PASS/FAIL`。
- PushPK 和八层输入均只读；review 结果写入独立输出目录。
- `REVIEW`、`NOT_APPLICABLE` 和 `NOT_EVALUATED` 不得计为 `PASS`。
- Review 图层不得进入八层正式交付树。
- 修改后必须运行相关测试、`python -m pytest project/tests -q` 和 `python project/scripts/validate_current_deliveries.py`。

## File Structure

### 新建

- `project/cad2gis/review/__init__.py`：公开审查入口。
- `project/cad2gis/review/models.py`：统一事实、规则和结果 dataclass。
- `project/cad2gis/review/catalog.py`：规则 YAML 加载与验证。
- `project/cad2gis/review/engine.py`：注册式规则执行器。
- `project/cad2gis/review/adapters/eight_layer.py`：八层 GPKG 适配器。
- `project/cad2gis/review/adapters/pushpk.py`：PushPK 目录/QGZ/GPKG 适配器。
- `project/cad2gis/review/rules/completeness.py`：包、字段、CRS、主键和值域规则。
- `project/cad2gis/review/rules/topology.py`：连接、越界、重复与第三方管线候选。
- `project/cad2gis/review/rules/resources.py`：管道、容量和材料规则。
- `project/cad2gis/review/rules/documentation.py`：照片、测量、状态和闭环规则。
- `project/cad2gis/review/writers.py`：JSON、GPKG、HTML 输出。
- `project/cad2gis/review/metrics.py`：覆盖率、precision、recall 和混淆矩阵。
- `project/config/review/rules.yaml`：20 条规则登记表。
- `project/config/review/pushpk_field_map.yaml`：PushPK 图层与字段映射。
- `project/config/review/eight_layer_field_map.yaml`：八层字段映射。
- `project/scripts/run_design_review.py`：命令行入口。
- `project/tests/review/`：审查子系统测试。
- `project/data/ground_truth/review/README.md`：GT 格式和冻结流程，不提交受限原始数据。

### 修改

- `project/services/conversion_api.py`：增加 `/review`，不修改 `/convert` 契约。
- `project/requirements.txt`：只在现有依赖缺失时增加明确版本。
- `project/docs/progress/ISSUES.md`：登记规则确认和 GT 冻结状态。
- `project/docs/progress/CHANGELOG.md`：完成后追加记录。

---

### Task 1: 建立统一审查模型

**Files:**
- Create: `project/cad2gis/review/__init__.py`
- Create: `project/cad2gis/review/models.py`
- Test: `project/tests/review/test_models.py`

**Interfaces:**
- Produces: `ReviewFeature`、`ReviewDataset`、`RuleDefinition`、`ReviewResult`、`ReviewRunSummary`。
- Consumes: Shapely `BaseGeometry` 和普通 JSON 可序列化属性。

- [ ] **Step 1: 写失败测试**

```python
def test_review_result_rejects_fail_without_evidence():
    with pytest.raises(ValueError, match="FAIL requires evidence"):
        ReviewResult(
            rule_id="TOP-001",
            rule_version="1.0",
            status=ReviewStatus.FAIL,
            severity=Severity.HIGH,
            source_ref="Pipes:1",
            message="断线",
            actual=None,
            expected="connected",
            standard_ref="ZTV 5.2",
            evidence=[],
            geometry=None,
            review_required=False,
        )
```

- [ ] **Step 2: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_models.py -q`  
Expected: FAIL，原因是 `cad2gis.review.models` 不存在。

- [ ] **Step 3: 实现最小模型**

```python
class ReviewStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    REVIEW = "REVIEW"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    NOT_EVALUATED = "NOT_EVALUATED"

@dataclass(frozen=True)
class ReviewFeature:
    source_kind: str
    source_dataset: str
    source_layer: str
    source_id: str
    fact_type: str
    geometry: BaseGeometry | None
    crs: str | None
    properties: dict[str, Any]
    evidence: tuple[str, ...]
```

`ReviewResult.__post_init__` 必须拒绝无证据的 `FAIL`，并保证 `REVIEW` 的 `review_required=True`。

- [ ] **Step 4: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_models.py -q`  
Expected: PASS。

- [ ] **Step 5: 提交**

```powershell
git add project/cad2gis/review project/tests/review/test_models.py
git commit -m "feat: 建立轻量审查统一数据模型"
```

### Task 2: 实现规则目录和确认门禁

**Files:**
- Create: `project/cad2gis/review/catalog.py`
- Create: `project/config/review/rules.yaml`
- Test: `project/tests/review/test_catalog.py`

**Interfaces:**
- Consumes: `load_rule_catalog(path: Path) -> list[RuleDefinition]`。
- Produces: 只包含合法元数据的规则定义；执行器仍需检查确认状态。

- [ ] **Step 1: 写失败测试**

```python
def test_pending_rule_cannot_emit_fail(tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text(
        "rules:\n  - id: X-001\n    version: '1.0'\n"
        "    title: x\n    category: completeness\n    severity: HIGH\n"
        "    standard_ref: test\n    applies_to: [ADDRESS]\n"
        "    required_fields: []\n    handler: required_source\n"
        "    parameters: {}\n    enabled: true\n    confirmation_status: PENDING\n",
        encoding="utf-8",
    )
    rule = load_rule_catalog(path)[0]
    assert rule.can_emit_fail is False
```

- [ ] **Step 2: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_catalog.py -q`  
Expected: FAIL，加载器不存在。

- [ ] **Step 3: 实现加载和验证**

加载器必须验证唯一 `id+version`、合法状态、非空 `standard_ref`、已知 handler 名称格式和必需字段列表。`can_emit_fail` 仅在 `enabled=true` 且 `confirmation_status=CONFIRMED` 时为真。

规则 YAML 先登记设计说明中的 20 条规则；尚未核实规范或字段的规则写 `enabled: false`、`confirmation_status: PENDING`。

- [ ] **Step 4: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_catalog.py -q`  
Expected: PASS。

- [ ] **Step 5: 提交**

```powershell
git add project/cad2gis/review/catalog.py project/config/review/rules.yaml project/tests/review/test_catalog.py
git commit -m "feat: 增加可追溯审查规则目录"
```

### Task 3: 实现八层 GPKG 适配器

**Files:**
- Create: `project/cad2gis/review/adapters/__init__.py`
- Create: `project/cad2gis/review/adapters/eight_layer.py`
- Create: `project/config/review/eight_layer_field_map.yaml`
- Test: `project/tests/review/test_eight_layer_adapter.py`

**Interfaces:**
- Produces: `load_eight_layer_gpkg(path: Path) -> ReviewDataset`。
- Consumes: 多图层 GPKG；允许空的标准层存在。

- [ ] **Step 1: 写失败测试**

```python
def test_eight_layer_adapter_preserves_code_and_source_id(tmp_path):
    gpkg = build_test_gpkg(tmp_path, layer="BOITE", code="PBO-001")
    dataset = load_eight_layer_gpkg(gpkg)
    feature = dataset.by_fact_type("ASSET")[0]
    assert feature.source_layer == "BOITE"
    assert feature.source_id == "PBO-001"
    assert feature.properties["CODE"] == "PBO-001"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_eight_layer_adapter.py -q`  
Expected: FAIL，适配器不存在。

- [ ] **Step 3: 实现只读适配器**

使用 `geopandas.list_layers()` 和 `read_file()`。主键优先级为 `CODE → ORIGINAL_ID → HANDLE → fid`，并在 evidence 中记录采用的主键字段。不得为缺失 CODE 生成新 CODE。

- [ ] **Step 4: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_eight_layer_adapter.py -q`  
Expected: PASS。

- [ ] **Step 5: 提交**

```powershell
git add project/cad2gis/review/adapters project/config/review/eight_layer_field_map.yaml project/tests/review/test_eight_layer_adapter.py
git commit -m "feat: 增加八层成果审查适配器"
```

### Task 4: 实现 PushPK 工程适配器

**Files:**
- Create: `project/cad2gis/review/adapters/pushpk.py`
- Create: `project/config/review/pushpk_field_map.yaml`
- Test: `project/tests/review/test_pushpk_adapter.py`

**Interfaces:**
- Produces: `load_pushpk_project(root: Path) -> ReviewDataset`。
- Consumes: 含 QGZ 和 14 个 GPKG 的目录；测试使用脱敏小夹具，不复制组委会原始数据。

- [ ] **Step 1: 写失败测试**

```python
def test_pushpk_adapter_classifies_sources_without_forcing_eight_layers(pushpk_fixture):
    dataset = load_pushpk_project(pushpk_fixture)
    assert len(dataset.by_fact_type("ADDRESS")) == 2
    assert len(dataset.by_fact_type("FOREIGN_UTILITY")) == 1
    assert not any(f.source_layer == "Fremdleitung" and f.fact_type == "INFRASTRUCTURE"
                   for f in dataset.features)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_pushpk_adapter.py -q`  
Expected: FAIL，PushPK 适配器不存在。

- [ ] **Step 3: 实现目录盘点和映射**

映射固定为：Address→ADDRESS、Pipes→ROUTE、PitWork→PIT、Infrastructure→DEVICE、Hauseinführung→HOUSE_ENTRY、Einmessung→SURVEY、Fremdleitung→FOREIGN_UTILITY、Fotos→PHOTO、Bereich→AREA、DT_Materials→MATERIAL、PO_Liste/Site_Nummer→ORDER。GBGS 保留为 ADDRESS_RECORD，不合并覆盖 Address。

解析 QGZ 内 `.qgs` 的相对数据源；网络 WMS/XYZ 只登记，不进行在线可用性判定。

- [ ] **Step 4: 增加缺文件、错误 CRS 和乱码文件名测试**

```python
def test_pushpk_adapter_reports_missing_gpkg(pushpk_fixture):
    (pushpk_fixture / "Pipes.gpkg").unlink()
    dataset = load_pushpk_project(pushpk_fixture)
    assert "Pipes.gpkg" in dataset.missing_sources
```

- [ ] **Step 5: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_pushpk_adapter.py -q`  
Expected: PASS。

- [ ] **Step 6: 提交**

```powershell
git add project/cad2gis/review/adapters/pushpk.py project/config/review/pushpk_field_map.yaml project/tests/review/test_pushpk_adapter.py
git commit -m "feat: 增加PushPK工程审查适配器"
```

### Task 5: 实现注册式规则引擎

**Files:**
- Create: `project/cad2gis/review/engine.py`
- Test: `project/tests/review/test_engine.py`

**Interfaces:**
- Produces: `register_handler(name)`、`RuleEngine.run(dataset, rules) -> tuple[list[ReviewResult], ReviewRunSummary]`。
- Consumes: Task 1 模型和 Task 2 规则定义。

- [ ] **Step 1: 写失败测试**

```python
def test_engine_downgrades_pending_fail_to_review(dataset, pending_rule):
    engine = RuleEngine({"always_fail": lambda *_: HandlerOutcome.fail("x", evidence=["e"])})
    results, _ = engine.run(dataset, [pending_rule])
    assert results[0].status == ReviewStatus.REVIEW
    assert results[0].review_required is True
```

- [ ] **Step 2: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_engine.py -q`  
Expected: FAIL，执行器不存在。

- [ ] **Step 3: 实现门禁和汇总**

执行器不得运行任意 YAML 表达式。未知 handler 产生 `NOT_EVALUATED`；缺必需字段产生 `NOT_EVALUATED`；PENDING 规则的失败候选降级为 `REVIEW`。

- [ ] **Step 4: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_engine.py -q`  
Expected: PASS。

- [ ] **Step 5: 提交**

```powershell
git add project/cad2gis/review/engine.py project/tests/review/test_engine.py
git commit -m "feat: 增加确定性审查规则引擎"
```

### Task 6: 实现完整性规则

**Files:**
- Create: `project/cad2gis/review/rules/__init__.py`
- Create: `project/cad2gis/review/rules/completeness.py`
- Test: `project/tests/review/test_completeness_rules.py`

**Interfaces:**
- Produces handlers: `required_source`、`qgz_local_reference`、`consistent_crs`、`unique_id`、`confirmed_domain`、`local_file_reference`。
- Consumes: `ReviewDataset` 盘点信息和 `ReviewFeature`。

- [ ] **Step 1: 为 PKG-001/PKG-002/CRS-001 写失败测试**

```python
@pytest.mark.parametrize("missing", ["Address.gpkg", "Pipes.gpkg"])
def test_required_source_fails_for_confirmed_missing_source(dataset, rule, missing):
    dataset.missing_sources.add(missing)
    result = required_source(dataset, rule)
    assert result.status == ReviewStatus.FAIL
    assert missing in result.actual
```

- [ ] **Step 2: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_completeness_rules.py -q`  
Expected: FAIL。

- [ ] **Step 3: 实现六个 handler**

网络底图 URL 不访问网络；它们只可产生 `REVIEW` 或 `NOT_EVALUATED`。照片引用规范化必须阻止 `..` 路径逃逸，并在根目录内按相对路径和文件名索引匹配。

- [ ] **Step 4: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_completeness_rules.py -q`  
Expected: PASS。

- [ ] **Step 5: 提交**

```powershell
git add project/cad2gis/review/rules project/tests/review/test_completeness_rules.py
git commit -m "feat: 增加工程完整性审查规则"
```

### Task 7: 实现拓扑和空间候选规则

**Files:**
- Create: `project/cad2gis/review/rules/topology.py`
- Test: `project/tests/review/test_topology_rules.py`

**Interfaces:**
- Produces handlers: `house_entry_to_address`、`house_entry_to_route`、`eight_layer_endpoints`、`foreign_utility_intersection`、`inside_area`、`duplicate_geometry`。
- Consumes: `ReviewDataset.spatial_index(fact_type)`。

- [ ] **Step 1: 写入户连接失败和多候选测试**

```python
def test_house_entry_with_no_address_fails(dataset, confirmed_rule):
    result = house_entry_to_address(dataset, confirmed_rule)
    assert result[0].status == ReviewStatus.FAIL

def test_house_entry_with_two_addresses_requires_review(dataset, confirmed_rule):
    result = house_entry_to_address(dataset, confirmed_rule)
    assert result[0].status == ReviewStatus.REVIEW
```

- [ ] **Step 2: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_topology_rules.py -q`  
Expected: FAIL。

- [ ] **Step 3: 实现空间索引和唯一性判定**

容差从已确认规则参数读取。第三方管线二维相交只能输出 `REVIEW`，消息必须说明“缺少高程/埋深，不能确认真实碰撞”。八层端点检查调用现有 `DesignChecker` 或抽取其公共逻辑，不复制出第二套不一致算法。

- [ ] **Step 4: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_topology_rules.py -q`  
Expected: PASS。

- [ ] **Step 5: 提交**

```powershell
git add project/cad2gis/review/rules/topology.py project/tests/review/test_topology_rules.py
git commit -m "feat: 增加拓扑与空间风险候选规则"
```

### Task 8: 实现容量、材料、状态和文档规则

**Files:**
- Create: `project/cad2gis/review/rules/resources.py`
- Create: `project/cad2gis/review/rules/documentation.py`
- Test: `project/tests/review/test_resource_rules.py`
- Test: `project/tests/review/test_documentation_rules.py`

**Interfaces:**
- Produces handlers: `pipe_component_sum`、`address_service_capacity`、`material_lookup`、`required_photos`、`required_survey`、`address_gbgs_consistency`、`status_transition`、`redline_closure`。
- Consumes: 只使用规则参数中已确认的公式、字段和状态机。

- [ ] **Step 1: 写 CAP-001 和 MAT-001 失败测试**

```python
def test_pipe_sum_mismatch_fails(pipe_feature, cap_rule):
    pipe_feature.properties.update({"SNRVe_7x12": 2, "SNR_1x7": 1, "Pipe_Summe": 4})
    result = pipe_component_sum(pipe_feature, cap_rule)
    assert result.status == ReviewStatus.FAIL
    assert result.actual == 3
    assert result.expected == 4
```

- [ ] **Step 2: 写 DOC/CONS 的缺证据与冲突测试**

```python
def test_completed_address_without_required_photo_fails(dataset, confirmed_photo_rule):
    results = required_photos(dataset, confirmed_photo_rule)
    assert results[0].status == ReviewStatus.FAIL

def test_unknown_status_mapping_is_not_evaluated(dataset, pending_status_rule):
    results = status_transition(dataset, pending_status_rule)
    assert results[0].status == ReviewStatus.NOT_EVALUATED
```

- [ ] **Step 3: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_resource_rules.py project/tests/review/test_documentation_rules.py -q`  
Expected: FAIL。

- [ ] **Step 4: 实现规则，禁止隐式阈值**

没有 `formula`、`required_statuses`、`join_keys` 或确认状态机的规则返回 `NOT_EVALUATED`。Address 与 GBGS 只在标准化街道、门牌和区域键唯一匹配时比较；多匹配返回 `REVIEW`。

- [ ] **Step 5: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_resource_rules.py project/tests/review/test_documentation_rules.py -q`  
Expected: PASS。

- [ ] **Step 6: 提交**

```powershell
git add project/cad2gis/review/rules/resources.py project/cad2gis/review/rules/documentation.py project/tests/review
git commit -m "feat: 增加资源与施工文档审查规则"
```

### Task 9: 实现三种审查输出

**Files:**
- Create: `project/cad2gis/review/writers.py`
- Test: `project/tests/review/test_writers.py`

**Interfaces:**
- Produces: `write_review_outputs(results, summary, output_dir) -> ReviewArtifacts`。
- Consumes: `ReviewResult[]` 和 `ReviewRunSummary`。

- [ ] **Step 1: 写 JSON/GPKG/HTML 对账测试**

```python
def test_outputs_have_same_result_count(tmp_path, review_results, summary):
    artifacts = write_review_outputs(review_results, summary, tmp_path)
    payload = json.loads(artifacts.json_path.read_text(encoding="utf-8"))
    layers = gpd.list_layers(artifacts.gpkg_path)
    gpkg_count = sum(len(gpd.read_file(artifacts.gpkg_path, layer=name)) for name in layers.name)
    assert len(payload["results"]) == gpkg_count == len(review_results)
    assert "REVIEW is not FAIL" in artifacts.html_path.read_text(encoding="utf-8")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_writers.py -q`  
Expected: FAIL。

- [ ] **Step 3: 实现独立输出**

无几何结果写 `REVIEW_TABLE`；点、线、面分别写对应图层。HTML 对 `FAIL/REVIEW/NOT_EVALUATED` 分栏统计，显示输入指纹、规则版本和生成时间。

- [ ] **Step 4: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_writers.py -q`  
Expected: PASS。

- [ ] **Step 5: 提交**

```powershell
git add project/cad2gis/review/writers.py project/tests/review/test_writers.py
git commit -m "feat: 输出可定位的智能审查成果"
```

### Task 10: 增加 CLI 与 FastAPI 审查入口

**Files:**
- Modify: `project/cad2gis/review/__init__.py`
- Create: `project/scripts/run_design_review.py`
- Modify: `project/services/conversion_api.py`
- Test: `project/tests/review/test_cli.py`
- Modify: `project/tests/test_services_api.py`

**Interfaces:**
- Produces: `run_review(input_path, output_dir, profile="auto") -> ReviewArtifacts`。
- Produces HTTP: `POST /review`，响应包含 job id、摘要和三个下载链接。

- [ ] **Step 1: 写 CLI 自动识别输入测试**

```python
def test_run_review_auto_detects_pushpk_directory(pushpk_fixture, tmp_path):
    artifacts = run_review(pushpk_fixture, tmp_path, profile="auto")
    assert artifacts.json_path.exists()
```

- [ ] **Step 2: 写 API 测试**

```python
def test_review_local_path_returns_artifacts(client, pushpk_fixture):
    response = client.post("/review", data={"local_path": str(pushpk_fixture)})
    assert response.status_code == 200
    assert set(response.json()["files"]) == {"review.json", "review.gpkg", "review.html"}
```

- [ ] **Step 3: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_cli.py project/tests/test_services_api.py -q`  
Expected: FAIL。

- [ ] **Step 4: 实现入口和路径安全**

上传模式只接受 `.gpkg`；PushPK 目录只允许服务器显式配置的根目录下路径。复用现有下载路径穿越防护。转换接口不得自动触发审查，避免改变现有 API 契约。

- [ ] **Step 5: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_cli.py project/tests/test_services_api.py -q`  
Expected: PASS。

- [ ] **Step 6: 提交**

```powershell
git add project/cad2gis/review/__init__.py project/scripts/run_design_review.py project/services/conversion_api.py project/tests
git commit -m "feat: 增加轻量设计审查服务入口"
```

### Task 11: 建立 GT 和指标计算

**Files:**
- Create: `project/cad2gis/review/metrics.py`
- Create: `project/data/ground_truth/review/README.md`
- Test: `project/tests/review/test_metrics.py`

**Interfaces:**
- Produces: `evaluate_review(results, gt_rows) -> ReviewMetrics`。
- Consumes GT columns: `DATASET,SOURCE_LAYER,SOURCE_ID,RULE_ID,EXPECTED_STATUS,REVIEWER_1,REVIEWER_2,FINAL_STATUS,EVIDENCE`。

- [ ] **Step 1: 写混淆矩阵测试**

```python
def test_metrics_exclude_review_from_pass_fail_accuracy():
    metrics = evaluate_review(
        results=[fail("1"), fail("2"), review("3")],
        gt_rows=[gt("1", "FAIL"), gt("2", "PASS"), gt("3", "FAIL")],
    )
    assert metrics.tp == 1
    assert metrics.fp == 1
    assert metrics.not_decided == 1
    assert metrics.precision == 0.5
```

- [ ] **Step 2: 运行测试确认失败**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_metrics.py -q`  
Expected: FAIL。

- [ ] **Step 3: 实现指标和冻结格式**

输出 TP/FP/FN/TN、precision、recall、规则级样本量、未判定数和 Wilson 95% CI。README 规定双人一致才冻结，不一致必须由第三人裁决；原始 PushPK 数据不复制进仓库。

- [ ] **Step 4: 运行测试确认通过**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/review/test_metrics.py -q`  
Expected: PASS。

- [ ] **Step 5: 提交**

```powershell
git add project/cad2gis/review/metrics.py project/data/ground_truth/review/README.md project/tests/review/test_metrics.py
git commit -m "feat: 建立审查真值与指标计算"
```

### Task 12: 全量试运行、规则确认和交付验收

**Files:**
- Modify: `project/config/review/rules.yaml`
- Create: `project/docs/gis/review/PushPK规则字段证据表_20260820.md`
- Create: `project/docs/gis/review/子赛题三验证报告_20260820.md`
- Modify: `project/docs/progress/ISSUES.md`
- Modify: `project/docs/progress/CHANGELOG.md`

**Interfaces:**
- Consumes: 组委会 PushPK 本地目录、当前 Morocco/Indonesia GPKG、双人复核 GT。
- Produces: 规则证据表、三套运行结果、指标报告和发布结论。

- [ ] **Step 1: 建立规则证据表**

逐条记录 `RULE_ID`、244 页规范章节、中文释义、适用图层、字段、阈值来源、确认人和状态。没有明确证据的规则保持 `PENDING/disabled`。

- [ ] **Step 2: 运行 PushPK 审查**

Run:

```powershell
project/.venv/Scripts/python.exe project/scripts/run_design_review.py `
  --input "D:\挑战杯\2026年挑战杯\组委会提供资料\PushPK_Dreieich_Mitte_Handwerk\PushPK_Dreieich Mitte_Handwerk" `
  --profile pushpk --output project/data/output/inspection/subtask3/pushpk
```

Expected: 生成 `review.json/review.gpkg/review.html`，源目录哈希不变。

- [ ] **Step 3: 运行 Morocco/Indonesia 审查**

分别使用 canonical GPKG，输出到 `project/data/output/inspection/subtask3/`；不得覆盖 `project/data/output/final`。

- [ ] **Step 4: GIS 双人复核关键风险样本**

每条正式规则至少复核 5 个正例、5 个负例；不足时加入有明确期望结果的人工注入夹具，但真实数据和合成数据分开统计。

- [ ] **Step 5: 运行全量验证**

Run:

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests -q --basetemp project/data/output/_tmp/pytest_review
project/.venv/Scripts/python.exe project/scripts/validate_current_deliveries.py
```

Expected: 全量测试零失败；现有 Morocco/Indonesia 交付验证通过。

- [ ] **Step 6: 检查验收指标**

只有满足 `confirmed_enabled_rules >= 16/20` 才报告目标规则覆盖率达到 80%；只有冻结 GT 的关键风险 precision 下限满足团队批准口径时，才在比赛材料中报告达到 95%。否则报告实际结果和样本数。

- [ ] **Step 7: 更新文档并提交**

```powershell
git add project/config/review project/docs/gis/review project/docs/progress/ISSUES.md project/docs/progress/CHANGELOG.md
git commit -m "docs: 完成子赛题三轻量审查验证闭环"
```

## 建议团队分工与节奏

| 阶段 | 工作日 | 主责 | 交付 |
|---|---:|---|---|
| 统一模型与规则目录 | 2 | 技术负责人＋开发1 | Tasks 1–2 |
| 双适配器 | 3 | 开发1＋GIS1 | Tasks 3–4 |
| 规则引擎与首批规则 | 5 | 开发2＋GIS2 | Tasks 5–8 |
| 输出、CLI、API | 3 | 开发1 | Tasks 9–10 |
| GT 与全量验证 | 4 | GIS组三人＋技术负责人 | Tasks 11–12 |
| 材料和演示 | 2 | 队长＋移动支援 | 报告、视频、答辩页 |

预计 19 个有效工作日。若时间压缩到 10 天，保留 Tasks 1–7、9、11–12，暂缓 FastAPI `/review`、状态机和红线闭环规则。

