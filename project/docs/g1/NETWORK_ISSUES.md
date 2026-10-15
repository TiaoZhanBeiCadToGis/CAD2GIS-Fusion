# Current-network diagnostics

`cad2gis.topology.issues.analyze_network_issues(network, rules, cancelled=...)`
returns a detached `IssueInventory`. Build the network with
`build_network_snapshot` first. Its canonical `assembly_rules` now travel with
the domain snapshot so analysis can reconstruct and verify the complete result;
older persisted domain snapshots must be regenerated. Frozen wire1.0–1.3 assets
are unaffected. Inputs, policy and inventory fingerprints bind the findings.

`NetworkIssueRules` requires a policy version and provenance reference. The host
registers and confirms this policy; clients cannot grant policy authority by
passing arbitrary rules through a command. Unconfirmed policy remains
UNVERIFIABLE. Explicit legacy rule mappings preserve original rule IDs,
severity, evidence, source detail and publication blocking.

## Capacity

Each `CapacityRule` declares resource/consumer types, allocation relation types
and direction, numeric fields, unit fields, completeness field and exact unit.
No country-specific capacity, conversion factor or reserve ratio is assumed.

Numeric values must be nonnegative integers. Values and units need confirmed
structured field evidence matching the preserved properties. Conflicting
admissible claims remain unresolved; a stronger grade does not silently discard
them. Confirmed exact UUID allocation relations supply ownership. Aggregate
demand is counted once per consumer/resource/rule even when there are multiple
proof rows; competing owners remain unknown. Candidates do not consume resources.

A confirmed `allocation_complete_field=True` is required before reporting a
total allocation, including zero. Otherwise `known_demand` is a lower bound and
`allocated` is null. A proven lower bound above confirmed capacity can still
prove overload. Unknown values, incompatible units or incomplete proof never
pass. `allocatable_quantity` is always null: aggregate arithmetic is not a
confirmed fibre/port resource allocation ledger.

## ZPM

Enable ZPM checks explicitly and supply root UUIDs. Confirmed CRS, valid
Polygon/MultiPolygon zones and Point premise/root geometries support 2D spatial
diagnostics. Missing/invalid geometries and absent zone inventories retain
unknown coverage. Geographic shapes spanning the dateline or outside ordinary
longitude/latitude bounds need a dedicated adapter and remain unknown here.
Only horizontal 2D projected/geographic CRS are admitted; geographic axes must
use degrees. Vertical, geocentric and 3D CRS remain UNVERIFIABLE. Explicitly
admitted PUBLIC_RESEARCH_INPUT snapshots retain the public hidden-answer guard.

`covers` includes boundaries. Multiple covering zones are ambiguous; positive
area zone overlaps are also diagnosed without requiring a premise in that
overlap. Shared edges alone do not imply area overlap. Selected-root presence
is spatial only, not proof of optical connection or service assignment. No
relation is added or edited. Candidate/unknown objects are not engineering facts.

Spatial indexes cover zone pairs, premises and roots. A shared query-pair budget
and one-million-coordinate budget refuse excessive inputs; cancellation is
checked between operations. Run in a consumer worker. This is not a certified
production-scale resource guarantee.

## Results and limits

The inventory preserves source issues and adds evidence gaps, CAPACITY_OVERLOAD,
ZPM_UNCOVERED, ZPM_OVERLAP and ZPM_NO_ROOT with object/evidence/rule identities.
Individual checks may PASS/FAIL/UNVERIFIABLE. Overall validation retains inherited
blockers and unevaluated fibre/carrier/impact gates; it never certifies a complete
engineering design. Current fields without unit or confirmation proof remain
useful review data, but do not become certified capacity checks.

```text
python -m pytest tests/topology -q
```
