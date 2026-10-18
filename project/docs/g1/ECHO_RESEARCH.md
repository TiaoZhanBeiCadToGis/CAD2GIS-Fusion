# ECHO coupled research candidates — command contract1.12

The owner backend now has a joint finite model for device opening/specification,
premise-to-device assignment, shared corridor activation and discrete service
capacity. It uses the installed SciPy/HiGHS MILP backend. Every returned incumbent
is checked independently for service conservation, device/corridor capacity,
root reachability, fixed decisions, cost and acyclic used flow. Shared civil
charge is counted once per selected corridor, regardless of its service load.

This is an explicit minimal research scope. Service units are named by the
registered policy; they are not inferred physical fibres, ports or optical paths.
The tiny exhaustive reference uses separate finite enumeration and an independent
augmenting-path flow check. Its optimum statement applies only to that tiny
model. Real-project results report their finite candidate scope, lower bound,
gap and any time limit. They do not establish a whole-project global optimum.

## Host registration

Use `EchoProjectService` with the existing registered native workspace, identity
bindings, actor/channel, generation/export roots and CRS confirmation. Register
trusted `EchoResearchPolicy` objects through `echo_policies`. A request selects a
policy reference; it cannot supply arbitrary costs, geometry, solver state,
filesystem paths or an executable checkpoint.

The minimal public projector reads current FACT premise demand and point
geometry plus one explicitly selected FACT root. It refuses hidden BPE
assignments, contradictory/unknown demand, unresolved observed premises and an
unconfirmed policy. Candidate devices, prior complete designs and generated
assignments are not survey observations. A registered metric CRS supplies the
distance calculation. Farthest-point site sampling and bounded neighboring
edges reduce the candidate space before the **joint** solve.

Geometric links remain research corridor hypotheses. Missing legal corridors,
device siting, engineering specifications, prices and physical resource
allocation are carried as publication blockers. The supplied service-device
specifications are research assumptions; there is no automatic engineering
catalog or construction approval.

## Common G2/G3 flow

1. `design.propose_echo` is Agent-safe PREVIEW. Parameters are `policy_ref`,
   `count` (1–5), and `time_limit_seconds` (positive, at most120). It returns a
   sealed portfolio, typed map objects/relations, named service units,
   structural signatures and explicit missing items. It does not change project
   revision, facts, native review state or command receipts.
2. Compare actual device, assignment and corridor changes. Specification labels,
   UUID namespaces and display names alone cannot fill the portfolio. If fewer
   layouts are supported, the result says `PORTFOLIO_STRUCTURAL_SHORTFALL`.
3. A human requests `design.transfer_echo` with the exact `artifact_ref`,
   `artifact_manifest_sha256`, selected `structure_digest` and a reason.
4. Review the normal G3 diff and submit its exact preview approval. The shared
   execution store publishes the selected objects, relations, provenance and
   missing evidence in WorkingState. All added design records remain CANDIDATE;
   original observations remain unchanged. Generic object/selection consumers
   can inspect the new UUIDs. Revalidation is required.
5. A pending transfer blocks managed readers until the existing recovery entry
   completes the exact approved transaction. Reopen/idempotent receipt handling
   uses the common execution store. Agent execution is forbidden.

The native solver is blocking while inside HiGHS; cancellation is checked around
each bounded solve, not by killing a native thread. Cancelled/invalid incumbents
cannot be returned as approved designs. A time limit can affect which feasible
incumbent is available; an existing preview replays its exact sealed result.
Concurrent retries wait at most10 seconds for the preview lock, observe
cancellation during acquisition and return a typed TIMEOUT if still busy.
All known demand aliases must agree; unconfirmed public premise candidates
must be resolved into facts before generation, rather than silently omitted.

## Preview authority and persistence

The bundle hashes are not their own authority. A separate host-managed SQLite
preview registry attests the original job and manifest digests, actor and
project. Repacking a bundle and changing its hashes cannot create a new host
attestation. Replay reprojects current public input, checks the policy and
producer (including SciPy/NumPy), verifies each model solution independently,
and derives its exact map records again, without rerunning optimization.

The preview registry is trusted registered host storage, like the existing
execution store. It is not protection against an owner who rewrites the trusted
host database itself. If the registry is lost, create a new preview. It does not
modify the project's command audit or grant project-write authority to Agent.

## Compatibility and deliberate limits

Contract1.12 is a command protocol version; the plugin remains on the1.2 mainline.
Existing staged generation under this host retains generator_contract1.11 and
its real native stage trace. ECHO does not fabricate those stages or register a
new StagedCheckpoint. ECHO transfer is a deliberate WorkingState adapter; native
ECHO generation installation and partial regeneration have not been implemented.

Existing working locks, native edits/decisions, staged decisions and PBO manual
overrides require a further explicit ECHO constraint adapter. This host refuses
unsupported protected transitions instead of ignoring those instructions.
Older hosts refuse ECHO-bearing workspaces. Ordinary inherited supported native
generation/current-copy operations remain versioned and separate.

QGIS/Agent teammates retain ownership of map tools, temporary-layer cleanup and
UI/Harness interaction. The backend provides portable schemas and actual
synthetic wire examples in `commands/schemas/v1_12` and `fixtures/v1_12`.
The owner registration, portable client and precise consumption/recovery flow
are described in [ECHO_CLIENT_INTEGRATION.md](ECHO_CLIENT_INTEGRATION.md).

No candidate is published. Permits, physical fibre/port allocation, BOM, optical
budget, growth and reliability remain outside this minimal model.

## Verification checkpoint

Source6fac1c1:3598passed,5existing skips,73warnings in one complete3603-case run; all49added ECHO tests passed.13portable contract gates passed. Public47-premise/804-service-unit acceptance and independent post-full reopen passed, with2completed/0pending transactions and18candidate objects. The three public alternatives differ by1–2premise assignments; they use the same device sites and corridors. This is not evidence of three different physical routes or construction approval.
