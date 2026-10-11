# Unified Candidate Engineering Evaluation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a truth-isolated, project-independent engineering snapshot and scorecard for frozen EJA02-MRJ02, HCA02, and HCA03 candidate options.

**Architecture:** Keep `FrozenCandidatePackage` unchanged as the service-assignment artifact. Freeze public/candidate-only capacity, route, reuse, constraint, and fibre facts into a second digest-bound snapshot, then evaluate the two immutable artifacts without access to planners, native results, geometry, or hidden truth. Apply total scores and ranks only through an explicit versioned policy and a strictly comparable cohort.

**Tech Stack:** Python 3.11+, frozen dataclasses, enums, SHA-256/JSON contracts, pytest, Ruff; existing `cad2gis.design` stage contracts and Morocco unified pipeline.

**Spec:** `project/docs/superpowers/specs/2026-10-11-unified-candidate-engineering-evaluation.md`

## Global Constraints

- Work only in the attached isolated worktree on `codex/hca03-anomaly-assisted-design`; do not modify the dirty main checkout.
- Execute natively in the current session; the user explicitly prohibited subagent delegation.
- `FrozenCandidatePackage` remains unchanged and contains only frozen service assignments.
- Snapshot/evaluation functions must not import truth handles, completed-design loaders, or read `IMB.BPE_CODE`.
- All new artifacts are immutable, deterministic, JSON-safe, SHA-256 bound, schema version `1.0`, and `construction_grade=false`.
- Missing data is `UNVERIFIABLE` or `NOT_APPLICABLE`, never a false pass and never an implicit zero.
- No default scoring weights; `total_score` and `rank` stay `None` without a valid explicit policy.
- Ranking is allowed only for identical project, scenario, public digest, scope, detail level, policy digest, and required metric set.
- Research or scenario-test capacity remains `ASSUMPTION_GATED`; it is never promoted to a confirmed product rule.
- HCA02/HCA03 assignment scope remains `INCREMENTAL_TARGET`; EJA02 remains `FULL_DEMAND`.
- Use test-driven development for every behavior change and commit after each task passes its focused suite.

## Review Focus

- Nested truth/native/geometry tokens in fact fields must be rejected before serialization; Task 1 adds a recursive forbidden-payload test.
- Several service boxes may share one upstream route ID; Task 3 proves physical length totals de-duplicate route IDs while box coverage still counts every box.
- Assumption-gated capacity may pass the arithmetic limit but must emit a warning and keep `approval_ready=false`; Task 3 pins this behavior.
- A base candidate without routing must report route metrics as unavailable rather than zero or pass; Tasks 2 and 3 cover HCA03 base.
- Mixed cohorts, unavailable positively weighted metrics, and reordered inputs must not create misleading ranks or unstable digests; Tasks 1, 2, and 4 cover all three cases.

## File structure

- Create `project/cad2gis/design/candidate_evidence.py`: evidence enums, fact contracts, snapshot contract, project adapters, and `freeze_candidate_engineering_snapshot`.
- Create `project/cad2gis/design/candidate_evaluation.py`: metric/scorecard contracts, deterministic evaluation, scoring policy, normalization, and ranking.
- Create `project/tests/design/test_candidate_evidence.py`: contract and real unified-adapter coverage.
- Create `project/tests/design/test_candidate_evaluation.py`: metric, eligibility, policy, and ranking coverage.
- Modify `project/cad2gis/design/__init__.py`: export only the stable public API and public contract types.
- Modify `project/docs/ARCHITECTURE.md`, `project/docs/USER_GUIDE.md`, `project/docs/progress/CHANGELOG.md`, and `project/docs/progress/HANDOFF.md`: document the new boundary and verification result.

---

### Task 1: Immutable engineering evidence contracts

**Files:**
- Create: `project/cad2gis/design/candidate_evidence.py`
- Create: `project/tests/design/test_candidate_evidence.py`

**Interfaces:**
- Consumes: `AssignmentScope` and `FrozenCandidatePackage` from `cad2gis.design.candidate_freeze`; `StageContractError` from `cad2gis.design.stages`.
- Produces: `CapacityEvidenceStatus`, `CandidateDeploymentRole`, `RouteEvidenceStatus`, `EngineeringFactStatus`, `PremiseDemandFact`, `BoxEngineeringFact`, `RouteEngineeringFact`, `FibreEngineeringSummary`, `EngineeringConstraintFact`, and `CandidateEngineeringSnapshot`.
- Produces constructors: each fact has `create(...) -> Self` and `to_record() -> dict[str, object]`; `CandidateEngineeringSnapshot.create(...) -> CandidateEngineeringSnapshot`.

- [ ] **Step 1: Write failing tests for enum parsing, fact validation, digest binding, and JSON safety**

Add these tests to `project/tests/design/test_candidate_evidence.py`:

```python
def test_fact_contracts_are_immutable_digest_bound_and_json_safe() -> None:
    premise = PremiseDemandFact.create(
        premise_id="IMB-1", expected_demand=8,
        demand_authority="SOURCE_FACT", source_ref="IMB:IMB-1",
    )
    box = BoxEngineeringFact.create(
        box_candidate_id="CAND-PBO-1", allocated_demand=8, capacity=8,
        capacity_status="ASSUMPTION_GATED", deployment_role="NEW",
        served_premise_count=1, rule_refs=("RULE-PBO8@1",),
    )
    assert premise.expected_demand == 8
    assert box.capacity_status is CapacityEvidenceStatus.ASSUMPTION_GATED
    assert len(premise.fact_digest) == len(box.fact_digest) == 64
    assert json.loads(json.dumps(box.to_record(), allow_nan=False))["capacity"] == 8
    with pytest.raises(FrozenInstanceError):
        premise.expected_demand = 9
    with pytest.raises(StageContractError, match="CANDIDATE_EVIDENCE_DIGEST_MISMATCH"):
        replace(box, allocated_demand=9)
```

Also add parametrized rejection tests for zero/negative/bool demand, negative/non-finite lengths, `capacity=None` with a non-`UNKNOWN` status, zero/negative capacity, zero served-premise count, invalid enum values, empty rule/source references, and `construction_grade=True`.

- [ ] **Step 2: Run the new contract tests and verify RED**

Run from `project/`:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evidence.py -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evidence_task1_red'
```

Expected: collection/import failure because `candidate_evidence` does not exist.

- [ ] **Step 3: Implement the enums and fact contracts**

In `candidate_evidence.py`, define:

```python
class CapacityEvidenceStatus(str, Enum):
    KNOWN = "KNOWN"
    ASSUMPTION_GATED = "ASSUMPTION_GATED"
    UNKNOWN = "UNKNOWN"

class CandidateDeploymentRole(str, Enum):
    NEW = "NEW"
    REUSED = "REUSED"
    UNKNOWN = "UNKNOWN"

class RouteEvidenceStatus(str, Enum):
    EVIDENCE_BACKED = "EVIDENCE_BACKED"
    REVIEW_GAP = "REVIEW_GAP"
    LOGICAL_ONLY = "LOGICAL_ONLY"
    UNAVAILABLE = "UNAVAILABLE"

class EngineeringFactStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNVERIFIABLE = "UNVERIFIABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    ERROR = "ERROR"
```

Implement frozen fact dataclasses with the exact fields from the spec and a final `fact_digest`. Every `create` method normalizes/sorts tuple fields before hashing. Use one local canonical JSON digest helper with `ensure_ascii=False`, `sort_keys=True`, `separators=(",", ":")`, and `allow_nan=False`.

- [ ] **Step 4: Write failing tests for snapshot ordering, scope binding, duplicate facts, and forbidden payloads**

Add tests asserting:

```python
def test_snapshot_is_order_independent_scope_bound_and_truth_free() -> None:
    left = CandidateEngineeringSnapshot.create(...facts_in_forward_order...)
    right = CandidateEngineeringSnapshot.create(...facts_in_reverse_order...)
    assert left.snapshot_digest == right.snapshot_digest
    assert left.to_record() == right.to_record()
    payload = json.dumps(left.to_record(), sort_keys=True, allow_nan=False).upper()
    for forbidden in ("BPE_CODE", "HIDDEN_TRUTH", "TRUTH_HANDLE", "NATIVE_RESULT", "WKB", "GEOMETRY"):
        assert forbidden not in payload
```

Reject duplicate premise IDs, box IDs, `(route_id, box_candidate_id)` pairs, conflicting constraint business keys, route facts referencing an unknown box, invalid fibre totals, a non-64-character digest, and any forbidden token nested inside source/rule/basis tuples.

- [ ] **Step 5: Implement `CandidateEngineeringSnapshot.create(...)`**

Use this final signature:

```python
@classmethod
def create(
    cls,
    *,
    adapter_id: str,
    project_id: str,
    scenario_id: str,
    public_digest: str,
    option_key: str,
    detail_level: str,
    assignment_scope: AssignmentScope | str,
    candidate_package_digest: str,
    premise_demands: tuple[PremiseDemandFact, ...],
    boxes: tuple[BoxEngineeringFact, ...],
    routes: tuple[RouteEngineeringFact, ...],
    constraints: tuple[EngineeringConstraintFact, ...],
    fibre_summary: FibreEngineeringSummary | None,
    missing_input_codes: tuple[str, ...],
) -> CandidateEngineeringSnapshot:
```

The snapshot validates unique identities and references, recursively rejects forbidden payload tokens, forces `construction_grade=False`, and hashes all serialized business fields. Route IDs may repeat across boxes, but `(route_id, box_candidate_id)` is unique.

- [ ] **Step 6: Run Task 1 tests and Ruff**

Run:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evidence.py -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evidence_task1_green'
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m ruff check cad2gis/design/candidate_evidence.py tests/design/test_candidate_evidence.py --no-cache
```

Expected: all Task 1 tests pass; Ruff reports no errors.

- [ ] **Step 7: Commit Task 1**

```powershell
git add project/cad2gis/design/candidate_evidence.py project/tests/design/test_candidate_evidence.py
git commit -m "feat: add candidate engineering evidence contracts"
```

---

### Task 2: Freeze EJA02, HCA02, and HCA03 engineering evidence

**Files:**
- Modify: `project/cad2gis/design/candidate_evidence.py`
- Modify: `project/tests/design/test_candidate_evidence.py`

**Interfaces:**
- Consumes: Task 1 fact/snapshot contracts; `UnifiedAssistedDesignResult`; `FrozenCandidatePackage`.
- Produces: `freeze_candidate_engineering_snapshot(result: UnifiedAssistedDesignResult, package: FrozenCandidatePackage) -> CandidateEngineeringSnapshot`.
- Preserves: no truth-handle parameter, no geometry, no native object in the returned record.

- [ ] **Step 1: Write failing real-adapter tests for the four supported flows**

Use the existing fixtures already imported by `test_candidate_freeze.py` and assert these observed values:

```python
@pytest.mark.parametrize(
    ("project_id", "scenario", "option_key", "detail", "premises", "boxes", "demand", "route_status"),
    [
        ("EJA02-MRJ02", eja02_reuse_scenario, "BALANCED_CAPACITY", "BASE", 47, 93, 804, "REVIEW_GAP"),
        ("HCA02", hca02_reuse_scenario, "REUSE_FIRST", "BASE", 45, 32, 248, "REVIEW_GAP"),
        ("HCA03", hca03_reuse_scenario, "DIRECT_ATTACHMENT", "BASE", 39, 39, 292, "UNAVAILABLE"),
    ],
)
def test_freeze_candidate_engineering_snapshot_normalizes_base_projects(...):
    result = run_unified_assisted_design(...)
    package = freeze_unified_option(result, option_key)
    snapshot = freeze_candidate_engineering_snapshot(result, package)
    assert len(snapshot.premise_demands) == premises
    assert len(snapshot.boxes) == boxes
    assert sum(item.expected_demand for item in snapshot.premise_demands) == demand
    assert {item.route_status.value for item in snapshot.routes} == {route_status}
    assert snapshot.candidate_package_digest == package.package_digest
```

For HCA03 detailed `DIRECT_ATTACHMENT:CORE_LENGTH_MIN`, assert 39 premises, 39 boxes, demand 292, 39 route facts, `REVIEW_GAP`, fibre summary `required_service_units=292`, `capacity_requirement_count=39`, `selected_capacity_count=0`, `demand_slot_count=292`, `allocated_fibre_count=0`, and `upstream_occupancy_resolved=False`.

- [ ] **Step 2: Run the adapter tests and verify RED**

Run:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evidence.py -k "freeze_candidate_engineering_snapshot" -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evidence_task2_red'
```

Expected: import or missing-function failure for `freeze_candidate_engineering_snapshot`.

- [ ] **Step 3: Implement shared adapter guards and EJA02 extraction**

`freeze_candidate_engineering_snapshot` first verifies exact equality of adapter/project/scenario/public digest/option/detail/scope and package digest integrity.

For every supported adapter, emit explicit source-immutability and hidden-truth-isolation constraint facts from the unified/native review evidence. Do not treat a missing finding by itself as a pass.

For EJA02:

- build 47 premise demand facts from public masked IMB `CODE/NB_LOC_TOT`;
- build 93 box facts from `option.access.candidate_objects[*].attributes.pbo_candidate_id`, with capacity/allocation from the access attributes and `ASSUMPTION_GATED/NEW`;
- map `AGGREGATES_PBO` relations to 12 BPE route candidates and emit one route fact per PBO; shared BPE route IDs are allowed;
- classify routes as `REVIEW_GAP` because `end_to_end_complete=False`, preserve evidenced carrier length and explicit access gaps, and set root reachability from logical-tree reachability;
- translate object constraints and stage findings; map stage severity `INFO -> PASS`, `WARNING -> FAIL`, `UNVERIFIABLE -> UNVERIFIABLE`, and `ERROR -> ERROR`, retaining the original blocking flag;
- emit an explicit source-immutability constraint from native mutation metrics rather than treating absence of an error as evidence;
- derive `missing_input_codes` from unavailable findings plus the existing cost/product/optical-budget/permit omissions.

- [ ] **Step 4: Implement HCA02 extraction**

For HCA02:

- use the 45 incremental demand records;
- emit 32 box facts from selected PBO candidates, with `ASSUMPTION_GATED` capacity and `NEW` deployment;
- emit one `REVIEW_GAP` route per PBO from `carrier_anchor_code/carrier_gap_m/route_role`; leave `root_reachable=None` where the public evidence does not close the PM-to-box path;
- preserve capacity/drop constraints and BPE product/port/spare-capacity missing-input codes;
- do not convert the logical uplink into a construction route.

- [ ] **Step 5: Implement HCA03 base and detailed extraction**

For HCA03 base, emit 39 `UNAVAILABLE` route facts with null lengths/reachability and a `ROUTING_NOT_GENERATED` missing-input code.

For HCA03 detailed:

- map the option prefix back to its base access option, as candidate freezing does;
- use selected scheme assignments to bind each PBO to its selected corridor alternative;
- emit 39 `REVIEW_GAP` route facts, preserving carrier/access-gap lengths without claiming end-to-end completeness;
- create the aggregate fibre summary from capacity and fibre-draft results;
- preserve `CABLE_CATALOGUE_MISSING`, `PORT_RULE_MISSING`, `SPLITTER_RULE_MISSING`, and `UPSTREAM_FIBRE_UNRESOLVED` as unavailable evidence;
- leave formal product and upstream occupancy unconfirmed.

- [ ] **Step 6: Add mismatch, reorder, and leakage regression tests**

Add tests that:

- reject a package from another option/scenario/digest;
- reject a tampered package digest before native extraction;
- produce the same snapshot digest when native option/relation order is reversed;
- serialize no forbidden tokens or geometry;
- prove adapter code does not import `truth_evaluation`, `hca03_truth_evaluation`, or survey truth loaders by scanning its module source.

- [ ] **Step 7: Run Task 2 tests and affected freeze/unified tests**

Run:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evidence.py tests/design/test_candidate_freeze.py tests/design/test_unified_pipeline.py -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evidence_task2_green'
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m ruff check cad2gis/design/candidate_evidence.py tests/design/test_candidate_evidence.py --no-cache
```

Expected: all selected tests pass; Ruff reports no errors.

- [ ] **Step 8: Commit Task 2**

```powershell
git add project/cad2gis/design/candidate_evidence.py project/tests/design/test_candidate_evidence.py
git commit -m "feat: freeze unified candidate engineering evidence"
```

---

### Task 3: Deterministic engineering metrics and eligibility scorecard

**Files:**
- Create: `project/cad2gis/design/candidate_evaluation.py`
- Create: `project/tests/design/test_candidate_evaluation.py`

**Interfaces:**
- Consumes: `FrozenCandidatePackage` and Task 1 `CandidateEngineeringSnapshot`.
- Produces: `CandidateMetricCategory`, `CandidateMetric`, `CandidateEngineeringScorecard`, and `evaluate_candidate_engineering(package, snapshot) -> CandidateEngineeringScorecard`.
- Does not consume: unified/native results, truth handles, GIS layers, or geometry.

- [ ] **Step 1: Write failing scorecard contract and scope-guard tests**

Create synthetic package/snapshot fixture builders and add tests asserting:

```python
def test_evaluator_requires_matching_immutable_artifacts() -> None:
    scorecard = evaluate_candidate_engineering(package, snapshot)
    assert scorecard.candidate_package_digest == package.package_digest
    assert scorecard.snapshot_digest == snapshot.snapshot_digest
    assert scorecard.total_score is None
    assert scorecard.rank is None
    assert scorecard.construction_grade is False
    with pytest.raises(StageContractError, match="CANDIDATE_EVALUATION_SCOPE_MISMATCH"):
        evaluate_candidate_engineering(other_package, snapshot)
```

Test metric/scorecard digest tampering, deterministic metric sorting, JSON safety, and rejection of non-finite raw or normalized values.

- [ ] **Step 2: Run Task 3 tests and verify RED**

Run:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evaluation.py -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evaluation_task3_red'
```

Expected: collection/import failure because `candidate_evaluation` does not exist.

- [ ] **Step 3: Implement metric and scorecard contracts**

Define:

```python
class CandidateMetricCategory(str, Enum):
    HARD_GATE = "HARD_GATE"
    QUALITY = "QUALITY"
    DATA_COMPLETENESS = "DATA_COMPLETENESS"
```

`CandidateMetric` stores code, category, status, hard flag, raw value/unit, numerator/denominator, optional normalized value, basis, rule refs, unavailable code, and `metric_digest`.

`CandidateEngineeringScorecard` stores cohort identifiers, package/snapshot digests, sorted metrics, validity/eligibility/readiness flags, code lists, optional policy/score/rank values, `construction_grade=False`, and `scorecard_digest`.

- [ ] **Step 4: Write failing tests for every hard metric state**

Add focused tests for:

- exact per-premise demand conservation pass and one-unit mismatch fail;
- assignment identity uniqueness pass;
- box allocation conservation pass and mismatch fail;
- known capacity pass/exceed fail, assumption-gated pass with warning, unknown capacity unverifiable;
- all route boxes reachable pass, an explicit `False` fail, and all-null/unavailable unverifiable;
- complete evidence-backed routes pass, review-gap/logical-only/unavailable routes unverifiable;
- source mutation finding fail and explicit immutable fact pass;
- hidden-truth isolation and construction-grade-forbidden pass;
- hard `UNVERIFIABLE` makes `engineering_eligible=False` but keeps the inspectable scorecard;
- soft unavailable data does not create a zero value.

- [ ] **Step 5: Implement `evaluate_candidate_engineering(package, snapshot)`**

The evaluator revalidates both digests and exact scope equality, then emits the nine hard metrics named in the spec plus quality/completeness metrics. Use assignment rows as the only service relation source.

Important aggregation rules:

- expected and assigned demand compare both per premise and in total;
- box allocations equal assignment sums by `box_candidate_id`;
- route coverage counts `(route_id, box_candidate_id)` facts per box;
- network length sums once per unique `route_id`, rejecting conflicting lengths for a shared route ID;
- capacity utilization only includes known/assumption-gated capacities and reports unknown count separately;
- `UNAVAILABLE` route data has an unavailable reason, never numeric zero;
- `structurally_valid=False` only for normalized hard candidate `ERROR` facts; contract corruption raises instead;
- `engineering_eligible=True` only when all applicable hard metrics and hard constraint facts pass;
- `approval_ready=False` when any missing input, assumption-gated capacity, unresolved prerequisite, or non-construction-grade condition remains.

- [ ] **Step 6: Write and pass shared-route and assumption-gate review-focus tests**

Create two boxes sharing `route_id="ROUTE-1"` with `carrier_length_m=100`. Assert box route coverage is `2/2`, total unique carrier length is `100`, not `200`. Change one duplicate length to `101` and assert `CANDIDATE_ROUTE_FACT_CONFLICT`.

Create a capacity-8 assumption-gated box allocated 8. Assert `BOX_CAPACITY_COMPLIANCE=PASS`, warning contains `ASSUMPTION_GATED_CAPACITY`, and `approval_ready=False`.

- [ ] **Step 7: Run Task 3 tests and cross-project integration checks**

Run:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evaluation.py tests/design/test_candidate_evidence.py tests/design/test_candidate_freeze.py -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evaluation_task3_green'
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m ruff check cad2gis/design/candidate_evidence.py cad2gis/design/candidate_evaluation.py tests/design/test_candidate_evidence.py tests/design/test_candidate_evaluation.py --no-cache
```

Expected: all selected tests pass; Ruff reports no errors.

- [ ] **Step 8: Commit Task 3**

```powershell
git add project/cad2gis/design/candidate_evaluation.py project/tests/design/test_candidate_evaluation.py
git commit -m "feat: evaluate frozen candidate engineering quality"
```

---

### Task 4: Explicit scoring policy and comparable-cohort ranking

**Files:**
- Modify: `project/cad2gis/design/candidate_evaluation.py`
- Modify: `project/tests/design/test_candidate_evaluation.py`

**Interfaces:**
- Consumes: Task 3 scorecards and metrics.
- Produces: `NormalizationDirection`, `MetricNormalizationRule`, `CandidateScoringPolicy`.
- Finalizes: `evaluate_candidate_engineering(package, snapshot, policy: CandidateScoringPolicy | None = None) -> CandidateEngineeringScorecard`.
- Produces: `rank_candidate_scorecards(scorecards: tuple[CandidateEngineeringScorecard, ...]) -> tuple[CandidateEngineeringScorecard, ...]`.
- Extends scorecards with `required_metric_codes` so cohort equality is explicit rather than inferred only from the policy digest.

- [ ] **Step 1: Write failing policy validation and normalization tests**

Define tests for:

```python
policy = CandidateScoringPolicy.create(
    policy_id="MOROCCO-RESEARCH-COMPARE-1",
    project_id="HCA03",
    detail_level="DETAILED",
    assignment_scope="INCREMENTAL_TARGET",
    metric_weights=(("DEMAND_COVERAGE_RATIO", 2.0), ("ROOT_REACHABLE_BOX_RATIO", 1.0)),
    required_metric_codes=("DEMAND_COVERAGE_RATIO", "ROOT_REACHABLE_BOX_RATIO"),
    normalization_rules=(
        MetricNormalizationRule.create("DEMAND_COVERAGE_RATIO", "HIGHER_IS_BETTER", 0.0, 1.0, ("POLICY@1",)),
        MetricNormalizationRule.create("ROOT_REACHABLE_BOX_RATIO", "HIGHER_IS_BETTER", 0.0, 1.0, ("POLICY@1",)),
    ),
    authority="RESEARCH_TEST_POLICY",
    rule_refs=("POLICY@1",),
)
```

Reject duplicate/missing/extra rules, a positive-weight metric outside the required set, boolean/negative/non-finite weights, zero total weight, equal/reversed bounds, and policy selectors that do not match the snapshot cohort.

- [ ] **Step 2: Run policy tests and verify RED**

Run:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evaluation.py -k "policy or normalization or ranking" -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evaluation_task4_red'
```

Expected: import failures for policy/normalization types.

- [ ] **Step 3: Implement explicit normalization and weighted scoring**

Define `NormalizationDirection` values `HIGHER_IS_BETTER` and `LOWER_IS_BETTER`. Normalize linearly between explicit lower/upper bounds and clamp to `[0, 1]`; reverse the result for lower-is-better.

`MetricNormalizationRule` and `CandidateScoringPolicy` are frozen, deterministically ordered, JSON-safe, and independently SHA-256 bound through `rule_digest` and `policy_digest`.

With `policy=None`, preserve Task 3 behavior. With a policy:

- validate exact project/detail/scope selectors;
- require every positive-weight code in the required set and every required code to have one normalization rule;
- require an available finite raw metric value for every positive-weight code;
- return `total_score=None` and add `WEIGHTED_METRIC_UNAVAILABLE` when an input is unavailable; never renormalize the denominator;
- otherwise calculate the fixed-weight mean and bind policy digest/components into the scorecard digest.

- [ ] **Step 4: Write failing ranking tests**

Add tests proving:

- two eligible same-cohort scorecards rank by descending score;
- equal scores break ties by `option_key`;
- input order does not affect output order or rank;
- ineligible candidates remain in output with `rank=None`;
- mixed project/scenario/public digest/scope/detail/policy/required metric set raises `CANDIDATE_RANKING_COHORT_MISMATCH`;
- an eligible candidate with `total_score=None` raises `CANDIDATE_SCORE_UNAVAILABLE`;
- rank replacement recomputes the scorecard digest.

- [ ] **Step 5: Implement `rank_candidate_scorecards`**

Validate a non-empty tuple of scorecards and exact cohort equality. Sort eligible scored cards by `(-total_score, option_key)`, assign one-based ordinal ranks, recompute digests, and append ineligible unranked cards deterministically by option key.

- [ ] **Step 6: Run Task 4 tests and Ruff**

Run:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evaluation.py -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evaluation_task4_green'
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m ruff check cad2gis/design/candidate_evaluation.py tests/design/test_candidate_evaluation.py --no-cache
```

Expected: all Task 4 tests pass; Ruff reports no errors.

- [ ] **Step 7: Commit Task 4**

```powershell
git add project/cad2gis/design/candidate_evaluation.py project/tests/design/test_candidate_evaluation.py
git commit -m "feat: rank comparable candidate scorecards"
```

---

### Task 5: Public API, workflow documentation, and regression verification

**Files:**
- Modify: `project/cad2gis/design/__init__.py`
- Modify: `project/docs/ARCHITECTURE.md`
- Modify: `project/docs/USER_GUIDE.md`
- Modify: `project/docs/progress/CHANGELOG.md`
- Modify: `project/docs/progress/HANDOFF.md`
- Modify: `project/tests/design/test_candidate_evidence.py`
- Modify: `project/tests/design/test_candidate_evaluation.py`

**Interfaces:**
- Consumes: Tasks 1-4 stable contracts and functions.
- Produces: public imports from `cad2gis.design` for the spec-listed API and contract types; documented `run -> freeze assignments -> freeze evidence -> evaluate -> optionally score/rank -> later truth compare` workflow.

- [ ] **Step 1: Write failing public-import and end-to-end workflow tests**

Import every public type/function from `cad2gis.design` rather than private modules. For EJA02, HCA02, HCA03 base, and HCA03 detailed:

```python
result = run_unified_assisted_design(request)
package = freeze_unified_option(result, option_key)
snapshot = freeze_candidate_engineering_snapshot(result, package)
scorecard = evaluate_candidate_engineering(package, snapshot)
assert scorecard.candidate_package_digest == package.package_digest
assert scorecard.snapshot_digest == snapshot.snapshot_digest
assert scorecard.total_score is None
assert scorecard.construction_grade is False
```

Assert aggregate project values remain 47/93/804, 45/32/248, and 39/39/292, and that no serialized artifact contains forbidden payload tokens.

- [ ] **Step 2: Run public API tests and verify RED**

Run:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evidence.py tests/design/test_candidate_evaluation.py -k "public_api or end_to_end" -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evaluation_task5_red'
```

Expected: imports fail until `cad2gis.design.__init__` exports the new API.

- [ ] **Step 3: Export the stable API**

Update `cad2gis/design/__init__.py` with sorted imports and `__all__` entries for all public enums/contracts plus:

- `freeze_candidate_engineering_snapshot`;
- `evaluate_candidate_engineering`;
- `rank_candidate_scorecards`.

Do not export project-private adapter helpers.

- [ ] **Step 4: Update architecture, user guide, changelog, and handoff**

Document:

- the three-artifact boundary and hidden-truth separation;
- the four supported adapter flows and their assignment scope;
- status meanings and why `UNVERIFIABLE` is not zero;
- why current candidates are not approval-ready or construction-grade;
- explicit policy/ranking restrictions;
- the exact Python workflow;
- known external verification issues: historical frozen-profile size/hash mismatch, Windows symlink restriction, worktree `.tmp` permissions, and transient Word `~$...docx` lock files.

- [ ] **Step 5: Run focused and affected design suites**

Run:

```powershell
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests/design/test_candidate_evidence.py tests/design/test_candidate_evaluation.py tests/design/test_candidate_freeze.py tests/design/test_unified_pipeline.py tests/design/test_eja02_workflow_smoke.py tests/design/test_truth_evaluation.py tests/design/test_hca03_truth_evaluation.py -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evaluation_task5_focused'
```

Expected: all selected tests pass.

- [ ] **Step 6: Run Ruff and the full regression suite**

Run Ruff with `--no-cache` on every changed Python file. Then run:

```powershell
$env:GIT_CONFIG_GLOBAL='NUL'
$env:GIT_CONFIG_NOSYSTEM='1'
& 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/.venv/Scripts/python.exe' -m pytest tests -q -p no:cacheprovider --basetemp 'D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/_tmp/candidate_evaluation_full_20261011'
```

Expected product result: all feature and affected tests pass. Report, do not conceal, any unchanged pre-existing frozen-profile mismatch, Windows symlink restriction, worktree write restriction, or transient Office lock-file failure. Do not modify historical baselines or delete user lock files to force green.

- [ ] **Step 7: Commit Task 5**

```powershell
git add project/cad2gis/design/__init__.py project/tests/design/test_candidate_evidence.py project/tests/design/test_candidate_evaluation.py project/docs/ARCHITECTURE.md project/docs/USER_GUIDE.md project/docs/progress/CHANGELOG.md project/docs/progress/HANDOFF.md
git commit -m "docs: document unified candidate engineering evaluation"
```

- [ ] **Step 8: Final branch review**

Review all commits since `8567685` against the specification. Verify no hidden-truth imports, no use of `BPE_CODE`, no default weights, no construction-grade claim, and no main-workspace changes. Resolve Critical/Important findings with RED-to-GREEN tests, record any explicit engineering rulings, and leave the branch clean.
