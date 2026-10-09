# Engineering Rule Registry and Design Readiness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task-by-task. Subagent execution is intentionally excluded by the user. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a read-only, evidence-governed rule registry and four-level design-readiness gate that reports the safest automation boundary without generating or modifying network designs.

**Architecture:** Add two focused modules inside `cad2gis.design`. `rule_registry.py` strictly loads immutable, scoped engineering rules and produces a deterministic digest; `readiness.py` consumes an existing `DesignInputPackage` plus the validated registry and returns a deterministic report covering input integrity, hidden-truth leakage, demand, routability, and fibre-detail prerequisites. Existing input, field-evidence, gap-analysis, scenario, candidate-design, QGIS, and delivery formats remain unchanged.

**Tech Stack:** Python 3, dataclasses, Enum, `pathlib`, `hashlib`, standard JSON normalization, PyYAML, pandas/geopandas, pytest.

**Spec:** `project/docs/superpowers/specs/2026-09-29-engineering-rule-readiness-design.md`

**Execution status:** Completed in the isolated worktree on 2026-09-29; final verification is recorded in `project/data/output/engineering-rule-readiness-progress.md`. No commit or integration has been performed.

## Global Constraints

- Work only in the isolated worktree; do not modify `develop/0-basic-environment`.
- Do not use subagents.
- Do not commit, push, create a PR, or merge unless the user later explicitly authorizes it.
- Use strict test-first development: write one failing behavior test, observe the expected failure, then implement the minimum behavior.
- Do not generate or modify GPKG, Shapefile, QGZ, formal design layers, PM/ZPM, BOITE, PTECH, CABLE, INFRASTRUCTURE, or fibre-detail outputs.
- Do not modify `DesignInputPackage`, scenario-policy formats, candidate-design models, or existing evidence-policy formats.
- Preserve `SOURCE_FACT`, `DERIVED_RULE`, `TEST_ASSUMPTION`, `PENDING_CONFIRM`, and `HIDDEN_TRUTH` as distinct values.
- `UNKNOWN`, blank, `NR`, `PENDING_CONFIRM`, and `TEST_ASSUMPTION` never silently become usable capacity or confirmed engineering facts.
- Expected data deficiencies produce report checks; malformed contracts and internal inconsistencies raise typed errors.
- Tests use real immutable model objects and local synthetic fixtures; do not mock geopandas or the design input domain.

## Review Focus

1. A valid-looking overlay must not relax a base safety rule through a new id, narrower scope, or different key order; Task 2 tests semantic safety categories in addition to id-based replacement.
2. Mixed numeric types, whitespace, `NaN`, `NR`, and negative IMB demand must not crash or become zero; Task 3 tests literal outcomes for each input class.
3. Existing BOITE/CABLE/INFRASTRUCTURE rows must not be called hidden truth merely because their layers are non-empty; Task 4 distinguishes forbidden fields/roles from legitimate existing-resource inputs.
4. Confirmed CRS without a rule-authorized carrier must remain below route readiness, while a carrier with conflicting evidence must not pass; Task 5 tests both boundaries.
5. Fibre prerequisites must not pass when rule domains exist but are proposed, pending, synthetic, out of scope, or backed by `UNKNOWN` object fields; Task 6 tests every false-positive path.

---

## File Map

| File | Responsibility |
|---|---|
| `project/cad2gis/design/rule_registry.py` | Rule enums, immutable models, strict YAML parser, validation, scoped overlay merge, canonical digest |
| `project/cad2gis/design/readiness.py` | Readiness enums/models, input checks, truth-leak checks, four gates, deterministic report |
| `project/config/engineering_rules/base.yaml` | Project-independent safety rules only |
| `project/tests/design/test_rule_registry.py` | Registry behavior and mutation-resistant validation tests |
| `project/tests/design/test_readiness.py` | Real `DesignInputPackage` readiness fixtures and gate tests |
| `project/cad2gis/design/__init__.py` | Stable public exports only |

## Task 1: Strict Engineering Rule Models and Base Loader

**Files:**
- Create: `project/cad2gis/design/rule_registry.py`
- Create: `project/tests/design/test_rule_registry.py`

**Interfaces:**
- Produces enums `RuleEvidenceClass`, `RuleLifecycleStatus`, `RuleScopeType`.
- Produces frozen dataclasses `RuleSourceRef`, `EngineeringRule`, `EngineeringRuleRegistry`.
- Produces `RuleRegistryError(code: str, message: str = "", **context: Any)`.
- Produces `load_engineering_rule_registry(base_path, overlay_path=None, *, scope_context=None) -> EngineeringRuleRegistry`; overlay behavior is completed in Task 2.

- [ ] **Step 1: Add a failing test for a valid minimal registry**

Create a temporary UTF-8 YAML registry with one active `SOURCE_FACT` rule and one structured source reference. Assert the loader returns frozen tuples, normalized enums, the literal id/version, and a 64-character uppercase digest.

```python
def test_loader_returns_immutable_validated_registry_with_stable_shape(tmp_path):
    registry = load_engineering_rule_registry(_write_registry(tmp_path, VALID_RULE))
    assert registry.registry_id == "TEST-REGISTRY"
    assert registry.rules[0].evidence_class is RuleEvidenceClass.SOURCE_FACT
    assert registry.rules[0].lifecycle_status is RuleLifecycleStatus.ACTIVE
    assert len(registry.digest) == 64
```

- [ ] **Step 2: Run the focused test and observe RED**

Run: `pytest project/tests/design/test_rule_registry.py::test_loader_returns_immutable_validated_registry_with_stable_shape -q`

Expected: FAIL during import because `cad2gis.design.rule_registry` does not exist.

- [ ] **Step 3: Implement the immutable model surface and strict root parser**

Implement in `rule_registry.py`:

```python
class RuleEvidenceClass(str, Enum): ...
class RuleLifecycleStatus(str, Enum): ...
class RuleScopeType(str, Enum): ...

@dataclass(frozen=True)
class RuleSourceRef:
    source_id: str
    source_type: str
    uri_or_path: str
    locator: str
    sha256: str | None
    authority: str
    license_or_confidentiality: str

@dataclass(frozen=True)
class EngineeringRule:
    rule_id: str
    rule_version: str
    title: str
    domain: str
    evidence_class: RuleEvidenceClass
    lifecycle_status: RuleLifecycleStatus
    scope_type: RuleScopeType
    scope_ref: str
    source_refs: tuple[str, ...]
    applies_to: tuple[str, ...]
    parameters: Mapping[str, Any]
    dependencies: tuple[str, ...]
    derivation: str | None
    design_gates: tuple[str, ...]
    notes: str | None
    supersedes: str | None

@dataclass(frozen=True)
class EngineeringRuleRegistry:
    schema_version: str
    registry_id: str
    registry_version: str
    base_registry_ref: str | None
    rules: tuple[EngineeringRule, ...]
    source_catalog: tuple[RuleSourceRef, ...]
    digest: str
```

`EngineeringRule.source_refs` contains `source_id` values that must resolve uniquely in `source_catalog`. Dependencies contain effective `rule_id` values. `supersedes` uses the literal `rule_id@rule_version` form. Store mappings as recursively frozen JSON-safe values so frozen dataclasses do not retain mutable nested dictionaries.

Use a private PyYAML loader that rejects duplicate mapping keys. Accept only schema version `1.0`. Reject unknown keys at the registry, source, and rule levels. Canonicalize mappings with sorted JSON keys and `allow_nan=False` before SHA-256 calculation.

- [ ] **Step 4: Run the focused test and observe GREEN**

Run: `pytest project/tests/design/test_rule_registry.py::test_loader_returns_immutable_validated_registry_with_stable_shape -q`

Expected: PASS.

- [ ] **Step 5: Add parameterized failing tests for invalid rule contracts**

Add literal cases asserting `RuleRegistryError.code` for:

- duplicate YAML key → `DUPLICATE_YAML_KEY`;
- unknown field → `UNKNOWN_FIELD`;
- duplicate `rule_id + rule_version` → `DUPLICATE_RULE_ID`;
- missing structured source → `MISSING_SOURCE_REFERENCE`;
- `PENDING_CONFIRM + ACTIVE` → `INVALID_EVIDENCE_STATUS_COMBINATION`;
- `TEST_ASSUMPTION` outside `SCENARIO` → `INVALID_SCOPE`;
- `HIDDEN_TRUTH` with non-empty `design_gates` → `INVALID_EVIDENCE_STATUS_COMBINATION`;
- `DERIVED_RULE` without dependencies or derivation → `UNDECLARED_DEPENDENCY`.

For each test, name the invalid branch it catches and assert the error code rather than complete message text.

- [ ] **Step 6: Run the invalid-contract tests and observe RED**

Run: `pytest project/tests/design/test_rule_registry.py -q`

Expected: FAIL because one or more invalid combinations are accepted.

- [ ] **Step 7: Implement the minimum contract validation**

Validate exact enum values, required non-empty strings, structured `source_refs`, legal scope references, lifecycle/evidence combinations, dependency ids, derivation text, `design_gates`, and JSON-safe parameters. Treat literal `UNKNOWN` as data; do not replace it.

- [ ] **Step 8: Run Task 1 tests**

Run: `pytest project/tests/design/test_rule_registry.py -q`

Expected: PASS with no warnings.

- [ ] **Step 9: Record the Task 1 checkpoint without committing**

Record changed files and the passing command in the working notes; leave the worktree uncommitted under the global constraint.

## Task 2: Scoped Overlay Merge, Safety Monotonicity, and Production Base Rules

**Files:**
- Modify: `project/cad2gis/design/rule_registry.py`
- Modify: `project/tests/design/test_rule_registry.py`
- Create: `project/config/engineering_rules/base.yaml`

**Interfaces:**
- Consumes Task 1 models and loader.
- Completes `load_engineering_rule_registry(..., overlay_path, scope_context=...)`.
- Adds `EngineeringRuleRegistry.active_rules(domain: str | None = None, gate: str | None = None) -> tuple[EngineeringRule, ...]`.
- Adds private semantic safety categories for hidden truth, unknown capacity, CRS confirmation, and test-assumption isolation.

- [ ] **Step 1: Add failing digest and deterministic-order tests**

Load two semantically identical registries whose YAML keys and rule order differ. Assert their digests are equal and `rules` are sorted by `(rule_id, rule_version)`.

- [ ] **Step 2: Run the deterministic tests and observe RED**

Run: `pytest project/tests/design/test_rule_registry.py -k "digest or order" -q`

Expected: FAIL if input order currently affects output or digest.

- [ ] **Step 3: Normalize ordering before model construction and digesting**

Canonicalize rules, sources, string sets, dependency ids, gates, and mapping keys. Preserve meaningful list order only where the schema says order has meaning; this first registry has no order-sensitive list fields.

- [ ] **Step 4: Add failing tests for explicit and safe overlays**

Cover:

- a project overlay that adds a new narrower-scope rule;
- a version replacement with explicit `supersedes`;
- same-id replacement without `supersedes` → `UNSAFE_OVERRIDE`;
- overlay scope not matching `scope_context` → rule excluded, not activated;
- overlay relaxing a safety rule under the same id → `UNSAFE_OVERRIDE`;
- overlay introducing a new rule in a protected safety category with weaker parameters → `UNSAFE_OVERRIDE`;
- two active rules in the same domain/gate with incompatible literal parameters → `RULE_CONFLICT`.

The safety-category test must prove that renaming a rule cannot bypass protection.

- [ ] **Step 5: Run overlay tests and observe RED**

Run: `pytest project/tests/design/test_rule_registry.py -k "overlay or override or conflict" -q`

Expected: FAIL because Task 1 does not merge overlays.

- [ ] **Step 6: Implement overlay merge and monotonic safety validation**

Apply `GLOBAL → PROFILE → PROJECT → DRAWING → SCENARIO` specificity only after exact `scope_context` matching. Require explicit `supersedes` for replacement. Define protected safety categories by `domain`, not by rule id. An overlay may add detail or narrow applicability, but may not remove protected gates, allow hidden truth, convert unknown to usable, allow unconfirmed CRS, or let test assumptions satisfy real-project gates.

- [ ] **Step 7: Add the production base registry and a real-load smoke test**

Create `project/config/engineering_rules/base.yaml` with these project-independent active safety rules:

- hidden truth cannot enter runtime design input;
- public survey `IMB.BPE_CODE` must be empty;
- unknown capacity is unavailable;
- unconfirmed CRS cannot satisfy route readiness;
- scenario assumptions cannot elevate real-project readiness;
- fibre detail requires confirmed equipment, splitting, cable structure, reserve, and rack/port domains.

Every rule source points to the approved spec or unified roadmap using repository-relative paths and a section locator. Do not place Morocco split ratios, product capacities, costs, or inferred `NR` meanings in this file.

Test the real file using `Path(__file__).parents[2] / "config/engineering_rules/base.yaml"` and assert its domains and digest, not its exact prose.

- [ ] **Step 8: Add a failing formal-source portability test**

Assert an active non-scenario rule whose only source is an absolute local path is rejected with `MISSING_SOURCE_REFERENCE`. A repository-relative source plus locator passes.

- [ ] **Step 9: Implement formal-source portability validation and run Task 2 tests**

Run: `pytest project/tests/design/test_rule_registry.py -q`

Expected: PASS with no warnings.

- [ ] **Step 10: Record the Task 2 checkpoint without committing**

Record files, digest of the loaded base registry, and passing command; do not commit.

## Task 3: Readiness Report Models, Audit Gate, Demand Gate, and Root Gate

**Files:**
- Create: `project/cad2gis/design/readiness.py`
- Create: `project/tests/design/test_readiness.py`

**Interfaces:**
- Consumes `DesignInputPackage`, `spatial_status_for`, and Task 1 registry models.
- Produces enums `DesignReadinessLevel`, `ReadinessCheckStatus`, `ReadinessSeverity`.
- Produces frozen dataclasses `ReadinessCheckResult`, `DesignReadinessReport`.
- Produces `ReadinessEvaluationError(code: str, message: str = "", **context: Any)`.
- Produces `evaluate_design_readiness(package, registry) -> DesignReadinessReport`.
- `DesignReadinessReport.to_dict(*, include_generated_at: bool = True) -> dict[str, Any]` returns JSON-safe values.

Use these exact data contracts:

```python
@dataclass(frozen=True)
class ReadinessCheckResult:
    check_id: str
    gate: DesignReadinessLevel
    status: ReadinessCheckStatus
    severity: ReadinessSeverity
    message: str
    object_refs: tuple[str, ...]
    field_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    rule_refs: tuple[str, ...]
    remediation: str
    auto_fix_authority: str
    context: Mapping[str, Any]

@dataclass(frozen=True)
class DesignReadinessReport:
    report_schema_version: str
    project_profile: str
    input_manifest_digest: str
    rule_registry_digest: str
    highest_safe_level: DesignReadinessLevel
    gate_statuses: Mapping[str, ReadinessCheckStatus]
    checks: tuple[ReadinessCheckResult, ...]
    leak_findings: tuple[str, ...]
    unknowns: tuple[str, ...]
    generated_at: datetime
```

Compute `input_manifest_digest` from canonical JSON containing the manifest identity fields and each frozen file's role, reference, SHA-256, and size. Exclude local resolved paths and timestamps so moving an identical package does not change its identity.

- [ ] **Step 1: Build a real synthetic `DesignInputPackage` fixture in the new test file**

Follow `test_gap_analysis.py` conventions: construct all eight GeoDataFrames, `DesignInputManifest`, `FrozenInputFile`, `EvidenceIndex`, and `DesignInputPackage`. Parameters must allow literal IMB demand rows, SITE roots, CRS state, file roles, and arbitrary existing-resource layers. Do not reuse permissive dictionary-only fixtures from global `conftest.py`.

- [ ] **Step 2: Add a failing audit-only test**

For a hash-trusted package with no IMB demand, assert:

```python
report = evaluate_design_readiness(package, registry)
assert report.highest_safe_level is DesignReadinessLevel.AUDIT_ONLY
assert report.gate_statuses["AUDIT_ONLY"] is ReadinessCheckStatus.PASS
assert report.gate_statuses["DEMAND_AND_PARTITION"] is ReadinessCheckStatus.BLOCKED
assert {c.check_id for c in report.checks} >= {"INPUT_PACKAGE_ACCEPTED", "IMB_DEMAND_UNKNOWN"}
```

- [ ] **Step 3: Run the audit test and observe RED**

Run: `pytest project/tests/design/test_readiness.py::test_trusted_package_without_demand_is_audit_only -q`

Expected: FAIL during import because `readiness.py` does not exist.

- [ ] **Step 4: Implement report models, deterministic sorting, and the audit gate**

Checks sort by `(gate rank, severity rank descending, check_id, object_refs)`. `generated_at` is timezone-aware UTC but excluded when `include_generated_at=False`. Expected deficiencies create check objects; wrong argument types and invalid registries raise typed errors.

- [ ] **Step 5: Add failing table-driven demand normalization tests**

Use literal rows and expected check ids for:

| Input | Expected behavior |
|---|---|
| `RES=8, PRO=2, TOT=10` | demand check passes |
| numeric strings with whitespace | accepted as exact integral values |
| `RES=8, PRO=2, TOT=11` | `IMB_DEMAND_MISMATCH`, gate blocked |
| `TOT=-1` | `IMB_DEMAND_NEGATIVE`, gate blocked |
| `TOT=None`, `NaN`, `""`, `"NR"`, `"UNKNOWN"` | `IMB_DEMAND_UNKNOWN`, never zero |
| `TOT=10`, components unknown | gate may pass with `IMB_DEMAND_BREAKDOWN_UNKNOWN` warning |
| non-integral `10.5` | `IMB_DEMAND_INVALID`, gate blocked |

Derive all expected values literally in the test; do not call production normalization helpers.

- [ ] **Step 6: Add failing root-node tests**

Cover unique SITE root, no root with an active candidate-selection rule, no root without such a rule, and multiple roots without service constraints. Exact outcomes:

- unique root → pass;
- candidate selection allowed → pass with `ROOT_SITE_CANDIDATE_REQUIRED` warning;
- no root evidence → `ROOT_SITE_MISSING` blocked;
- ambiguous roots → `ROOT_SITE_AMBIGUOUS` blocked.

- [ ] **Step 7: Run demand/root tests and observe RED**

Run: `pytest project/tests/design/test_readiness.py -k "demand or root" -q`

Expected: FAIL on unimplemented branches.

- [ ] **Step 8: Implement demand and root checks**

Parse only finite integral values. Keep unknown tokens unknown. Use non-empty `SITE` rows and an active, in-scope `root_selection` registry rule; never choose a root by code similarity or nearest distance.

- [ ] **Step 9: Run Task 3 tests**

Run: `pytest project/tests/design/test_readiness.py -k "audit or demand or root" -q`

Expected: PASS.

- [ ] **Step 10: Record the Task 3 checkpoint without committing**

Record passing tests and report example; do not write a report file and do not commit.

## Task 4: Hidden-Truth Leakage Without Existing-Resource False Positives

**Files:**
- Modify: `project/cad2gis/design/readiness.py`
- Modify: `project/tests/design/test_readiness.py`

**Interfaces:**
- Consumes Task 3 evaluator and report models.
- Adds private checks that emit `TRUTH_LEAK_IMB_BPE_CODE`, `TRUTH_LEAK_FILE_ROLE`, and `TRUTH_LEAK_RULE_DEPENDENCY`.
- Populates `DesignReadinessReport.leak_findings` as the stable tuple of leak check ids.

- [ ] **Step 1: Add a failing `IMB.BPE_CODE` leakage test**

Use otherwise demand-ready IMB rows and set one `BPE_CODE` to `PBO-001`. Assert a `CRITICAL/BLOCKED` check targets `IMB:I-001`, `leak_findings` contains the id, and highest level remains `AUDIT_ONLY`.

- [ ] **Step 2: Run the focused test and observe RED**

Run: `pytest project/tests/design/test_readiness.py::test_nonempty_imb_bpe_code_blocks_design_as_hidden_truth -q`

Expected: FAIL because no leakage check exists.

- [ ] **Step 3: Implement field leakage detection without mutation**

Treat non-empty values other than null/blank as leakage, including `NR`; the field itself is forbidden in public survey input, so `NR` does not make it safe. Report only; do not clear the source frame.

- [ ] **Step 4: Add failing file-role and rule-dependency leakage tests**

File roles `HIDDEN_TRUTH`, `GROUND_TRUTH`, and `FULL_DESIGN_TRUTH` are forbidden case-insensitively. A runtime-active rule depending directly or transitively on a `HIDDEN_TRUTH` rule is forbidden. Assert stable evidence/rule references in each check.

- [ ] **Step 5: Add the false-positive regression test for existing resources**

Populate BOITE, CABLE, PTECH, and INFRASTRUCTURE with source-confirmed existing-resource rows, leave forbidden fields and file roles absent, and assert no `TRUTH_LEAK_*` check appears. This test does not assert route readiness; it only protects classification.

- [ ] **Step 6: Run leakage tests and observe RED**

Run: `pytest project/tests/design/test_readiness.py -k "truth or existing_resource" -q`

Expected: FAIL until all branches are distinguished.

- [ ] **Step 7: Implement file-role and dependency traversal checks**

Traverse registry dependencies by id with a visited set. Cycles should already be rejected by registry validation; if one reaches evaluation, raise `ReadinessEvaluationError("INVALID_RULE_REGISTRY")` rather than looping.

- [ ] **Step 8: Verify immutability and deterministic leakage output**

Serialize all frames before/after evaluation and compare. Evaluate twice and compare `to_dict(include_generated_at=False)` exactly.

Run: `pytest project/tests/design/test_readiness.py -k "truth or existing_resource or deterministic or mutate" -q`

Expected: PASS.

- [ ] **Step 9: Record the Task 4 checkpoint without committing**

Record passing tests and leak codes; do not commit.

## Task 5: Route-Candidate Gate and Construction-Constraint Warning

**Files:**
- Modify: `project/cad2gis/design/readiness.py`
- Modify: `project/tests/design/test_readiness.py`

**Interfaces:**
- Consumes `spatial_status_for(package)` and active registry rules.
- Recognizes an active `routing_substrate` rule with parameters:
  - `target_layer`;
  - `type_field` and `accepted_types`;
  - `status_field` and `accepted_statuses`;
  - optional `role_field` and `accepted_roles`.
- Emits `CRS_NOT_CONFIRMED`, `ROUTABLE_CARRIER_RULE_MISSING`, `ROUTABLE_CARRIER_MISSING`, `ROUTABLE_CARRIER_CONFLICT`, and `CONSTRUCTION_CONSTRAINTS_UNKNOWN`.

- [ ] **Step 1: Add failing CRS boundary tests**

Parameterize `RELATIVE_SPACE`, `GEOREFERENCE_CANDIDATE`, and confirmed projected CRS inputs. Only confirmed `GEOREFERENCED` may proceed to carrier evaluation. Assert the first two produce `CRS_NOT_CONFIRMED` and cannot reach `ROUTE_CANDIDATE`.

- [ ] **Step 2: Run CRS tests and observe RED**

Run: `pytest project/tests/design/test_readiness.py -k "route and crs" -q`

Expected: FAIL because route gate is not implemented.

- [ ] **Step 3: Implement the CRS portion using `spatial_status_for`**

Do not reproduce CRS allowlists. Use the existing function as the single authority.

- [ ] **Step 4: Add failing carrier-rule and carrier-object tests**

Use a test overlay with literal accepted type/status/role values. Cover:

- confirmed CRS without active carrier rule → `ROUTABLE_CARRIER_RULE_MISSING`;
- active rule without a matching line → `ROUTABLE_CARRIER_MISSING`;
- matching line and confirmed evidence → route gate passes;
- matching type but conflicting/unaccepted evidence status → `ROUTABLE_CARRIER_CONFLICT`;
- source role accepted but design-result role rejected;
- geometry copied from `CABLE` without an authorized infrastructure rule does not pass.

- [ ] **Step 5: Run carrier tests and observe RED**

Run: `pytest project/tests/design/test_readiness.py -k "carrier or route" -q`

Expected: FAIL until registry parameters and real rows are jointly checked.

- [ ] **Step 6: Implement the carrier matcher**

Require a LineString/MultiLineString geometry, accepted type, accepted status, and optional accepted role on one row in the configured layer. Missing evidence produces missing; explicit conflicting tokens produce conflict. Do not use distance or arbitrary layer non-emptiness.

- [ ] **Step 7: Add and implement the construction-constraint warning**

If route prerequisites pass but no active in-scope `construction_constraints` rule exists, keep `ROUTE_CANDIDATE` eligible and emit a warning whose context includes `construction_grade: false`. If such a rule exists, omit the warning. Never label either result construction-approved.

- [ ] **Step 8: Run Task 5 tests**

Run: `pytest project/tests/design/test_readiness.py -k "route or carrier or construction" -q`

Expected: PASS.

- [ ] **Step 9: Record the Task 5 checkpoint without committing**

Record the exact highest level and warning set for both route fixtures; do not commit.

## Task 6: Fibre-Detail Gate, Public API, and Full Regression

**Files:**
- Modify: `project/cad2gis/design/readiness.py`
- Modify: `project/cad2gis/design/rule_registry.py`
- Modify: `project/cad2gis/design/__init__.py`
- Modify: `project/tests/design/test_readiness.py`
- Modify: `project/tests/design/test_rule_registry.py`

**Interfaces:**
- Consumes all earlier tasks.
- Requires active in-scope domains `equipment_capacity`, `splitter_policy`, `cable_structure`, `reserve_policy`, `rack_port_policy`, and `rooted_topology` for `FIBRE_DETAIL`.
- Reads each domain rule's `parameters.required_fields_by_layer` mapping to validate in-scope rows.
- Publicly exports all spec-listed models, errors, loader, and evaluator from `cad2gis.design`.

- [ ] **Step 1: Add failing prerequisite-domain tests**

Starting from a route-ready package, add the six rule domains one at a time. Assert fibre detail stays blocked until all six are active, applicable, non-synthetic, non-pending rules. Check ids identify missing domains individually as `FIBRE_RULE_DOMAIN_MISSING:<domain>` in the check context, not by parsing message text.

- [ ] **Step 2: Run prerequisite-domain tests and observe RED**

Run: `pytest project/tests/design/test_readiness.py -k "fibre and domain" -q`

Expected: FAIL because fibre gate is not implemented.

- [ ] **Step 3: Implement required-domain evaluation**

Only `ACTIVE` `SOURCE_FACT` and dependency-complete `DERIVED_RULE` records may satisfy a domain. `TEST_ASSUMPTION`, `PENDING_CONFIRM`, `HIDDEN_TRUTH`, proposed, rejected, superseded, and scope-mismatched rules do not satisfy it.

- [ ] **Step 4: Add failing capacity and detailed-field tests**

Define test rules with literal required fields such as:

```yaml
required_fields_by_layer:
  BOITE: [CAPACITE]
  CABLE: [CAPACITE, MODULO]
```

For in-scope rows, assert null, blank, `UNKNOWN`, `NR`, NaN, non-positive capacity, and non-integral capacity block fibre detail with `CAPACITY_UNKNOWN` or `CAPACITY_INVALID`. Valid positive integers pass. Rows explicitly outside the design scope do not block.

- [ ] **Step 5: Add failing topology-relation tests**

Assert dangling or ambiguous `InputRelation.resolution_status` blocks fibre detail. Multiple SITE roots without confirmed service ownership block it. A single root with resolved upstream references and all rule domains can pass. Never infer a parent from geometry or identifier similarity.

- [ ] **Step 6: Run fibre field/topology tests and observe RED**

Run: `pytest project/tests/design/test_readiness.py -k "fibre or capacity or topology" -q`

Expected: FAIL until all false-positive paths are closed.

- [ ] **Step 7: Implement fibre field and relation checks**

Validate only fields declared by active rules. Preserve `UNKNOWN` as unknown. Treat non-positive/inexact numeric values as invalid. Check explicit relation statuses and root uniqueness; do not invoke candidate generation.

- [ ] **Step 8: Add failing gate-continuity and public API tests**

Assert no report can pass a higher gate while a lower gate is blocked. Directly import all public symbols from `cad2gis.design`. A deliberately inconsistent private result set must raise `ReadinessEvaluationError("NON_CONTIGUOUS_GATES")`.

- [ ] **Step 9: Export the stable API and complete report validation**

Modify `project/cad2gis/design/__init__.py` only to import and list:

- registry enums/models/error/loader;
- readiness enums/models/error/evaluator.

Do not export private checkers or normalization helpers.

- [ ] **Step 10: Run focused feature tests**

Run:

```text
pytest project/tests/design/test_rule_registry.py -q
pytest project/tests/design/test_readiness.py -q
pytest project/tests/design/test_input_package.py -q
```

Expected: all pass with no warnings introduced by this feature.

- [ ] **Step 11: Run the design-domain regression suite**

Run: `pytest project/tests/design -q`

Expected: all pass. If a pre-existing failure appears, rerun the same test against the untouched base state before classifying it; report the exact test name and both results.

- [ ] **Step 12: Run the full repository suite**

Run: `pytest project/tests -q`

Expected: all tests pass, except any independently verified pre-existing failure must be named explicitly. Do not claim a clean suite if output contains a failure, error, or warning treated as failure.

- [ ] **Step 13: Verify the read-only and file-scope contract**

Run `git diff --check`, inspect `git status --short`, and confirm changes are limited to the six planned files plus the already approved documentation changes. Confirm no files exist under formal output directories with new timestamps from this implementation.

- [ ] **Step 14: Record the final implementation checkpoint without committing**

Summarize tests, highest-level fixtures, unresolved external data, and changed files. Await explicit user authorization before any commit, push, PR, merge, formal scenario generation, or UI integration.

## Execution Order and Stop Conditions

Execute Tasks 1 through 6 sequentially because later public contracts depend on earlier immutable models. Stop and return to specification review if implementation requires any of the following:

- modification of `DesignInputPackage` or existing manifest schema;
- automatic source-data mutation;
- creation of a new persistent report format;
- use of geometry-only nearest-neighbor matching as engineering evidence;
- project-specific Morocco parameters in the global base registry;
- design generation, formal GIS output, UI work, or database migration;
- weakening any truth-leak, UNKNOWN, CRS, or test-assumption safety invariant.

## Completion Evidence

The implementation is complete only when:

- both new test files pass after each test was observed failing for the intended missing behavior;
- existing input-package and design-domain tests pass;
- the full repository test result is reported without omissions;
- repeated evaluation produces identical `to_dict(include_generated_at=False)` output;
- input GeoDataFrames, manifests, rule objects, and source files are byte/semantic unchanged;
- the public API imports from `cad2gis.design`;
- no formal design or GIS delivery is generated;
- no commit or branch integration occurs without later authorization.
