# ECHO 1.12 client integration implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans inline. The user authorized continuous execution of the existing three-person roadmap without routine approval stops.

**Goal:** Provide the owner's registered 1.12 host and portable consumption entry, prove G3 through actual clients, and prepare an honest joint 1.2 acceptance package.

**Architecture:** Keep domain transitions in EchoProjectService and ReviewCommandProvider. A portable command client pins actor, channel, protocol and exact preview; a portable portfolio consumer supplies map records and structural differences. The owner plugin entry registers these interfaces without implementing the teammates' workbench, map tools or Agent gateway.

**Tech Stack:** Existing Python/Pydantic command contracts, pytest and installed QGIS 3.44 Python runtime for an isolated map-consumption smoke check.

**Spec:** Latest owner plan section22.6/22.7 and private03 ownership split in the original plugin_demo_analysis directory; public docs/g1/ECHO_RESEARCH.md. Private documents and real data are never committed.

## Global Constraints

- Work in the existing isolated owner branch; all Git through invoke_project_git.ps1, preserve local author.
- Preserve raw survey files and every prior sealed acceptance bundle. New evidence uses a new directory.
- Contract1.12 is explicit. No silent downgrade, automatic migration, automatic human approval or automatic recovery.
- Agent sees only real READ/PREVIEW commands with the correct exposure; writes and recovery stay on the trusted human side.
- CANDIDATE, NOT_PUBLISHED, false construction grade and research gaps survive client consumption and reopening.
- Preserve teammate ownership of workbench/map tools/i18n and Agent sidecar. Missing teammate code blocks only the corresponding real joint verdict, not owner integration work.
- Existing native generation stays1.11. No new ECHO native installation, partial regeneration, physical fibres or engineering rules in this round.
- Retain the ongoing worktree and verification evidence; no remote integration requested.

## Review Focus

1. Mixed actor/channel/protocol, mutated prepared requests and cross-session approval must fail closed.
2. Failed previews, unsupported commands, stale contexts and pending transactions must preserve typed errors and never auto-approve/retry a new intent.
3. Different artifact UUIDs and capacity labels must not be presented as different physical structures.
4. Client map selection must preserve source UUIDs, geometry CRS, candidate state and research/publication blockers.
5. Reopening and receipt recovery must replay the exact approved transaction without generating a replacement candidate.

## Task 1: Registered host and exact command client

**Files:** Create commands/host.py, commands/client.py, tests/commands/test_command_client.py, tests/commands/test_registered_host.py.

**Interfaces:** Consumes ReviewCommandProvider and v1_12 envelopes. Produces ProjectHostRegistration.open(actor_id, channel, contract_version='1.12') and CommandClient(provider, actor_id, channel, contract_version='1.12'); PreparedCommand contains a detached exact request/result. Client prepare returns typed results, approval creates only a versioned execution, execute/result/recover use existing provider routes.

- [x] Write RED tests for strict negotiation, trusted host registration, Agent allowlist, read/preview dispatch, approval correlation, caller mutation isolation, failure handling and explicit recovery. Expected missing client/host assertion.
- [x] Implement a minimal portable client with immutable serialized prepared handles, frozen actor/channel/version, explicit approvals and no filesystem/Qt/solver import. Implement trusted host factory with lazy domain imports and no request-driven registration.
- [x] Run task tests GREEN; verify actual registered1.12 service and QGIS/Agent channels on a synthetic workspace. Expected no domain state changes for reads/previews.
- [x] Commit with existing repository-local author and record command/result.

## Task 2: Typed ECHO consumption and plugin registration

**Files:** Create commands/echo_client.py, tests/commands/test_echo_client.py; modify qgis_plugin/cad2gis_design/plugin.py; add focused plugin registration tests.

**Interfaces:** Consumes Task1 PreparedCommand and v1_12 EchoPreviewData. Produces EchoPortfolioView.from_prepared(), layer(structure_digest), differences(left,right), transfer_parameters(structure_digest,reason); plugin register_command_host supplies a human QGIS CommandClient, unload releases reference.

- [x] Write RED tests for exact successful preview consumption, assignment/site/corridor differences, cloned UUID/spec labels, invalid layer correlation/selection, retained gaps and CRS, and plugin lifecycle without Qt initialization.
- [x] Implement detached typed views and owner registration hook; no teammate UI/map/gateway files changed.
- [x] Run consumer and plugin tests GREEN. Expected exact digest selection, real assignment differences, no implicit approval/publication.
- [x] Commit verified changes and record results.

## Task 3: G3 client acceptance, independent review and release evidence

**Files:** Create client integration tests and docs/g1/ECHO_CLIENT_INTEGRATION.md; new private scratch/acceptance evidence only.

**Interfaces:** Consumes Tasks1/2; drives the actual host/provider/client boundary through migrate, propose, map consumption, human transfer, selected-object read, stale preview, injected before_receipt failure, explicit recovery and independent reopen.

- [x] Write RED integration tests for any missing behavior, then verify real QGIS and Agent client channels against the same registered project; approved writes must refresh contexts and invalidate old previews while preserving original facts.
- [x] Run installed QGIS offscreen consumption smoke with real QgsVectorLayer/QgsGeometry/selection/removal; record dependency/runtime failures honestly. This is owner smoke evidence, not the absent teammate workbench/Harness joint verdict.
- [x] Dispatch one fresh whole-change reviewer, regrade by user impact; one Important/Critical RED-to-GREEN correction batch, defer Minors.
- [x] Freeze source and run the complete project suite in one process, without session-added periodic faulthandler. Expected zero failures/errors; keep existing skips and original timeouts. Run13 contract gates and scoped Ruff from project cwd.
- [x] Run a fresh masked-public-input client acceptance and independent new-process reopen, verify protected-input hashes and seal new artifacts. Do not write prior sealed bundles. Final seal status is recorded in the private final_integrity.json and independent seal check.
- [x] Update owner plan with actual owner completion, unavailable teammate acceptance items, time spent and fixed remaining estimate. Commit documentation and report evidence, all rulings and deferred Minors.

## Joint verdict

Full1.2 joint acceptance requires the teammates' actual new workbench and Agent Harness registration code plus their GUI/runtime checks. The currently available local tree and remote develop plugin expose the legacy workbench only. This round can complete owner integration and real QGIS primitive smoke; it must not label missing teammate checks passed.

The user confirmed that the teammates have not connected their parts yet and
explicitly directed this round to complete the owner scope first. Fixed
production/test source09fa035 passed the complete3637-case single-process suite:
3632 passed,5 existing skipped,73 warnings,0 failures/errors; producer, test and
plugin-source guards all unchanged. The original process survived the host's
sleep/tool interruption; wall time52297.234 seconds includes that interruption,
not active development time. No partitioning or timeout/assertion changes.

Both masked-public-input runtimes passed47premises/804service units,57unchanged
facts,18selected CANDIDATE objects,2completed/0pending transactions. Independent
post-suite fresh-process reopen and exact receipt replay passed in both original
Python3.12.4 and installed QGIS3.44.13/Python3.12.13; source map CRS remains4326.
The real QGIS primitive smoke passed. Owner scope is complete, with the final
private seal as the authoritative artifact-integrity record. Joint acceptance
remains pending. After teammates are ready, owner assistance is estimated at2–4
active hours; only a backend change would require another full regression.
