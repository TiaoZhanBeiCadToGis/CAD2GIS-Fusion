# Working-copy transactions (command wire 1.6)

This opt-in extension continues the registered native engineering workspace and
its unified project revision. Product releases and wire versions are independent.
Published 1.5 and earlier schema/golden assets remain frozen.

## Host and admission

`WorkingProjectService` extends `ReviewProjectService`. The host supplies its
persisted `IdentityBindings`, trusted actor/channel/sample classification, private
preview directory, and registered conversion/network/impact services. Explicit
`project.migrate_review` remains required before a working-copy write. READ and
PREVIEW do not migrate, repair native caches, or update source files.

Spatial writes require a host-registered `ProjectCrsConfirmation`: exact project
CRS, confirming actor, provenance reference and the actual native public-facts
file SHA. The native reader must also admit mapping. A declared CRS without this
binding returns `CRS_REQUIRED`. Confirmation does not certify engineering rules.

`ReviewCommandProvider(service=working_service)` negotiates wire 1.6 and composes
the registered previews with the working transactions. Existing native pending
transactions and completed receipts retain their original wire version. A 1.5
host refuses a workspace containing published working overlays rather than
silently ignoring them.

Adapters may be registered on the working service or explicitly supplied to the
provider. The provider resolves all three registrations before constructing the
shared context; conflicting instances are rejected. Previews and working writes
therefore use the same conversion inputs, network policy and impact policy.

The new commands are human-only WRITE operations:

| Command | Approved input | Effect |
| --- | --- | --- |
| `conversion.commit_working_copy` | Exact registered conversion artifact UUID and manifest SHA | Adds detached converted objects, evidence, issues and source records to the design working layer, preserving persistent UUIDs |
| `topology.apply_candidates` | Exact network artifact UUID/SHA, policy and selected L0 relation UUIDs | Adds selected source-supported relations and separately attributed human endpoint evidence |
| `design.apply_changeset` | Exact impact artifact UUID/SHA and policy | Applies permitted changes to working-owned records; native records retain their existing review entry point |
| `review.set_manual_lock` | Selected object/relation UUIDs, lock/unlock and human reason | Protects those working values and native candidate edits through this command gateway |
| `design.recompute_affected` | Changed object UUIDs and registered network policy | Conservatively reevaluates current network topology/capacity/zone evidence and records affected scope and preserved locks |

All execution requests copy the approval preview UUID, diff SHA and
`artifact_binding_sha256`, and include `approved_by` plus a nonblank approval
reason. An Agent cannot execute these commands. Approval under one actor/channel
cannot be reused under another. Project, scene, dataset namespace and REAL versus
SYNTHETIC_TEST bindings continue to be checked on retry and recovery.

## Publication and recovery

The working overlay is a typed, bounded JSON value stored inside the same durable
execution reservation as the exact approved intent. Its entire before/after value
is present in the approval diff; the one project-level change is an aggregate
diff, not a truncated list. Conversion previews remain private temporary bundles.
The raw converter output and original CAD/CSV/GIS files are never replaced.
Imported missing items, blocking issues, original fields, source identity and
audit metadata remain available after publication. Different UUIDs sharing a
type/code require an explicit import identity mapping; the adapter cannot silently
merge them or count duplicated demand.

The project store lock precedes the native journal lock. A reservation blocks
normal reads and other writes until completion or explicit recovery. Before
publication, recovery checks the latest source, full context, rules, engine,
expiry, exact registered artifact and proposed state again. The overlay becomes
visible only when SQLite atomically commits the successful receipt and next
project revision. A crash before that commit leaves the prior working state
authoritative; recovery can finish or produce a failed receipt without advancing
revision. A retry after completion returns the stored receipt without another
effect. No secondary file index can expose an uncommitted state.

Native candidate decisions continue to use the existing strict native review
journal. Working overlay operations do not append synthetic events to that
journal. Native and unified project revisions therefore retain distinct meanings.

## Authority and remaining gates

Human approval of a source-supported L0 endpoint is recorded as an explicit new
human evidence item. The old evidence remains unchanged. This grants only the
selected object-level connectivity assertion: fibre, port, splice, carrier,
capacity, physical path and protection independence are not inferred.

Recomputation preserves locked values while still checking their constraints.
Missing rules, demand, capacity or evidence remain UNVERIFIABLE. The current
network report does not regenerate the legacy A13 algorithm's PBO/BPE/routing
proposals and cannot erase their native review invalidation flags. Candidate
regeneration must use the existing stage dependency/freeze policy and needs its
own reviewed native persistence bridge. Bulk scheme approval and native QGIS UI
acceptance remain separate follow-up gates.

The dependency plan includes both explicitly submitted changed objects and all
outstanding dirty objects, including removed working objects. Changes to report
inputs, policy or engine make the saved report stale even when no dirty object
remains. Both reads and subsequent working execution receipts report `REQUIRED`;
the receipt also sets `requires_revalidation=true`. Locking or unlocking does not
implicitly refresh that report.

The existing native freezer is unavailable when a working layer contains added
objects or L0 relations: it would otherwise omit them. Complete working-layer
freeze/export and conversion identity mapping are follow-up adapters. The native
consumer also needs a viewer for the entire aggregate approval diff before
enabling interactive acceptance of large imports.

All resulting work remains `LOGICAL_DRAFT`, `NOT_PUBLISHED`,
`construction_grade=false`, with `ENGINEERING_GRADE_NOT_CERTIFIED`. There is no
implicit engineering or construction certification.
