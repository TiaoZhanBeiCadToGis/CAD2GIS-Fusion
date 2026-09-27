# EJA01-MRJ01 纤芯拓扑与证据追踪 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建覆盖完整 EJA01-MRJ01 的证据可追溯纤芯关系模型、双图拓扑、只读 QGIS 联动和网站查询，并为智能设计输出仅包含“明确可用”纤芯的安全输入。

**Architecture:** 在 `cad2gis.fibre_topology` 中实现唯一业务核心，从八层 GIS 和四类光学工作簿生成版本化 `fibre_topology.gpkg/json`。QGIS 插件和 FastAPI/React 网站只调用共享查询接口，不在界面层重复推断；源八层 GIS 和源工作簿始终只读。

**Tech Stack:** Python 3.12、dataclasses/Pydantic、openpyxl、GeoPandas/Pyogrio、SQLite/GeoPackage、Shapely、FastAPI、PyQGIS/PyQt、React 19、Vite 8、Node 内置测试。

**Spec:** `project/docs/superpowers/specs/2026-09-27-eja01-mrj01-fibre-topology-design.md`

## Global Constraints

- 第一版覆盖完整 `EJA01-MRJ01`，包括 `JAD-MAR-0001`、`JAD-MAR-0002` 及跨 PM 连接。
- 保持正式八层 GIS 的层名、记录和几何不变；新增内容只能进入独立版本化拓扑包的非空间表或展示层。
- 第一版所有 QGIS、HTTP 和网站交互只读，不提供正式熔接编辑或发布。
- `UNKNOWN`、冲突、仅空间邻近或仅编号相似的纤芯不得标记为 `AVAILABLE_CONFIRMED`。
- `available_confirmed_count` 只能来自逐芯明确证据，禁止用 `CAPACITE-used_count` 回填。
- 所有推导关系必须绑定 `ft_evidence` 或明确规则 ID；原始证据不可覆盖。
- GeoPackage 和 JSON 必须由 manifest 的 SHA-256、模式版本和项目代码共同约束。
- QGIS 和网站必须对同一个拓扑包返回一致的设备、光缆、状态汇总和追踪路径。
- 测试不得依赖用户正在 WPS 中打开的文件；测试夹具使用脱敏最小工作簿和合成 GeoPackage。

## Review Focus

- 同一纤芯在不同工作簿中出现冲突：保留双方证据，状态为 `CONFLICT/UNKNOWN`，测试归属 Task 3。
- 光缆容量存在但使用字段为空：不得显示0或全可用，测试归属 Task 5。
- 多条光缆几何完全重合但起终点不同：只建立 corridor 关系，不合并业务边，测试归属 Task 4。
- 光路存在环路或一个端点有多条已确认下一跳：追踪必须停止并返回明确原因，测试归属 Task 4。
- 拓扑包被替换、篡改或通过不安全路径加载：加载器拒绝，测试归属 Task 6。

---

## File Structure

### 新建核心包

- `project/cad2gis/fibre_topology/__init__.py`：稳定公共接口。
- `project/cad2gis/fibre_topology/models.py`：领域枚举、不可变记录和查询结果。
- `project/cad2gis/fibre_topology/sources.py`：GIS 与工作簿来源描述、哈希和读取边界。
- `project/cad2gis/fibre_topology/excel_parser.py`：四类工作簿的只读标准化解析。
- `project/cad2gis/fibre_topology/assembler.py`：跨来源匹配、证据绑定和冲突保留。
- `project/cad2gis/fibre_topology/graph.py`：物理图、纤芯图、重合通道和追踪。
- `project/cad2gis/fibre_topology/quality.py`：容量、端点、熔接、光路和汇总校验。
- `project/cad2gis/fibre_topology/package.py`：GeoPackage/JSON/manifest 原子写入和严格加载。
- `project/cad2gis/fibre_topology/query.py`：供 QGIS、API、网站和智能设计共享的只读查询门面。

### 新建/修改集成文件

- `project/services/conversion_api.py`：增加拓扑包生成和只读查询端点。
- `project/qgis_plugin/cad2gis_design/plugin.py`：注册独立光纤拓扑入口和纯 Python 会话。
- `project/qgis_plugin/cad2gis_design/fibre_adapter.py`：把共享查询结果转换为 QGIS 视图模型。
- `project/qgis_plugin/cad2gis_design/fibre_dock.py`：光纤拓扑 Dock。
- `web/src/api.js`：增加拓扑 API 客户端。
- `web/src/App.jsx`：增加 `/topology/:jobId` 路由。
- `web/src/components/FibreTopologyWorkbench.jsx`：网站拓扑工作台。
- `web/src/components/FibreTopologyWorkbench.css`：拓扑页面样式。
- `web/src/fibreTopology.js`：前端纯函数状态/树结构适配，供 Node 测试。

### 新建测试与夹具

- `project/tests/fibre_topology/conftest.py`
- `project/tests/fibre_topology/test_models.py`
- `project/tests/fibre_topology/test_excel_parser.py`
- `project/tests/fibre_topology/test_assembler.py`
- `project/tests/fibre_topology/test_graph.py`
- `project/tests/fibre_topology/test_quality.py`
- `project/tests/fibre_topology/test_package.py`
- `project/tests/fibre_topology/test_query.py`
- `project/tests/fibre_topology/test_eja01_mrj01_acceptance.py`
- `project/tests/design/test_qgis_fibre_integration.py`
- `project/tests/test_fibre_topology_api.py`
- `web/src/fibreTopology.test.js`

---

### Task 1: 领域模型与状态语义

**Files:**
- Create: `project/cad2gis/fibre_topology/__init__.py`
- Create: `project/cad2gis/fibre_topology/models.py`
- Create: `project/tests/fibre_topology/test_models.py`

**Interfaces:**
- Consumes: 无。
- Produces: `ServiceState`、`ConnectionState`、`RelationStatus`、`RouteStatus`、`EvidenceRef`、`CableTube`、`Fibre`、`FibreEndpoint`、`Splice`、`Termination`、`NodeEvent`、`Route`、`RouteMember`、`CorridorMember`、`QualityIssue`、`TopologyDataset`。

- [ ] **Step 1: 写状态正交性和不可变记录的失败测试**

```python
def test_unknown_is_not_available_and_connection_state_is_independent():
    fibre = Fibre(
        fibre_id="C1:T01:F01", cable_code="C1", tube_no=1,
        fibre_no=1, global_no=1, service_state=ServiceState.UNKNOWN,
        connection_state=ConnectionState.SPLICED,
    )
    assert fibre.service_state is ServiceState.UNKNOWN
    assert fibre.connection_state is ConnectionState.SPLICED
    assert not fibre.is_available_for_design

def test_stable_fibre_id_uses_two_digit_tube_and_fibre():
    assert make_fibre_id("CDI-JAD-MAR-01-1006", 1, 1) == \
        "CDI-JAD-MAR-01-1006:T01:F01"
```

- [ ] **Step 2: 运行测试确认失败**

Run from `project/`: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_models.py -v`

Expected: FAIL，模块或类型尚不存在。

- [ ] **Step 3: 实现最小领域模型**

在 `models.py` 实现：

```python
def make_fibre_id(cable_code: str, tube_no: int, fibre_no: int) -> str: ...

@dataclass(frozen=True)
class Fibre:
    fibre_id: str
    cable_code: str
    tube_no: int
    fibre_no: int
    global_no: int | None
    service_state: ServiceState
    connection_state: ConnectionState
    certainty: RelationStatus = RelationStatus.UNKNOWN

    @property
    def is_available_for_design(self) -> bool: ...
```

所有 ID 去除首尾空白但保留原始大小写；Tube/Fibre 必须为正整数；`is_available_for_design` 仅在 `AVAILABLE_CONFIRMED + CONFIRMED` 时为真。

- [ ] **Step 4: 运行模型测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_models.py -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add project/cad2gis/fibre_topology project/tests/fibre_topology/test_models.py
git commit -m "feat: define evidence-backed fibre topology model"
```

---

### Task 2: GIS 与四类工作簿标准化解析

**Files:**
- Create: `project/cad2gis/fibre_topology/sources.py`
- Create: `project/cad2gis/fibre_topology/excel_parser.py`
- Create: `project/tests/fibre_topology/conftest.py`
- Create: `project/tests/fibre_topology/test_excel_parser.py`

**Interfaces:**
- Consumes: Task 1 的枚举和 `EvidenceRef`。
- Produces: `SourceBundle`、`RawCableRecord`、`RawOpticalRelation`、`RawTerminationRecord`、`parse_source_bundle(paths: SourcePaths) -> SourceBundle`。

- [ ] **Step 1: 创建脱敏最小工作簿夹具和失败测试**

```python
def test_parser_preserves_blank_usage_and_cell_evidence(source_paths):
    bundle = parse_source_bundle(source_paths)
    cable = bundle.cables_by_code["CTR-JAD-MAR-01-1002"]
    assert cable.capacity == 24
    assert cable.used is None
    assert cable.available is None
    assert cable.origin == "BPE-JAD-MAR-1003"
    assert cable.extremity == "JAD-MAR-0002"
    assert cable.evidence["capacity"].field_name == "CAPACITE"

def test_plan_de_baie_maps_position_without_inventing_splice(source_paths):
    bundle = parse_source_bundle(source_paths)
    item = bundle.terminations[0]
    assert (item.tray_code, item.tray_position, item.tube_no, item.fibre_no) == \
        ("TDI01-MRJ01-A", 1, 1, 1)
    assert bundle.splices == ()
```

- [ ] **Step 2: 运行解析测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_excel_parser.py -v`

Expected: FAIL，解析器不存在。

- [ ] **Step 3: 实现来源边界和只读解析器**

实现：

```python
@dataclass(frozen=True)
class SourcePaths:
    gis_path: Path
    routes_optiques: Path
    plans_de_boite: Path
    plan_de_baie: Path
    synoptique: Path

def parse_source_bundle(paths: SourcePaths) -> SourceBundle: ...
```

要求：

- `openpyxl.load_workbook(..., read_only=True, data_only=True)`。
- 保留工作表名、单元格范围和文件 SHA-256。
- 空白保持 `None`，不转0。
- 标题匹配允许法语重音、空格、下划线差异，但必须记录原始标题。
- 不以编号相似生成熔接；只输出标准化原始记录。
- GIS 支持 `.gpkg` 和 Shapefile 目录，字段别名沿用现有 `NB_FIBRE_U/NB_FIBRE_D` 兼容策略。

- [ ] **Step 4: 运行解析测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_excel_parser.py -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add project/cad2gis/fibre_topology/sources.py project/cad2gis/fibre_topology/excel_parser.py project/tests/fibre_topology
git commit -m "feat: parse optical workbooks with cell evidence"
```

---

### Task 3: 关系装配、证据绑定与冲突保留

**Files:**
- Create: `project/cad2gis/fibre_topology/assembler.py`
- Create: `project/tests/fibre_topology/test_assembler.py`

**Interfaces:**
- Consumes: `SourceBundle`、Task 1 领域模型。
- Produces: `assemble_topology(bundle: SourceBundle, *, project_code: str) -> TopologyDataset`。

- [ ] **Step 1: 写已确认关系、缺失和冲突测试**

```python
def test_exact_fibre_relation_becomes_confirmed_and_keeps_all_evidence(bundle):
    dataset = assemble_topology(bundle, project_code="EJA01-MRJ01")
    splice = dataset.splice_by_endpoints("1006:T01:F01:A", "0001:T01:F01:B")
    assert splice.status is RelationStatus.CONFIRMED
    assert len(dataset.evidence_for("splice", splice.splice_id)) >= 1

def test_conflicting_workbooks_do_not_choose_a_winner(conflicting_bundle):
    dataset = assemble_topology(conflicting_bundle, project_code="EJA01-MRJ01")
    fibre = dataset.fibre("C1:T01:F01")
    assert fibre.service_state is ServiceState.UNKNOWN
    assert dataset.issues_for(fibre.fibre_id)[0].code == "CONFLICTING_FIBRE_STATE"
    assert len(dataset.evidence_for("fibre", fibre.fibre_id)) == 2
```

- [ ] **Step 2: 运行装配测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_assembler.py -v`

Expected: FAIL，装配器不存在。

- [ ] **Step 3: 实现确定性装配**

实现：

```python
def assemble_topology(
    bundle: SourceBundle,
    *,
    project_code: str,
    schema_version: str = "1.0",
) -> TopologyDataset: ...
```

匹配键依次使用完整 cable code、node code、Tube/Fibre、端点角色和托盘位置。相同键的相同结论合并证据；不同结论生成冲突，不按文件顺序覆盖。所有集合在输出前按稳定 ID 排序。

- [ ] **Step 4: 运行装配测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_assembler.py -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add project/cad2gis/fibre_topology/assembler.py project/tests/fibre_topology/test_assembler.py
git commit -m "feat: assemble fibre relations without hiding conflicts"
```

---

### Task 4: 双图、重合光缆束和端到端追踪

**Files:**
- Create: `project/cad2gis/fibre_topology/graph.py`
- Create: `project/tests/fibre_topology/test_graph.py`

**Interfaces:**
- Consumes: `TopologyDataset`。
- Produces: `PhysicalGraph`、`FibreGraph`、`TraceResult`、`build_physical_graph()`、`build_fibre_graph()`、`trace_fibre()`、`find_corridor_members()`。

- [ ] **Step 1: 写追踪、歧义、环路和重合测试**

```python
def test_trace_returns_ordered_end_to_end_members(dataset_1006):
    graph = build_fibre_graph(dataset_1006)
    result = trace_fibre(graph, "CDI-JAD-MAR-01-1006:T01:F01", direction="DOWNSTREAM")
    assert result.status is RouteStatus.COMPLETE
    assert [m.object_code for m in result.members] == [
        "JAD-MAR-0001", "CDI-JAD-MAR-01-1006", "BPE-JAD-MAR-1006",
        "CDI-JAD-MAR-01-0001", "PBO-JAD-MAR-0001",
    ]

def test_overlap_never_merges_cable_identity(overlap_dataset):
    members = find_corridor_members(overlap_dataset, "UNF-INF-0001")
    assert [m.cable_code for m in members] == ["C1006", "C1008", "C1010"]
    assert len(build_physical_graph(overlap_dataset).edges) == 3

def test_trace_stops_on_cycle_or_confirmed_fork(cyclic_dataset):
    result = trace_fibre(build_fibre_graph(cyclic_dataset), "C1:T01:F01", direction="DOWNSTREAM")
    assert result.status in {RouteStatus.CONFLICT, RouteStatus.AMBIGUOUS}
    assert result.stop_reason in {"CYCLE_DETECTED", "MULTIPLE_CONFIRMED_NEXT_HOPS"}
```

- [ ] **Step 2: 运行图测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_graph.py -v`

Expected: FAIL，图模块不存在。

- [ ] **Step 3: 实现图构建和有界追踪**

实现：

```python
def build_physical_graph(dataset: TopologyDataset) -> PhysicalGraph: ...
def build_fibre_graph(dataset: TopologyDataset) -> FibreGraph: ...
def trace_fibre(
    graph: FibreGraph,
    fibre_id: str,
    *,
    direction: Literal["UPSTREAM", "DOWNSTREAM", "BOTH"] = "BOTH",
    max_hops: int = 512,
) -> TraceResult: ...
def find_corridor_members(dataset: TopologyDataset, corridor_id: str) -> tuple[CorridorMember, ...]: ...
```

追踪采用确定性邻接表；已访问端点集合防环；零下一跳返回 `PARTIAL`；多条已确认下一跳返回 `AMBIGUOUS`；任何结果都包含最后已证实成员和问题 ID。

- [ ] **Step 4: 运行图测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_graph.py -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add project/cad2gis/fibre_topology/graph.py project/tests/fibre_topology/test_graph.py
git commit -m "feat: trace physical and fibre topology graphs"
```

---

### Task 5: 容量账本、NB_SPLICES 与质量规则

**Files:**
- Create: `project/cad2gis/fibre_topology/quality.py`
- Create: `project/tests/fibre_topology/test_quality.py`

**Interfaces:**
- Consumes: `TopologyDataset`、Task 4 图结果。
- Produces: `CapacitySummary`、`SpliceSummary`、`validate_topology()`、`summarize_cable_capacity()`、`summarize_boite_splices()`。

- [ ] **Step 1: 写未知容量和熔接对账测试**

```python
def test_blank_usage_remains_unknown_not_zero_or_available(dataset_with_1002):
    summary = summarize_cable_capacity(dataset_with_1002, "CTR-JAD-MAR-01-1002")
    assert summary.capacity == 24
    assert summary.used_count is None
    assert summary.available_confirmed_count is None
    assert summary.unknown_count == 24
    assert not summary.design_eligible

def test_splice_summary_keeps_source_and_derived_values(splice_dataset):
    summary = summarize_boite_splices(splice_dataset, "BPE-JAD-MAR-1006")
    assert summary.source_value == 84
    assert summary.derived_value == 82
    assert summary.difference == -2
    assert "NB_SPLICES_MISMATCH" in summary.issue_codes
```

- [ ] **Step 2: 运行质量测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_quality.py -v`

Expected: FAIL，质量模块不存在。

- [ ] **Step 3: 实现汇总和质量规则**

实现：

```python
def summarize_cable_capacity(dataset: TopologyDataset, cable_code: str) -> CapacitySummary: ...
def summarize_boite_splices(dataset: TopologyDataset, node_code: str) -> SpliceSummary: ...
def validate_topology(dataset: TopologyDataset) -> tuple[QualityIssue, ...]: ...
```

校验至少包含：容量越界、重复 global fibre、非法 Tube/Fibre、端点不存在、同端点多重确认熔接、悬空端接、环路、跨 PM 归属异常、`NB_SPLICES` 不一致、状态覆盖不完整。显式空值保持 `None`；只有逐芯全集存在时才可由逐芯状态精确计算各桶。

- [ ] **Step 4: 运行质量测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_quality.py -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add project/cad2gis/fibre_topology/quality.py project/tests/fibre_topology/test_quality.py
git commit -m "feat: add fibre capacity and splice reconciliation"
```

---

### Task 6: 版本化拓扑包写入与严格加载

**Files:**
- Create: `project/cad2gis/fibre_topology/package.py`
- Create: `project/tests/fibre_topology/test_package.py`

**Interfaces:**
- Consumes: 完整 `TopologyDataset` 和质量结果。
- Produces: `write_topology_package()`、`load_topology_package()`、`TopologyPackage`。

- [ ] **Step 1: 写无损往返、篡改和路径安全测试**

```python
def test_package_roundtrip_writes_attribute_tables_and_manifest(dataset, tmp_path):
    manifest = write_topology_package(dataset, tmp_path / "topology")
    loaded = load_topology_package(tmp_path / "topology")
    assert loaded.dataset.to_record() == dataset.to_record()
    assert manifest["publication_status"] == "NOT_PUBLISHED"
    assert set(manifest["files"]) == {
        "fibre_topology.gpkg", "fibre_topology.json", "quality_report.json"
    }

def test_package_rejects_hash_mismatch(dataset, tmp_path):
    write_topology_package(dataset, tmp_path / "topology")
    (tmp_path / "topology" / "fibre_topology.json").write_text("{}")
    with pytest.raises(TopologyPackageError, match="HASH_MISMATCH"):
        load_topology_package(tmp_path / "topology")
```

- [ ] **Step 2: 运行包测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_package.py -v`

Expected: FAIL，包模块不存在。

- [ ] **Step 3: 实现原子写入和只读验证**

实现：

```python
def write_topology_package(
    dataset: TopologyDataset,
    destination: Path,
    *,
    quality_issues: Sequence[QualityIssue] = (),
) -> Mapping[str, Any]: ...

def load_topology_package(directory: Path) -> TopologyPackage: ...
```

要求参考 `cad2gis.design.writers` 的安全模式：目标已存在则拒绝、临时目录完成后原子重命名、SQLite 句柄在 Windows 重命名前关闭、固定文件白名单、拒绝符号链接、SHA-256 校验、JSON 与 GPKG 表逐行一致。GeoPackage 保留八层空间事实的只读副本引用或包外绑定，不复制成新的业务几何。

- [ ] **Step 4: 运行包测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_package.py -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add project/cad2gis/fibre_topology/package.py project/tests/fibre_topology/test_package.py
git commit -m "feat: write versioned fibre topology packages"
```

---

### Task 7: 共享只读查询门面与智能设计安全输入

**Files:**
- Create: `project/cad2gis/fibre_topology/query.py`
- Modify: `project/cad2gis/fibre_topology/__init__.py`
- Create: `project/tests/fibre_topology/test_query.py`

**Interfaces:**
- Consumes: `TopologyPackage`、Task 4 图和 Task 5 汇总。
- Produces: `FibreTopologyQuery` 及 `TopologyOverview`、`ObjectDetails`、`DesignAvailability` DTO。

- [ ] **Step 1: 写 QGIS/API 共用结果和智能设计过滤测试**

```python
def test_query_filters_pm_and_searches_exact_codes(package):
    query = FibreTopologyQuery(package)
    overview = query.overview(pm_code="JAD-MAR-0001")
    assert all(edge.ref_pm == "JAD-MAR-0001" for edge in overview.edges)
    assert query.search("1006")[0].object_code == "CDI-JAD-MAR-01-1006"

def test_design_availability_excludes_unknown_reserved_and_conflict(package):
    result = FibreTopologyQuery(package).design_availability("CDI-JAD-MAR-01-1006")
    assert all(item.service_state == "AVAILABLE_CONFIRMED" for item in result.fibres)
    assert "UNKNOWN" in result.excluded_reasons
```

- [ ] **Step 2: 运行查询测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_query.py -v`

Expected: FAIL，查询门面不存在。

- [ ] **Step 3: 实现查询门面**

实现：

```python
class FibreTopologyQuery:
    def __init__(self, package: TopologyPackage): ...
    def overview(self, *, pm_code: str | None = None) -> TopologyOverview: ...
    def search(self, text: str, *, limit: int = 50) -> tuple[SearchHit, ...]: ...
    def object_details(self, object_code: str) -> ObjectDetails: ...
    def fibre_matrix(self, cable_code: str) -> FibreMatrix: ...
    def trace(self, fibre_id: str, *, direction: str = "BOTH") -> TraceResult: ...
    def corridor(self, cable_code: str) -> CorridorView: ...
    def design_availability(self, cable_code: str) -> DesignAvailability: ...
```

所有 DTO 提供 `to_record()`，JSON 字段顺序和排序稳定；搜索大小写不敏感但不做模糊自动连接。

- [ ] **Step 4: 运行查询测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_query.py -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add project/cad2gis/fibre_topology/query.py project/cad2gis/fibre_topology/__init__.py project/tests/fibre_topology/test_query.py
git commit -m "feat: expose shared fibre topology queries"
```

---

### Task 8: FastAPI 只读拓扑接口

**Files:**
- Modify: `project/services/conversion_api.py`
- Create: `project/tests/test_fibre_topology_api.py`

**Interfaces:**
- Consumes: `load_topology_package()` 和 `FibreTopologyQuery`。
- Produces: 生成端点及 `/jobs/{job_id}/topology/*` 只读端点。

- [ ] **Step 1: 写 API 契约和路径安全失败测试**

```python
def test_topology_overview_and_trace_are_read_only(client, topology_job):
    overview = client.get(f"/jobs/{topology_job}/topology?pm=JAD-MAR-0001")
    assert overview.status_code == 200
    assert overview.json()["project_code"] == "EJA01-MRJ01"
    trace = client.get(
        f"/jobs/{topology_job}/topology/fibres/"
        "CDI-JAD-MAR-01-1006%3AT01%3AF01/trace"
    )
    assert trace.status_code == 200
    assert trace.json()["status"] in {"COMPLETE", "PARTIAL"}

def test_topology_api_rejects_untrusted_server_path(client):
    response = client.post("/jobs/x/topology/build", json={"source_path": "C:/secret"})
    assert response.status_code == 422
```

- [ ] **Step 2: 运行 API 测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_fibre_topology_api.py -v`

Expected: FAIL，端点不存在。

- [ ] **Step 3: 实现固定任务目录内的 API**

增加：

- `POST /jobs/{job_id}/topology/build`：只从任务 manifest 已登记输入生成，不接受任意绝对路径。
- `GET /jobs/{job_id}/topology?pm=`。
- `GET /jobs/{job_id}/topology/search?q=`。
- `GET /jobs/{job_id}/topology/objects/{object_code}`。
- `GET /jobs/{job_id}/topology/cables/{cable_code}/fibres`。
- `GET /jobs/{job_id}/topology/fibres/{fibre_id}/trace?direction=`。
- `GET /jobs/{job_id}/topology/cables/{cable_code}/corridor`。
- `GET /jobs/{job_id}/topology/quality`。

复用 `_design_operation_lock` 的锁和安全目录模式，但使用独立 `topology` 子目录和锁资源；所有错误返回稳定 `code/message/context`，不泄露服务器绝对路径。

- [ ] **Step 4: 运行 API 与既有服务测试**

Run: `.venv/Scripts/python.exe -m pytest tests/test_fibre_topology_api.py tests/test_services_api.py -q`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add project/services/conversion_api.py project/tests/test_fibre_topology_api.py
git commit -m "feat: expose read-only fibre topology API"
```

---

### Task 9: QGIS 光纤拓扑会话、适配器与 Dock

**Files:**
- Create: `project/qgis_plugin/cad2gis_design/fibre_adapter.py`
- Create: `project/qgis_plugin/cad2gis_design/fibre_dock.py`
- Modify: `project/qgis_plugin/cad2gis_design/plugin.py`
- Modify: `project/qgis_plugin/cad2gis_design/metadata.txt`
- Create: `project/tests/design/test_qgis_fibre_integration.py`

**Interfaces:**
- Consumes: `FibreTopologyQuery` DTO。
- Produces: `FibreTopologySession`、`FibreQgisAdapter`、`FibreTopologyDock`。

- [ ] **Step 1: 写不依赖 QGIS 运行时的会话和视图模型测试**

```python
def test_qgis_session_selects_pm_object_and_fibre_without_mutation(package_dir):
    session = FibreTopologySession()
    session.load(package_dir)
    session.select_pm("JAD-MAR-0001")
    payload = session.select_object("CDI-JAD-MAR-01-1006")
    assert payload["capacity"] == 144
    assert len(payload["fibre_matrix"]["tubes"]) == 12
    trace = session.select_fibre("CDI-JAD-MAR-01-1006:T01:F01")
    assert trace["members"]
    assert not session.dirty

def test_corridor_preview_offsets_are_display_only(package_dir):
    session = FibreTopologySession()
    session.load(package_dir)
    before = session.package_fingerprint
    preview = session.corridor_preview("CDI-JAD-MAR-01-1006")
    assert len(preview["members"]) > 1
    assert session.package_fingerprint == before
```

- [ ] **Step 2: 运行 QGIS 集成测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/design/test_qgis_fibre_integration.py -v`

Expected: FAIL，新模块不存在。

- [ ] **Step 3: 实现纯 Python 会话和 QGIS 适配器**

实现：

```python
class FibreTopologySession:
    def load(self, directory: str | Path) -> None: ...
    def select_pm(self, pm_code: str | None) -> dict: ...
    def search(self, text: str) -> list[dict]: ...
    def select_object(self, object_code: str) -> dict: ...
    def select_fibre(self, fibre_id: str) -> dict: ...
    def corridor_preview(self, cable_code: str) -> dict: ...
```

`fibre_adapter.py` 只生成 QGIS 内存预览记录和地图高亮所需的源 feature ID，不复制业务规则。

- [ ] **Step 4: 实现 Dock 和插件菜单入口**

`FibreTopologyDock` 包含 PM 下拉框、搜索框、结果列表、拓扑树、Tube/Fibre 表格、详情/证据/问题页签、重合光缆列表和“临时展开”按钮。所有文本使用纯文本渲染；关闭 Dock 不修改数据；预览层名称加固定前缀并只删除自身创建的图层。

- [ ] **Step 5: 运行 QGIS 纯 Python 集成和既有审核回归测试**

Run: `.venv/Scripts/python.exe -m pytest tests/design/test_qgis_fibre_integration.py tests/design/test_qgis_review_integration.py -q`

Expected: PASS，现有候选审核入口行为不变。

- [ ] **Step 6: 在 QGIS 中执行手工烟雾验证**

验证：加载包、切换两个 PM、搜索1006、选择 Tube1/Fibre1、查看证据、展开重合光缆、关闭并重开 Dock。确认源图层编辑状态和要素计数未变化。

- [ ] **Step 7: 提交**

```bash
git add project/qgis_plugin/cad2gis_design project/tests/design/test_qgis_fibre_integration.py
git commit -m "feat: add read-only QGIS fibre topology explorer"
```

---

### Task 10: 网站拓扑工作台

**Files:**
- Modify: `web/src/api.js`
- Modify: `web/src/App.jsx`
- Create: `web/src/fibreTopology.js`
- Create: `web/src/fibreTopology.test.js`
- Create: `web/src/components/FibreTopologyWorkbench.jsx`
- Create: `web/src/components/FibreTopologyWorkbench.css`

**Interfaces:**
- Consumes: Task 8 HTTP JSON。
- Produces: `/topology/:jobId` 页面和纯函数 `buildTopologyTree()`、`capacityBuckets()`、`fibreCellState()`。

- [ ] **Step 1: 写前端纯函数失败测试**

```javascript
test('unknown usage never becomes available', () => {
  const buckets = capacityBuckets({ capacity: 24, used_count: null, available_confirmed_count: null })
  assert.equal(buckets.unknown, 24)
  assert.equal(buckets.availableConfirmed, null)
})

test('tree keeps overlapping cables as separate edges', () => {
  const tree = buildTopologyTree(overlapFixture)
  assert.deepEqual(tree.edges.map((edge) => edge.code), ['C1006', 'C1008', 'C1010'])
})
```

- [ ] **Step 2: 添加 `node --test` 脚本并确认测试失败**

Modify `web/package.json` scripts with `"test": "node --test src/fibreTopology.test.js"`。

Run from `web/`: `npm test`

Expected: FAIL，纯函数不存在。

- [ ] **Step 3: 实现前端纯函数和 API 客户端**

在 `api.js` 增加 `getTopologyOverview`、`searchTopology`、`getTopologyObject`、`getFibreMatrix`、`traceFibre`、`getTopologyQuality`。所有参数使用 `encodeURIComponent`；AbortSignal 透传；不在前端重算证据状态。

- [ ] **Step 4: 实现拓扑工作台页面**

页面包含 PM 切换、搜索、全网拓扑、对象详情、Tube/Fibre 矩阵、光路、证据和质量问题。容量图例固定区分在用、明确可用、预留、连接占用、未知；未知不得使用绿色。网络规模大时默认折叠到 BPE 层，用户展开 PBO。

- [ ] **Step 5: 增加路由并运行测试、lint 和构建**

Run from `web/`:

```bash
npm test
npm run lint
npm run build
```

Expected: 全部成功，Vite 生成生产构建。

- [ ] **Step 6: 浏览器验证关键交互**

验证两个 PM 切换、搜索、未知状态、重合光缆列表、键盘导航、窄屏布局和 API 失败提示。确认页面错误不会修改后台任务。

- [ ] **Step 7: 提交**

```bash
git add web/package.json web/src
git commit -m "feat: add web fibre topology workbench"
```

---

### Task 11: EJA01-MRJ01 全量基线与端到端验收

**Files:**
- Create: `project/tests/fibre_topology/test_eja01_mrj01_acceptance.py`
- Create: `project/config/fibre_topology/eja01_mrj01.yaml`
- Modify: `project/docs/ARCHITECTURE.md`
- Modify: `web/README.md`
- Modify: `project/qgis_plugin/tracenet_cad2gis/README.md`

**Interfaces:**
- Consumes: Tasks 1–10 全部公共接口。
- Produces: 项目配置、受控全量验收、使用说明和正式架构边界。

- [ ] **Step 1: 写基于外部参考资料存在时运行的验收测试**

```python
def test_eja01_mrj01_baseline_keeps_known_unknowns(eja01_source_paths, tmp_path):
    bundle = parse_source_bundle(eja01_source_paths)
    dataset = assemble_topology(bundle, project_code="EJA01-MRJ01")
    package_dir = tmp_path / "topology"
    write_topology_package(dataset, package_dir, quality_issues=validate_topology(dataset))
    query = FibreTopologyQuery(load_topology_package(package_dir))
    assert {item.code for item in query.overview().pm_nodes} >= {
        "JAD-MAR-0001", "JAD-MAR-0002"
    }
    assert query.object_details("CTR-JAD-MAR-01-1002").capacity.used_count is None
    assert query.object_details("CTR-JAD-MAR-01-1002").capacity.available_confirmed_count is None
```

当参考目录未配置时测试应 `pytest.skip`，不能复制竞赛原始资料进 Git。

- [ ] **Step 2: 添加项目配置并运行全量验收**

配置明确工作簿角色、GIS 入口、字段别名、默认模块大小的证据状态，以及不参与自动连接的编号规则。

Run from `project/`: `.venv/Scripts/python.exe -m pytest tests/fibre_topology/test_eja01_mrj01_acceptance.py -v`

Expected: 在已配置参考资料的机器上 PASS；缺资料机器明确 SKIP。

- [ ] **Step 3: 运行聚焦 Python 回归**

Run:

```bash
.venv/Scripts/python.exe -m pytest \
  tests/fibre_topology \
  tests/test_fibre_topology_api.py \
  tests/design/test_qgis_fibre_integration.py \
  tests/design/test_qgis_review_integration.py \
  tests/test_fibre_allocation_audit.py \
  tests/test_layer5c_topology.py -q
```

Expected: PASS，无源八层字段语义回归。

- [ ] **Step 4: 运行网站回归**

Run from `web/`: `npm test && npm run lint && npm run build`

Expected: PASS。

- [ ] **Step 5: 执行跨入口一致性验收**

对固定对象 `CDI-JAD-MAR-01-1006`、`CDI-JAD-MAR-01-0013`、`CTR-JAD-MAR-01-1002`，记录核心查询、FastAPI、QGIS 会话和网站显示的容量桶及追踪成员，要求完全一致。检查 QGIS 临时展开前后 GeoPackage 哈希不变。

- [ ] **Step 6: 更新架构和操作文档**

文档必须说明：想法来源、双图差异、状态语义、未知政策、证据查看、QGIS 操作、网站操作、智能设计输入限制、如何重建拓扑包、如何解释 `NB_SPLICES` 差异。

- [ ] **Step 7: 最终提交**

```bash
git add project/config/fibre_topology project/tests/fibre_topology/test_eja01_mrj01_acceptance.py project/docs/ARCHITECTURE.md web/README.md project/qgis_plugin/tracenet_cad2gis/README.md
git commit -m "docs: finalize EJA01 fibre topology delivery"
```

---

## Delivery Milestones

### M1：可信数据核心

完成 Tasks 1–6。交付关系表、证据、双图、质量报告和版本化拓扑包；即使没有 UI，也能稳定回答查询。

### M2：共享查询与 QGIS

完成 Tasks 7–9。QGIS 可以加载完整 EJA01-MRJ01，切换两个 PM、搜索对象、查看矩阵和追踪光路。

### M3：网站与全量验收

完成 Tasks 10–11。网站与 QGIS 使用同一查询语义，并完成真实参考资料的端到端对账。

## Final Acceptance Gate

- Python 聚焦测试、网站测试、lint、build 全部通过。
- EJA01-MRJ01 两个 PM 可加载并搜索。
- `CTR-JAD-MAR-01-1002` 不被误标为全空闲。
- 重合光缆保持独立身份且可临时展开。
- 光路在证据缺口处停止并显示 `PARTIAL/UNKNOWN`。
- `NB_SPLICES` 有源值、计算值、差异和明细。
- QGIS、API、网站的固定样例结果一致。
- 构建和浏览不改变源八层 GIS、工作簿或拓扑包哈希。
- 智能设计输入只含 `AVAILABLE_CONFIRMED + CONFIRMED` 纤芯。
