# Profile Qualification and Auto-Acceptance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a deterministic Profile qualification registry and four-level acceptance gate that can shadow-evaluate or automatically version trusted assisted-design scenarios without requiring a human to inspect every CAD drawing or YAML file.

**Architecture:** Add immutable acceptance contracts, version-pinned Profile qualification records, deterministic input feature signatures, and an independent acceptance evaluator beside the existing assisted-design modules. `DesignWorkspace` orchestrates shadow or enforce mode; enforce mode reuses the existing append-only review journal and immutable design-version pipeline, while runtime quarantine prevents a Profile with a failed sample audit from continuing to auto-approve.

**Tech Stack:** Python 3.12, dataclasses/enums, GeoPandas/Shapely/PyProj, existing CAD2GIS design models and locking, FastAPI, pytest. No new runtime dependency is introduced.

**Spec:** `docs/superpowers/specs/2026-09-27-agentic-smart-design-and-auto-acceptance-design.md`

## Global Constraints

- Local LLMs and LangGraph remain optional and are outside this plan; the completed gate must work with neither installed.
- Source CAD, frozen GIS facts, candidate packages, Profile definitions, and qualification evidence are immutable inputs.
- A Profile may auto-approve only when its exact normalized digest has a `TRUSTED` qualification record and the current input remains inside that record's tested scope.
- LLM confidence and candidate self-declarations never satisfy an acceptance check.
- Hard `FAIL` or `ERROR` cannot be overridden by a soft score; critical missing evidence remains non-approvable.
- `SHADOW` is the default mode and may not mutate review journals or create design versions.
- `ENFORCE` creates a version only for `AUTO_APPROVED` or `SAMPLE_AUDIT`; `REVIEW_REQUIRED` and `BLOCKED` never create one.
- All persisted JSON uses strict finite values, canonical digests, atomic replacement, safe workspace-relative paths, and existing interprocess locks.
- Profile runtime quarantine is stored outside version-controlled configuration, append-only, and shared by jobs under the same output root.
- Tests use synthetic fixtures only; no real competition source or delivery file may be modified.

## Scope of This Plan

This plan implements phases one and two of the confirmed spec: independent acceptance plus Profile qualification and automatic approval. The already-written Task 1 survey baseline plan owns survey/scenario generation. Full greenfield design algorithms, LangGraph/local-model orchestration, and the visual anomaly-review workbench each require a later implementation plan after this gate is stable.

## File Structure

| File | Responsibility |
| --- | --- |
| `project/cad2gis/design/acceptance_models.py` | Immutable acceptance modes, statuses, checks, evidence cards and reports |
| `project/cad2gis/design/profile_qualification.py` | Qualification records, legal promotion, exact-digest lookup and runtime quarantine |
| `project/cad2gis/design/feature_signature.py` | Deterministic input signature and tested-scope evaluation |
| `project/cad2gis/design/acceptance.py` | Independent check execution, status precedence, sampling and evidence-card creation |
| `project/cad2gis/design/acceptance_store.py` | Atomic report/index persistence and stale-report detection |
| `project/cad2gis/design/session.py` | Atomic batch review transactions used by automatic approval |
| `project/cad2gis/design/versioning.py` | Acceptance provenance in immutable design-version identity and manifest |
| `project/cad2gis/design/workspace.py` | Safe scenario acceptance orchestration and summary integration |
| `project/cad2gis/design/__init__.py` | Public exports for the new contracts |
| `project/services/conversion_api.py` | Shadow/enforce and sample-audit HTTP endpoints |
| `project/config/design/profile_qualification/README.md` | Qualification record contract and operational boundary |
| `project/tests/design/test_acceptance_models.py` | Serialization and state-contract tests |
| `project/tests/design/test_profile_qualification.py` | Qualification, promotion, lookup, quarantine and concurrency tests |
| `project/tests/design/test_feature_signature.py` | Stable signature and out-of-scope tests |
| `project/tests/design/test_acceptance.py` | Independent checks, precedence, sampling and evidence-card tests |
| `project/tests/design/test_acceptance_store.py` | Atomic/idempotent persistence and tamper tests |
| `project/tests/design/test_auto_acceptance_workspace.py` | Shadow/enforce/version/quarantine integration tests |
| `project/tests/test_design_api.py` | Public API contract and path-safety tests |

## Review Focus

1. A qualification record names the correct Profile but contains a stale digest: Task 2 must prove lookup rejects it and Task 6 must prove the scenario cannot auto-approve.
2. A package is internally consistent but object-level evidence is unavailable: Task 4 must return `REVIEW_REQUIRED`, not treat consistency as semantic proof.
3. Two workers enforce the same scenario concurrently: Task 5 and Task 6 must prove one complete review journal and one idempotent design version are produced.
4. A candidate or qualification file changes after a shadow decision: Task 5 must prove the stored decision becomes stale and cannot be reused for enforcement.
5. A sample audit reports one critical mistake after prior success: Task 7 must quarantine the exact Profile digest and block subsequent auto-approval across sibling jobs.

---

### Task 1: Acceptance Domain Contracts

**Files:**
- Create: `project/cad2gis/design/acceptance_models.py`
- Modify: `project/cad2gis/design/__init__.py`
- Test: `project/tests/design/test_acceptance_models.py`

**Interfaces:**
- Consumes: existing `ConstraintResult` and `ConstraintStatus` from `cad2gis.design.models`.
- Produces: `AcceptanceMode`, `AcceptanceStatus`, `EvidenceCard`, `AcceptanceReport`, `acceptance_decision_digest(report)` and strict `to_record()` / `from_record()` methods.

- [ ] **Step 1: Write the failing contract tests**

Add tests named:

```python
def test_acceptance_report_round_trip_preserves_four_level_decision():
    assert AcceptanceReport.from_record(report.to_record()) == report
    assert {item.value for item in AcceptanceStatus} == {
        "AUTO_APPROVED", "SAMPLE_AUDIT", "REVIEW_REQUIRED", "BLOCKED",
    }

def test_acceptance_report_rejects_approvable_status_with_blocking_check():
    for status in (AcceptanceStatus.AUTO_APPROVED, AcceptanceStatus.SAMPLE_AUDIT):
        with pytest.raises(ValueError, match="blocking check"):
            make_report(status=status, checks=(hard_unverifiable_check,))

def test_acceptance_decision_digest_ignores_later_version_link_only():
    assert acceptance_decision_digest(report) == acceptance_decision_digest(
        replace(report, design_version_id="DVER-EXAMPLE")
    )

def test_acceptance_contract_rejects_nan_unknown_keys_and_naive_time():
    with pytest.raises((TypeError, ValueError)):
        AcceptanceReport.from_record({**valid_record, "unknown": True})
    with pytest.raises((TypeError, ValueError)):
        AcceptanceReport.from_record({**valid_record, "created_at": "2026-09-27T10:00:00"})
```

Assert exactly four statuses: `AUTO_APPROVED`, `SAMPLE_AUDIT`, `REVIEW_REQUIRED`, `BLOCKED`; exactly two modes: `SHADOW`, `ENFORCE`; stable digest length 64; and rejection of `AUTO_APPROVED` when a hard check is `FAIL`, `ERROR`, or `UNVERIFIABLE`.

- [ ] **Step 2: Run the tests and verify the missing module failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_acceptance_models.py -q --basetemp project/.tmp/pytest-acceptance-task1`

Expected: FAIL during import because `cad2gis.design.acceptance_models` does not exist.

- [ ] **Step 3: Implement the immutable contracts**

In `acceptance_models.py`, implement:

```python
class AcceptanceMode(str, Enum): ...
class AcceptanceStatus(str, Enum): ...

@dataclass(frozen=True)
class EvidenceCard:
    card_id: str
    severity: str
    title: str
    message: str
    object_refs: tuple[str, ...]
    source_refs: tuple[str, ...]
    check_ids: tuple[str, ...]
    details: Mapping[str, Any]

@dataclass(frozen=True)
class AcceptanceReport:
    report_id: str
    scenario_id: str
    mode: AcceptanceMode
    status: AcceptanceStatus
    created_at: datetime
    input_digest: str
    candidate_digest: str
    profile_name: str
    profile_digest: str
    qualification_digest: str | None
    feature_signature_digest: str
    rule_version: str
    checks: tuple[ConstraintResult, ...]
    evidence_cards: tuple[EvidenceCard, ...]
    sampled_candidate_ids: tuple[str, ...]
    reasons: tuple[str, ...]
    design_version_id: str | None = None

def acceptance_decision_digest(report: AcceptanceReport) -> str: ...
```

Use canonical sorted JSON. The decision digest includes all decision inputs and outputs except `created_at` and `design_version_id`, preventing the version link from creating a circular identity.

- [ ] **Step 4: Export the public types and run tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_acceptance_models.py project/tests/design/test_public_api.py -q --basetemp project/.tmp/pytest-acceptance-task1-pass`

Expected: PASS.

- [ ] **Step 5: Commit Task 1**

```bash
git add project/cad2gis/design/acceptance_models.py project/cad2gis/design/__init__.py project/tests/design/test_acceptance_models.py
git commit -m "feat: add auto-acceptance domain contracts"
```

### Task 2: Profile Qualification Registry and Legal Promotion

**Files:**
- Create: `project/cad2gis/design/profile_qualification.py`
- Create: `project/config/design/profile_qualification/README.md`
- Create: `project/tests/design/test_profile_qualification.py`
- Modify: `project/cad2gis/design/__init__.py`

**Interfaces:**
- Consumes: normalized Profile name and digest from `load_design_profile()` / `design_profile_digest()`.
- Produces: `QualificationStatus`, `QualificationEvidence`, `QualificationRecord`, `QualificationRegistry`, `load_qualification_record(path)`, `qualification_digest(record)` and `promote_qualification(record, evidence, target)`.

- [ ] **Step 1: Write failing qualification tests**

Add tests covering:

```python
def test_trusted_promotion_requires_all_four_suite_classes_and_zero_critical_false_accepts():
    with pytest.raises(ValueError, match="NEGATIVE"):
        promote_qualification(verified, evidence_without_negative, QualificationStatus.TRUSTED)
    with pytest.raises(ValueError, match="critical_false_accepts"):
        promote_qualification(verified, evidence_with_false_accept, QualificationStatus.TRUSTED)

def test_registry_requires_exact_profile_digest_not_name_only():
    assert registry.resolve("morocco", digest_a).profile_digest == digest_a
    assert registry.resolve("morocco", digest_b) is None

def test_illegal_status_skip_and_trust_inheritance_are_rejected():
    with pytest.raises(ValueError, match="transition"):
        promote_qualification(draft, complete_evidence, QualificationStatus.TRUSTED)

def test_qualification_loader_rejects_symlink_duplicate_keys_and_nonfinite_values():
    with pytest.raises(QualificationError):
        QualificationRegistry.open(symlink_root, state_root)
    with pytest.raises(QualificationError):
        load_qualification_record(duplicate_key_json)

def test_concurrent_quarantine_events_are_append_only_without_lost_updates():
    assert {event["report_id"] for event in events} == {"AR-1", "AR-2"}
    assert [item["sequence"] for item in journal["events"]] == [1, 2]
```

The four required evidence classes are `GOLD`, `HOLDOUT`, `PERTURBATION`, and `NEGATIVE`. `TRUSTED` requires each class to contain at least one executed case, all required cases to pass, and `critical_false_accepts == 0`.

- [ ] **Step 2: Run tests and verify they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_profile_qualification.py -q --basetemp project/.tmp/pytest-acceptance-task2`

Expected: FAIL because the registry and models are absent.

- [ ] **Step 3: Implement qualification records and transitions**

Implement these stable contracts:

```python
class QualificationStatus(str, Enum):
    DRAFT = "DRAFT"
    CANDIDATE = "CANDIDATE"
    VERIFIED = "VERIFIED"
    TRUSTED = "TRUSTED"
    QUARANTINED = "QUARANTINED"

@dataclass(frozen=True)
class QualificationEvidence:
    suite_digest: str
    case_counts: Mapping[str, int]
    passed_counts: Mapping[str, int]
    critical_false_accepts: int
    artifact_digests: Mapping[str, str]

@dataclass(frozen=True)
class QualificationRecord:
    schema_version: str
    profile_name: str
    profile_digest: str
    status: QualificationStatus
    scope: Mapping[str, Any]
    auto_acceptance: Mapping[str, Any]
    evidence: QualificationEvidence
    predecessor_digest: str | None

def promote_qualification(
    record: QualificationRecord,
    evidence: QualificationEvidence,
    target: QualificationStatus,
) -> QualificationRecord: ...
```

Only adjacent forward transitions are legal; any status may transition to `QUARANTINED`. A modified Profile must start at `DRAFT` with a new digest. Validate `auto_acceptance` as exactly `enabled: bool`, `sample_audit_basis_points: int` in `0..10000`, and `require_object_evidence: bool`; unknown keys are rejected.

- [ ] **Step 4: Implement safe registry lookup and runtime quarantine**

Implement:

```python
class QualificationRegistry:
    @classmethod
    def open(cls, records_root: Path, runtime_state_root: Path) -> "QualificationRegistry": ...
    def resolve(self, profile_name: str, profile_digest: str) -> QualificationRecord | None: ...
    def is_quarantined(self, profile_digest: str) -> bool: ...
    def quarantine(self, profile_digest: str, *, report_id: str, actor: str, reason: str) -> Mapping[str, Any]: ...
```

Reject symlinks, path escapes, duplicate JSON keys, non-finite values, duplicate active records and mismatched file/record identity. Store runtime events in an atomic append-only JSON journal protected by `interprocess_lock`.

- [ ] **Step 5: Document the qualification JSON contract and run tests**

Document exact fields, legal transitions, the four required suite classes, basis-point sampling (`0..10000`), immutable records, and the separation between committed qualification and runtime quarantine.

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_profile_qualification.py project/tests/design/test_public_api.py -q --basetemp project/.tmp/pytest-acceptance-task2-pass`

Expected: PASS.

- [ ] **Step 6: Commit Task 2**

```bash
git add project/cad2gis/design/profile_qualification.py project/cad2gis/design/__init__.py project/config/design/profile_qualification/README.md project/tests/design/test_profile_qualification.py
git commit -m "feat: add version-pinned profile qualification"
```

### Task 3: Deterministic Input Signature and Tested-Scope Gate

**Files:**
- Create: `project/cad2gis/design/feature_signature.py`
- Create: `project/tests/design/test_feature_signature.py`
- Modify: `project/cad2gis/design/__init__.py`

**Interfaces:**
- Consumes: `DesignInputPackage` and `QualificationRecord.scope`.
- Produces: `FeatureSignature`, `feature_signature_digest(signature)`, `build_feature_signature(package)` and `evaluate_qualification_scope(signature, record) -> tuple[ConstraintResult, ...]`.

- [ ] **Step 1: Write failing signature and range tests**

Add tests named:

```python
def test_signature_is_stable_across_layer_row_order():
    assert feature_signature_digest(build_feature_signature(first)) == feature_signature_digest(
        build_feature_signature(reordered)
    )

def test_signature_changes_for_crs_geometry_field_and_relation_changes():
    assert len({digest(base), digest(changed_crs), digest(changed_geometry),
                digest(changed_fields), digest(changed_relations)}) == 5

def test_scope_reports_layer_count_and_required_field_drift():
    assert {item.rule_id for item in evaluate_qualification_scope(signature, record)} >= {
        "QUAL_LAYER_COUNT_RANGE", "QUAL_REQUIRED_FIELDS",
    }

def test_unknown_crs_is_blocking_even_when_other_features_match():
    result = evaluate_qualification_scope(unknown_crs_signature, record)
    assert any(item.rule_id == "QUAL_CRS" and item.status is ConstraintStatus.FAIL for item in result)

def test_scope_cannot_use_country_or_filename_as_sole_evidence():
    assert feature_signature_digest(named_morocco) == feature_signature_digest(named_indonesia)
```

The signature must include project Profile, spatial/CRS status, per-layer counts, geometry-type counts, normalized field presence, relation-type counts, unresolved issue codes and frozen file-role digests. It must not include row order, absolute paths, source filename or country label as a decision feature.

- [ ] **Step 2: Run tests and verify they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_feature_signature.py -q --basetemp project/.tmp/pytest-acceptance-task3`

Expected: FAIL because `feature_signature` is absent.

- [ ] **Step 3: Implement signature construction and scope checks**

Implement:

```python
@dataclass(frozen=True)
class FeatureSignature:
    project_profile: str
    crs_status: str
    output_crs: str | None
    layer_counts: Mapping[str, int]
    geometry_type_counts: Mapping[str, Mapping[str, int]]
    field_presence: Mapping[str, tuple[str, ...]]
    relation_type_counts: Mapping[str, int]
    unresolved_issue_codes: tuple[str, ...]
    file_role_digests: Mapping[str, tuple[str, ...]]

def build_feature_signature(package: DesignInputPackage) -> FeatureSignature: ...
def evaluate_qualification_scope(
    signature: FeatureSignature,
    record: QualificationRecord,
) -> tuple[ConstraintResult, ...]: ...
```

Return hard `FAIL` for unknown/invalid CRS where the qualification requires georeferencing, and hard `UNVERIFIABLE` for missing required fields or evidence. Ordinary count-range or geometry-distribution drift is hard `UNVERIFIABLE`, causing abstention rather than a guessed match.

- [ ] **Step 4: Run focused and input-package regression tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_feature_signature.py project/tests/design/test_input_package.py -q --basetemp project/.tmp/pytest-acceptance-task3-pass`

Expected: PASS.

- [ ] **Step 5: Commit Task 3**

```bash
git add project/cad2gis/design/feature_signature.py project/cad2gis/design/__init__.py project/tests/design/test_feature_signature.py
git commit -m "feat: detect profile qualification scope drift"
```

### Task 4: Independent Acceptance Evaluation and Evidence Cards

**Files:**
- Create: `project/cad2gis/design/acceptance.py`
- Create: `project/tests/design/test_acceptance.py`
- Modify: `project/cad2gis/design/validation.py`
- Modify: `project/cad2gis/design/__init__.py`

**Interfaces:**
- Consumes: `DesignInputPackage`, a candidate package directory, normalized Profile name/digest, `QualificationRecord | None`, `FeatureSignature`, runtime quarantine state and `AcceptanceMode`.
- Produces: `evaluate_acceptance(...) -> AcceptanceReport`, `select_sample_candidates(...) -> tuple[str, ...]` and evidence cards derived only from failed/unverifiable checks.

- [ ] **Step 1: Write failing precedence and proof tests**

Add tests named:

```python
def test_trusted_in_scope_scenario_with_independent_evidence_is_auto_approved():
    assert evaluate_acceptance(**trusted_context).status is AcceptanceStatus.AUTO_APPROVED

def test_internal_package_consistency_without_object_evidence_requires_review():
    report = evaluate_acceptance(**context_without_object_evidence)
    assert report.status is AcceptanceStatus.REVIEW_REQUIRED
    assert "OBJECT_EVIDENCE_NOT_INDEXABLE" in report.reasons

def test_missing_or_untrusted_qualification_requires_review():
    assert evaluate_acceptance(**context_without_qualification).status is AcceptanceStatus.REVIEW_REQUIRED

def test_hard_failure_or_quarantined_digest_is_blocked():
    assert evaluate_acceptance(**hard_failure_context).status is AcceptanceStatus.BLOCKED
    assert evaluate_acceptance(**quarantined_context).status is AcceptanceStatus.BLOCKED

def test_scope_drift_requires_review_but_unknown_crs_blocks():
    assert evaluate_acceptance(**drift_context).status is AcceptanceStatus.REVIEW_REQUIRED
    assert evaluate_acceptance(**unknown_crs_context).status is AcceptanceStatus.BLOCKED

def test_sampling_is_deterministic_from_profile_scenario_and_candidate_ids():
    assert select_sample_candidates(**sample_args) == select_sample_candidates(**sample_args)

def test_evidence_cards_contain_only_affected_refs_and_source_refs():
    assert report.evidence_cards[0].object_refs == ("CANDIDATE-2",)
    assert report.evidence_cards[0].source_refs == ("CAD:AB12",)
```

- [ ] **Step 2: Run tests and verify they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_acceptance.py -q --basetemp project/.tmp/pytest-acceptance-task4`

Expected: FAIL because the evaluator is absent.

- [ ] **Step 3: Expose read-only delivery checks as acceptance inputs**

Keep `validate_design_delivery(directory)` backward-compatible. Add a helper that converts its errors, warnings, external checks and candidate blockers into `ConstraintResult` values without claiming source verification:

```python
def delivery_constraint_results(directory: str | Path) -> tuple[ConstraintResult, ...]: ...
```

Package consistency remains necessary but insufficient for semantic approval.

- [ ] **Step 4: Implement acceptance status precedence**

Implement:

```python
def evaluate_acceptance(
    *,
    input_package: DesignInputPackage,
    candidate_package: Path,
    profile_name: str,
    profile_digest: str,
    qualification: QualificationRecord | None,
    feature_signature: FeatureSignature,
    mode: AcceptanceMode,
    runtime_quarantined: bool,
) -> AcceptanceReport: ...
```

Apply this precedence:

1. `BLOCKED`: tamper/security/package errors, hard `FAIL`/`ERROR`, invalid CRS, runtime quarantine.
2. `REVIEW_REQUIRED`: missing/untrusted qualification, scope drift, hard `UNVERIFIABLE`, missing object-level evidence, conflicting authoritative sources.
3. `SAMPLE_AUDIT`: otherwise approvable and deterministic sampling selects at least one candidate.
4. `AUTO_APPROVED`: otherwise approvable with no sampled candidate.

Use `sha256(profile_digest + scenario_id + candidate_id) % 10000` against the qualification's `sample_audit_basis_points`; never use process-random state.

- [ ] **Step 5: Run focused acceptance and delivery tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_acceptance.py project/tests/design/test_design_delivery.py project/tests/design/test_constraints_scoring.py -q --basetemp project/.tmp/pytest-acceptance-task4-pass`

Expected: PASS with existing delivery-report records unchanged.

- [ ] **Step 6: Commit Task 4**

```bash
git add project/cad2gis/design/acceptance.py project/cad2gis/design/validation.py project/cad2gis/design/__init__.py project/tests/design/test_acceptance.py
git commit -m "feat: evaluate independent design acceptance"
```

### Task 5: Atomic Acceptance Store and Shadow Workspace Flow

**Files:**
- Create: `project/cad2gis/design/acceptance_store.py`
- Create: `project/tests/design/test_acceptance_store.py`
- Modify: `project/cad2gis/design/workspace.py`
- Modify: `project/tests/design/test_design_workspace.py`

**Interfaces:**
- Consumes: `AcceptanceReport` from Task 4 and the existing frozen workspace identities.
- Produces: `AcceptanceStore.open(directory)`, `write(report)`, `load_current(scenario_id, expected_decision_inputs)` and `DesignWorkspace.run_acceptance(scenario_id, *, mode=AcceptanceMode.SHADOW) -> AcceptanceReport`.

- [ ] **Step 1: Write failing store and shadow-mode tests**

Add tests named:

```python
def test_acceptance_store_is_idempotent_for_same_decision_digest():
    assert store.write(report).read_bytes() == store.write(report).read_bytes()

def test_acceptance_store_rejects_symlink_path_escape_and_tampered_report():
    with pytest.raises(AcceptanceStoreError):
        AcceptanceStore.open(symlink_or_escape)
    with pytest.raises(AcceptanceStoreError, match="digest"):
        store.load_current(report.scenario_id, expected_inputs)

def test_shadow_acceptance_writes_report_without_review_or_version_mutation():
    result = workspace.run_acceptance(scenario_id)
    assert result.mode is AcceptanceMode.SHADOW
    assert not workspace.reviews_dir.exists()
    assert not workspace.versions_dir.exists()

def test_changed_candidate_profile_or_input_invalidates_shadow_report():
    mutate_candidate_after_shadow()
    with pytest.raises(AcceptanceStoreError, match="STALE"):
        store.load_current(scenario_id, current_inputs())

def test_two_shadow_workers_do_not_lose_or_mix_reports():
    assert {item.scenario_id for item in concurrent_results} == {scenario_id}
    assert len({acceptance_decision_digest(item) for item in concurrent_results}) == 1
```

- [ ] **Step 2: Run tests and verify they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_acceptance_store.py project/tests/design/test_design_workspace.py -q --basetemp project/.tmp/pytest-acceptance-task5`

Expected: FAIL for missing store/workspace API while existing workspace tests remain otherwise valid.

- [ ] **Step 3: Implement the store**

Persist one directory per safe scenario ID:

```text
design/acceptance/<scenario_id>/
  feature_signature.json
  acceptance_report.json
  evidence_cards.json
```

Use a scenario-specific interprocess lock and atomic JSON replacement. Loading must recompute the report decision digest and compare current input, candidate, Profile, qualification and feature-signature digests.

- [ ] **Step 4: Add shadow orchestration to `DesignWorkspace`**

Add properties `acceptance_dir`, `qualification_records_root`, and `qualification_state_root`. Extend `DesignWorkspace.open()` with optional keyword-only roots for tests; production defaults are `project/config/design/profile_qualification` and `<job-parent>/_design_profile_state`.

Implement:

```python
def run_acceptance(
    self,
    scenario_id: str,
    *,
    mode: AcceptanceMode | str = AcceptanceMode.SHADOW,
) -> AcceptanceReport: ...
```

For this task, reject `ENFORCE` with `AUTO_ACCEPTANCE_ENFORCEMENT_NOT_READY`. Add acceptance summaries and relative artifacts to `summary()` without changing existing actions when no report exists.

- [ ] **Step 5: Run workspace and store tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_acceptance_store.py project/tests/design/test_design_workspace.py project/tests/design/test_design_workflow_smoke.py -q --basetemp project/.tmp/pytest-acceptance-task5-pass`

Expected: PASS.

- [ ] **Step 6: Commit Task 5**

```bash
git add project/cad2gis/design/acceptance_store.py project/cad2gis/design/workspace.py project/tests/design/test_acceptance_store.py project/tests/design/test_design_workspace.py
git commit -m "feat: persist shadow acceptance decisions"
```

### Task 6: Atomic Machine Review and Enforced Design Version

**Files:**
- Modify: `project/cad2gis/design/session.py`
- Modify: `project/cad2gis/design/versioning.py`
- Modify: `project/cad2gis/design/workspace.py`
- Create: `project/tests/design/test_auto_acceptance_workspace.py`
- Modify: `project/tests/design/test_design_session.py`
- Modify: `project/tests/design/test_design_versioning.py`

**Interfaces:**
- Consumes: current approvable `AcceptanceReport`, candidate IDs, and existing `QgisReviewRequest(action="ACCEPT")` semantics.
- Produces: `PersistentReviewSession.apply_batch(...)`, acceptance-pinned design-version provenance, and working `ENFORCE` mode.

- [ ] **Step 1: Write failing atomic-batch and version-provenance tests**

Add tests named:

```python
def test_batch_accept_validates_all_requests_before_one_atomic_journal_write():
    before = journal_bytes_or_none()
    with pytest.raises(ReviewError):
        session.apply_batch([valid_request, invalid_request], expected_revisions={scenario_id: 0})
    assert journal_bytes_or_none() == before

def test_enforce_auto_approves_all_dependency_candidates_and_creates_one_version():
    report = workspace.run_acceptance(scenario_id, mode="ENFORCE")
    assert report.status in {AcceptanceStatus.AUTO_APPROVED, AcceptanceStatus.SAMPLE_AUDIT}
    assert report.design_version_id.startswith("DVER-")

def test_enforce_never_versions_review_required_or_blocked_report():
    with pytest.raises(DesignWorkspaceError, match="NOT_APPROVABLE"):
        workspace.run_acceptance(review_required_scenario, mode="ENFORCE")
    assert not workspace.versions_dir.exists()

def test_version_manifest_pins_acceptance_decision_and_qualification_digests():
    assert manifest["acceptance_decision_digest"] == acceptance_decision_digest(report)
    assert manifest["qualification_digest"] == report.qualification_digest

def test_concurrent_enforce_is_idempotent_and_never_partially_approves():
    assert len({item.design_version_id for item in concurrent_reports}) == 1
    assert all(count == expected_count for count in approved_counts)

def test_stale_shadow_report_cannot_be_reused_for_enforcement():
    mutate_profile_after_shadow()
    with pytest.raises(DesignWorkspaceError, match="STALE"):
        workspace.run_acceptance(scenario_id, mode="ENFORCE")
```

- [ ] **Step 2: Run tests and verify they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_design_session.py project/tests/design/test_design_versioning.py project/tests/design/test_auto_acceptance_workspace.py -q --basetemp project/.tmp/pytest-acceptance-task6`

Expected: FAIL for missing batch and acceptance provenance.

- [ ] **Step 3: Add one-write batch review**

Implement:

```python
def apply_batch(
    self,
    requests: Sequence[QgisReviewRequest],
    *,
    expected_revisions: Mapping[str, int],
) -> list[dict[str, Any]]: ...
```

Acquire the journal lock once, replay into a fresh `ReviewService`, validate and apply every request in memory, then replace the journal once. Any failure leaves the journal and in-memory session unchanged.

- [ ] **Step 4: Pin acceptance provenance in design versions**

Extend `create_design_version()` with:

```python
acceptance_provenance: Mapping[str, str] | None = None
```

For auto-approved versions require exactly `acceptance_decision_digest`, `acceptance_status`, `profile_digest`, and `qualification_digest`. Include these values in version identity, manifest validation and reload checks. Preserve compatibility with existing human-reviewed versions that omit the entire block.

- [ ] **Step 5: Implement `ENFORCE` in the workspace**

Under the existing design-operation lock:

1. Recompute acceptance; never trust a prior report alone.
2. Stop unless status is `AUTO_APPROVED` or `SAMPLE_AUDIT`.
3. Batch-accept all candidates with actor `AUTO_ACCEPTANCE:<report_id>` and a reason containing the decision digest.
4. Call `create_version()` with acceptance provenance and current report as a version guard.
5. Rewrite `acceptance_report.json` with `design_version_id`; its stable decision digest must remain unchanged.
6. On retry, validate and return an existing version linked to the same decision digest. If the machine ACCEPT transactions exist for the same digest but version creation was interrupted, resume version creation without appending decisions. If candidates were approved by another digest or actor, stop with a conflict instead of taking ownership.

- [ ] **Step 6: Run focused integration tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_design_session.py project/tests/design/test_design_versioning.py project/tests/design/test_auto_acceptance_workspace.py project/tests/design/test_drop_routing.py -q --basetemp project/.tmp/pytest-acceptance-task6-pass`

Expected: PASS.

- [ ] **Step 7: Commit Task 6**

```bash
git add project/cad2gis/design/session.py project/cad2gis/design/versioning.py project/cad2gis/design/workspace.py project/tests/design/test_design_session.py project/tests/design/test_design_versioning.py project/tests/design/test_auto_acceptance_workspace.py
git commit -m "feat: enforce qualified automatic design approval"
```

### Task 7: Sample-Audit Feedback and Automatic Profile Quarantine

**Files:**
- Modify: `project/cad2gis/design/profile_qualification.py`
- Modify: `project/cad2gis/design/workspace.py`
- Modify: `project/tests/design/test_profile_qualification.py`
- Modify: `project/tests/design/test_auto_acceptance_workspace.py`

**Interfaces:**
- Consumes: an existing `SAMPLE_AUDIT` report and an operator audit outcome.
- Produces: `DesignWorkspace.record_sample_audit(...) -> Mapping[str, Any]` and cross-job quarantine enforcement for the exact Profile digest.

- [ ] **Step 1: Write failing feedback and cross-job tests**

Add tests named:

```python
def test_passed_sample_audit_records_feedback_without_quarantine():
    workspace.record_sample_audit(scenario_id, passed=True, actor="GIS-A", reason="抽查一致")
    assert not registry.is_quarantined(profile_digest)

def test_failed_sample_audit_quarantines_exact_digest_and_preserves_reason():
    event = workspace.record_sample_audit(
        scenario_id, passed=False, actor="GIS-A", reason="PBO类别误判",
    )
    assert event["reason"] == "PBO类别误判"
    assert registry.is_quarantined(profile_digest)

def test_failed_audit_blocks_sibling_job_using_same_profile_digest():
    assert sibling.run_acceptance(other_scenario).status is AcceptanceStatus.BLOCKED

def test_new_profile_digest_does_not_inherit_old_runtime_quarantine():
    assert not registry.is_quarantined(new_profile_digest)

def test_duplicate_feedback_is_idempotent_and_conflicting_feedback_is_rejected():
    assert record_same_feedback_twice()[0] == record_same_feedback_twice()[1]
    with pytest.raises(DesignWorkspaceError, match="CONFLICT"):
        record_conflicting_feedback()
```

- [ ] **Step 2: Run tests and verify they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_profile_qualification.py project/tests/design/test_auto_acceptance_workspace.py -q --basetemp project/.tmp/pytest-acceptance-task7`

Expected: FAIL for missing sample-audit API.

- [ ] **Step 3: Implement audit feedback**

Implement:

```python
def record_sample_audit(
    self,
    scenario_id: str,
    *,
    passed: bool,
    actor: str,
    reason: str,
) -> Mapping[str, Any]: ...
```

Require a current `SAMPLE_AUDIT` report and non-empty actor/reason. A failed outcome appends a runtime quarantine event for the report's exact Profile digest. The next acceptance run must classify that digest as `BLOCKED`; it must not edit the committed qualification file or retroactively overwrite historical reports.

- [ ] **Step 4: Run focused and concurrency tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/design/test_profile_qualification.py project/tests/design/test_auto_acceptance_workspace.py -q --basetemp project/.tmp/pytest-acceptance-task7-pass`

Expected: PASS.

- [ ] **Step 5: Commit Task 7**

```bash
git add project/cad2gis/design/profile_qualification.py project/cad2gis/design/workspace.py project/tests/design/test_profile_qualification.py project/tests/design/test_auto_acceptance_workspace.py
git commit -m "feat: quarantine profiles after failed sample audits"
```

### Task 8: HTTP API, Security Boundary and Full Regression

**Files:**
- Modify: `project/services/conversion_api.py`
- Modify: `project/tests/test_design_api.py`
- Modify: `project/cad2gis/design/__init__.py`
- Modify: `project/config/design/profile_qualification/README.md`

**Interfaces:**
- Consumes: `DesignWorkspace.run_acceptance()` and `record_sample_audit()`.
- Produces: stable HTTP endpoints and final public exports.

- [ ] **Step 1: Write failing API contract tests**

Add tests for:

```python
def test_post_design_acceptance_defaults_to_shadow():
    response = client.post(f"/jobs/{job_id}/design/scenarios/{scenario_id}/acceptance", json={})
    assert response.status_code == 200
    assert response.json()["acceptance"]["mode"] == "SHADOW"

def test_enforce_requires_exact_mode_and_never_accepts_client_actor_override():
    assert client.post(url, json={"mode": "enforce"}).status_code == 400
    assert client.post(url, json={"mode": "ENFORCE", "actor": "spoof"}).status_code == 400

def test_get_design_exposes_relative_acceptance_artifacts_only():
    artifact = client.get(f"/jobs/{job_id}/design").json()["artifacts"]["acceptance"]
    assert artifact.startswith("design/acceptance/") and not Path(artifact).is_absolute()

def test_sample_audit_requires_boolean_outcome_actor_and_reason():
    assert client.post(audit_url, json={"passed": "yes", "actor": "", "reason": ""}).status_code == 400

def test_acceptance_routes_reject_unsafe_scenario_ids_and_symlink_trees():
    assert client.post(unsafe_scenario_url, json={}).status_code == 400
    assert client.post(symlink_tree_url, json={}).status_code == 400

def test_api_maps_stale_tampered_and_quarantined_errors_without_leaking_paths():
    response = client.post(url, json={"mode": "ENFORCE"})
    assert response.status_code in {409, 422}
    assert str(tmp_path) not in response.text
```

- [ ] **Step 2: Run API tests and verify route failures**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_design_api.py -q --basetemp project/.tmp/pytest-acceptance-task8`

Expected: FAIL with 404 for the new endpoints.

- [ ] **Step 3: Add acceptance endpoints**

Add:

```text
POST /jobs/{job_id}/design/scenarios/{scenario_id}/acceptance
  body: {"mode": "SHADOW" | "ENFORCE"}

POST /jobs/{job_id}/design/scenarios/{scenario_id}/sample-audit
  body: {"passed": true | false, "actor": "...", "reason": "..."}
```

Use the existing design-operation lock, safe design-tree checks and `_design_http_exception()` mapping. The server chooses the automatic-approval actor; clients cannot inject it. Return relative artifact paths only.

- [ ] **Step 4: Run focused API and design suites**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_design_api.py project/tests/design project/tests/ai_design -q --basetemp project/.tmp/pytest-acceptance-task8-pass`

Expected: PASS. The AI suite must pass without starting or installing a model.

- [ ] **Step 5: Run broader regression and deterministic replay**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_profile_schema.py project/tests/test_profile_layers.py project/tests/test_project_profile.py project/tests/test_field_evidence.py project/tests/test_delivery_regression_contract.py -q --basetemp project/.tmp/pytest-acceptance-regression`

Expected: PASS.

Run the focused auto-acceptance suite twice with a fresh `--basetemp` path and compare the canonical decision digests recorded by the tests; expected digests are identical.

- [ ] **Step 6: Update operational documentation**

Complete the qualification README with:

- how to keep a record at `VERIFIED` while shadow metrics are collected;
- why no production Profile is marked `TRUSTED` merely by installing this code;
- how a test report supplies the four evidence classes;
- how to inspect and clear quarantine only by issuing a new qualified Profile digest or an explicitly audited administrative record;
- how the later UI should render evidence cards instead of raw YAML.

- [ ] **Step 7: Commit Task 8**

```bash
git add project/services/conversion_api.py project/cad2gis/design/__init__.py project/config/design/profile_qualification/README.md project/tests/test_design_api.py
git commit -m "feat: expose qualified auto-acceptance workflow"
```

## Completion Gate

Before claiming the plan implemented:

1. Run every command from Tasks 1–8 with fresh writable `--basetemp` directories.
2. Run `git diff --check` and confirm only planned files changed.
3. Confirm the repository contains no model weight, generated real-data fixture, absolute user path or committed runtime quarantine journal.
4. Demonstrate one synthetic `SHADOW` run for each of the four statuses.
5. Demonstrate one synthetic `ENFORCE` run creating an acceptance-pinned design version.
6. Demonstrate a failed sample audit blocking a sibling job with the same Profile digest.
7. Demonstrate that no-model operation produces the same deterministic acceptance decision as the corresponding model-disabled run.
