# Local runtime corrections

`full_service_geometry.py` is the packaged engine's shared-carrier noding
module, with an endpoint-index correction. The unmodified baseline SHA-256 is
`8bb3518781a0b778eca51733960d5b4cf0b83d8f91f515ae4f395a68bfb5e7ef`.

Canonical union already merges coordinates within 0.0001 m. A generated junction
and a fixed support can consequently have different rounded graph keys even
though they represent the same numerical position. Endpoint lookup now accepts
exactly one existing node within that same tolerance, inside the cable's own
existing carrier corridor. It retains equipment coordinates, rejects ambiguous
aliases and larger gaps, and records every alias. It creates no new corridor.

`build_multisource_package.py` installs this module in `engine/cold_runtime`.
The read-only engine worktree is not changed. Regression tests are in
`test_underground_endpoint_alias.py`.

## Project metric context

`design_metric_context.py` supplies `metric_crs()`, `set_metric_crs(value)` and
`using_metric_crs(value)`. The default remains `EPSG:32629`; workers must set
their project's projected metre CRS before importing/using design operations.
Setting validates the CRS before changing state and returns a ContextVar token.
The context manager restores prior state after nested calls and exceptions.
Async tasks and threads have independent contexts; a fresh thread must receive
the project CRS explicitly (or run in a copied context).

The nine dependent override modules replace only their legacy metric literals.
Explicit source/boundary CRSs, project metadata precedence, source identities,
pricing, route algorithms and tolerances retain their existing meanings.
`boite_support_semantics` preserves its existing nonempty-data metric inference;
only its empty-data legacy fallback uses the context. Imports use a getter alias
where an existing `metric_crs` keyword parameter would otherwise hide it.

`metric_context_manifest.json` records source and input SHA-256 values and the
per-module changes. The installed engine is the frozen source; these copies
must be packaged into the matching `cad2gis/design` directory together. The
pre-existing geometry alias correction is retained. The default literal in
`multisource_surface_contract` and solver/native-export context setup are owned
by the integration task. `test_design_metric_context.py` exercises actual
frozen dependencies plus the local overrides, including UTM48S lengths and
indoor geometry preservation.

## Generic distribution service zones

`design_service_zones.py` adds dispatch only when
`design_scope.kind == 'PROJECT_DISTRIBUTION'`; the legacy functions retain
their original algorithms and checks. `generic_service_zones.py` uses formal
`premise_pbo` and `REF_PM` ownership, a declared planning boundary, and the
project metric context. It generates planned ZPM polygons, preserves holes,
blocks disconnected MultiPolygon results, and marks provenance as
`GENERATED_PLANNED_SERVICE_ZONES_NOT_OBSERVED`.

`design_scope.source_znro` must contain canonical imported ZNRO rows (possibly
empty). They are copied unchanged; source NRO sites, parent zones and network
identities are never invented. Known PM reference fields are copied to its ZPM,
and absent values remain null. Shared transport does not seed downstream zones.
Shared route seed conflicts are recorded rather than used to reassign users.
Replay may rebuild an emptied ZNRO delivery layer from its frozen source list,
but rejects changes to an existing imported ZNRO row. Tests cover zero/multiple
NRO zones, arbitrary PM identifiers, demand and geometry tampering, Polygon
schema compatibility, source preservation and geographic input.
