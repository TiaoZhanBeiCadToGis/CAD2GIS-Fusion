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

## Opt-in 1.7 identity references and working archives

`ArchiveProjectService` extends the existing 1.6 host with three human-only WRITE
commands. Construct it with an existing dedicated `export_root`; the directory
must be outside the native workspace, registered conversion sources and preview
scratch trees. Symlink/reparse ancestors are refused. The same
`ReviewCommandProvider` composes its reads, previews and writes under wire 1.7.
Published 1.6 and earlier assets remain unchanged.

| Command | Parameters | Result |
| --- | --- | --- |
| `conversion.commit_mapped_working_copy` | Exact conversion artifact/SHA, one-to-one `identity_mappings`, reason | Adds reference-only import observations without duplicating canonical objects or demand |
| `working.freeze_snapshot` | Reason | Publishes an immutable complete logical snapshot with the shared receipt/revision transaction |
| `working.export_snapshot` | Owned `snapshot_ref`, exact `content_digest`, safe JSON `output_name`, reason | Exports the approved frozen snapshot under the registered directory without overwriting files |

Each identity mapping contains `source_uuid` (the imported **object's fw_uuid**,
not a SourceRecord UUID), `target_uuid` (an existing canonical object's fw_uuid)
and `target_digest` (the complete existing object fingerprint). Up to 200 explicit
pairs are allowed. The objects must share a nonempty CODE and object type, and
the mapping must be one-to-one. Existing canonical UUIDs cannot be redirected to
another UUID. Changed targets and manual locks invalidate the mapping. CODE
correction and attribute merging remain separate review workflows.

The mapping records both original objects for comparison, preserves the complete
original converted package in import audit, and rewrites only typed working
references. Raw fields and raw evidence values remain intact. Canonical geometry,
properties, evidence lists and demand are not overwritten. Rewritten connections
remain candidates with unconfirmed evidence; imported observations generate a
review blocker. Mapped canonical targets become dirty even if no new object is
added. Identity approval does not grant engineering connectivity or capacity.

A frozen snapshot contains the complete detached `ReadSnapshot`: all engineering
and context tables, planning, carriers, ports, fibres, splices, evidence, issues,
reviews, previous receipt references, candidate summaries and unknown fields.
It also contains working imports/mappings/locks/recomputation, exact previous
command intents/results, and the original native JSONL review journal with its
byte SHA. The content checksum covers metadata, context and audit as well as the
payload. Snapshot IDs derive from the request ID. Snapshot bodies are stored in
completed execution records rather than nested recursively inside later working
states. Pending snapshots are unavailable through normal reads.

The snapshot records the **pre-freeze revision** and excludes its own future
receipt. Its `snapshot_validation_status`, `recompute_status`, lock counts and
`requires_revalidation` describe that frozen view at `input_revision`; exporting
an older snapshot does not revalidate it against a newer project. FAIL,
UNVERIFIABLE, dirty markers, missing evidence and unreviewed candidates survive
unchanged. The artifact is explicitly `NOT_ENGINEERING_APPROVED`, `NOT_PUBLISHED`
and `construction_grade=false`. This is a complete logical working checkpoint;
the original approved `draft.freeze` guard remains in place and cannot omit a
working layer. Native approved working-draft integration, GPKG/standard delivery
and QGIS UI acceptance remain separate follow-up work.

Exports contain the frozen envelope, its completed freeze approval proof and the
export request ID. The successful command result returns the exact
`file_sha256`; consumers must supply that trusted digest to
`load_export(path, expected_sha256=exported_result.data["file_sha256"])` before
using the detached contents. Snapshot metadata integrity is checked too. JSON
filenames may use Unicode but cannot contain paths, Windows device names,
alternate streams or other unsafe components. Existing files are refused even
when their contents happen to match.

Publication uses a flushed same-directory temporary file and an atomic exclusive
publication step. A file can become visible before its SQLite receipt completes;
the durable reservation then blocks ordinary project reads. The transport result
is `FAILED` with `data.execution_state=PENDING_RECOVERY`, while the stored record
is `PENDING`. Explicit recovery verifies already-published exact bytes and does
not rewrite them. Unpublished operations must still pass current context,
registry, engine and expiry checks. A replaced or conflicting file is never
silently repaired or overwritten. The exact file/path is checked again immediately
before receipt completion. Completed retries return the historical receipt;
they do not certify that a file modified or deleted afterward is still present.
Use a new approved request/name for a new export.

Snapshots are bounded to 24 MiB and exports to 32 MiB, alongside existing working
state and approval-job limits. Original CAD binaries remain in the source archive;
the JSON checkpoint contains their converted records and provenance, not a copy
of every original file. Production-scale/network-share/power-loss guarantees are
not established by the local workflow tests.
