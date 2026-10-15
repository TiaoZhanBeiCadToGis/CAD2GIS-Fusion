# Current-project UUID connectivity, task4A domain API

This first assembly slice reads a detached `EngineeringPackage`. It does not
edit QGIS layers, apply relations or replace the native carrier-routing graph.

```python
from cad2gis.topology.assembly import AssemblyRules, build_network_snapshot

result = build_network_snapshot(package, AssemblyRules(
    version="project-reviewed-rules-v1",
    connection_types=["CABLE_ENDPOINT", "SERVICE_CONNECTION"],
    root_uuids=[selected_site_uuid],
))
```

The caller selects semantic relation types and roots explicitly. Root names,
coordinate contact and crossings do not create connections. Optical vertices
(SITE/BOITE/IMB/CABLE) and carrier vertices (PTECH/INFRASTRUCTURE) have separate
component lists; a common line is not proof of shared construction or protection.

Confirmed graph links require a FACT/CONFIRMED relation and confirmed structured
or human evidence attached to that relation. Its normalized connection must
identify the exact from/to UUID pair. Conflicting evidence, geometry-only claims,
self references, unsupported kinds and weaker legacy confirmation metadata remain
unverified. This is deliberately stricter than accepting a label that says
“confirmed”; a typed migration may be needed for legacy records. No optical fibre
connection or flow direction is inferred from this undirected connectivity view.

Cable endpoint fields default to ORIGINE/EXTREMITE and can be configured. A unique
SITE/BOITE CODE reference with matching nong­eometric source evidence can propose
an **L0 CANDIDATE** relation. CODE locates the referenced object; stable UUIDs
identify the proposal and endpoints. Duplicate CODEs never choose the first or
nearest device. Candidates remain separate from confirmed components and retain
input/rule bindings and review requirements. Missing evidence remains a gap.
All applicable endpoint evidence is checked before proposing L0. Competing
claims withhold the proposal and produce ENDPOINT_EVIDENCE_CONFLICT with the
original evidence IDs and values; a stronger claim is not silently selected.

The result retains the input package plus confirmed/unverified relation IDs,
proposed relations, separate components, object count, source issues and new
orphan/isolated/dangling/service/carrier/evidence diagnostics. Source geometry and
records remain unchanged. Table order does not change the topology fingerprint.
Known hidden-truth roles and public-survey hidden assignments are refused.

Capacity rules, spatial ZPM checks, fibre reevaluation, carrier assignments and
impact calculations are explicitly unevaluated. Validation is FAIL if inherited
blockers exist, otherwise UNVERIFIABLE; it never certifies a complete design.
Run assembly in a consumer worker. Initial limits cover100,000 objects/evidence/
topology records; production-scale resource guarantees remain later work.

This is a domain API, not the finished `topology.assemble_preview` command. L1
calibrated geometry proposals, L2/L3 designs, four-level shared tracing, impact,
native UI and G3 review/commit integration remain later task4/5 gates. The existing
1.1 native fibre/corridor READs remain available through their own adapter.
