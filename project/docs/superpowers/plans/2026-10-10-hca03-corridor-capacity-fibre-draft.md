# HCA03 Corridor, Capacity, and Fibre Draft Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend the existing HCA03 dual-track MVP from 39 logical building-access candidates to evidence-backed carrier alternatives, four comparable schemes, gated cable-capacity requirements, scenario-only fibre drafts, and post-freeze hidden-truth evaluation.

**Architecture:** Reuse one generic explicit-carrier graph for EJA02 and HCA03, but keep the unproved building-to-chamber segment as an access gap rather than a cable. Generate per-PBO route alternatives first, select global schemes with deterministic objectives second, and only then derive capacity and fibre drafts under an explicit conservative/test mode gate. Keep hidden truth behind an opaque post-freeze evaluation handle and preserve the existing HCA03 APIs for backward compatibility.

**Tech Stack:** Python 3.11+, GeoPandas, Shapely, SciPy `optimize.milp`, PyYAML, pytest, existing `cad2gis.design`, `cad2gis.fibre_topology`, and survey-scenario contracts.

**Spec:** `project/docs/superpowers/specs/2026-10-10-hca03-corridor-capacity-fibre-draft.md`

## Global Constraints

- Execution is native in the current isolated worktree; do not use subagents.
- The route core may use only public `PTECH.TYPE=CHAMBRE` and public `INFRASTRUCTURE.TYPE=SOUTERRAIN` whose status is `DEPLOYE` and whose endpoint codes resolve exactly.
- A geometric crossing is not a graph connection; a building/PBO-to-chamber straight segment is an `access_gap`, never an approved CABLE.
- Every result remains `construction_grade=false` and `end_to_end_complete=false` until entrance, road, ownership, crossing, and approval evidence exists.
- Planning must not read target `IMB.BPE_CODE`, hidden BOITE/CABLE/ZPM/ZNRO, review repairs, or hidden-truth metrics.
- `required_service_units` may be derived from demand, but `required_fibres` stays unknown in conservative mode because splitter and port rules are unconfirmed.
- The 16-core/modulo-4 branch and one-service-unit-per-fibre mapping run only under explicit `SCENARIO_TEST` and remain `TEST_ASSUMPTION`.
- Candidate fibre records never become confirmed `TopologyDataset` records and never create upstream splices, splitters, ODF/OLT, rack, tray, port, or optical-budget data.
- `NB_FIBRE_U/D` is retained as ambiguous source evidence and is never consumed as available capacity.
- Source GeoDataFrames remain immutable; identical normalized input and rules produce stable candidate and snapshot digests.
- No formal GPKG, Shapefile, QGZ, source mutation, push, merge, or change to `develop`.
- Existing EJA02, HCA02, and HCA03 dual-track behavior remains backward compatible.

## Review Focus

- Lines that cross geometrically without shared endpoint codes must remain disconnected; Task 1 adds the regression test.
- Missing CRS, duplicate codes, an empty carrier graph, or a BPE that cannot be exactly anchored and rooted must block or exclude the affected route without fabricating a straight-line cable; Task 2 tests each case.
- The load-balancing optimizer must reject infeasible/unsolved models and return the same assignment under row and candidate reordering; Task 3 tests solver status and determinism.
- Demand must not silently become a physical fibre count in conservative mode, and `NB_FIBRE_U/D` must not be treated as spare capacity; Task 4 tests both gates.
- Hidden truth must be unusable before a candidate snapshot is frozen and unresolved/`NR` truth must be reported as unavailable rather than counted as a miss; Task 7 tests both cases.

---

### Task 1: Shared explicit-carrier graph and stage contracts

**Files:**
- Modify: `project/cad2gis/design/access_planning.py`
- Modify: `project/cad2gis/design/stages.py`
- Modify: `project/tests/design/test_access_planning.py`
- Modify: `project/tests/design/test_stages.py`

**Interfaces:**
- Consumes: public PTECH and INFRASTRUCTURE GeoDataFrames.
- Produces: `PublicCarrierGraph.from_layers(ptech, infrastructure, *, required_status="DEPLOYE")`, `PublicCarrierGraph.node_point(node_id)`, `PublicCarrierGraph.connected_components()`, and new stages `SCHEME_SELECTION` and `FIBRE_DRAFT`.

- [ ] **Step 1: Write failing generic-carrier tests**

Add tests asserting that `from_layers(...)` reproduces the current EJA02 node/edge/path result, excludes non-chamber/non-underground/non-deployed resources, raises a contract error for missing or inconsistent CRS, rejects duplicate non-identical node codes, and does not connect two crossing lines without shared endpoint codes.

- [ ] **Step 2: Run the focused tests to verify RED**

Run: `python -m pytest project/tests/design/test_access_planning.py -q`

Expected: FAIL because `from_layers`, `node_point`, and `connected_components` do not exist and current construction does not expose duplicate/CRS validation.

- [ ] **Step 3: Implement the generic carrier entry point**

Add the exact signature:

```python
@classmethod
def from_layers(
    cls,
    ptech: gpd.GeoDataFrame,
    infrastructure: gpd.GeoDataFrame,
    *,
    required_status: str = "DEPLOYE",
) -> PublicCarrierGraph: ...
```

Make `from_planner_input(...)` delegate to it. Add `node_point(node_id: str) -> Point` and `connected_components() -> tuple[tuple[str, ...], ...]`. Return copies or immutable values only; do not expose mutable graph dictionaries.

- [ ] **Step 4: Add the two stage values and dependency order**

Insert `SCHEME_SELECTION` after `CARRIER_ROUTING` and `FIBRE_DRAFT` after `CABLE_CAPACITY`. Update `DEFAULT_STAGE_DEPENDENCIES` to keep one acyclic chain ending at `FINAL_REVIEW`, and update the fixed-order/dependency tests.

- [ ] **Step 5: Run shared routing and stage regressions**

Run: `python -m pytest project/tests/design/test_access_planning.py project/tests/design/test_eja02_routing.py project/tests/design/test_stages.py -q`

Expected: all tests pass with unchanged EJA02 paths and candidate IDs.

- [ ] **Step 6: Commit**

Commit: `refactor: 提取通用显式承载图`

### Task 2: HCA03 corridor inventory and Top-3 alternatives

**Files:**
- Create: `project/cad2gis/design/hca03_corridor.py`
- Create: `project/tests/design/test_hca03_corridor.py`
- Modify: `project/cad2gis/design/__init__.py`

**Interfaces:**
- Consumes: `Hca03PlannerInput`, one `Hca03IncrementalOption`, and Task 1 `PublicCarrierGraph`.
- Produces: `Hca03AccessGap`, `Hca03RouteAlternative`, `Hca03CorridorResult`, and `plan_hca03_corridor_alternatives(...)`.

Define the public records with these fields:

```python
@dataclass(frozen=True)
class Hca03AccessGap:
    premise_id: str
    pbo_candidate_id: str
    access_node_code: str
    geometry: LineString
    length_m: float
    authority: str  # RULE_DERIVED

@dataclass(frozen=True)
class Hca03RouteAlternative:
    alternative_id: str
    premise_id: str
    pbo_candidate_id: str
    bpe_code: str
    access_node_code: str
    bpe_anchor_node_code: str
    access_gap: Hca03AccessGap
    carrier_geometry: LineString
    carrier_core_length_m: float
    total_estimated_length_m: float
    node_ids: tuple[str, ...]
    support_ids: tuple[str, ...]
    source_object_ids: tuple[str, ...]
    field_authority: Mapping[str, str]
    evidence_complete: bool
    end_to_end_complete: bool
    construction_grade: bool

@dataclass(frozen=True)
class Hca03CorridorResult:
    access_objective: Hca03DesignObjective
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    access_gaps: tuple[Hca03AccessGap, ...]
    alternatives: tuple[Hca03RouteAlternative, ...]
    metrics: Mapping[str, object]
```

The planner signature is:

```python
def plan_hca03_corridor_alternatives(
    planner_input: Hca03PlannerInput,
    access_option: Hca03IncrementalOption,
    *,
    rule_digest: str,
    generated_at: datetime,
    max_alternatives: int = 3,
) -> Hca03CorridorResult: ...
```

- [ ] **Step 1: Write failing carrier-inventory tests**

Build a compact fixture with one PM, deployed BPE/PTECH/CABLE/INFRASTRUCTURE resources, one planned premise, and explicit endpoint codes. Assert that only deployed BPEs with exact `CODE_PTC` anchors and a public CABLE path to the PM are eligible. Assert BPE type mismatch, duplicate code, missing anchor, ambiguous root, missing CRS, and disconnected carrier components produce the documented blocking or exclusion findings.

- [ ] **Step 2: Write failing alternative-ranking tests**

Assert one access gap and at most three distinct BPE alternatives per PBO, ordered by `(total_estimated_length_m, carrier_core_length_m, bpe_code)`. Assert carrier geometry contains only public INFRASTRUCTURE paths, access-gap geometry is separate, and every alternative has `end_to_end_complete is False` and `construction_grade is False`.

- [ ] **Step 3: Run the tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca03_corridor.py -q`

Expected: FAIL with missing HCA03 corridor API.

- [ ] **Step 4: Implement inventory validation and root reachability**

Create an internal typed inventory from public layers. Build an undirected endpoint graph from deployed CABLE rows whose endpoints resolve to SITE/BPE codes; determine BPE eligibility by exact anchor plus reachability to the single PM. Preserve `NB_FIBRE_U/D` only in source references and never read them as residual capacity.

- [ ] **Step 5: Implement access gaps and stable Top-3 alternatives**

Use the PBO candidate geometry from the selected access option, Task 1 nearest nodes, and shortest explicit carrier paths. Stable IDs must include scenario, access objective, PBO, BPE, ordered support evidence, and rule version, but no hidden assignment code.

- [ ] **Step 6: Add minimal/reuse/conflict behavior tests**

Assert minimal input emits `PUBLIC_CARRIER_GRAPH_MISSING` and no route; reuse input produces candidates; conflict input exposes missing/ambiguous references without using `IMB.BPE_CODE` or silently repairing source values.

- [ ] **Step 7: Run HCA03 and EJA02 routing regressions**

Run: `python -m pytest project/tests/design/test_hca03_corridor.py project/tests/design/test_hca03_incremental_planning.py project/tests/design/test_eja02_routing.py -q`

Expected: all tests pass.

- [ ] **Step 8: Commit**

Commit: `feat: 生成HCA03承载走廊候选`

### Task 3: Deterministic global scheme selection

**Files:**
- Create: `project/cad2gis/design/hca03_scheme.py`
- Create: `project/tests/design/test_hca03_scheme.py`
- Modify: `project/cad2gis/design/__init__.py`

**Interfaces:**
- Consumes: `Hca03PlannerInput`, `Hca03IncrementalOption`, and `Hca03CorridorResult` from Task 2.
- Produces: `Hca03RoutingObjective`, `Hca03BpeAssignment`, `Hca03SchemeResult`, and `select_hca03_schemes(...)`.

```python
class Hca03RoutingObjective(str, Enum):
    CORE_LENGTH_MIN = "CORE_LENGTH_MIN"
    LOAD_BALANCED = "LOAD_BALANCED"

@dataclass(frozen=True)
class Hca03BpeAssignment:
    assignment_id: str
    premise_id: str
    pbo_candidate_id: str
    bpe_code: str
    route_alternative_id: str
    allocated_demand: int
    authority: str  # RULE_DERIVED

@dataclass(frozen=True)
class Hca03SchemeResult:
    access_objective: Hca03DesignObjective
    routing_objective: Hca03RoutingObjective
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    assignments: tuple[Hca03BpeAssignment, ...]
    metrics: Mapping[str, object]

def select_hca03_schemes(
    planner_input: Hca03PlannerInput,
    access_option: Hca03IncrementalOption,
    corridor_result: Hca03CorridorResult,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> tuple[Hca03SchemeResult, ...]: ...
```

- [ ] **Step 1: Write failing shortest-scheme tests**

Assert `CORE_LENGTH_MIN` chooses the first ranked alternative for every PBO, assigns every PBO exactly once, conserves premise count and 292 demand, and fails if any PBO has no alternative or appears twice.

- [ ] **Step 2: Write failing balanced-scheme optimization tests**

Use a small counterexample where greedy nearest assignment is not load-optimal. Assert `LOAD_BALANCED` first minimizes maximum BPE incremental demand, then total carrier length, then a stable assignment-rank objective. Assert a non-optimal/infeasible SciPy MILP result emits `SCHEME_OPTIMIZATION_FAILED` and no partial scheme.

- [ ] **Step 3: Run the tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca03_scheme.py -q`

Expected: FAIL with missing scheme API.

- [ ] **Step 4: Implement the two objectives**

For `LOAD_BALANCED`, solve three bounded binary MILP passes: minimize maximum BPE load; fix that optimum and minimize millimetre-rounded total carrier length; fix both optima and minimize stable candidate rank. Check solver success and integrality after every pass rather than accepting a best-effort result.

- [ ] **Step 5: Add determinism and metric tests**

Shuffle buildings, BPEs, and alternatives; assert identical assignment IDs and digest. Assert metrics include per-BPE premise/PBO/demand totals, maximum load, load range/variance, total core length, and added length relative to shortest.

- [ ] **Step 6: Run focused tests**

Run: `python -m pytest project/tests/design/test_hca03_scheme.py project/tests/design/test_stages.py -q`

Expected: all tests pass.

- [ ] **Step 7: Commit**

Commit: `feat: 增加HCA03全局方案选择`

### Task 4: Conservative and scenario-test capacity planning

**Files:**
- Create: `project/cad2gis/design/hca03_capacity.py`
- Create: `project/tests/design/test_hca03_capacity.py`
- Modify: `project/config/design/hca03_mvp.yaml`
- Modify: `project/config/engineering_rules/research/morocco_observed.yaml`
- Modify: `project/cad2gis/design/__init__.py`
- Modify: `project/tests/design/test_rule_registry.py`

**Interfaces:**
- Consumes: `Hca03PlannerInput`, one `Hca03SchemeResult`, the active engineering-rule registry, and an explicit design mode.
- Produces: `Hca03DesignMode`, `Hca03CableRequirement`, `Hca03BpeLoad`, `Hca03CapacityResult`, and `plan_hca03_capacity(...)`.

```python
class Hca03DesignMode(str, Enum):
    CONSERVATIVE = "CONSERVATIVE"
    SCENARIO_TEST = "SCENARIO_TEST"

@dataclass(frozen=True)
class Hca03CableRequirement:
    requirement_id: str
    bpe_code: str
    pbo_candidate_id: str
    required_service_units: int
    required_fibres: int | None
    selected_capacity: int | None
    module_size: int | None
    authority: str
    assumption_refs: tuple[str, ...]

@dataclass(frozen=True)
class Hca03BpeLoad:
    bpe_code: str
    premise_count: int
    pbo_count: int
    required_service_units: int
    candidate_branch_capacity: int | None

@dataclass(frozen=True)
class Hca03CapacityResult:
    mode: Hca03DesignMode
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    requirements: tuple[Hca03CableRequirement, ...]
    bpe_loads: tuple[Hca03BpeLoad, ...]
    assumption_manifest: tuple[str, ...]

def plan_hca03_capacity(
    planner_input: Hca03PlannerInput,
    scheme: Hca03SchemeResult,
    *,
    mode: Hca03DesignMode,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
    generated_at: datetime,
) -> Hca03CapacityResult: ...
```

- [ ] **Step 1: Write failing conservative-mode tests**

Assert every BPE→PBO requirement has `required_service_units` equal to allocated demand while `required_fibres`, `selected_capacity`, and `module_size` are `None`. Assert findings contain `SPLITTER_RULE_MISSING`, `PORT_RULE_MISSING`, and `CABLE_CATALOGUE_MISSING`, and assert neither `NB_FIBRE_U` nor `NB_FIBRE_D` changes any result.

- [ ] **Step 2: Write failing scenario-test tests**

Add registry entries `MRC-HCA03-BPE-PBO16-TEST-001` and `MRC-HCA03-FIBRE-UNIT-TEST-001` with `TEST_ASSUMPTION`, `TEST_ONLY`, and scope `hca03_mvp_v1`. Assert explicit `SCENARIO_TEST` maps one service unit to one logical fibre, chooses 16/core modulo 4 for 4- or 8-unit branches, and blocks a requirement greater than 16 instead of inventing a larger product.

- [ ] **Step 3: Run the tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca03_capacity.py project/tests/design/test_rule_registry.py -q`

Expected: FAIL because capacity API and HCA03 test-only rules do not exist.

- [ ] **Step 4: Implement service-unit, branch, and BPE-load records**

Generate one requirement per selected BPE→PBO assignment and aggregate premise count, PBO count, service units, and candidate branch capacity by BPE. Always emit `UPSTREAM_FIBRE_UNRESOLVED`; never generate or consume a SITE/BPE 64-core requirement.

- [ ] **Step 5: Enforce authority and mode gates**

Validate that scenario values come from the two active test-only rules and that `formal_product_confirmed` remains false. Reject rule activation in formal/research-only contexts and include every activated assumption in the result manifest.

- [ ] **Step 6: Run capacity and registry regressions**

Run: `python -m pytest project/tests/design/test_hca03_capacity.py project/tests/design/test_rule_registry.py project/tests/design/test_cable_planning.py -q`

Expected: all tests pass and EJA02 capacity behavior is unchanged.

- [ ] **Step 7: Commit**

Commit: `feat: 增加HCA03容量门控与测试目录`

### Task 5: Isolated fibre-demand and fibre-matrix drafts

**Files:**
- Create: `project/cad2gis/design/hca03_fibre_draft.py`
- Create: `project/tests/design/test_hca03_fibre_draft.py`
- Modify: `project/cad2gis/design/__init__.py`

**Interfaces:**
- Consumes: `Hca03PlannerInput` and one `Hca03CapacityResult` from Task 4.
- Produces: `Hca03FibreDemandSlot`, `Hca03DraftTube`, `Hca03DraftFibre`, `Hca03DraftEndpoint`, `Hca03FibreDraftResult`, and `draft_hca03_fibres(...)`.

```python
@dataclass(frozen=True)
class Hca03FibreDemandSlot:
    slot_id: str
    premise_id: str
    pbo_candidate_id: str
    bpe_code: str
    requirement_id: str
    authority: str

@dataclass(frozen=True)
class Hca03DraftTube:
    cable_candidate_id: str
    tube_no: int
    fibre_count: int
    module_size: int
    status: RelationStatus

@dataclass(frozen=True)
class Hca03DraftFibre:
    fibre_id: str
    cable_candidate_id: str
    tube_no: int
    fibre_no: int
    global_no: int
    service_slot_id: str | None
    service_state: ServiceState
    connection_state: ConnectionState
    certainty: RelationStatus

@dataclass(frozen=True)
class Hca03DraftEndpoint:
    endpoint_id: str
    fibre_id: str
    end_role: str
    node_code: str
    status: RelationStatus

@dataclass(frozen=True)
class Hca03FibreDraftResult:
    mode: Hca03DesignMode
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    demand_slots: tuple[Hca03FibreDemandSlot, ...]
    tubes: tuple[Hca03DraftTube, ...]
    fibres: tuple[Hca03DraftFibre, ...]
    endpoints: tuple[Hca03DraftEndpoint, ...]
    splices: tuple[Splice, ...]  # always empty in this phase
    terminations: tuple[Termination, ...]  # always empty in this phase
    metrics: Mapping[str, object]

def draft_hca03_fibres(
    planner_input: Hca03PlannerInput,
    capacity_result: Hca03CapacityResult,
    *,
    generated_at: datetime,
) -> Hca03FibreDraftResult: ...
```

- [ ] **Step 1: Write failing conservative draft tests**

Assert conservative capacity creates exactly 292 logical service-demand slots and zero candidate cables, tubes, fibres, endpoints, splices, or terminations. Every slot retains premise, PBO, BPE, scheme, source requirement, and `PENDING_CONFIRMATION` authority.

- [ ] **Step 2: Write failing scenario fibre-matrix tests**

Assert each 16-core branch creates 4 tubes × 4 fibres, two candidate endpoints per fibre, and no splice/termination. For each branch, the first `required_fibres` are `RESERVED/CANDIDATE`; the remainder are `UNKNOWN/CANDIDATE`, never `AVAILABLE_CONFIRMED`. Assert 39 branches yield 156 tubes, 624 fibres, 1,248 endpoints, and 292 reserved fibres for the real baseline.

- [ ] **Step 3: Write failing ledger-validation tests**

Assert duplicate fibre IDs, duplicate service allocation, wrong tube counts, wrong module size, or capacity/fibre mismatch blocks the result. Assert draft records cannot be inserted into or serialized as a confirmed `TopologyDataset` without a future explicit adapter.

- [ ] **Step 4: Run the tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca03_fibre_draft.py -q`

Expected: FAIL with missing draft API.

- [ ] **Step 5: Implement immutable draft records and stable IDs**

Reuse `ServiceState`, `ConnectionState`, `RelationStatus`, and `make_fibre_id` values where semantically correct, but keep the new records in `cad2gis.design`. Candidate cable IDs must derive from the frozen scheme assignment and must not resemble or reuse hidden source CABLE codes.

- [ ] **Step 6: Run fibre-model regressions**

Run: `python -m pytest project/tests/design/test_hca03_fibre_draft.py project/tests/fibre_topology/test_models.py -q`

Expected: all tests pass.

- [ ] **Step 7: Commit**

Commit: `feat: 生成HCA03逐纤逻辑草案`

### Task 6: Comprehensive review and detailed-design orchestration

**Files:**
- Create: `project/cad2gis/design/hca03_design_review.py`
- Create: `project/tests/design/test_hca03_design_review.py`
- Modify: `project/cad2gis/design/hca03_planner.py`
- Modify: `project/cad2gis/design/__init__.py`
- Create: `project/tests/design/test_hca03_detailed_workflow.py`

**Interfaces:**
- Consumes: the base HCA03 result and Tasks 2–5 stage results.
- Produces: `Hca03DetailedReviewResult`, `review_hca03_detailed_option(...)`, `Hca03DetailedOptionResult`, `Hca03DetailedDesignResult`, and `run_hca03_detailed_assisted_design(...)`.

```python
@dataclass(frozen=True)
class Hca03DetailedOptionResult:
    corridor: Hca03CorridorResult
    scheme: Hca03SchemeResult
    capacity: Hca03CapacityResult
    fibre_draft: Hca03FibreDraftResult
    final_review: Hca03DetailedReviewResult

@dataclass(frozen=True)
class Hca03DetailedDesignResult:
    base: Hca03AssistedDesignResult
    options: tuple[Hca03DetailedOptionResult, ...]
    summary: Mapping[str, object]

def run_hca03_detailed_assisted_design(
    scenario: ProjectedSurveyScenario,
    *,
    config_root: Path,
    mvp_config_path: Path,
    design_mode: Hca03DesignMode = Hca03DesignMode.CONSERVATIVE,
    generated_at: datetime,
) -> Hca03DetailedDesignResult: ...
```

Keep `run_hca03_assisted_design(...)` and `run_hca03_dual_track_research(...)` behavior and return types unchanged.

- [ ] **Step 1: Write failing cross-stage review tests**

Assert blocking findings for leakage, demand loss/duplication, duplicate PBO assignment, missing/ambiguous root, access gap promoted to route, capacity insufficiency, tube/fibre mismatch, duplicate fibre use, attempted upstream occupancy, source mutation, or `construction_grade=true`. Assert missing formal splitter/product/port inputs remain explicit unverifiable findings rather than disappearing.

- [ ] **Step 2: Run review tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca03_design_review.py -q`

Expected: FAIL with missing detailed review API.

- [ ] **Step 3: Implement the aggregate final review**

The review accepts only same-input-digest stage results, recomputes 39/292 conservation, checks candidate and fibre ledgers, and emits metrics for coverage, candidate counts, carrier graph, access gaps, evidence-backed length, BPE loads, capacity gates, fibre conservation, unresolved upstreams, construction grade, and source mutation.

- [ ] **Step 4: Write failing orchestration tests**

Assert two base access options × two routing objectives produce at most four detailed options in reuse mode; minimal mode produces a blocked carrier result and no fabricated downstream stages; conservative mode produces demand slots only; scenario-test mode produces candidate matrices. Assert different full-design review inputs cannot change planning digests because the detailed entry point accepts no truth/review layers.

- [ ] **Step 5: Implement detailed orchestration**

Run base planning once, one corridor result per access option, two schemes per successful corridor, then capacity, fibre draft, and final review per scheme. Stop downstream generation after a blocking stage and keep the blocked result in the returned audit trail.

- [ ] **Step 6: Add stability and source-immutability tests**

Shuffle all public rows and rerun both modes. Assert stable option IDs/business digests, unchanged source frames, four distinct design-intent keys even when direct/indoor route geometry is identical, and `construction_grade=false` everywhere.

- [ ] **Step 7: Run HCA03 workflow regressions**

Run: `python -m pytest project/tests/design/test_hca03_design_review.py project/tests/design/test_hca03_detailed_workflow.py project/tests/design/test_hca03_incremental_planning.py project/tests/design/test_hca03_real_source_smoke.py -q`

Expected: all tests pass; legacy summaries still report two base options.

- [ ] **Step 8: Commit**

Commit: `feat: 串联HCA03走廊容量逐纤审查`

### Task 7: Candidate freeze and isolated HCA03 truth evaluation

**Files:**
- Create: `project/cad2gis/design/hca03_truth_evaluation.py`
- Create: `project/tests/design/test_hca03_truth_evaluation.py`
- Modify: `project/cad2gis/design/__init__.py`

**Interfaces:**
- Consumes: one `Hca03DetailedDesignResult`, one selected detailed option, and the existing opaque `TruthEvaluationHandle`.
- Produces: `FrozenHca03CandidateSnapshot`, `Hca03TruthEvaluationReport`, `freeze_hca03_option(...)`, and `evaluate_hca03_truth(...)`.

```python
def freeze_hca03_option(
    result: Hca03DetailedDesignResult,
    option: Hca03DetailedOptionResult,
) -> FrozenHca03CandidateSnapshot: ...

def evaluate_hca03_truth(
    snapshot: FrozenHca03CandidateSnapshot,
    truth: TruthEvaluationHandle,
) -> Hca03TruthEvaluationReport: ...
```

- [ ] **Step 1: Write failing freeze-boundary tests**

Assert evaluation rejects non-snapshot inputs, digest mismatches, mutated snapshots, and truth handles bound to another public digest. Serialize the snapshot and assert no hidden BOITE/CABLE identifiers or truth assignments appear.

- [ ] **Step 2: Write failing comparable/unavailable metric tests**

Resolve hidden truth only when `IMB.BPE_CODE` identifies a BOITE and a unique typed CABLE endpoint path reaches a BPE. Assert `NR`, missing codes, ambiguous paths, and invalid references increase unavailable counts and are excluded from hit-rate denominators rather than treated as misses.

- [ ] **Step 3: Write failing evaluation metric tests**

For comparable buildings, assert Top-1/Top-3 BPE hits, selected-path support Jaccard, and branch capacity/modulo conformity. If reviewed identity correspondence or support evidence is unavailable, return the metric name in `unavailable_metrics`; never substitute zero.

- [ ] **Step 4: Run the tests to verify RED**

Run: `python -m pytest project/tests/design/test_hca03_truth_evaluation.py -q`

Expected: FAIL with missing HCA03 freeze/evaluation API.

- [ ] **Step 5: Implement snapshot and aggregate-only evaluator**

Freeze the public digest, detailed option key, per-premise Top-3 BPE codes, selected BPE, selected support IDs, branch capacity pattern, hard failures, and candidate digest. Build all truth indexes only inside `evaluate_hca03_truth(...)`; return aggregates and difference codes, never truth object identities in the report.

- [ ] **Step 6: Prove no feedback path exists**

Run planning twice with two different truth handles and assert identical candidate, scheme, capacity, fibre, and review digests before evaluating each frozen snapshot.

- [ ] **Step 7: Run truth-evaluation regressions**

Run: `python -m pytest project/tests/design/test_hca03_truth_evaluation.py project/tests/design/test_truth_evaluation.py -q`

Expected: all tests pass and EJA02 truth evaluation is unchanged.

- [ ] **Step 8: Commit**

Commit: `feat: 增加HCA03冻结后隐藏真值评价`

### Task 8: Real-source acceptance, documentation, and full verification

**Files:**
- Modify: `project/tests/design/test_hca03_real_source_smoke.py`
- Create: `project/tests/design/test_hca03_corridor_real_source.py`
- Modify: `project/docs/architecture/四套摩洛哥FTTH场勘与完整设计逆向研究_20260929.md`
- Modify: `project/docs/architecture/FiberWeave统一产品与研发路线_20260929.md`
- Modify: `project/docs/ARCHITECTURE.md`
- Modify: `project/docs/progress/CHANGELOG.md`
- Modify: `project/docs/progress/HANDOFF.md`

**Interfaces:**
- Consumes: the complete detailed workflow and tracked HCA03 reference data.
- Produces: reproducible real-source acceptance evidence, updated capability boundaries, and handoff notes.

- [ ] **Step 1: Add real-source conservative acceptance tests**

Assert the reuse scenario exposes 54 BOITE, 107 PTECH, 56 CABLE, and 172 INFRASTRUCTURE; the strict carrier graph has 29 nodes, 28 edges, and one component; 14/14 deployed BPEs are exactly anchored and PM-rooted; 39 buildings and 292 demand are conserved; access gaps have approximately 8.02 m minimum, 28.78 m median, and 58.70 m maximum; and every result remains incomplete/non-construction-grade.

- [ ] **Step 2: Add real-source scenario-test acceptance tests**

Assert four design-intent combinations are available when all route candidates exist; 39 branch requirements are selected as 16/core modulo 4; the fibre ledger contains 156 tubes, 624 fibres, 1,248 endpoints, and 292 reserved fibres per scheme; there are no splices, terminations, confirmed available fibres, upstream occupations, or source mutations.

- [ ] **Step 3: Add real-source truth-evaluation tests**

Freeze one option before opening the hidden truth handle. Assert comparable and unavailable counts sum to 39, `NR` and unresolved references stay unavailable, metrics are aggregate-only, and evaluation does not change the snapshot or any public-stage digest.

- [ ] **Step 4: Run the real-source tests**

Run: `python -m pytest project/tests/design/test_hca03_real_source_smoke.py project/tests/design/test_hca03_corridor_real_source.py -q`

Expected: all tests pass with the stated baselines; if a measured tolerance differs, investigate source/CRS handling rather than weakening the assertion silently.

- [ ] **Step 5: Update architecture and handoff documents**

Record the implemented data flow, four fact labels, exact real-source metrics, optimizer semantics, conservative/test-mode boundary, hidden-truth comparison rules, remaining construction evidence gaps, and the fact that formal GIS export is still deferred.

- [ ] **Step 6: Run focused verification**

Run: `python -m pytest project/tests/design/test_hca03_incremental_planning.py project/tests/design/test_hca03_anomaly_review.py project/tests/design/test_hca03_real_source_smoke.py project/tests/design/test_hca03_corridor.py project/tests/design/test_hca03_scheme.py project/tests/design/test_hca03_capacity.py project/tests/design/test_hca03_fibre_draft.py project/tests/design/test_hca03_design_review.py project/tests/design/test_hca03_detailed_workflow.py project/tests/design/test_hca03_truth_evaluation.py project/tests/design/test_hca03_corridor_real_source.py project/tests/survey_scenarios/test_hca03_scenarios.py project/tests/design/test_access_planning.py project/tests/design/test_stages.py project/tests/design/test_rule_registry.py project/tests/design/test_truth_evaluation.py -q`

Expected: all focused tests pass.

- [ ] **Step 7: Run lint and the full repository suite**

Run Ruff on every changed Python file, then run the full repository suite. Report any environmental or pre-existing failure by exact test name and prove there is no new HCA03/EJA02/HCA02 regression.

- [ ] **Step 8: Verify repository scope**

Run `git diff --check`, inspect `git status --short`, and confirm no formal GPKG/Shapefile/QGZ, source-data edit, unrequested dependency, develop change, push, or merge occurred.

- [ ] **Step 9: Commit**

Commit: `docs: 完成HCA03走廊容量逐纤验收`
