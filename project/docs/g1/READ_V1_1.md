# Real READ integration, contract 1.1

Contract 1.0 remains the default. Its schemas, catalog, Mock and goldens are
unchanged. Opt in at both boundaries: construct `RealCommandProvider` with
`contract_version="1.1"` and send `CommandRequestV1_1` from
`cad2gis.commands.v1_1`. Mixing versions returns `INVALID_REQUEST`.

Successful 1.1 responses report `provenance`, `sample_kind` and `input_role`.
`REAL` provenance identifies the backend. Synthetic inputs remain
`SYNTHETIC_TEST`; historical designs read for review remain
`EXISTING_NETWORK_REVIEW`. These labels do not grant engineering approval.

## Native topology packages

Use the native writer/loader format containing `manifest.json`,
`fibre_topology.json`, `fibre_topology.gpkg` and `quality_report.json`.
Original survey, design and evaluation files remain separate.

```python
import json
from pathlib import Path
from uuid import UUID, uuid4

from cad2gis.commands import IdentityBindings, RealCommandProvider
from cad2gis.commands.bindings import TopologyIdentityMap
from cad2gis.commands.adapters.topology import (
    prepare_topology_identity_map, read_topology_snapshot,
)
from cad2gis.commands.v1_1 import CommandRequestV1_1

bindings = IdentityBindings(
    UUID("0b7616e7-e2c4-4618-98dc-4a81145b6e74"), "assigned-network-v1"
)
package = Path("project_resources/native_topology")
identity_path = Path("project_resources/topology_identities.json")

# Explicit one-time import step, outside READ handling. Persist before using it.
# Do not regenerate this mapping on every open. Keep it outside the native package.
if not identity_path.exists():
    mapping = prepare_topology_identity_map(
        package, bindings, input_role="EXISTING_NETWORK_REVIEW"
    )
    with identity_path.open("x", encoding="utf-8") as stream:
        stream.write(mapping.model_dump_json(indent=2))

mapping = TopologyIdentityMap.model_validate_json(identity_path.read_text())
loader = lambda: read_topology_snapshot(
    package, bindings, mapping, sample_kind="REAL",
    input_role="EXISTING_NETWORK_REVIEW", ruleset_version="NOT_FORMALLY_EVALUATED",
    crs_confirmed=False,
)
provider = RealCommandProvider(
    loader, allowed_channel="SCRIPT", actor_id="local-designer",
    contract_version="1.1",
)
result = provider.request(CommandRequestV1_1(
    request_id=uuid4(), command_id="selection.inspect", actor_id="local-designer",
    channel="SCRIPT", context=provider.context(), parameters={"limit": 50},
))
```

The identity map records source lookup locators separately from opaque native
identities. Rename migrations update locators while retaining native IDs. Map
project/dataset and input role must match the reader. No READ assigns IDs, edits
the map, changes source geometry, repairs review caches or allocates resources.

## Additional reads

| Command | Parameters | Result |
|---|---|---|
| `object.details` | `object_uuid` | Object, linked relations, evidence and issues |
| `relation.inspect` | `relation_uuid` | Relation, evidence and issues |
| `evidence.inspect` | `evidence_uuid` | Source evidence and linked record UUIDs |
| `fibre.inspect` | `cable_uuid` | Native tube/fibre matrix, unknown states retained |
| `fibre.trace` | `fibre_uuid`, `direction` | Ordered UUIDs, evidence, native status and explicit stop reason |
| `capacity.inspect` | `cable_uuid` | Nullable summary plus service/connection ledgers |
| `corridor.inspect` | `cable_uuid` | Shared members/segments, geometry and evidence limits |
| `topology.issues` | Paging, severity/code/kind/PM/blocking filters | Normalized issue pages |

Trace directions are `UPSTREAM`, `DOWNSTREAM`, `BOTH`. Only confirmed endpoints,
splices and terminations enter the trace. A terminal-looking CODE does not prove
optical completion. A passing trace describes recorded connectivity, not free
capacity, construction approval or an independently protected path.

Capacity summaries keep unknown usage/availability as null. Ledger confirmed-free
counts can be zero while unknown counts are positive; inspect both, plus
`design_eligible`. Never derive allocatable fibres by subtracting aggregate usage.

Geometric overlap is not confirmed carrier use. `carrier_confirmed` additionally
requires explicit confirmed carrier evidence. Without confirmed consistent CRS,
`length_m` is null; `legacy_length` retains the original number without asserting
metre units. There is no geometry offset or source edit in this service.

Issue severity filters use the projected severity; native severity/context remain
in `native_issue`. Blocking queries agree with projected validation.

Native records are preserved in detached `EngineeringObject` views and the native
snapshot. This read adapter does not manufacture normalized engineering ports,
allocations or draft records. Those write integrations belong to later tasks.

## Candidate comparison and limits

Legacy workspace 1.1 comparison returns recorded scorecards and nullable new/reuse
lengths with explicit missing items. It does not compute a new ranking or fill
unknown values with zero. The same workspace keeps 1.0 comparison unavailable
until complete 1.0 metrics exist.

Schemas are in `commands/schemas/v1_1/`; synthetic native READ goldens are in
`commands/fixtures/v1_1/read_goldens.json`. The separate gate needs only
Python/Pydantic:

```text
python scripts/check_g0_contracts.py
python scripts/check_g1_read_contracts.py
```

Large packages are currently revalidated/projected per request. Run calls in a
worker rather than the UI thread. Persistent caching and native QGIS/Agent entry
point acceptance remain integration work. Source license/capture time and absent
historical provenance are not reconstructed or certified by these reads.
