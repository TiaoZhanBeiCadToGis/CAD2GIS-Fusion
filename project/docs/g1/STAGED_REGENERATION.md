# A13 staged generation and native review bridge

This domain slice executes existing project generators, persists their results
as new native workspaces, and supports atomic review batches. It does not change
published command contracts 1.0–1.7. QGIS and Agent consumers continue to use the
unified provider; a versioned command adapter for this slice remains required.

## Actual staged execution

`cad2gis.design.staged_generation.generate_staged(request, previous=None,
changed_stages=(), decisions=None)` returns a `StagedCheckpoint` containing a
`UnifiedAssistedDesignResult`, actual upstream payloads, a dependency plan,
executed stage names, manual decisions, and a complete content digest.

The first concrete adapter is EJA02 BASE. Other projects and explicitly requested
unimplemented stages fail with `STAGED_ADAPTER_UNSUPPORTED` or
`STAGED_STAGE_UNSUPPORTED`. Existing full-generation adapters remain available.

The runner calls the existing audit, demand, service-domain, PBO, aggregation,
logical-tree, access, routing, capacity and final-review generators. It executes
only invalidated downstream stages; unsupported stages are never reported as
executed. New input, rules, code or dependency versions expands invalidation to INPUT_AUDIT. The checkpoint
detaches public frames and retains no hidden layers or correspondence handles.

Native options reference candidates across several stages. A13 planning runs
separately against each original StageRun, then merges dependency closures;
candidate IDs are preserved. LOCK protects exact candidate payloads, REJECT
cannot silently resurrect a candidate, and NEEDS_INFORMATION blocks the affected
downstream chain. A rejected design that requires different choices must change
the supported input or wait for the candidate-edit adapter.

Superseded decisions retain their original actor and reason in the checkpoint
audit, while current planning uses only valid run references. Additional supplied
decisions append to existing history; omitting old history cannot remove a LOCK.
An explicit unlock requires the original lock owner.
Repeated intent preserves its original audit time while it is still the current
decision. A subsequent lock after an intervening unlock is a new transition,
even when the owner reuses the same reason.

Checkpoints are executable in-memory caches. Their JSON projections provide
audit evidence; this release does not deserialize arbitrary typed stage payloads
into executable checkpoints after a process restart. A restart can regenerate
from the registered public input and reopen persisted native outputs.

## New native workspace publication

`cad2gis.design.native_regeneration.prepare_regeneration(checkpoint, parent_path,
source_path, policy, output_root=..., output_name=..., actor=..., reason=...)`
returns a complete preview. Preparation reads the parent without repairing its
caches and validates the registered public-source binding.

`persist_regeneration(preview, approved_digest=..., approved_by=...)` requires
the exact preview digest and actor. It stages the existing native writer's
GeoPackage and JSON artifacts under a dedicated existing output root, validates
them, and publishes a new directory without overwriting an existing one.
The parent workspace and source GeoPackage are unchanged. Parent journal and
output locks serialize cooperating writers; context and expiry are rechecked
before publication. An already published exact result can be reopened on retry.

`load_regeneration(path, expected_digest=...)` checks native artifacts against the
approved preview and validates `regeneration_lineage.json`. The lineage includes
actual stage outputs, parent identity/revisions, original review events and
manual reasons. Unchanged original proposals and impact scopes may carry their
active decisions through ReviewService; changed proposals retain their original
audit and require new review. Additional valid child reviews remain possible.

Native-addressable stage LOCK decisions are projected into immutable scenario
metadata and enforced by the existing ReviewService for both single and batch
changes, including affected dependencies. Stage REJECT/NEEDS_INFORMATION choices
whose native transition semantics have not been adapted are explicitly refused
at publication; they cannot silently become pending proposals. Non-addressable
stage locks likewise require a dedicated reference adapter.
Existing parent locks are inherited across fresh-checkpoint regeneration with
their original owner and origin. A changed or missing locked proposal blocks
publication. Persisted locks cannot be unlocked through this standalone bridge;
that operation requires the future owner-authorized command adapter, including
when an in-memory checkpoint contains an owner unlock.

Published workspaces remain NOT_PUBLISHED and construction_grade=false. Native
GeoPackage generation here establishes serialization and reopen compatibility;
it does not establish QGIS UI acceptance or engineering/construction approval.

## Atomic native batch review

`cad2gis.design.engineering_batch_review.preview_batch(session, option_key,
intents, batch_id=..., actor=..., reason=..., expires_at=None)` prepares 1–200
unique candidate intents in caller order. Supported actions are ACCEPT, REJECT,
MODIFY and NEEDS_INFORMATION. The existing ReviewService validates all items,
including hard constraints, resource budgets and downstream invalidation.

`apply_batch(session, preview, approved_digest=..., approved_by=...)` replays
every exact prepared transaction before one atomic replacement of the native
journal. Each item keeps its native option revision; this is not a single unified
CommandReceipt. Existing native journal schema and replay remain unchanged.

Stable batch identities bind each prepared decision ID. Exact retries, including
after journal publication and before cache persistence, return original
transactions without duplicate decisions. Changed intent with the same ID,
stale journal, expired unpublished preview or payload tampering fails explicitly.
`BatchReviewPreview.to_record/from_record` can retain the exact approved preview
across a restart; it is a domain record, not a new Agent tool or wire contract.

Independent native workspaces are the supported write target. Projects registered
in `review/command_execution.sqlite` require the managed 1.8 adapter below;
direct batch writes must not bypass their reservation, revision, receipts or
working overlays. Agent WRITE exposure is unchanged.

## Negotiated managed commands (1.8)

`StagedProjectService` extends the existing archive host. Register an immutable
EJA02 BASE generation template and a dedicated existing `generation_root`, then
use the normal `ReviewCommandProvider` with explicit wire version **1.8**.
Versions 1.0–1.7 retain their published schemas and fixtures.

| Command | Parameters | Result |
| --- | --- | --- |
| `design.regenerate_working_copy` | safe `output_name`, `reason` | new native workspace, effective-input/approval digests, mapping/lock counts |
| `review.apply_batch` | 1–200 ordered unique candidate UUID intents, `reason` | one project revision and receipt, all native decision IDs and per-item revisions |

Both commands require the exact approved preview, actor, context, diff digest
and artifact binding. They remain WRITE commands with Agent exposure NONE.
The host coordinates its pending ExecutionStore intent with folder or journal
publication. Ordinary reads/writes block during `PENDING_RECOVERY`; recover the
original execution after restart. Exact retries do not publish a second folder,
append duplicate native decisions or advance the project revision twice.

Generation projects current canonical objects and explicit normalized fields,
rather than reloading original survey values. Mapped observations retain their
raw/evidence audit without duplicating demand. Native proposals are excluded
from survey input. Hidden assignments, stale locks and unsupported working
design layers/topology fail explicitly. Source UUIDs, option-scoped generated
candidate UUIDs, unresolved references, complete effective snapshot and lock
ownership are retained in sealed `working_input_binding.json` and lineage.
The derived source GeoPackage also retains source `FW_UUID` values.
Residential/commercial demand maps to the planner's `NB_LOC_RES`/`NB_LOC_PRO`;
converter `floors` maps to `NB_ETAGE`. Conflicting normalized aliases fail.
Business `fid` fields survive through a distinct internal GeoPackage row ID.
Registered YAML/JSON/CSV configuration contents are pinned, including external
config roots, and are checked again immediately before publication. Changed
configuration cannot be bypassed through an already cached generation preview.

`generated_workspace(execution_id)` reopens an approved completed output. The
managed parent, existing objects and dirty state are preserved. Generated
proposals still require review. Consumer selection of the new workspace,
canonical reattachment of its UUID map, and replacement of current-project
candidates remain separate integration work. The managed command currently
executes a fresh complete stage run. Explicit 1.9 incremental reuse, stage
REJECT/NEEDS_INFORMATION mapping and persisted-lock release are documented in
[incremental regeneration](INCREMENTAL_REGENERATION.md).

Batch intents accept ACCEPT, REJECT, MODIFY or NEEDS_INFORMATION. MODIFY alone
accepts proposed changes; NEEDS_INFORMATION requires missing facts and role.
Mixed options, duplicate UUIDs, stale context, changed approved cardinality,
manual-lock conflicts and failed hard constraints are refused. Complete batch
effects are nested in one diff entry, preserving full detail without truncation
at the transport's outer diff-count limit. Consumers must display these effects.
An individual batch intent may affect more than 100 dependencies; every nested
effect still participates in manual-lock checks. Existing single-command limits
remain unchanged. Batch receipts preserve an existing working-layer need for
revalidation, including dirtiness or a stale recomputation report.

Run `scripts/check_g1_staged_contracts.py` for the independent schema and actual
synthetic preview/execution golden gate. Its import boundary excludes GIS,
QGIS, Agent and runtime transaction/generation algorithms. Native QGIS
interaction, network-drive/power-loss durability and engineering approval
require their own acceptance gates; outputs retain NOT_PUBLISHED and
construction_grade=false.

## Explicit stage controls and durable domain checkpoints

The default `prepare_regeneration` bridge retains its legacy refusal of stage
REJECT/NEEDS_INFORMATION. `prepare_reviewed_regeneration` explicitly enables
their validated native projection and requires `stage_decision_contexts`.
NEEDS_INFORMATION contexts are keyed by the full original StageDecision record
digest and contain missing facts and a responsible role. Stage ACCEPT only
resolves a planning-stage choice; it never approves an engineering candidate.
Shared stage candidates affect every corresponding option. Ambiguous references
across different stage runs require another adapter.

Projected choices retain the original actor, reason, time and proposal digest.
An unchanged rejected proposal cannot become pending through a fresh executable
cache. Missing information continues to block downstream acceptance/modification
until explicitly resolved; a persisted parent's choices survive regeneration.
Changed rejected proposals retain superseded choice audit and require new review.

Native UNLOCK requires the original actor, complete lock digest and unchanged
current candidate. Its journal transaction removes protection without changing
candidate values or granting approval. Owner undo restores the protection.
Released origins remain in derived audit; an old release cannot remove a new
explicit lock. Public native UNLOCK preview/apply refuse a registered managed
workspace, which requires the coordinated 1.9 command adapter.

`checkpoint_storage` saves sealed EJA02 BASE checkpoints as bounded (64 MiB),
whitelisted typed JSON, including actual upstream payloads, frames and geometry.
It rejects unknown types, duplicate fields, changed digests, unsafe paths and
configuration scope mismatches. No pickle or caller-selected module import is
used. `generate_effective_staged` separates algorithm business input from audit
source fingerprints while retaining complete provenance in the checkpoint.
Real input, rule or producer changes invalidate reuse; audit-only changes may
reuse upstream stages. The existing `generate_staged` behavior is unchanged.

The explicit 1.9 `IncrementalProjectService` coordinates these domain extensions.
Consumer installation of a new workspace, arbitrary manual-edit adapters and
engineering/construction approval remain separate work.
