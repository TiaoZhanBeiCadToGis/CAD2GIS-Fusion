# G3 1.9 staged review and incremental workspace copies

The opt-in `IncrementalProjectService` extends the existing managed G3 service. Published 1.0–1.8 contracts remain unchanged. Consumers negotiate 1.9 explicitly and use the catalog and schemas in `commands/schemas/v1_9`.

| Command | Purpose |
|---|---|
| `design.regenerate_working_copy` | Generate a new complete research working copy and seal a typed checkpoint. |
| `design.read_generation` | Read generated UUIDs, exact stage references, decisions and lock proofs; offset/limit pagination is bounded to100. |
| `review.apply_stage_decision` | Record ACCEPT/REJECT/LOCK/NEEDS_INFORMATION against a completed generation and an exact stage/candidate reference. |
| `review.unlock_persisted` | Release a registered native protection or an unmaterialized shared stage protection using its original owner and exact lock proof. |
| `design.regenerate_affected` | Reopen a completed checkpoint and rerun the declared stage closure; upstream data is reused only when business input, rules and producer match. |

All writes retain the existing preview → exact artifact/diff approval → managed execution → receipt workflow. WRITE exposure to agents remains NONE. The generated-candidate reader is READ. Successful regeneration creates a new folder; it does not install that folder as the current engineering design.

Stage choices explicitly require `apply_to_all_occurrences=true`. A shared candidate ID across options cannot be presented as an option-only edit. Ambiguous stage references refuse. Rejection is terminal for the unchanged proposal. A physically changed proposal can be regenerated as a new unreviewed value with the old decision retained as superseded; changes to audit or rule provenance alone do not revive the rejected value.

Checkpoints and native choice records seal the business values associated with a rejection. Those values remain protected after an intervening genuinely changed proposal and after reopening a checkpoint. Fresh native inheritance compares business values while retaining the original full source digest and audit. Historical records remain readable; regeneration or inheritance refuses when the rejection lacks the business-value proof needed to judge a changed proposal.

NEEDS_INFORMATION records missing facts and the responsible role, blocks affected downstream execution, and prevents downstream engineering acceptance. Resolution cites existing canonical evidence UUIDs and retains their original grades. Stage ACCEPT resolves a planning barrier; it does not approve an engineering candidate or upgrade uncertain facts.

Native release validates the original owner, complete origin lock digest and current candidate digest. If a working-layer protection also exists, its separate exact proof and owner are required. Native journal publication and the working overlay are coordinated by a pending managed execution; restart replays the exact prepared transaction and advances the project revision once. A protected proposal must be explicitly unlocked before review changes mutate its value.

Ordinary managed review undo cannot change persisted lock metadata. Reversing a coordinated release requires its own reverse-transaction adapter; the generic preview refuses before reservation instead of restoring only the native protection with an empty diff. The current batch contract does not accept UNDO, and its shared proposal adapter also guards persisted metadata. Direct native-domain undo/replay remains available in its original scope.

Checkpoint-only stage release uses the original stage-lock record digest and explicit all-occurrences scope. Native locks already materialized in a generated copy require the native scoped transaction adapter; unsupported releases refuse. A later lock is a new origin, so an older release cannot clear it.

The typed JSON codec accepts a fixed whitelist of EJA02 BASE payload types, validates checkpoint and payload digests, checks configuration scope, rejects duplicate JSON keys and nonfinite data, and bounds size/depth/item count. Approved execute/recovery loads the sealed checkpoint rather than rerunning algorithms. No pickle or caller-selected type imports are used.

Business-input identity excludes changes that only affect audit context. Approval identity still binds the complete snapshot, files, actor/channel, stage decisions, locks and source journals. Effective facts, geometry, demand, registered rules or producer changes invalidate reuse. Base generation sources are rechecked even when a process-local preview exists.

Supported generation input remains EJA02 BASE public survey facts and the existing evidenced resources. Unsupported working design layers, topology relations, native proposal modifications and independent source-copy native review semantics refuse rather than being silently omitted. Current engineering candidate installation, UUID remapping, map comparison, QGIS/Agent presentation and broader project adapters remain separate work.

All outputs retain `NOT_PUBLISHED` and `construction_grade=false`. The three existing candidate algorithms remain research algorithms and are not ECHO-Net.
