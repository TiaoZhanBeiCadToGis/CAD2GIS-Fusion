# G0 contract 1.0

This is the shared integration surface for a QGIS workbench, an Agent gateway
and scripts. It is an initial freeze candidate based on commit `2c260a8`.
It provides contracts and synthetic behavior; production providers remain a
separate integration milestone.

## Start here

Only Python and Pydantic 2 are needed. The gate is tested with Pydantic 2.5.3
and 2.13.4; it imports no QGIS, Qt, GIS library, Agent framework or algorithms.
From `project/`:

```powershell
python scripts/check_g0_contracts.py
python -m pytest -q tests/g0
# Optional independent validator, on an interpreter with jsonschema >= 4:
python scripts/validate_g0_json_schema.py
```

Assets live beside the package, so consumers need not find repository config
directories:

- `cad2gis/commands/schemas/*.schema.json`: 13 JSON Schemas, draft 2020-12.
- `cad2gis/commands/schemas/catalog.json`: 25 descriptors, input and output schemas.
- `cad2gis/commands/fixtures/*.json`: eight synthetic scenes and command goldens.
- `invalid_examples.json`: shared Python/JSON Schema rejection examples.

`python scripts/check_g0_contracts.py --write-assets` regenerates snapshots.
Review model changes, their version impact and snapshot diffs together. Normal
gate execution never modifies assets. Schemas normalize equivalent Pydantic
representations to avoid library-version-only drift.

## Public Python interface

```python
from uuid import uuid4
from cad2gis.commands import CommandRequest, CommandExecution, MockProvider

provider = MockProvider("normal")
catalog = provider.describe()
context = provider.context()
request = CommandRequest(
    request_id=uuid4(), command_id="selection.inspect",
    actor_id="local-designer", channel="QGIS", context=context,
    parameters={"offset": 0, "limit": 20},
)
result = provider.request(request)
record = result.to_record()  # JSON-safe, canonical aliases (including "schema")
```

`CommandProvider` is a structural protocol with these methods:

| Method | Result | Meaning |
|---|---|---|
| `describe()` | `list[CommandDescriptor]` | Detached command catalog |
| `context()` | `SelectionContext` | Current project/scene/revision/versions |
| `request(CommandRequest \| dict)` | `CommandResult` | Read, or preview of a non-read command |
| `preview(CommandRequest \| dict)` | `CommandResult` | Preflight, diff, TTL; no revision mutation |
| `execute(CommandExecution \| dict)` | `CommandResult` | Approved write, or failed receipt |
| `result(execution_id)` | `CommandResult \| None` | Detached execution result, including failures |

Core models are exported from `cad2gis.commands`. Domain records are in
`cad2gis.scene.models`; `CommandResult.data` uses the command-specific models
in `cad2gis.commands.payloads`. Catalog `result_data_schema` describes successful
`request`/`preview` payloads; `execution_data_schema` describes successful
`execute` payloads and is present only for WRITE commands. Failures use
`CommandError`. `assets.validate_result` validates both envelope and data.

Use `to_record()` or `model_dump(mode="json", by_alias=True)` at the transport
boundary. Do not send raw Pydantic objects, UUIDs or datetime instances through
Qt signals, HTTP or MCP JSON channels.

## Identity, versions and engineering package

`SourceIdentity(provider, dataset_id, native_id)` identifies an immutable source
dataset and its native entity. `stable_uuid` deterministically derives UUIDv5
from these three fields. CODE, display name, language, file path, geometry and
QGIS feature ID are not identity inputs. Assign and persist an immutable dataset
ID before importing; renaming a file must not assign a new dataset ID. Splits
and merges require new identities and explicit lineage.

`VersionSet` records independent `format`, `schema`, `ruleset`, `evidence_model`,
`producer` and `source_profile` values. Format/schema/evidence major 1 is
supported. Future minor versions and unknown domain fields are preserved.
Unsupported majors are rejected; no migration implementation is promised by G0.
`fingerprint` hashes canonical, sorted, finite JSON including unknown content.

`EngineeringPackage` is a JSON interchange snapshot. It is not a GeoPackage
writer or a claim that referenced artifact paths already exist.

| Snapshot field | Intended table/view | Typed record |
|---|---|---|
| `manifest` | `scene_manifest` | `SceneManifest` |
| `manifest.sources` | sources | `SourceRecord` |
| `manifest.admin_areas` | administrative area suggestions/confirmation | `AdminAreaRecord` |
| `context` | `context_{roads,buildings,admin}_{raw,normalized}` | `ContextFeature`, filter role/stage |
| `planning` | `planning_{route,premise}_candidates` | `PlanningCandidate`, filter kind |
| `objects` | eight spatial layers | `EngineeringObject`, filter object_type |
| `topology` | topology/service connections | `TopologyRelation` |
| `carriers` | cable/route segment/corridor occupancy | `CarrierRelation` |
| `ports` | device ports | `PortRecord` |
| `fibres` | cable/tube/fibre positions | `FibreRecord` |
| `splices` | fibre connections and unknown endpoints | `SpliceRecord` |
| `evidence` | per-field evidence | `EvidenceRecord` |
| `issues` | rules, severity, blocking, map location | `IssueRecord` |
| `reviews` | review audit links | `ReviewRecord` |
| `receipt_uuids` | links to separately stored command receipts | `CommandReceipt` schema |

Full receipts use the command schema and are stored by the provider/transaction
service, not embedded in an opaque domain JSON column. Mock receipts are
available through `result()`. Unknown fields and future table extensions survive
interchange. Known typed references check both existence and contradictory
object types. Evidence/issues can reference spatial objects, context/planning
records and typed relation/port/fibre/splice records. Unknown future object types
are preserved for passthrough; that alone does not authorize engineering edits.

Supported canonical object types: SITE, BOITE, PTECH, IMB, CABLE, INFRASTRUCTURE,
ZPM, ZNRO. Canonical states: FACT, DERIVED, CANDIDATE, APPROVED_DRAFT, UNKNOWN.
Evidence grade vocabulary is exported as `EVIDENCE_GRADES`. Unknown domain values
must display literally or with an unknown-value label, without changing them.
Severity is INFO/WARNING/ERROR/BLOCKER, separately from `blocks_publication`.
Publication remains `NOT_PUBLISHED` throughout G0.

Source records keep original/project CRS, hash, source identity, license, query,
server, time and transformation evidence. CRS may be null. Context objects are
not promoted to IMB/INFRASTRUCTURE by these contracts. Unknown capacity remains
null; an unknown splice endpoint remains null and tracing stops.

JSON Schema covers structural and representable value checks, including version
patterns, geometry coordinate shape and result status/error requirements.
Application validation additionally checks UUID uniqueness/references/types,
polygon closure, confirmed CRS consistency, receipt revision monotonicity and
cross-envelope equality. Consumers must use the Python models or implement
those semantic checks; JSON Schema alone cannot compare arbitrary record fields.

## Preview, execution and approval

Every request binds project UUID, scene UUID, revision, CRS, all versions, the
canonical engineering snapshot fingerprint,
selection UUID/type, actor and channel. Parameters are per-command strict schemas;
unknown command IDs and unknown parameter fields produce machine errors.

For an executable review, build a `review.apply_decision` request and call
`provider.preview(request)`. Its returned `CommandPreview` binds the **exact**
request, context, diff hash and a five-minute expiry. Then:

```python
candidate = next(item for item in result.data["items"] if item["state"] == "CANDIDATE")
write_request = CommandRequest(
    request_id=uuid4(), command_id="review.apply_decision",
    actor_id="local-designer", channel="QGIS", context=provider.context(),
    parameters={"candidate_uuid": candidate["fw_uuid"], "action": "ACCEPT",
                "reason": "Reviewed synthetic evidence"},
)
preview_result = provider.preview(write_request)
if preview_result.status == "PREVIEW":
    preview = preview_result.preview
    execution = CommandExecution(
        execution_id=uuid4(), request=write_request,
        preview_id=preview.preview_id, diff_sha256=preview.diff_sha256,
        approved_by=write_request.actor_id,
        approval_reason="Human reviewed the diff and evidence",
    )
    receipt_result = provider.execute(execution)
```

The UI obtains the approval fields from its trusted human action. They are
audit data, not authentication. `review.preview_decision` is a separate,
preview-only command; its preview cannot execute `review.apply_decision`.
Source facts never change during preview. Mock success changes only the simulated
revision and, for `draft.freeze`, its simulated frozen flag. It does not change
candidate/fact status, persist a domain review, generate a real draft or publish.
Its success payload explicitly says `domain_write_performed=false`.

Review parameters preserve existing ACCEPT/MODIFY/REJECT/NEEDS_INFORMATION/UNDO
action shapes. MODIFY requires proposed_changes; NEEDS_INFORMATION requires a
nonempty list and responsible_role; UNDO requires decision_id. The latter is an
opaque string so an adapter can carry existing review-journal identifiers.
The Mock validates intent only and never applies these domain transitions.

Request IDs bind intent. An identical preview retry returns the original preview
and expiry; changed intent requires a new request ID. A new context or an expired
preview also requires a fresh request ID. Execution retries must reuse the entire
execution envelope and execution ID: they return the original receipt even after
the revision advances. Reusing an execution ID with altered fields fails.
Failed executions are also cached; retrying corrected approval uses a new
execution ID. Concurrent valid writes on one revision yield one success and a
revision conflict. Receipts bind IDs, versions, actor, time, preview hash and
before/after revision. Failure does not change the engineering snapshot.

Mock state lives only in one provider instance. Restarting it clears previews
and receipts. Production adapters must persist receipts and preserve existing
review-journal/immutable-version guarantees.

## QGIS and Agent integration

QGIS should use descriptors for command availability, label keys, parameter
forms and capability display. Map tools supply UUID/type selection references
and own the temporary graphics lifecycle. `corridor.expand_display` returns
temporary cable IDs and cleanup flags; it does not move source geometry.
Preview candidate summaries carry object/route/evidence UUIDs. Retrieve their
geometry through `selection.inspect` with the matching SelectionContext refs,
rather than accessing internal algorithm objects.

The Agent gateway should instantiate `MockProvider(allowed_channel="AGENT")`
and supply trusted actor/channel context itself. Client-provided channel or
approver text must not become an authorization decision. Bound Agent providers
reject a spoofed QGIS channel. READ and PREVIEW exposures are explicit in the
catalog; every WRITE command has exposure NONE. No Shell/file/browser tools are
part of this interface. Production authorization and thread-safe PyQGIS access
belong to the gateway/adapter, not these records.

Pagination uses `offset`, `limit` (1–100), total and next_offset. Consumers carry
the same context across a page traversal and restart when revision changes.
Message/label keys are language-independent; localization is a presentation task.

Scene previews use `ScenePreviewData`: scene manifest (AOI, sources, CRS, versions,
administrative suggestions), raw/normalized context records and explicit mock
import status. They contain no cable design candidates. Administrative codes,
levels and confidence remain null when unknown. `scene.build_package` can carry
selected admin UUID/confirmation, selected source UUIDs and an opaque mapping
reference; confirmation appears only in its preview snapshot. Import failure
does not prevent defining an AOI. Real persistence remains a Provider concern.

## Fixed fixtures

| ID | Purpose |
|---|---|
| normal | Eight layers, raw/normalized/context, evidence, three distinct synthetic routes |
| crs_blocked | Unknown CRS; readiness false and CRS-dependent previews blocked |
| import_failure | Road/building import failure with typed error |
| topology_gap | Unconnected premise issue and publication block |
| stale_preview | Revision 1 snapshot with revision 0 preview example |
| fibre_breakpoint | Unknown splice; UNVERIFIABLE and stop reason |
| multi_cable_corridor | Two distinct cable UUIDs sharing one corridor |
| transaction_failure | Failed receipt with unchanged snapshot/revision |

All carry `SYNTHETIC_TEST`. Catalog implementations are `MOCK_ONLY`, result
provenance is `MOCK`, and unavailable algorithms remain UNVERIFIABLE/UNSUPPORTED.
`fixture_preview()` supplies the stale example for the stale-preview fixture.
No private drawings or evaluation ground truth are included.

## Compatibility and next integration gate

No existing converter, design model, API, plugin entry, review state machine or
dependency lock is modified. The current engineering path is
`qgis_plugin/cad2gis_design/engineering_adapter.py::EngineeringWorkspaceSession`,
backed by `cad2gis.design.engineering_workspace_review.EngineeringReviewSession`
and `engineering_workspace_versioning.create_engineering_draft`. Real adapters
should delegate to those services. The earlier `PersistentReviewSession`,
`DesignWorkspace` and `design.versioning` remain available for their existing
callers. Translate existing IDs and errors through an explicit identity mapping.
Existing candidate IDs are not silently replaced with UUIDs; their mapping must
include workspace and option scope, because current engineering revisions and
candidate keys are option-scoped. G0 Mock uses a single project revision; it does
not promise a ready-made translation of those scopes. Existing approved status
is not silently treated as a published fact.

G1 requires a real context/identity adapter and read-only Provider parity. G2
requires real candidate previews. G3 requires the existing review transaction and
version services behind the execute/receipt interface. Native QGIS install,
restart, map behavior and deployment remain later gates.

Changing a frozen command envelope, ID, error vocabulary or payload requires
review and a contract version change. Do not regenerate snapshots to hide an
unreviewed contract change. Domain schema/rules versions remain independent.
