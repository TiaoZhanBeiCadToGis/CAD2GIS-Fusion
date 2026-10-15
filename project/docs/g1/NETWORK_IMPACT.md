# Read-only network impact

`cad2gis.topology.impact.preview_network_impact(before, after, policy,
cancelled=..., max_seeds=16, max_trace_nodes=1000)` compares two detached
ReadSnapshots with a registered NetworkPolicy. It returns an ImpactReport and
changes neither input. This is the task4E domain API; unified change-set/impact
commands and G3 application remain subsequent integration work.

The `after` input must explicitly declare `WORKING_DESIGN` and
`package_scope=IMPACT_WORKING_COPY`, with frozen=False. Project/scene/sample,
CRS, original sources/bindings, base revision and versions remain the same.
Existing permanent source identity and RAW/native source attributes cannot be
rewritten. Reviews, receipts and source validation issues cannot be edited to
claim success. Make a working copy and change design fields; source facts remain
available for comparison. This does not unlock or modify the original project.

The report lists added/removed/changed objects and relations, stale field proof,
known downstream premises, spatially affected premises, capacity-check changes
and candidate invalidations. Evidence-only changes also seed dependent-object
and relation impact. Removing a selected root is a hypothetical root-loss case,
not a lookup shortcut or replacement-root guess.

New/changed evidence in the proposed scenario cannot grant confirmation.
Changed scalar fields invalidate old matching field proof. Changes to allocation
relations/proof or demand invalidate affected completeness claims. Unchanged
capacity proof survives a CODE rename. New objects/relations remain candidates
in the assessed scenario, even if supplied with a purported FACT state. The
report binds the original before/after input and the assessed after copy.
Deleting or changing a conflicting claim also invalidates surviving proof for
that field and dependent connections/completeness. Promoting an existing
candidate or unknown object cannot enable confirmed connectivity; material
endpoint changes invalidate adjacent connection proofs.

Demand quantities are confirmed-subgraph lower bounds with explicit units and
reviewed mapping. Unknown directions/claims and limits remain visible. `delta`
is null: subtracting partial lower bounds would invent a complete demand change.
ZPM coverage differences are reported separately from confirmed downstream
service impact. Capacity checks may show hypothetical FAIL or UNVERIFIABLE;
they do not approve a design change.

Existing L0 candidates become stale after semantic input changes. Working-copy
role/scope labels alone are not physical edits. Legacy candidates without
recorded bindings remain UNVERIFIABLE. Actual G3 commits must still refresh the
complete context and invalidate old previews, including on metadata changes.

Typed context/planning/carrier/port/fibre/splice changes are listed as
unassessed. Fibre/port/path, BOQ/BOM and SRLG effects remain unevaluated. Overall
validation retains blockers and never certifies a complete design. No approval,
write, receipt or project revision increment occurs. Future G3 uses the existing
review/transaction services; this API does not create a parallel state machine.

Run in a consumer worker. Seed and trace budgets mark partial results; domain
cancellation is cooperative. Full production-scale time/memory guarantees and
native UI acceptance remain later gates.

```text
python -m pytest tests/topology/test_impact.py -q
```
