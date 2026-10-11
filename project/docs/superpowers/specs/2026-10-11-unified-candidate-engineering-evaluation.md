# Unified Candidate Engineering Evaluation Specification

## 1. Objective

Create one project-independent engineering evaluation boundary for frozen assisted-design candidates from EJA02-MRJ02, HCA02, and HCA03.

The evaluator must answer three different questions without mixing them:

1. Is the frozen candidate internally consistent and free of confirmed engineering violations?
2. Which engineering properties are supported by the available public evidence, and which remain unverified?
3. When two candidates are genuinely comparable, how do their evidence-backed qualities differ?

The evaluator must not read `IMB.BPE_CODE`, hidden completed-design layers, truth handles, or project-native mutable candidate objects. Historical-design similarity remains a later, isolated evaluation step and never determines engineering eligibility.

## 2. Shared understanding and success criteria

The product is an engineering assistant, not an opaque one-shot optimizer. A designer must be able to inspect every metric, its evidence basis, its rule reference, and any missing input that prevents a conclusion.

This phase succeeds when:

- all three Morocco project adapters produce the same immutable engineering-snapshot contract;
- the snapshot is cryptographically bound to the selected `FrozenCandidatePackage` and public input digest;
- demand, capacity, assignment, route, root-reachability, reuse, and evidence-completeness metrics use explicit `PASS`, `FAIL`, `UNVERIFIABLE`, or `NOT_APPLICABLE` states;
- missing evidence never becomes a false pass or an arbitrary zero score;
- no default weight silently produces a total score;
- candidate ranking is allowed only inside a declared comparable cohort;
- serialized records contain no hidden truth, source GeoDataFrames, native result objects, or construction-grade claim;
- deterministic tests cover EJA02, HCA02, HCA03 base, and HCA03 detailed results.

## 3. Selected architecture

The selected architecture has three immutable stages:

```text
Unified native design result
        | public/candidate facts only
        v
FrozenCandidatePackage ------> CandidateEngineeringSnapshot
        | package_digest               | snapshot_digest
        +-------------------------------+
                        |
                        v
              CandidateEngineeringScorecard
                        |
             optional later truth comparison
```

### 3.1 Service-relation freeze

`FrozenCandidatePackage` remains the authoritative service-assignment artifact. It preserves the many-to-many-capable building-to-box relation and assignment demand. Its current responsibilities do not expand to routing, capacity, fibre, or scoring.

### 3.2 Engineering-evidence freeze

A new adapter freezes normalized engineering facts from the already generated unified result into `CandidateEngineeringSnapshot`. The adapter may read the selected project-native candidate exactly once, but it receives no truth handle and emits no native object or geometry.

### 3.3 Independent evaluation

The evaluator consumes only `FrozenCandidatePackage`, `CandidateEngineeringSnapshot`, and an optional explicit scoring policy. It verifies both digests before computing metrics. It cannot call a planner, access hidden layers, or repair a candidate.

## 4. Data contracts

All records are frozen dataclasses, deterministically sorted, JSON-safe, SHA-256 bound, and use schema version `1.0`.

### 4.1 `PremiseDemandFact`

- `premise_id`
- `expected_demand`
- `demand_authority`
- `source_ref`

These are public normalized demand facts in the package's declared assignment scope. They let the evaluator independently verify the assignment totals rather than trusting a previous stage's pass result.

### 4.2 `BoxEngineeringFact`

- `box_candidate_id`
- `allocated_demand`
- `capacity`
- `capacity_status`: `KNOWN`, `ASSUMPTION_GATED`, or `UNKNOWN`
- `deployment_role`: `NEW`, `REUSED`, or `UNKNOWN`
- `served_premise_count`
- `rule_refs`

`capacity=None` is valid only with `capacity_status=UNKNOWN`. An assumption-gated capacity remains visible and can support a scenario-test metric, but it cannot be presented as a confirmed formal-product result.

### 4.3 `RouteEngineeringFact`

- `route_id`
- `box_candidate_id`
- `route_status`: `EVIDENCE_BACKED`, `REVIEW_GAP`, `LOGICAL_ONLY`, or `UNAVAILABLE`
- `carrier_length_m`
- `access_gap_length_m`
- `root_reachable`: `true`, `false`, or `null`
- `reuse_length_m`
- `new_length_m`
- `source_refs`
- `rule_refs`

Lengths are non-negative metric values or `null`. No WKB, GIS geometry, or inferred construction route is stored in this snapshot.

### 4.4 `FibreEngineeringSummary`

This optional aggregate exists only where the selected design detail level has produced fibre evidence:

- `required_service_units`
- `capacity_requirement_count`
- `selected_capacity_count`
- `demand_slot_count`
- `allocated_fibre_count`
- `reserved_fibre_count`
- `upstream_occupancy_resolved`
- `product_structure_confirmed`
- `rule_refs`

It does not expose per-fibre hidden truth or claim that a scenario-test matrix is a formal equipment design.

### 4.5 `EngineeringConstraintFact`

- `code`
- `status`: `PASS`, `FAIL`, `UNVERIFIABLE`, `NOT_APPLICABLE`, or `ERROR`
- `hard_constraint`
- `rule_refs`
- `object_refs`
- `basis`

Constraint facts preserve the selected candidate's review findings in a project-independent form. Duplicate facts are normalized by their complete business key; conflicting duplicate states are rejected.

### 4.6 `CandidateEngineeringSnapshot`

- schema, adapter, project, scenario, option, detail-level, and scope identifiers;
- `public_digest` and `candidate_package_digest`;
- sorted premise, box, route, constraint, and optional fibre facts;
- `missing_input_codes`;
- `construction_grade=false`;
- `snapshot_digest`.

The snapshot is invalid when its project, scenario, option, detail level, scope, public digest, or package digest differs from the frozen candidate package.

### 4.7 `CandidateMetric`

- stable metric code and category;
- state: `PASS`, `FAIL`, `UNVERIFIABLE`, or `NOT_APPLICABLE`;
- raw value, unit, numerator, and denominator where applicable;
- optional normalized value in `[0, 1]` only when an explicit rule defines the normalization;
- hard/soft classification;
- evidence basis, rule references, and unavailable reason code.

A metric has either a value or an unavailable reason. `UNVERIFIABLE` is never encoded as zero.

### 4.8 `CandidateEngineeringScorecard`

- package and snapshot digests;
- the same project/cohort identifiers;
- sorted metrics;
- `structurally_valid`;
- `engineering_eligible`;
- `approval_ready`;
- hard-failure, warning, and unavailable codes;
- optional score components, policy digest, total score, and rank;
- `construction_grade=false`;
- scorecard digest.

Contract corruption is rejected before a scorecard exists. Within a valid scorecard, `structurally_valid` means no normalized candidate constraint has a confirmed hard `ERROR`. `engineering_eligible` requires every applicable hard metric to pass; a hard `FAIL`, `ERROR`, or `UNVERIFIABLE` makes it false. `approval_ready` additionally requires no unresolved approval prerequisite and remains false for the current research candidates.

## 5. Project adapter mapping

### 5.1 EJA02-MRJ02

- premise demand comes from the masked public IMB layer;
- box facts come from selected PBO candidates and their capacity attributes;
- route facts come from selected routing candidates and logical-tree reachability;
- reuse/new status comes only from explicit candidate/source evidence;
- final-review constraints and missing cost, product, permit, and optical-budget inputs are preserved;
- scope is `FULL_DEMAND`.

### 5.2 HCA02

- premise demand is the 45-building incremental target ledger;
- box facts come from selected incremental PBO candidates;
- route facts distinguish reused carrier evidence, review gaps, logical-only links, and unresolved carrier paths;
- unconfirmed BPE product/port/spare-capacity semantics remain `UNVERIFIABLE`;
- scope is `INCREMENTAL_TARGET`.

### 5.3 HCA03 base

- premise and box facts come from the selected access option;
- building-direct and shared-PBO layouts remain comparable assignment alternatives;
- route metrics are `UNVERIFIABLE` or `NOT_APPLICABLE` when the base result has not produced a routed corridor;
- scope is `INCREMENTAL_TARGET`.

### 5.4 HCA03 detailed

- service assignments remain those of the selected base access objective;
- route facts come from the selected corridor and scheme assignment;
- capacity and fibre summaries come from the selected capacity and fibre-draft stages;
- unresolved splitter, rack, port, splice, and upstream occupancy facts remain explicit approval blockers;
- scenario-test product values stay assumption-gated;
- scope is `INCREMENTAL_TARGET`.

Adapters may translate project-specific fact names, but they may not reinterpret a missing fact as present or upgrade a research rule's authority.

## 6. Evaluation rules

### 6.1 Hard engineering metrics

The first implementation evaluates:

- `DEMAND_ASSIGNMENT_CONSERVATION`: per-premise and total assigned demand equals public expected demand;
- `ASSIGNMENT_IDENTITY_UNIQUENESS`: relation IDs and premise-box pairs are unique;
- `BOX_ALLOCATION_CONSERVATION`: box allocated demand equals the sum of its service assignments;
- `BOX_CAPACITY_COMPLIANCE`: known or assumption-gated capacity is not exceeded;
- `ROOT_REACHABILITY`: every routed service box is root-reachable where routing evidence exists;
- `ROUTE_COMPLETENESS`: every service box has an accepted route state for stages that claim routed completion;
- `SOURCE_IMMUTABILITY`: no source mutation finding is present;
- `HIDDEN_TRUTH_ISOLATION`: public and candidate artifacts carry no declared leakage finding;
- `CONSTRUCTION_GRADE_FORBIDDEN`: research candidates do not claim construction grade.

If the necessary input is absent, the metric is `UNVERIFIABLE`; it does not pass by omission.

### 6.2 Quality and optimization metrics

- demand coverage ratio;
- capacity utilization distribution and reserve ratio where capacity is known;
- average and maximum service assignments per premise;
- average and maximum premises per box;
- new/reused/unknown box counts and reuse ratio;
- evidence-backed, review-gap, logical-only, and unavailable route counts;
- carrier, access-gap, reused, and new route lengths;
- root-reachable box ratio;
- assignment concentration and load dispersion;
- fibre-demand conservation and selected-capacity coverage where fibre evidence exists;
- evidence completeness ratio, with required-metric denominator declared by the adapter/detail-level profile.

Raw values are always retained. Normalized values require an explicit threshold or comparison policy and cannot be invented from the current sample alone.

### 6.3 Eligibility and missing information

- confirmed hard `FAIL` or `ERROR`: candidate is not engineering-eligible;
- hard `UNVERIFIABLE`: candidate remains inspectable but is not engineering-eligible or approval-ready;
- soft `UNVERIFIABLE`: candidate can remain eligible, but the unavailable metric is excluded from any permitted weighted score;
- `NOT_APPLICABLE`: excluded from the denominator with an explicit basis;
- warnings never compensate for a hard failure.

## 7. Scoring and ranking policy

No default weights are built into the evaluator. Without an explicit versioned policy, the scorecard exposes raw and normalized components but `total_score=null` and `rank=null`.

An optional `CandidateScoringPolicy` contains:

- policy ID and digest;
- applicable project/detail/scope selectors;
- metric weights;
- required metric set;
- normalization rules and thresholds;
- authority and rule references.

A weighted total is produced only when:

- the candidate is engineering-eligible;
- every metric with a positive policy weight is included in the policy's required metric set and is available;
- every normalization rule is explicit;
- weights are finite, non-negative, and have a positive total.

An unavailable positively weighted metric makes `total_score=null`; the evaluator never removes that metric and silently changes the denominator. A policy may omit a metric entirely, but it must do so explicitly and consistently for the whole comparison cohort.

Candidates can be ranked together only when all of these cohort keys match:

- project ID;
- scenario ID and public digest;
- assignment scope;
- detail level;
- scoring-policy digest;
- required metric set.

Tie-breaking is deterministic by total score, then option key. Cross-project leaderboards and silent denominator changes are forbidden.

## 8. Hidden-truth boundary

The engineering snapshot and scorecard modules must not import hidden-truth handle types or completed-design loaders. Their public functions accept no truth argument.

A later truth-comparison consumer may receive the immutable package/snapshot/scorecard and an opaque truth handle. It may report aggregate similarity metrics, but it cannot:

- mutate or regenerate a candidate;
- change engineering eligibility;
- reveal hidden assignments or geometries;
- feed a historical identifier such as `BPE_CODE` back into design generation;
- declare the historical design uniquely optimal.

## 9. Error handling and integrity gates

Contract violations raise stable `StageContractError` codes. Required gates include:

- package/snapshot scope or digest mismatch;
- duplicate or conflicting fact identities;
- invalid enum, negative length, non-positive demand, or non-finite number;
- box allocation inconsistent with assignment totals;
- fact referencing an unknown premise or box;
- route fact not bound to a service box;
- illegal construction-grade claim;
- truth-related field or payload detected in serialized engineering artifacts;
- incomparable cohort passed to ranking;
- scoring policy with missing, extra, invalid, or unavailable required components.

## 10. Serialization and provenance

The implementation writes only JSON-safe records. Deterministic ordering precedes every digest. Mapping order, native option order, and relation order must not change any digest or scorecard.

Every metric includes a human-readable basis and machine-readable rule references. Source object identifiers may be retained when they are already public evidence; hidden-truth identifiers are forbidden.

## 11. Testing strategy

Test-driven implementation must cover:

1. immutable contract validation, digest tampering, JSON safety, and deterministic ordering;
2. package/snapshot mismatch and truth-payload rejection;
3. exact demand conservation for EJA02, HCA02, HCA03 base, and HCA03 detailed;
4. one-premise-to-many-box and one-box-to-many-premise assignments;
5. known, assumption-gated, exceeded, and unknown capacity states;
6. evidence-backed, review-gap, logical-only, unavailable, reachable, and unreachable routes;
7. hard failure versus hard/soft unverifiable semantics;
8. no-policy scorecards with null total score;
9. explicit-policy scoring, unavailable-component refusal, deterministic ranking, and cohort mismatch rejection;
10. serialization checks excluding `BPE_CODE`, hidden truth, native results, geometry, and construction-grade claims;
11. regression integration with the existing unified pipeline and candidate freeze tests.

The known frozen-profile hash mismatch and environment-specific Windows lock/symlink failures remain separately reported; they are not to be masked by this feature.

## 12. Non-goals

- No candidate GIS, Shapefile, QGZ, or construction drawing publication.
- No new route generation or candidate repair.
- No formal PM/BPE/PBO product-catalog promotion.
- No cost estimate without an explicit cost catalogue.
- No optical-loss, splitter, rack, port, splice, or per-fibre approval without the required evidence.
- No cross-country or cross-project total-score comparison.
- No automatic approval, publication, or construction-grade designation.

## 13. Implementation boundary

This specification is one implementation unit:

1. add normalized snapshot and scorecard contracts;
2. add project adapters that freeze public/candidate engineering facts;
3. add deterministic metrics and eligibility evaluation;
4. add optional explicit-policy scoring and comparable-cohort ranking;
5. expose the API through `cad2gis.design` and document the workflow;
6. run focused tests, the affected design suite, and the full regression suite.

The public API names are:

- `freeze_candidate_engineering_snapshot(result, package)`;
- `evaluate_candidate_engineering(package, snapshot, policy=None)`;
- `rank_candidate_scorecards(scorecards)`.

Contracts and adapters live in `cad2gis.design.candidate_evidence`; metrics, policies, scorecards, and ranking live in `cad2gis.design.candidate_evaluation`. The existing `candidate_freeze` module remains responsible only for service-relation freezing.

Candidate GeoPackage preview is the next separate subsystem. It will consume the accepted frozen package and scorecard rather than bypassing them.
