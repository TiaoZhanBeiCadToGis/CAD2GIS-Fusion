# G1 read-only provider integration

For the current owner delivery and QGIS/Agent integration, start with the
[2026-10-19 team handoff](TEAM_INTEGRATION_20261019.md) and the explicit
[1.12 client entry](ECHO_CLIENT_INTEGRATION.md). The read-only slice below is
the historical base, not the complete current capability catalog.

This is the first real-service slice of G1. It adapts verified public survey
packages and legacy engineering workspaces to the existing G0 1.0 transport.
It does not generate designs, approve candidates, freeze drafts or write files.

An explicit [contract 1.1 READ extension](READ_V1_1.md) now adds native fibre,
capacity, corridor, relation and evidence reads, plus comparison with nullable
metrics. The default provider remains 1.0; version selection is explicit.

The separate [local scene API](LOCAL_SCENE.md) adds import preview and offline
context containers. Its native UI and command write integration remain pending.

The explicit 1.2 scene/context READ extension is described in that local scene
guide. [Frozen CAD conversion review reads](CAD_READ.md) additionally expose
existing audit and mapping evidence without rerunning or approving conversion.

[Contract1.3 real conversion previews](CONVERSION_PREVIEW.md) now run the native
pipeline in private isolation and verify actual CAD/CSV/GIS roundtrips. This is a
separate preview provider; the default read-only provider still cannot write.

[Task4A UUID network assembly](NETWORK_ASSEMBLY.md) now separates confirmed
connectivity, unverified relations and unapplied L0 candidates in a domain API.

[Evidence-bound capacity/ZPM diagnostics](NETWORK_ISSUES.md),
[wire1.4 network previews and four-level tracing](NETWORK_PREVIEW.md), and
[read-only hypothetical impact](NETWORK_IMPACT.md) extend this domain layer.
Engineering approval/application and native consumer acceptance remain later gates.

[G3 1.10 planning controls](PLANNING_CONTROLS.md) add an explicitly negotiated
service for actual shared PBO location overrides and coordinated persisted-lock
release/inverse transactions. The default read provider keeps its original scope.

## Public survey packages

From `project/`, with an existing public survey package:

```python
from pathlib import Path
from uuid import UUID, uuid4

from cad2gis.commands import CommandRequest, IdentityBindings, RealCommandProvider
from cad2gis.commands.adapters.survey import read_public_survey_snapshot

# Assign and persist these identities in the calling project's configuration.
# Keep them when the package moves or a business CODE changes.
bindings = IdentityBindings(
    UUID("b42bf0ec-8792-4a11-b39f-19a935758b46"), "example-public-dataset-v1"
)
manifest = Path("survey_package/input/manifest.json")
provider = RealCommandProvider(
    lambda: read_public_survey_snapshot(
        manifest, bindings, sample_kind="REAL", ruleset_version="NOT_EVALUATED",
        crs_confirmed=False,
    ),
    allowed_channel="SCRIPT", actor_id="local-designer",
)
result = provider.request(CommandRequest(
    request_id=uuid4(), command_id="selection.inspect",
    actor_id="local-designer", channel="SCRIPT", context=provider.context(),
    parameters={"offset": 0, "limit": 50},
))
assert result.status == "SUCCEEDED", result.error
print(result.data, result.page)
```

The adapter reuses the public-only package loader, verifies payload hashes,
uses GeoPackage FIDs within the assigned dataset, retains public evidence, and
checks the files again after projection. Hidden assignment fields are rejected.
Malformed GIS payloads and failed layer reads return safe transport errors;
internal driver messages and source paths are not exposed in command results.
Resource-retention test assumptions remain `UNKNOWN`; their deployment labels
do not grant engineering authority. The caller must explicitly classify the
sample as real or synthetic. `REAL` provenance identifies the real backend;
the manifest's sample kind still identifies the data.

CRS confirmation is a trusted caller decision, not something inferred from an
EPSG declaration. Source license and capture time remain unrecorded unless
supplied/documented. Source audit therefore reports `UNVERIFIABLE`.

## Legacy engineering workspaces

Use `read_workspace_snapshot(path, bindings, sample_kind=..., crs_confirmed=False)` from
`cad2gis.commands.adapters.workspace` as the provider's loader. The new
`read_engineering_review_snapshot()` domain entry point validates and replays
the existing journal without opening a writable session, repairing caches or
creating a write lock. Unknown future workspace minors remain read-only.

Source geometries must declare the same CRS as the workspace output; missing or
mismatching declarations return `CRS_REQUIRED` rather than relabelling coordinates.
`map_allowed` does not confirm a CRS. Confirmation requires an explicit caller
decision. The adapter preserves the actual source CRS in its source record.

Objects, candidate relations, candidate evidence, constraint issues, option
scorecards and legacy review status are projected into the detached snapshot.
Approved candidates retain `CANDIDATE` state: review acceptance is not publication
or immutable-draft creation. Same candidate IDs in different options receive
different UUIDs.

Relation evidence, unknown attributes/extensions and constraint details survive
projection even when endpoints remain unresolved. Known hard `FAIL`/`ERROR`
constraints produce failing validation; unevaluated rules remain unverifiable.
Hidden `BPE_CODE` assignment checks ignore column case and surrounding whitespace.
Explicit `input_role=TEST_ASSUMPTION` source objects remain `UNKNOWN`. Workspaces
that lost their original transformation records require separate provenance
reconciliation; this adapter cannot reconstruct absent assumption history.
Public-fact capture time remains `NOT_RECORDED`; workspace generation time is
not substituted for source capture time. Source object counts reflect payloads.

The G1 project revision is the append-only journal event count; per-option
revisions remain in `snapshot.source_binding["option_revisions"]`. The context
also binds the full journal digest, workspace business digest, mapped contents,
validation, native manifest fingerprint and versions. Changing any option or the
native workspace schema invalidates an old context. This
is a read projection, not the future G3 project write ledger migration.

## Available commands and boundaries

Both adapters expose real reads for:

- `project.check_readiness`: source/package readiness for reading.
- `selection.inspect`: stable UUID-sorted object pages and validated selection.
- `gap.list`: existing projected issues; no new topology diagnosis is run.
- `design.check_readiness`: explicitly reports unevaluated engineering rules.
- `scene.audit_sources`: actual source records, with audit limitations retained.
- `validation.run`: projected validation and issues, not a new engineering audit.

`design.compare_candidates` is available when a `ReadSnapshot` supplies complete
G0 `CandidateSummary` records with real length metrics. Legacy workspaces with
unavailable metrics do not fill them with zero and do not advertise this command.
The optional 1.1 contract provides richer comparison/trace/relationship reads;
the legacy 1.0 trace and display commands remain unavailable in this backend.

`describe()` lists only available real READ commands. Other known commands return
`CAPABILITY_UNAVAILABLE`; Agent WRITE attempts return `AGENT_FORBIDDEN`.
`preview()` and `execute()` never simulate successful writes. No receipts are
created by this read-only provider; `result()` returns `None`.

The application supplies trusted actor and channel when constructing the
provider. Request JSON must match that identity. A provider is bound to one
caller identity and is not an authentication system by itself. Request IDs bind
exact intent for the provider instance; its read-intent index is not persistent.

Native source IDs must be stable within a dataset. Replacing feature IDs or
regenerating rows requires an explicit identity migration. CODE, geometry,
file path and content hashes are not substitutes for that identity.

## Consumer handling

A `SUCCEEDED` READ means that the query completed. Inspect its validation,
`ready`, missing items and sample kind before drawing an engineering conclusion.
In particular, `validation.run` can succeed while returning failing validation.

| Result | Consumer action |
|---|---|
| `REVISION_CONFLICT` / `VERSION_CONFLICT` | Refresh context and review the changed source/option; issue a new request ID |
| `CONTEXT_MISMATCH` | Rebind to the intended project/scene/CRS; do not reuse a different project's selection |
| `CRS_REQUIRED` | Supply confirmed, consistent source CRS through the scene workflow |
| `CAPABILITY_UNAVAILABLE` | Keep the feature unavailable or explicitly use the separately labelled Mock backend |
| `AGENT_FORBIDDEN` | Check the trusted caller binding and exposure policy; request JSON cannot grant access |
| `INVALID_REQUEST` with `PUBLIC_TRUTH_LEAKAGE` | Use a separately prepared public input with hidden assignment fields masked |

The provider's in-memory request index binds a request ID to exact intent,
including context, selection and parameters. Retrying unchanged intent can reuse
that ID; refreshing context or changing intent requires a new ID. Consumers
should not present `result()` as a persistent read history or transaction store.

## Validation

Opt-in contract 1.5 adds bounded [change-set impact](NETWORK_IMPACT.md) and
[durable logical review transactions](REVIEW_TRANSACTIONS.md). Its provider
persists execution results and has explicit recovery; the earlier read-only
provider's result-history limitation above still applies to that provider.

Opt-in contract 1.6 adds [working-copy transactions](WORKING_COPY_TRANSACTIONS.md):
conversion and exact L0 publication, permitted working changes, manual locks and
affected network rechecks through the same durable execution store. Native stage
candidate regeneration, complete working-layer freezing and native QGIS UI
acceptance remain separate gates.

```text
python -m pytest tests/commands tests/g0 -q --basetemp .pytest_cache/g1-check
python scripts/check_g0_contracts.py
```

Run from `project/`; choose an unused temporary directory. Tests create synthetic
packages and exercise real loaders/journals, including CODE renames, file moves,
stale caches, review replay, UUID scopes, channel/actor guards, invalid source
versions and hidden assignment rejection. Native QGIS UI integration is a later
gate. Original source files and confidential planning materials are not bundled.

Opt-in contract 1.7 adds explicit same-type/CODE identity references and complete
logical working snapshots/registered JSON exports through `ArchiveProjectService`.
See [working archive semantics](WORKING_COPY_TRANSACTIONS.md#opt-in-17-identity-references-and-working-archives).
It preserves existing facts and all unresolved evidence; archive freezing is
separate from native approved draft freezing. The standalone contract gate is
`python scripts/check_g1_archive_contracts.py`.

A13 actual staged regeneration, new native workspace publication and atomic
native batch review are documented in [the native domain bridge](STAGED_REGENERATION.md).
They preserve published wire contracts. The explicit 1.8 `StagedProjectService`
now coordinates effective-input generation and ordered native batches in managed
projects; direct domain writes still refuse those projects. See
[the managed command boundary](STAGED_REGENERATION.md#negotiated-managed-commands-18)
and run `python scripts/check_g1_staged_contracts.py` for its independent gate.

Opt-in contract 1.9 adds `IncrementalProjectService`: stage rejection and missing
information, exact owner releases and checkpoint-backed affected-stage generation.
See [incremental regeneration](INCREMENTAL_REGENERATION.md), its supported scope,
generated UUID/proof reader and source-journal guards. The standalone gate is
`python scripts/check_g1_incremental_contracts.py`. All writes remain unavailable
to agents; generated copies retain NOT_PUBLISHED/construction_grade=false.
