# Unified Candidate Freeze and Building-Box Assignment Specification

## Objective

Freeze one reviewed assisted-design option into a deterministic, JSON-safe candidate package before any hidden-truth evaluation or GIS publication. The package establishes an explicit one-to-many building-to-box service relation and stops using scalar `IMB.BPE_CODE` as the candidate service model.

## Contracts

### `BuildingBoxAssignment`

- project and scenario scope;
- premise identifier;
- candidate PBO identifier;
- allocated demand for this premise-box pair;
- source relation identifier and generation rule;
- assignment role `SERVES_PREMISE`;
- relation business digest.

One premise may have several assignment rows and one candidate PBO may serve several premises. The `(premise_id, box_candidate_id)` pair is unique.

### `FrozenCandidatePackage`

- unified adapter, project, scenario and public input digest;
- selected option key and detail level;
- assignment scope (`FULL_DEMAND` or `INCREMENTAL_TARGET`);
- sorted immutable assignments;
- engineering blocker codes;
- package digest;
- `construction_grade=false`.

Serialization excludes native planner objects, GeoDataFrames, hidden truth and geometry.

## Project adapters

- EJA02: use `SERVES_PREMISE` relations from the selected logical tree; scope is full demand.
- HCA02: use `PBO_TO_IMB` relations from the selected incremental option; scope is incremental target.
- HCA03 base: use `SERVES_PREMISE` relations from the selected access option; scope is incremental target.
- HCA03 detailed: map the access-objective prefix of `option_key` to the corresponding base access option, then freeze the same service assignments; routing objective does not change building-box service identity.

## Hard validation

- input digest must equal the unified result public digest;
- option key must identify exactly one option;
- an option with blocking stage results cannot be frozen;
- relation endpoints must be a candidate BOITE/PBO and `IMB:<premise>`;
- allocated demand must be a positive integer;
- assignment demand per premise must equal public normalized demand in the declared scope;
- no duplicate assignment pair or relation identifier;
- package digest must cover every serialized business field.

## Safety boundary

The freeze adapter reads only the already-produced native result held by the unified result. It never receives a truth handle. Hidden truth comparison is a later consumer of the immutable package and has no callback into candidate generation.

## Non-goals

- No formal BOITE codes.
- No GeoPackage, Shapefile or QGZ publication.
- No BPE aggregation, cable, fibre, splitter or rack rewriting.
- No automatic option approval.
