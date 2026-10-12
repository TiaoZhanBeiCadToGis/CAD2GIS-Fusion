# Multisource Evidence and Research Rules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task-by-task. Subagent execution is intentionally excluded by the user. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a deterministic multisource evidence corpus, authority-gated research rules, promotion records, and EJA02/HCA02/HCA03 coverage reports without generating formal network designs.

**Architecture:** Extend the existing immutable rule registry with an orthogonal authority level and explicit execution context, then add a separate evidence-corpus layer for source files, observations, conflicts, and coverage. Morocco reverse-engineered rules run only in `RESEARCH` mode; formal mode excludes them, while explicit promotion creates a new formally authorized rule version. Existing design-input, survey-scenario, candidate-design, PushPK source schemas, and formal GIS delivery formats remain unchanged.

**Tech Stack:** Python 3, frozen dataclasses, Enum, pathlib, hashlib, canonical JSON, PyYAML, pandas/geopandas/pyogrio, pytest.

**Spec:** `project/docs/superpowers/specs/2026-09-29-multisource-evidence-research-rules-design.md`

## Global Constraints

- Work only in the isolated worktree; do not modify `develop/0-basic-environment`.
- Do not use subagents.
- Do not commit, push, create a PR, or merge unless the user later explicitly authorizes it.
- Use strict test-first development: write one failing behavior test, observe the intended failure, implement the minimum behavior, and rerun the focused suite.
- Do not generate or modify formal GPKG, Shapefile, QGZ, fibre workbooks, PM/ZPM, BOITE, PTECH, CABLE, INFRASTRUCTURE, or approved-design outputs.
- Do not modify the existing `DesignInputPackage` manifest schema, survey-scenario policy schema, candidate-design models, or native PushPK GeoPackages.
- `RuleEvidenceClass`, `RuleAuthorityLevel`, lifecycle status, scope, and execution mode remain orthogonal; no field may silently stand in for another.
- Default execution mode is `FORMAL`; an omitted context must never activate research or test rules.
- `HIDDEN_TRUTH` never participates in rule execution; `TEST_ONLY` is restricted to `SCENARIO` mode and `SCENARIO` scope.
- Research-rule promotion creates a new version with an explicit approval record; it never mutates or reclassifies the source rule in place.
- Germany/Telekom source rules remain reference-only. A separately identified derived rule may cross countries only when its basis is a physical invariant, an applicable open standard, or independently validated multi-project evidence; operator products, ratios, costs, status enums, and local construction policy remain scoped.
- Preserve unknown, conflict, pending, reserve, existing, planned, and hidden-truth states without converting them to zero, usable capacity, or formal authority.

## Review Focus

1. **Legacy registry loading:** schema 1.0 registries must retain their former formal behavior, while new schema 1.1 records must state authority explicitly; test both versions and digest stability in Task 1.
2. **Authority bypass:** changing lifecycle, scope, rule id, or overlay order must not make a research/test rule formal; test every bypass path in Task 2.
3. **Path portability and source replacement:** the same logical evidence corpus moved between machines must keep its digest, while a source hash, locator, or observation decision change must alter it; test in Task 3.
4. **Cross-project contamination and valid reuse:** EJA02, HCA02, HCA03, and Telekom operator-specific rules must activate only in exact contexts, while a new rule derived from a physical invariant/open standard may activate cross-country without activating its source rule; test both paths in Task 5.
5. **Hidden-truth leakage through statistics:** aggregate observations may be public, but object-level box assignment, cable endpoint, zone membership, or service path must remain hidden; test prohibited predicates and roles in Task 4.

---

## Task 1: Rule Authority and Execution Context Contracts

**Files:**
- Create: `project/cad2gis/design/rule_authority.py`
- Create: `project/tests/design/test_rule_authority.py`
- Modify: `project/cad2gis/design/rule_registry.py`
- Modify: `project/config/engineering_rules/base.yaml`
- Modify: `project/tests/design/test_rule_registry.py`

**Interfaces:**
- Produces `RuleAuthorityLevel`, `RuleExecutionMode`, `RuleExecutionContext`, and `authority_is_allowed`.
- Extends `EngineeringRule` with `authority_level`.
- Extends `EngineeringRuleRegistry.active_rules(domain=None, gate=None, execution_context=None)` without breaking existing callers.
- Extends `load_engineering_rule_registry(..., scope_context=None, execution_context=None)`; an execution context supplies the exact scope map, and inconsistent simultaneous arguments are rejected.
- Loads legacy schema `1.0` and new schema `1.1`; production `base.yaml` migrates to `1.1`.

- [x] **Step 1: Add failing enum and default-context tests**

Create tests asserting:

```python
context = RuleExecutionContext()
assert context.mode is RuleExecutionMode.FORMAL
assert authority_is_allowed(RuleAuthorityLevel.FORMAL_ENGINEERING, context)
assert not authority_is_allowed(RuleAuthorityLevel.RESEARCH_VALIDATED, context)
assert not authority_is_allowed(RuleAuthorityLevel.TEST_ONLY, context)
assert not authority_is_allowed(RuleAuthorityLevel.REFERENCE_ONLY, context)
```

Also assert `RESEARCH` allows formal/research, and `SCENARIO` allows formal/research/test but never reference-only.

- [x] **Step 2: Run the new tests and observe RED**

Run from `project/`:

```text
pytest tests/design/test_rule_authority.py -k "context or authority" -q
```

Expected: import failure because `rule_authority.py` does not exist.

- [x] **Step 3: Implement authority enums and immutable context**

Use exact contracts:

```python
class RuleAuthorityLevel(str, Enum):
    FORMAL_ENGINEERING = "FORMAL_ENGINEERING"
    RESEARCH_VALIDATED = "RESEARCH_VALIDATED"
    TEST_ONLY = "TEST_ONLY"
    REFERENCE_ONLY = "REFERENCE_ONLY"

class RuleExecutionMode(str, Enum):
    FORMAL = "FORMAL"
    RESEARCH = "RESEARCH"
    SCENARIO = "SCENARIO"

@dataclass(frozen=True)
class RuleExecutionContext:
    mode: RuleExecutionMode = RuleExecutionMode.FORMAL
    profile_id: str | None = None
    project_id: str | None = None
    drawing_id: str | None = None
    scenario_id: str | None = None

    def scope_context(self) -> Mapping[str, str]: ...
```

`authority_is_allowed(level, context)` is a pure allowlist function. `SCENARIO` mode requires nonblank `scenario_id`.

- [x] **Step 4: Add failing schema 1.0/1.1 registry tests**

Assert:

- an existing schema 1.0 rule loads as `FORMAL_ENGINEERING` to preserve old behavior;
- schema 1.1 requires `authority_level` on every rule;
- production `base.yaml` uses schema 1.1 and all active safety rules are formal;
- unknown authority values are rejected with a stable `RuleRegistryError` code;
- authority participates in the registry digest.

- [x] **Step 5: Implement backward-compatible registry authority loading**

Support `SUPPORTED_REGISTRY_SCHEMA_VERSIONS = {"1.0", "1.1"}`. For schema 1.0 only, map absent authority to `FORMAL_ENGINEERING`; schema 1.1 rejects omission. Add authority to normalized payloads, validation, and digest computation. Migrate `base.yaml` to 1.1 explicitly.

- [x] **Step 6: Add failing active-rule filtering tests**

Build one scoped registry containing formal, research, test, and reference rules. Assert `active_rules()` with no context returns only formal rules; explicit research/scenario contexts return only allowed rules. Verify domain/gate filtering still composes with authority filtering.

- [x] **Step 7: Implement context-aware active-rule filtering**

Keep existing positional arguments compatible. Add `execution_context` as a keyword-only optional argument to both the loader and `active_rules`. The loader derives `PROFILE`/`PROJECT`/`DRAWING`/`SCENARIO` scope values from the execution context; if legacy `scope_context` is also supplied, require exact equality or raise `INVALID_EXECUTION_CONTEXT`. Authority filtering happens in `active_rules`; omitted context means formal mode.

- [x] **Step 8: Run Task 1 suites**

```text
pytest tests/design/test_rule_authority.py tests/design/test_rule_registry.py -q
```

Expected: PASS, with production base registry loading under formal mode.

- [x] **Step 9: Record the Task 1 checkpoint without committing**

Record schema migration, base-registry digest, focused test count, and any rulings in `project/data/output/multisource-evidence-progress.md`.

## Task 2: Promotion Records and Authority-Safety Validation

**Files:**
- Modify: `project/cad2gis/design/rule_authority.py`
- Modify: `project/cad2gis/design/rule_registry.py`
- Modify: `project/tests/design/test_rule_authority.py`
- Modify: `project/tests/design/test_rule_registry.py`

**Interfaces:**
- Produces frozen `RulePromotionRecord`.
- Adds `promotion_records: tuple[RulePromotionRecord, ...]` to `EngineeringRuleRegistry`.
- Schema 1.1 accepts top-level `promotion_records`; schema 1.0 treats it as absent.

- [x] **Step 1: Add failing promotion-model tests**

Use exact fields from the spec and assert normalization of ids, scope, evidence refs, validation refs, and timezone-aware `approved_at`. Blank approval identity, role, scope, evidence, or validation refs must fail.

- [x] **Step 2: Implement `RulePromotionRecord`**

Use a frozen dataclass and JSON-safe deterministic `to_dict()`. Parse ISO-8601 timestamps and require timezone information; do not use the current clock during loading.

- [x] **Step 3: Add failing registry-promotion validation tests**

Cover:

- source rule exists and has `RESEARCH_VALIDATED` authority;
- target rule exists, has `FORMAL_ENGINEERING` authority, and declares `supersedes=source@version`;
- source and target ids form an allowed lineage without replacing the source object;
- approval `evidence_refs` exist in the source catalog;
- promotion `validation_refs` are nonblank stable references;
- target version differs from source version;
- duplicate promotion ids and promotion cycles are rejected;
- research lifecycle/status changes without a promotion record never create formal authority.

- [x] **Step 4: Implement strict promotion loading and validation**

Extend schema 1.1 strict keys and canonical payload. Validate promotions only after base/overlay merge so records may reference rules and sources from both files. Use stable errors such as `INVALID_PROMOTION`, `PROMOTION_SOURCE_MISSING`, `PROMOTION_APPROVAL_MISSING`, and `PROMOTION_CYCLE`.

- [x] **Step 5: Add authority-bypass regression tests**

Attempt to bypass formal isolation through a new rule id, narrower scope, `ACTIVE` lifecycle, overlay ordering, `supersedes` without approval, or a manually forged registry. All must be rejected or excluded in formal mode.

- [x] **Step 6: Run Task 2 suites**

```text
pytest tests/design/test_rule_authority.py tests/design/test_rule_registry.py -q
```

Expected: PASS; no research rule appears in default/formal `active_rules()`.

- [x] **Step 7: Record the Task 2 checkpoint without committing**

Record promotion error codes and the successful research-to-formal fixture lineage.

## Task 3: Multisource Evidence Corpus Contracts

**Files:**
- Create: `project/cad2gis/design/evidence_corpus.py`
- Create: `project/tests/design/test_evidence_corpus.py`
- Modify: `project/cad2gis/design/__init__.py`

**Interfaces:**
- Produces `EvidenceSourceRole`, `EvidenceDecisionStatus`, `EngineeringEvidenceSource`, `EvidenceObservation`, `EvidenceConflict`, `EngineeringEvidenceCorpus`, and `EvidenceCorpusError`.
- Produces `load_engineering_evidence_corpus(path, *, source_roots=None)`.
- Corpus objects remain detached and read-only; loading never mutates or copies a source.

- [x] **Step 1: Add failing valid-corpus shape and immutability test**

Create a literal YAML fixture with one source, two observations, and one conflict. Assert normalized sort order, immutable mappings/tuples, source lookup, observation lookup, and a 64-character uppercase digest.

- [x] **Step 2: Run the shape test and observe RED**

```text
pytest tests/design/test_evidence_corpus.py::test_valid_corpus_is_immutable_and_deterministic -q
```

Expected: import failure because the module does not exist.

- [x] **Step 3: Implement strict corpus dataclasses and YAML loader**

Use corpus schema `1.0`. Reject duplicate YAML keys, unknown fields, duplicate ids, non-JSON values, missing source references, and conflict references to absent observations. Freeze all nested values and produce stable error codes/context.

- [x] **Step 4: Add failing portability and digest tests**

Assert:

- key/list order changes do not change the digest after normalization;
- changing a source digest, locator, value, decision, or conflict changes it;
- changing an external mount root or resolved absolute path does not change it;
- a formal config containing a local absolute logical reference is rejected;
- a logical alias such as `MOROCCO_TEMPLATES:EJA02/Shape/IMB.shp` is accepted.

- [x] **Step 5: Implement canonical corpus identity**

Digest only schema version, corpus id/version, logical sources, observations, and conflicts. Runtime-resolved paths are kept in a separate non-digest lookup. A locally unavailable source produces availability metadata/reporting later, not a loader crash, unless the caller requests verification.

- [x] **Step 6: Add failing hidden-truth-role tests**

Assert any observation sourced exclusively from `HIDDEN_TRUTH` cannot carry `SURVEY_INPUT` or `EXISTING_RESOURCE` as an accepted runtime role. Aggregate count/distribution observations are allowed only when their predicate is explicitly non-object-assigning. Reject object-level predicates such as box assignment, cable endpoint, service path, or zone membership from being marked public.

- [x] **Step 7: Implement role and predicate safety validation**

Use explicit prohibited predicate families, not string similarity. Unknown predicates remain evidence-only and cannot become runtime design inputs.

- [x] **Step 8: Export the stable evidence-corpus API and run Task 3 tests**

```text
pytest tests/design/test_evidence_corpus.py -q
```

Expected: PASS; direct imports from `cad2gis.design` succeed.

- [x] **Step 9: Record the Task 3 checkpoint without committing**

Record corpus digest and the public/hidden predicate boundary tested.

## Task 4: Real Evidence Catalogs and PushPK Source Mapping

**Files:**
- Create: `project/config/engineering_evidence/morocco_templates.yaml`
- Create: `project/config/engineering_evidence/task3_spec.yaml`
- Create: `project/config/engineering_evidence/pushpk_dreieich.yaml`
- Modify: `project/config/review/profiles/pushpk.yaml`
- Modify: `project/cad2gis/review/pushpk.py`
- Modify: `project/tests/review/test_pushpk_adapter.py`
- Create: `project/tests/design/test_real_evidence_catalogs.py`

**Interfaces:**
- Uses Task 3 corpus loader.
- Reuses `load_pushpk_dataset(root, catalog)` without rewriting native schemas.
- Adds candidate attachment and mapping-gap records to the PushPK review manifest; accepted object relations remain empty unless exact evidence exists.

- [x] **Step 1: Add failing real-catalog smoke tests**

Load all three repository configs and assert:

- no absolute developer paths;
- every source/observation has a scope and content role;
- Morocco object-level design relations remain hidden;
- Telekom product/split/fibre observations are reference-only;
- PushPK mappings preserve native layer names and candidate status.

- [x] **Step 2: Author the three evidence catalogs**

Register:

- Plan/EJA02/HCA02/HCA03 source families and inverse-study observations;
- task-three PDF chapter/page locators for reuse, survey, crossings, private land, site photos, GIS inputs, split/building/fibre rules, and documentation;
- PushPK 14 GeoPackages, QGIS project, photo directories, layer counts, CRS, fields, and candidate eight-layer mappings.

Use source-relative logical aliases. Mark unverified hashes or missing external mounts explicitly rather than inventing values.

- [x] **Step 3: Add failing PushPK real-field mapping tests with synthetic native schemas**

Extend the fixture with native `address`, `Pipes`, `PitWork`, `Hauseinführung`, `Einmessung`, `Fotos`, and `Fremdleitung` layers. Assert exact field-based candidate keys, preserved CRS/columns, unresolved mapping gaps, and no mutation.

- [x] **Step 4: Add failing photo-candidate safety tests**

Cover exact manifest link, missing file, unsupported extension, duplicate candidate, address-name-only candidate, and path escape. Only an exact manifest link becomes accepted; directory/address heuristics remain candidate or unresolved.

- [x] **Step 5: Implement PushPK profile mappings and candidate attachment inventory**

Extend the manifest; do not change source GeoPackages. Keep foreign utilities as construction constraints, never automatically as reusable carrier. Keep address-string candidates separate from accepted spatial keys.

- [x] **Step 6: Verify real local inputs read-only when mounted**

Run a read-only inventory against the supplied Morocco, PDF, and PushPK roots. Compare tree/file digests before and after. Do not create manifests inside the supplied-data directories.

- [x] **Step 7: Run Task 4 suites**

```text
pytest tests/design/test_real_evidence_catalogs.py tests/review/test_pushpk_adapter.py -q
```

Expected: PASS. If local external roots are absent, repository-config tests still pass and mounted-data tests skip with an explicit reason.

- [x] **Step 8: Record the Task 4 checkpoint without committing**

Record verified local counts, source availability, mapping gaps, and unchanged source digests.

## Task 5: Morocco Research Rules, Telekom References, and Cross-Country Principles

**Files:**
- Create: `project/config/engineering_rules/research/morocco_observed.yaml`
- Create: `project/config/engineering_rules/reference/telekom_ztv21.yaml`
- Create: `project/config/engineering_rules/research/shared_telecom_principles.yaml`
- Create: `project/tests/design/test_research_rule_packs.py`
- Modify: `project/tests/design/test_rule_registry.py`

**Interfaces:**
- Uses the schema 1.1 registry and Task 1 execution context.
- One Morocco overlay contains profile-wide rules plus EJA02/HCA02/HCA03 project-scoped rules.
- Telekom source pack is loaded for evidence comparison; all original rules are `REFERENCE_ONLY`.
- Cross-country rules are new `DERIVED_RULE` records with explicit applicability basis and evidence references; they never activate the original operator rule.

- [x] **Step 1: Add failing pack-load and scope tests**

For contexts `EJA02-MRJ02`, `HCA02`, and `HCA03`, assert the exact project receives common Morocco rules plus only its own rules. A fourth Morocco project receives only profile-wide rules. A Telekom operator rule never enters any Morocco active-rule set. A separately derived physical-invariant rule may enter all applicable profiles while retaining the Telekom fact as an evidence reference.

- [x] **Step 2: Author common Morocco research rules**

Include safety and structural rules for BPE_CODE masking, unknown capacity, state separation, carrier type separation, exact-evidence relationships, and non-use of design codes as survey identity. Cite the inverse-study report and evidence-corpus observation ids.

- [x] **Step 3: Author EJA02 rules**

Register single-root tree baseline, observed 12-capacity PBO family, underground/building vertical separation, and unresolved formal fibre-detail domains. Product/structure rules use `RESEARCH_VALIDATED`; unresolved split/rack rules remain `PENDING_CONFIRM`/`PROPOSED`.

- [x] **Step 4: Author HCA02 rules**

Register mixed building strategies, underground/indoor/facade carriers, observed PBO8/BPE products, NR incremental-task semantics as pending, and duplicate-code/coordinate review observations.

- [x] **Step 5: Author HCA03 rules**

Register dense-building/direct-mount patterns, PBO8 observations, incremental tasks, invalid endpoint/reference/INFRA checks, coordinate deviations, and candidate-only code repair authority.

- [x] **Step 6: Author Telekom reference rules**

Register source-located workflow, reuse, survey, crossing, building-type, splitter, fibre, and documentation facts as `REFERENCE_ONLY`. Assert none have Morocco scope or active Morocco gates.

- [x] **Step 7: Add failing cross-country applicability tests and author shared principles**

Cover exact applicability categories `PHYSICAL_INVARIANT`, `OPEN_STANDARD`, `MULTI_PROJECT_OBSERVATION`, `OPERATOR_POLICY`, and `LOCAL_CONSTRUCTION_POLICY`. Assert:

- capacity conservation, unique fibre/port allocation, rooted connectivity, and explicit unknown handling can be represented as new cross-country derived rules;
- an open-standard rule requires the protocol/standard identifier and version;
- a multi-project rule references at least two independent project/profile observations and records checked counterexamples;
- splitter ratios, per-building fibre counts, OneBox models, reserve percentages, prices, right-of-way, and local approval processes cannot expand scope;
- activating the derived rule does not activate the `REFERENCE_ONLY` source rule.

Author `shared_telecom_principles.yaml` only with principles whose applicability evidence satisfies these tests.

- [x] **Step 8: Add formal/research/scenario execution tests**

Assert:

- formal mode excludes every Morocco observed product/design rule;
- research mode activates only context-matching Morocco rules;
- scenario mode can add a literal test-only reserve/cost fixture;
- research/scenario reports list every nonformal rule used;
- allowed shared physical/protocol rules activate without activating their operator-specific source facts;
- hidden truth is excluded in all modes.

- [x] **Step 9: Run Task 5 suites**

```text
pytest tests/design/test_research_rule_packs.py tests/design/test_rule_registry.py tests/design/test_rule_authority.py -q
```

Expected: PASS with stable pack digests.

- [x] **Step 10: Record the Task 5 checkpoint without committing**

Record per-project active/excluded rule ids and pack digests.

## Task 6: Evidence Coverage and Research-Aware Design Readiness

**Files:**
- Create: `project/cad2gis/design/evidence_coverage.py`
- Create: `project/tests/design/test_evidence_coverage.py`
- Modify: `project/cad2gis/design/readiness.py`
- Modify: `project/tests/design/test_readiness.py`
- Modify: `project/cad2gis/design/__init__.py`

**Interfaces:**
- Produces frozen `EvidenceCoverageReport` and `analyze_evidence_coverage(corpus, registry, execution_context)`.
- Extends `evaluate_design_readiness(package, registry, execution_context=None)`; omitted context remains formal.
- Extends `DesignReadinessReport` with execution/authority metadata while preserving deterministic serialization.

- [x] **Step 1: Add failing coverage-report tests**

Assert exact fields from the spec: digests, execution mode, active/excluded rule refs, source/observation counts, conflicts, covered/missing domains, hidden-truth risks, promotion candidates, and unknowns. Repeated runs must match with timestamps excluded.

- [x] **Step 2: Implement deterministic coverage analysis**

Count only normalized corpus items. Covered domains require at least one active rule allowed by the execution context and supported by registered evidence. Excluded rules retain a reason code: authority, lifecycle, scope, dependency, hidden truth, or missing evidence.

- [x] **Step 3: Add failing three-project matrix tests**

Use the real configs to assert:

- EJA02: single-root/tree/PBO12 research coverage; formal splitter/rack detail missing;
- HCA02: mixed access and PBO8 research coverage; NR semantics and duplicate identities unresolved;
- HCA03: dense/direct-mount research coverage; invalid references and repair authority unresolved;
- all projects: BPE_CODE input prohibited, formal product/split/cost/approval domains missing.

- [x] **Step 4: Add failing readiness-context tests**

Using existing synthetic `DesignInputPackage` fixtures, assert:

- omitted/formal context produces the same result as before and excludes research rules;
- research mode may satisfy research capacity/route domains but sets `formal_engineering_approved=False` and `construction_grade=False`;
- scenario mode reports test-only rule ids and remains nonformal;
- a reference-only Telekom operator rule never raises Morocco readiness;
- an allowed shared physical/protocol derived rule can contribute without importing operator-specific parameters;
- a promoted formal rule works in formal mode only through its new version.

- [x] **Step 5: Implement research-aware readiness**

Pass execution context to every active-rule query and dependency traversal. Add deterministic report fields:

```text
execution_mode
formal_engineering_approved
construction_grade
nonformal_rule_refs
excluded_rule_refs
```

Existing callers and serialized fields remain compatible; new fields are additive. Formal mode remains the default.

- [x] **Step 6: Add invalid/forged-context tests**

Reject scenario mode without a scenario id, inconsistent scope context, forged authority values, invalid promotion records, and manually constructed registries whose digest no longer matches authority/promotion content.

- [x] **Step 7: Export public APIs and run Task 6 tests**

```text
pytest tests/design/test_evidence_coverage.py tests/design/test_readiness.py -q
```

Expected: PASS; public imports from `cad2gis.design` succeed.

- [x] **Step 8: Record the Task 6 checkpoint without committing**

Record formal versus research highest levels and exact nonformal warning metadata for each fixture.

## Task 7: Documentation, Source Safety, and Full Regression

**Files:**
- Modify: `project/docs/architecture/FiberWeave统一产品与研发路线_20260929.md`
- Modify: `project/docs/architecture/四套摩洛哥FTTH场勘与完整设计逆向研究_20260929.md`
- Modify: `project/docs/ARCHITECTURE.md`
- Modify: `project/docs/README.md`
- Modify: `project/docs/USER_GUIDE.md`
- Modify: `README.md`

**Interfaces:**
- Documents implemented versus planned behavior, authority terminology, source roles, research warnings, promotion workflow, and remaining external-data gaps.
- Does not add a formal report writer, scenario generator, or GIS delivery.

- [x] **Step 1: Update documentation only after implementation tests pass**

State that evidence catalogs, research execution, authority isolation, promotion records, and coverage reports are implemented. Keep PM/ZPM generation, network routing, scenario outputs, fibre allocation, costing, and formal GIS delivery marked as not implemented.

- [x] **Step 2: Run focused new-feature tests**

```text
pytest tests/design/test_rule_authority.py tests/design/test_rule_registry.py tests/design/test_evidence_corpus.py tests/design/test_real_evidence_catalogs.py tests/design/test_research_rule_packs.py tests/design/test_evidence_coverage.py tests/design/test_readiness.py tests/review/test_pushpk_adapter.py -q
```

Expected: all new/modified feature tests pass.

- [x] **Step 3: Run the design and review regression suites**

```text
pytest tests/design tests/review -q
```

Expected: no newly introduced failures. Independently reproduce any pre-existing failure against the untouched base state before classifying it.

- [x] **Step 4: Run the full repository suite from the repository root**

```text
pytest project/tests -q
```

Expected: no new failures. Name every skip, failure, or warning category honestly. The known frozen v3.1 profile hash/size mismatch may remain only if it still reproduces on untouched develop.

- [x] **Step 5: Verify source immutability and output boundaries**

Compare supplied Morocco/PDF/PushPK source digests before and after; run `git diff --check` and inspect `git status --short`. Confirm no formal GPKG, Shapefile, QGZ, workbook, approved design, commit, push, PR, or merge was created.

- [x] **Step 6: Perform final self-review**

Because subagents are prohibited, review the complete diff against the spec using the code-review checklist. Any Critical/Important finding receives a test-first fix pass; record Minor findings without silently expanding scope.

- [x] **Step 7: Record the final checkpoint without committing**

Complete `project/data/output/multisource-evidence-progress.md` with tests, source counts, rule-pack digests, three-project coverage, unresolved data, self-review rulings, and the exact full-suite result. Await explicit authorization before integration or the next scenario-generation phase.

## Execution Order and Stop Conditions

Execute Tasks 1 through 7 sequentially. Stop and request a new architectural decision only if implementation requires:

- changing native supplied files or formal GIS outputs;
- modifying the `DesignInputPackage` or survey-scenario schemas;
- treating directory/address similarity as an accepted object relation;
- activating German reference rules for Morocco;
- permitting research/test rules in default formal mode;
- automatically creating approval or promotion records;
- generating network design objects or fibre-detail deliverables;
- modifying develop, committing, pushing, opening a PR, or merging.

Ordinary field-name, error-code, fixture, and internal decomposition choices remain delegated to the implementer and do not require user interruption when they preserve this specification.

## Completion Evidence

The implementation is complete only when:

- evidence sources, observations, conflicts, and catalogs load deterministically;
- formal, research, scenario, and reference rule authorities cannot cross-contaminate;
- Morocco research rules run in research mode and are excluded by default/formal mode;
- explicit promotion creates a new formal version with complete approval evidence;
- three-project coverage reports expose useful rules, unknowns, conflicts, hidden-truth risks, and formal gaps;
- Telekom/PushPK operator-local facts remain scoped and read-only, while explicitly justified shared principles retain full cross-source lineage;
- focused, design/review, and full repository tests are reported without omissions;
- source digests and formal output directories remain unchanged;
- no subagent, commit, push, PR, merge, or formal design output is produced.
