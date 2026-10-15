# Logical review transactions (opt-in contract 1.5)

`ReviewProjectService` registers an existing engineering working workspace with
explicit `IdentityBindings`, trusted human actor/channel, sample kind and private
scratch directory. `ReviewCommandProvider(service=...)` exposes its READ,
PREVIEW, WRITE and result/recovery methods. Supplying both `network_service` and
`impact_service` adds network/impact previews to the same source context; policy
bindings then participate in review previews and receipt fingerprints too.

The first READ reports revision 0 and `MIGRATION_REQUIRED`. READ and PREVIEW
never create the execution database, append native decisions, repair workspace
caches or create draft versions. Preview scratch artifacts are private and pinned.
Use `project.migrate_review` with a reviewed preview and explicit approval to
create project revision 1 and a migration receipt. The receipt records the old
native event count and each option's revision. Later successful decisions and
freezes increment the project revision; native option revisions remain separate.

`review.preview_decision` and `review.apply_decision` use the existing native
review state machine for ACCEPT, MODIFY, REJECT, NEEDS_INFORMATION and UNDO.
The preview exposes every changed proposal (maximum 100, otherwise rejected),
binds its exact diff, context, actor, engine and expiry, and requires approval.
MODIFY preserves proposed changes and invalidates dependent checks through the
native service. Affected checks require revalidation before later approval;
this bridge does not manufacture a recalculated PASS.

Execution uses `CommandExecutionV1_5`: a unique execution UUID, request,
preview UUID, diff SHA-256, matching `approved_by` and a nonblank approval reason.
It must also carry the preview's original `artifact_binding_sha256`; execution
rejects a repacked bundle under that approval even if its diff is unchanged.
The host's SCRIPT or QGIS identity is authoritative; an AGENT cannot write.
An AGENT host may inspect `review.preview_decision` as advertised by the catalog;
migration, apply and freeze stay forbidden. Human execution requires a preview
issued under the human host identity, rather than adopting the Agent's approval.
An approved `review.preview_decision` may be executed as `review.apply_decision`
with identical parameters and context. The receipt names the actual apply request.

SQLite stores the exact execution intent, reserved receipt identity and complete
prepared native transaction before the native journal is appended. Exact retry
returns the same receipt, including after restart; changing an execution's
approval or other intent returns `IDEMPOTENCY_CONFLICT`. A pending execution
blocks ordinary project reads and other writes until explicit recovery. Call
`recover(execution_id)` or retry the same execution to verify the reserved native
decision and finish the receipt without adding a second native event. No expired
or changed-engine plan is applied if its native side effect has not occurred.
An already appended exact decision can still be finalized after expiry.
Before applying an unapplied reservation, recovery rechecks the full current
context (including registered policy bindings). A changed context yields a
failure receipt without advancing revision. Already-written exact effects are
finalized without applying another effect. Replay and recovery enforce the stored
project, dataset, scene and sample-kind bindings.

`draft.freeze` selects approved proposal UUIDs from one option. The existing
draft service checks source/evidence binding and hard blockers, and creates one
content-addressed immutable version. Preview derives the same version identity
without writing. An interrupted freeze verifies the existing version before
finishing its receipt. Native journal count does not change during freeze.

All approval and draft results are `LOGICAL_DRAFT`, `NOT_PUBLISHED` and
`construction_grade=false`; validation remains UNVERIFIABLE for engineering
certification. Original public inputs and RAW facts are preserved. The bridge
currently supports registered legacy engineering working workspaces. General CAD
conversion work-copy commit, typed network change-set application, downstream
engineering recomputation and bulk approval still need explicit adapters. Native
edits made outside this project transaction service are detected as journal drift
and require explicit reconciliation; READ never silently adopts them.

Contract assets and actual synthetic golden results live under
`cad2gis/commands/{schemas,fixtures}/v1_5`. Run
`python scripts/check_g1_review_contracts.py` for the standalone static gate.
It imports no GIS, QGIS, design engines, execution store or Agent runtime.
