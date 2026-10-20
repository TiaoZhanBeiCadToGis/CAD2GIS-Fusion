# Contract1.12 client and G3 consumption

The owner provides a trusted host registration, a portable exact-command client,
and a typed ECHO portfolio consumer. The command protocol remains1.12; native
staged generation remains1.11. This does not claim that the teammates' new QGIS
workbench or Agent Harness has passed joint acceptance.

## Registration

`cad2gis.commands.host.ProjectHostRegistration` holds the existing native
workspace, persisted `IdentityBindings`, explicitly classified sample kind,
scratch/export/generation roots, generation template, CRS confirmation and
trusted ECHO/planning policies. These are host configuration, never command or
Agent tool arguments. It imports the domain services only when opened.

`registration.open(actor_id=..., channel="QGIS", contract_version="1.12")`
returns a `CommandClient` over the real shared `ReviewCommandProvider`.
Version mismatches fail before opening storage. There is no downgrade.
Optional `adapter_factory(actor_id=..., channel=...)` must return only registered
conversion/network/impact services, bound to that same caller. Do not share a
QGIS-authorized adapter instance with an Agent client.

The owner plugin entry exposes
`plugin.register_command_host(registration, actor_id=..., contract_version="1.12")`.
Its returned client is also `plugin.command_client`; failed replacement leaves
the old registration intact and unload releases the reference. No project is
auto-opened and no migration is auto-approved. The existing legacy dock is
preserved; the QGIS teammate's workbench consumes the injected client.

An Agent gateway gets a separate `channel="AGENT"` client from trusted host code.
For suggestions intended for later human transfer, both channels use the same
registered human project principal; channel controls caller authority. A
different actor cannot claim another actor's attested preview. The gateway must
derive actor/channel from its trusted connection and never let the model choose
them. Python objects are not a sandbox: do not expose the registration, provider,
service or arbitrary Python execution over Agent IPC.

## Client flow

1. `client.commands()` supplies detached REAL descriptors. Agent sees only
   READ/READ and PREVIEW/PREVIEW entries. Writes, results and recovery are denied
   on its channel. Future contract versions and mixed catalogs are rejected.
2. `client.prepare(command_id, parameters, selection=..., cancelled=...)`
   obtains current context and dispatches reads or previews. The returned
   `PreparedCommand.request` and `.result` are detached copies. It preserves
   backend errors, including missing policy/CRS, unsupported manual protection,
   cancellation, contention and stale context reasons. It does not execute.
3. For `design.propose_echo`, pass the successful prepared handle to
   `EchoPortfolioView.from_prepared()`. `overview()` retains named service
   units, finite-model status, missing items and publication blockers.
   `options()` retains each verified solution's cost/bound/gap and scope.
4. Use `layer(structure_digest)` for typed objects/relations and
   `view.project_crs` for their **original source coordinates**. The policy's
   metric CRS is only used for distance calculations; do not relabel map
   coordinates with it. `selection(digest, object_uuids)` returns exact ObjectRefs
   and refuses objects from another option.
5. `differences(left,right)` compares model site, premise assignment and corridor
   identities. Capacity labels and generated UUID namespaces cannot fill the
   portfolio. Identical sites/corridors with different premise assignments are
   reported as the same physical layout with changed assignments. Geometric
   corridors remain research hypotheses without construction permission.
6. A human chooses a digest and calls
   `view.transfer_parameters(digest, reason=...)`. The human client prepares
   `design.transfer_echo`; display its exact diff and validation/gaps.
7. Only an explicit human action calls
   `client.approve(prepared, approved_by=client.actor_id, reason=...)`.
   It builds a detached execution with the exact preview/diff/artifact binding;
   it does not execute. A different client session cannot approve that handle.
   Persist the execution in the trusted application's pending-operation storage
   **before** sending it; a new execution ID is a different operation.
8. `client.execute(execution)` sends that same execution. Refresh context after a
   successful receipt, read actual working objects/relations, and clear the
   teammate's temporary preview layers. The same execution may be retried after
   reopen; a new intent cannot borrow its old approval. Source FACT objects stay
   unchanged and transferred objects stay CANDIDATE/NOT_PUBLISHED.

`client.refresh()` refreshes context and revalidates the live REAL capability
catalog. Each new prepare also refreshes it; a changed host protocol fails rather
than being used with a cached catalog. Execution replies require the exact
execution/preview/diff/actor/project/scene receipt, not just a successful status.

Read results and failed/cancelled previews must be inspected before creating a
portfolio view or offering approval. Existing unsupported native ECHO generation
installation, manual-protection adaptation and partial regeneration remain the
explicit limits in [ECHO_RESEARCH.md](ECHO_RESEARCH.md).

## Interrupted transactions

`PROJECT_RECOVERY_REQUIRED` intentionally blocks managed reads and normal
capability discovery. On the trusted human side, open
`registration.open(actor_id=..., channel="QGIS", recovery_only=True)`.
This narrow client advertises no commands, cannot read context or prepare/execute
new commands, and exposes only `result(execution_id)` and explicit
`recover(execution_id)` from the same registered service. Agent cannot open it.

Recover the saved execution ID, verify the returned receipt, then open a normal
client again. Recovery does not optimize another candidate or approve a new
intent. `result(unknown_id)` returns `None`; `recover(unknown_id)` raises the
existing `SceneError` with code `NOT_FOUND`. Unauthorized or conflicting
recovery fails under the existing service checks. Never resolve this condition
by deleting the execution database or re-importing facts.

## Joint acceptance checklist

| Owner evidence | QGIS teammate acceptance | Agent teammate acceptance |
|---|---|---|
| Strict1.12 registration and same current project reads | Register actual workbench at the plugin entry | Register real gateway connection with fixed actor/channel |
| Typed portfolio/layers, structural differences, gaps | Temporary layers, option switching, bidirectional selection and cleanup | Render real preview result, status and refusal reasons |
| Agent preview to exact human-approved G3 transfer | Real human diff/approval action, context and actual working-layer refresh | READ/PREVIEW allowlist, no write or recovery tool |
| Pending read gate, explicit recovery, exact receipt replay | Persist pending execution before sending; reopen and recover UI | Real timeout/cancel/crash/isolation tests in Harness |
| Masked public-input and real QGIS primitive smoke | Target QGIS GUI smoke on the joint candidate build | End-to-end joint build with the same version/identity bindings |

The installed-QGIS offscreen primitive smoke validates actual memory layers,
geometry/CRS, selection, rendering and removal in an isolated project. It is
distinct from the teammate workbench's GUI lifecycle and Agent Harness tests.
Full1.2 joint acceptance remains pending until those actual integrations are
available and checked. Do not infer that verdict from backend or primitive tests.

## Owner validation checkpoint

Production/test checkpoint09fa035 completed the whole3637-case suite in one
process:3632 passed,5 existing skipped,73 warnings,0 failures/errors. Producer,
all test sources and all plugin Python sources were unchanged across the run.
The long wall time includes a host sleep/tool interruption; the original process
continued, with no partitioning or relaxed test limits. All13contract gates pass.

The original project Python3.12.4 and installed QGIS3.44.13/Python3.12.13 each
passed masked-public-input acceptance and an independent post-suite reopen:
47premises/804service units,57unchanged facts,18selected CANDIDATE objects,
2completed/0pending transactions, exact original receipt replay, unchanged source
GPKG, and no generation during reopen. The QGIS primitive smoke also verified
actual source-coordinate layers, selection, rendering and cleanup. These checks
complete the owner scope; teammates' workbench and Harness are still pending,
as confirmed by the user. No joint1.2 or construction/publication verdict follows.
