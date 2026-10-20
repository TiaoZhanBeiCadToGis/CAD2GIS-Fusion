# Working network operations

Extend the installed live editing/network workbench with trace, quantities and protection planning. Keep the existing working-layer identity, snapshots, background/main-thread boundary and versioned scenario acceptance.

## Design and contract

- Trace: select a Working object on map or by CODE, trace upstream/downstream/both from the evidenced rooted network, locate and highlight results. Logical SERVICE links remain distinguishable from surveyed cables.
- Quantities: full geometry length, cable procurement allowance, equipment counts by specification, unique infrastructure records, shared-route utilisation, selected scope and parent-version delta. CSV item catalogue with explicit prices/currency; missing prices/counts/specifications remain unresolved. Never sum endpoint chords or silently treat stock assets as new construction.
- Reliability: cable/device/site/carrier failures, affected premises and known/unknown households, ranked single failures; optional routed bypass candidates excluding failed resources. Simulate each proposed bypass under the same fault. Report graph restoration separately from optical capacity, common-risk and service readiness.
- All operations use detached metric snapshots. Result contract: kind/fingerprint/rule_version/summary, rows and map_features (id/object_id/code/kind/detail/geometry), candidates in existing apply_plan format, unresolved. Persist input, options, result, CSV and GPKG; every exported row retains UUID and input fingerprint.
- All current source objects remain intact. New protection cables are PLANNED/DRAFT in a separate scenario. English canonical layer tree and icon-only toolbar remain.

## Execution

1. [x] Implement/test trace and fault/protection core in live_operations.py.
2. [x] Implement/test quantity core in live_quantities.py.
3. [x] Integrate Operations panel, map outputs, CSV and versioned protection apply.
4. [x] Independently review algorithms and adapter boundaries.
5. [x] Build/install and drive real QGIS against the current project plus clearly labelled acceptance additions; restore original project and report measured results.

Execution decision: retain this checkout and its uncommitted prior work. Use isolated subagent tasks for the two pure cores under subagent-driven-development; coordinator owns QGIS integration and installed validation. The user has directly authorized this reversible feature work; no additional design permission gate. Do not commit, publish, or overwrite source data. Video/documents are reference material, not authorization to invent engineering facts.

## Verified delivery

- `data/temp/operations-host-release/report.json`: final installed Desktop PASS. Map-selected upstream trace, geometry quantities, rate-template round trip, scoped export after refresh, stored fingerprints and baselines, protection apply, same-fault re-simulation, scenario reopen and stale-export rejection.
- Current real data: 25 cables / 777.378233 m; 34 infrastructure objects / 777.378234 m; 17 connected IMB with unknown household counts. These lengths are separate cable/carrier inventories, not a sum of construction work.
- Highest-impact cable `CDI-AGA-ALB-TR2-0013`: 4 newly lost premises; accepted 16.368263 m routed bypass restores 2. The other 2 have no supported bypass under current inputs/limits. No 100% protection or physical independence claim.
- Delta: 16.368263 m installation; 21.186676 m procurement using explicit acceptance assumptions 5% allowance + 2 m per end. Original 125 geometries/identities retained, additions in isolated scenario. Original project restored in the verification host.
- 138 focused regression tests passed; 1,014 installed files match the release ZIP (`data/temp/operations-package-verification.json`). Independent review findings fixed and scoped re-review passed. Native symbol-ownership regression found and fixed during Desktop acceptance.
