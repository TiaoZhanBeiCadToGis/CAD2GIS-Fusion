# Local context and offline scene containers

The optional [OSM acquisition API](OSM_CONTEXT.md) produces registered local
resources for this same preview/package pipeline, retaining original responses.

Task 2A provides a domain API for registered local GeoPackage/Shapefile resources.
Native QGIS/Agent UI and engineering workspace creation remain later integration
tasks. Contract 1.2 provides the shared read boundary described below. External
buildings remain context.

```python
from pathlib import Path
from uuid import UUID
from cad2gis.scene.service import ContextResource, CRSDecision, SceneService
from cad2gis.scene.package import load_scene_package

# Assign and persist these IDs in project configuration before importing.
service = SceneService(
    UUID("219109ac-f4db-493c-8301-5cd5ce52af81"),
    UUID("33f993b6-273f-4ba5-913e-44742b71b484"),
    Path("registered_project_resources"),
    [ContextResource(
        source_ref="local-roads-v1",
        source_id=UUID("a9de266b-b5e7-4f3f-a48e-8a6c079fb7a3"),
        path="roads.gpkg", layer="roads", role="roads",
        identity_field="stable_id", input_role="PUBLIC_CONTEXT",
        license="NOT_RECORDED", captured_at="NOT_RECORDED",
    )],
    project_crs="EPSG:3857", sample_kind="REAL", actor_id="local-designer",
    scratch_root=Path("project_scratch"),
)
preview = service.prepare_context(
    "local-roads-v1", "roads", {"name": "source_name"},
    CRSDecision(project_crs="EPSG:3857", confirmed=True),
)
# Present preview/missing_items to the caller before exporting.
result = service.build_scene_package([preview], Path("new_scene_directory"))
assert load_scene_package(result.path).business_digest == result.business_digest
```

CRS confirmation is a trusted caller decision. An absent source CRS needs explicit
`source_crs`; conflicting declared CRS is refused. Unconfirmed previews remain
inspectable but cannot be packaged. License/capture gaps remain unrecorded.

Resource references are registered relative paths. Unknown references, path
escapes, symlinks and known hidden-truth layers/assignment fields are refused.
Each source needs a stable identity field; row order, labels, geometry and file
paths do not supply feature identity. Unknown source properties survive mapping.

Original files remain unchanged. RAW features preserve original geometry, CRS
and properties; NORMALIZED features have separate identities, raw links and field
evidence. An optional polygon AOI is in project CRS and filters normalized rows by
intersection without clipping. All RAW rows remain, including empty AOI results.

Administrative boundaries remain candidates. Overlap within an imported source
and across registered sources generates warnings. Pass
`AdminConfirmation(admin_area_uuid=..., actor_id=..., confirmed=True, reason=...)`
to select one with the service's trusted actor. A named boundary does not prove
official status.

Output contains scene JSON, context GPKG, copied source/sidecar files, mapping,
rules, evidence, quality and consumer-defined style preferences. Offline reopen
checks required file hashes/sizes, business digest, references, CRS, actual GIS
contents and source/RAW/NORMALIZED lineage. Integrity checking is not a digital
signature or source-license approval. `COMPLETE_CONTEXT_ONLY` does not certify
an engineering design package.

Previews bind project/scene/actor/CRS/AOI/rules, source registry and input bytes;
changed inputs need a new preview. Export publishes a new directory atomically,
refuses existing output and publishes nothing on cancellation/failure. Identical
frozen input has a stable business digest.

The synchronous API belongs in a consumer worker. Source limit defaults to 20,000
features; large-resource indexing/caching remains integration work. This slice
does not expose scene WRITE commands, generate designs or infer connections.

Import reads a hash-verified temporary copy, bounded to the feature limit plus one
row. Configure `scratch_root` outside registered sources when the host's default
temporary directory is unavailable. Active SQLite WAL/SHM/journal sidecars are
refused, including in offline containers: close/checkpoint the producing app and
create a static input before importing. The importer never checkpoints sources.

## Shared scene READ boundary, contract 1.2

```python
from cad2gis.commands.adapters.scene import open_scene_provider
from cad2gis.commands.v1_2 import CommandRequestV1_2
from uuid import uuid4

provider = open_scene_provider(
    result.path, expected_project_uuid=service.project_uuid,
    expected_scene_uuid=service.scene_uuid, actor_id="local-designer",
    allowed_channel="SCRIPT", contract_version="1.2",
)
response = provider.request(CommandRequestV1_2(
    request_id=uuid4(), command_id="context.inspect", actor_id="local-designer",
    channel="SCRIPT", context=provider.context(),
    parameters={"stage": "NORMALIZED", "role": "roads", "limit": 50},
))
```

The host binds the registered package path, namespace, actor and channel. Request
JSON cannot choose paths or grant caller identity. QGIS/Agent adapters use their
trusted channel with the same factory; this does not implement either teammate's
UI or gateway. Native runtime acceptance remains a separate gate.

- `scene.inspect`: manifest, revision and context/engineering/admin/issue counts.
- `context.inspect`: stable UUID pages, optional role/stage/source filters.
- `context.details`: feature, raw link, source, field evidence, admin candidates
  and issues. Pass `feature_uuid`; engineering selection stays engineering-only.

Contract 1.2 inherits 1.1 reads and source labels, with separate schemas/goldens.
Defaults remain 1.0; 1.0/1.1 catalogs do not advertise scene/context additions.
No real WRITE or simulated preview is enabled. Source/license/design gaps remain
visible and cannot become engineering readiness because a READ succeeded.

Tests use real GIS writers/loaders on labelled synthetic files:

```text
python -m pytest tests/scene/test_local_scene.py -q --basetemp .pytest_cache/scene-check
```
