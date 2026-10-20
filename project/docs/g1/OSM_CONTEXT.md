# Optional OSM context acquisition

This opt-in domain API acquires small areas. It is not an Agent WRITE tool.
Roads/buildings remain context; OSM tags do not confirm IMB demand or capacity.

```python
from pathlib import Path
from uuid import UUID
from cad2gis.scene.providers.osm import OSMProvider, OSMRequest

provider = OSMProvider(Path("project_resources"))
request = OSMRequest(bounds=(48.8565, 2.3515, 48.8570, 2.3520),
                     role="roads", sample_kind="REAL")  # south, west, north, east
result = provider.acquire(request, source_ref="registered-osm-roads",
    source_id=UUID("a1fbf68c-5827-4ba1-b121-325706fa3a56"), mode="PREFER_CACHE")
```

Assign/persist `source_id` once for the logical source, independent of AOI, query,
hash and location. OSM `way/id` supplies feature identity within that source.
The caller explicitly classifies real/synthetic data; scene import refuses a
mismatch. Register `result.resource` with `SceneService` using `provider.root`.
Use an external writable scratch directory and, for example, `{"name": "name"}`.

Result status is `READY`, `PARTIAL`, `EMPTY` or `UNSUPPORTED`. Only nonempty
projected context has a resource. Building relations and open/invalid building
ways remain in original JSON with explicit losses; no guessed multipolygon
assembly occurs. Losses propagate to scene missing items. Source JSON, acquisition
metadata, license notice and asset manifest become hashed scene attachments.

FiberWeave client limits, distinct from server quotas:

- At most 25 km² and 0.5° per coordinate span, no antimeridian wrap, WGS84 ±85°.
- Default 5,000 elements / 8 MiB; maximum 20,000 / 32 MiB.
- Default 20 seconds / maximum 30, with socket timeouts and a watchdog that
  interrupts connected socket I/O, including slow headers and chunk framing.
  Cancellation callbacks must be thread-safe, nonblocking predicates (for example,
  `threading.Event.is_set`); never access QGIS/UI state from them. Run acquisition
  in a worker. DNS resolution remains subject to the host resolver; connection
  establishment also uses its socket timeout.
- One encoded POST with JSON/identity encoding, no automatic retries/redirects.
  Endpoint is trusted host configuration, not request data. HTTPS or a local
  self-hosted HTTP endpoint is supported.

The query requests metadata/geometry plus a final count. Remarks, inconsistent
counts, duplicate IDs, malformed/truncated JSON, incomplete geometry and limit
violations refuse acquisition. Full way geometry survives; scene AOI filtering
does not clip RAW.

`PREFER_CACHE` opens a verified snapshot first; `OFFLINE` never sends HTTP;
`REFRESH` explicitly downloads. Versions are immutable actual-response snapshots.
Refresh changes an atomic pointer, never previously registered sources. Identical
responses reuse the first acquisition metadata; last-check time is separate.
Reopen checks hashes, JSON/counts, provenance, attribution and GPKG projection.
Threaded identical acquisitions converge; cross-process publication conflicts
return safe errors without overwriting frozen files.

On HTTP 429/504, timeout or failure, offer the existing local import workflow.
`cached_snapshot_available` indicates a pointer exists; `OFFLINE` still validates
its contents. Damaged cache is never silently used. Failed refresh publishes no
scene and does not update the selected source.

Snapshot time comes from `osm3s.timestamp_osm_base`; query, endpoint, download
time, bounds, counts, transformation policy and losses are retained. The package
stores `ODbL-1.0`, **© OpenStreetMap contributors**, and the
[OSM copyright/license link](https://www.openstreetmap.org/copyright).
Consumers must present retained attribution when displaying/redistributing data.
This backend does not certify distribution compliance or engineering approval.

References: [Overpass usage](https://dev.overpass-api.de/overpass-doc/en/preface/commons.html),
[output formats](https://dev.overpass-api.de/output_formats.html),
[Overpass QL](https://wiki.openstreetmap.org/wiki/Overpass_API/Overpass_QL).
Tests use actual GIS/cache I/O and a local HTTP server; public-service smoke
availability is reported separately.
