# Live engineering network implementation plan

> Implement inline with executing-plans; review the completed change independently.

**Goal:** Run growth, topology and repeated completion from the current QGIS editing layers.
**Architecture:** A detached metric snapshot feeds a host-independent graph/planning core. QGIS publishes persistent diagnostics and creates a new eight-layer scenario for accepted changes; source geometry stays recoverable in the parent project.
**Tech stack:** PyQGIS 3.44, QgsTask, Shapely, GeoPackage, Qt widgets.
**Spec:** `basic_info/internal/plugin_demo_analysis/06_拓扑_逐纤_增长_工程量与高可靠.md` and user reference video through 07:00.

## Constraints
- Canonical English layer names; one active Working group, collapsed Source, derived results separate.
- Read live edit buffers; fingerprint includes geometry, attributes and CRS. Never publish stale results.
- Physical carrier routes and optical/service relations remain separate. Crossings alone do not splice cables.
- Unknown demand must be explicit; planning assumptions are recorded and never labelled industry standards.
- Iterations preserve UUIDs and source fields, have parent/input receipts, and can be reopened.

## Review focus
Ambiguous co-located devices; disconnected carrier islands; unsaved edits during tasks; repeated completion; missing counts/capacity and wrong CRS.

### Task 1: Detached network core
- [x] Add `cad2gis/design/live_network.py`: `build_network(snapshot, options)`, `plan_completion(snapshot, options)`, `plan_growth(snapshot, options)`, `apply_plan(snapshot, plan, ids)`.
- [x] Red/green tests: roots and intermediate cable devices, crossing isolation, stale/duplicate plans, carrier detours, unknown growth counts and selected scope.

### Task 2: QGIS adapter and tree
- [x] Add `workbench/network.py`: capture current features in metric CRS, publish diagnostics/edges, fork selected patches to persistent working scenario, retain input snapshot and receipts.
- [x] Normalize `editing.py` names/tree while preserving styles; include empty PTECH; reopen and compare identities.

### Task 3: Usable panel and installed validation
- [x] Add `workbench/planning.py`: topology/growth/completion modes, explicit parameters, candidate selection, locate, generate/apply, iteration history; background tasks guarded by fingerprints.
- [x] Connect icon-only actions in `live.py`; installed Desktop acceptance exercises real current data and controlled added engineering features in a copy.
- [x] Build/install package, open final user project, inspect canvas and tree; record measured counts, remaining limits and evidence.

Ruling: retain the existing development checkout with prior uncommitted editing work; no unrelated commits or worktree reset. Implement the user's authorized reversible changes without an extra design approval gate.

Validated: `data/temp/network-host-release/report.json` (final installed Desktop, 17→18→19 connected premises, two carrier routes 39.275315 m / 50.915332 m, selected growth, reopen, stale rejection); `network-native-05/native-report.json` (original geometry preservation and user Analysis group ownership). All 82 focused regression tests passed. The 1,011 installed package files match the release ZIP (`data/temp/network-package-verification.json`). Independent review regressions cover service backfeeding, missing geometry, deleted snapping references, parameter invalidation, multi-carrier associations and valid target fallback. Original working project is open with 125 objects / 17 connected premises; acceptance additions remain in separate scenario files.
