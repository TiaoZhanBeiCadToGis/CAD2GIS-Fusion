# Frozen CAD conversion review reads

Task 3A exposes existing conversion evidence through the shared read provider.
It accepts a verified legacy `design_input_manifest.json` that pins a formal
eight-layer GeoPackage, its rich audit GeoPackage and report. Unpinned converter
outputs require the later conversion bridge; this API does not execute DWG/DXF
conversion or implement `conversion.preview`.

```python
from pathlib import Path
from uuid import UUID
from cad2gis.commands import IdentityBindings, RealCommandProvider
from cad2gis.commands.adapters.conversion import read_frozen_conversion_snapshot

bindings = IdentityBindings(UUID("48f1f99f-d570-45e6-bd59-d4c6214d1f1b"),
                            "persisted-conversion-review-dataset")
provider = RealCommandProvider(
    lambda: read_frozen_conversion_snapshot(
        Path("resources/design_input_manifest.json"), bindings,
        resource_root=Path("resources"), sample_kind="REAL",
        input_role="EXISTING_NETWORK_REVIEW", crs_confirmed=False,
        scratch_root=Path("scratch"),
    ), actor_id="local-reviewer", allowed_channel="SCRIPT",
    contract_version="1.2",
)
```

Persist the dataset identity; never derive it from a file path, CODE or hash.
The loader verifies pins, reads private verified copies through the native input
loader and checks original hashes again. Supply writable scratch outside sources
on hosts with restricted temporary directories. Source files are not modified.

Object UUIDs bind layer and CAD HANDLE. Formal CODE is used only to associate the
formal and rich audit rows. Missing/duplicate handles or ambiguous row associations
are refused. Eight layers, raw formal/audit properties, audit geometry, evidence
ledger records and unknown metadata survive projection. Formal/audit geometry
differences produce a blocker; neither geometry is repaired. FDT port metadata
survives when present, without inferring connections from coincident geometry.

Explicit nonphysical layout roles (legend, title, table or schematic) are
quarantined with their records and geometry; they do not become engineering
objects. Missing physical partition review remains an explicit loss. Accepted
field evidence remains derived and unconfirmed. Missing legacy field evidence is
reported rather than reconstructed. Native relations preserve their resolution
and confirmation metadata; this adapter does not certify optical connectivity.

`cad.audit` and `mapping.inspect` become available alongside the existing reads.
An existing blocker yields audit `FAIL`; otherwise absent fidelity/engineering
checks yield `UNVERIFIABLE`. A successful command means the read completed.
Converter identity, direction transforms, geometry history, profile digest,
unsupported entities, unrecorded source license/capture time and unconfirmed CRS
remain visible limitations. The caller cannot promote a complete design to public
survey input through this review API.

Raw DWG/DXF fidelity verification, conversion execution/preview, table ingestion,
engineering write transactions and native consumer UI acceptance remain later
gates. Synthetic regression fixtures exercise real GIS files; their placeholder
DWG is never passed off as a converted drawing.
