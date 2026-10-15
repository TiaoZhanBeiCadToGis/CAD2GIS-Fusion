# Real conversion previews, negotiated command contract 1.3

Wire contract **1.3** is independent of the product release roadmap. Contracts
1.0/1.1/1.2 remain frozen. This slice converts registered CAD and explicit CSV/XLSX
point tables into private, expiring review previews. It does not commit an
engineering workspace, approve a design or produce a transaction receipt.

```python
from pathlib import Path
from uuid import UUID
from cad2gis.scene.conversion_bridge import CADResource, ConversionService
from cad2gis.commands.conversion import ConversionCommandProvider
from cad2gis.commands.v1_3 import CommandRequestV1_3

service = ConversionService(
    project_uuid=project_uuid, scene_uuid=scene_uuid,
    resource_root=Path("registered_sources"), scratch_root=Path("private_scratch"),
    actor_id="local-designer", sample_kind="REAL",
    resources=[CADResource(
        source_ref="survey-cad", source_id=persisted_source_uuid,
        dataset_id="persisted-drawing-identity", path="survey.dxf",
        source_epsg=3857, crs_confirmed=True,  # trusted host decision
    )],
)
provider = ConversionCommandProvider(
    snapshot_loader, service=service, actor_id="local-designer",
    allowed_channel="SCRIPT",
)
result = provider.preview(CommandRequestV1_3(
    request_id=UUID("f54c5755-6a99-4ccd-8ab1-31a4905e3041"),
    command_id="conversion.preview", actor_id="local-designer", channel="SCRIPT",
    context=provider.context(), parameters={"source_ref": "survey-cad"},
))
```

The host supplies `snapshot_loader` for the current project/scene, with a confirmed
project CRS. Project, scene, actor and sample classification must match the domain
service. Register and persist source UUID/dataset identities before import; CODE,
geometry, paths and hashes do not replace identity. QGIS/Agent adapters bind their
own trusted channel and use this same boundary. Native UI acceptance remains a
separate gate.

Embedded hosts such as QGIS must explicitly configure `python_executable` with
a compatible Python runtime. The QGIS application executable is not a worker
interpreter. The worker binary digest participates in the implementation binding;
dependency-environment certification remains a deployment gate.

Request JSON selects a registered `source_ref`; it cannot supply file paths,
profile paths, a source role or CRS approval. Initial sources are explicitly
`EXISTING_NETWORK_REVIEW`. Complete designs are not promoted to public survey
inputs. Source registration retains license/capture gaps as `NOT_RECORDED`.

The direct domain call is
`service.prepare(source_ref, source_epsg=..., target_epsg=..., crs_confirmed=...)`.
It belongs in a consumer worker and is a trusted host API. It returns a detached
snapshot, counts, preview UUID, business digest and expiry. `service.open(id)`
revalidates the private preview; `service.discard(id)` removes only that preview.
Unknown CRS is refused, not inferred from coordinate size or a filename.

## Conversion and isolation

Inputs are copied and hash-checked before the native pipeline runs in a hidden
child process. Native review autoload, workbench generation and LLM calls are
disabled. A host-registered `semantic_profile_ref` may select an explicit YAML
recipe from the frozen configuration tree; source SHA authorization still applies
to its project facts. A recipe from another drawing cannot import those facts.

YAML/JSON/CSV algorithm configuration is copied. Installed implementation/rule
identity is also bound because some native policies use installed paths. Custom
configuration does not shadow every installed policy. Reference PDFs, review
databases and spreadsheets are not silently treated as algorithm inputs.

The child timeout defaults to 120 seconds, with an explicit maximum of 1,800.
Admission copying/hashing and subsequent readback are separate validation work.
Cancellation checks surround execution; a running child process tree is stopped
on cancellation/timeout. Failure publishes no engineering state. Input limit is
128 MiB for CAD and16 MiB for tables; production-scale indexing and resource
quotas remain later work.

For DWG, native AutoCAD scripting may require an ASCII temporary path. Supply
`runtime_temp_root=Path("C:/a_writable_ascii_directory")` on restricted hosts.
Otherwise the service uses the host temporary directory. Runtime directories are
owned and cleaned per run; project/source paths may contain Unicode. System
environment, app configuration and original files are not changed.

## Evidence and roundtrip

The private bundle retains original input, frozen configuration, native exports
and reports, parsed inventory, detached snapshot and an eight-layer exchange
GeoPackage. An additional `conversion_bundle.json` version1.0 pins actual file
bytes/sizes; the existing converter manifest1.0 is retained. It is an integrity
record, not a signature or source-license approval.

Reopen checks the exact file set, static database state, pins, trusted namespace,
role/sample labels, source identity and live input/implementation bindings. The
exchange GPKG is checked against the snapshot; native CAD GPKG handles, geometry
and original projected attributes are checked too. Explicit nonphysical records
are quarantined and block the audit. FDT footprint/port metadata and accepted
field evidence survive; automatic acceptance is still unconfirmed evidence.

Local-grid GEODATA remains distinct from projected source coordinates. The source
record retains declared EPSG, coordinate space and the applied affine matrix.
A required but unrecorded transform is refused. Parsed inventory is labelled by
stage and is not a DWG/DXF fidelity certificate; original source bytes remain the
authoritative raw record.

CAD HANDLE determines object identity within the registered drawing. Missing
business CODE stays unknown. Native derived relationships are retained in native
artifacts; typed engineering topology remains the next domain task. Conversion,
partition and engineering-certification gaps remain explicit. A `PREVIEW` can
carry audit `FAIL` or `UNVERIFIABLE` and must not be displayed as approved design.

Reopen reconstructs the complete detached CAD field evidence from the checked
native ledger. Added, removed or altered evidence is refused. Native audit
findings also determine issues, losses, missing items and readiness summaries;
versions and source bindings must match the trusted job. Rehashing detached
metadata cannot grant engineering certification. Bundle hashes establish
integrity and derivation consistency, not an external signature or source audit.

## CSV/XLSX point tables

Register `TableResource(kind="CSV", object_type="IMB", identity_field="id",
x_field="east", y_field="north", mapping={"code": "code", "households": "units"},
...)`. SITE/BOITE/PTECH/IMB point rows are supported, up to20,000. Mapping, encoding
and delimiter are host configuration. Duplicate row keys/headers, incomplete
rows, missing columns or unknown coordinates are refused.

Raw fields survive. Explicit nonnegative integer mappings for households/floors/
capacity keep `NR`, blanks and invalid numbers unknown, with issues and field
evidence; they do not become zero. Other mapped values remain strings. CSV row
keys supply identity, not CAD HANDLE or row order. Reopen rederives the mapping
from pinned input without writing. Relational/nonspatial table joins and richer
spreadsheet semantics require later explicit adapters.

For XLSX use `kind="XLSX"` and an explicit `sheet_name`. Source cell positions,
types, formats and formula text are retained. Formulas are not evaluated and cached
formula values are not adopted; formula-dependent fields remain unknown. ZIP
expansion and worksheet scanning are bounded. Legacy XLS, relational joins and
nonspatial attachment tables are not inferred from point-table mappings.
Formula/error cells cannot supply row identity, and boolean/formula/error cells
cannot supply coordinates; they are refused before numeric coercion.

## Consumer lifecycle

`PREVIEW` includes an opaque artifact UUID, actual manifest binding, business
digest, counts, audit and missing items. It exposes no host paths. Exact request
retries reuse the same result only while context, inputs, artifact binding and
expiry remain valid. Changed intent with the same request UUID is refused.
Default expiry is15 minutes. A new preview requires a new request UUID.

`requires_approval=False` means this temporary read/preview requires no engineering
write approval. It does not grant future commit permission. `request()` does not
execute conversion; use `preview()`. `execute()` remains unavailable and
`result(execution_id)` returns `None`. G3 will supply persistent transactions and
receipts; no project revision is incremented here.

Validation:

```text
python -m pytest tests/scene/test_conversion* tests/scene/test_table_conversion.py tests/commands/test_conversion_preview.py
python scripts/check_g1_conversion_contracts.py
```

Public tests use actual labelled synthetic DXF/CSV/GIS data. Confidential source
and real acceptance artifacts stay local and are not test-fixture releases.
