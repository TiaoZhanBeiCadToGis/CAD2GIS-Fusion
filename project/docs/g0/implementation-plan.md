# G0 contracts implementation plan

Goal: let QGIS, scripts and an Agent consume identical versioned engineering
records and command results without QGIS, a model service or domain algorithms.

Baseline: `2c260a87b6d012dc27152fdeb1385c57c4a32c90`.
Workspace: `.worktrees/g0-contracts-20261014`, branch `codex/g0-contracts-20261014`.
The original checkout and its uncommitted files are outside this change.

## Design decisions

- Use Pydantic 2 (already a project dependency) for JSON-safe models and generated
  JSON Schema. No Qt, PyQGIS, GIS or algorithm imports in the shared packages.
- Stable UUIDs depend on source identity, never CODE, display language or feature ID.
- Preserve unknown domain fields and enum values for exchange; reject unknown
  command envelope fields and parameters. Reject unsupported major versions.
- Separate source/context/planning/facts, typed relations and evidence/issues.
  Keep format, schema, ruleset, evidence, producer and source-profile versions.
- Freeze all 25 P0 command IDs and their risk/exposure/capability/parameter schemas.
- Provider API: `describe`, `request`, `preview`, `execute`, `result`.
  Context binds project, scene, revision and versions. Execution additionally binds
  stored preview, exact intent, TTL and explicit approval; receipts are idempotent.
- G0 mock only changes its in-memory simulation. It never downloads, converts,
  generates engineering designs, persists reviews or publishes. Real adapters
  must use existing engineering workspace review/versioning services; older
  `PersistentReviewSession`/`DesignWorkspace` callers remain compatible.
- Synthetic fixtures explicitly carry `SYNTHETIC_TEST`. No private drawings or
  confidential handoff documents are copied into the deliverable.

## Execution (inline, as requested)

1. [x] Models and exchange: write failing identity/version/unknown-data/typed-table
   tests; implement `cad2gis.scene.models` and strict command envelopes; verify.
2. [x] Registry and provider: write failing parity, access, stale/tampered preview,
   approval, pagination and replay tests; implement registry and in-memory Mock;
   verify without QGIS or algorithms.
3. [x] Freeze assets and acceptance: export schemas, catalog and eight fixed JSON
   scenes plus request/preview/result goldens; test schema drift and round trips;
   add usage/compatibility notes and a standalone G0 gate; run regression suite.
4. [x] Review, address findings, rerun checks, and prepare small commit candidates
   containing only this work. Do not merge/push or commit original checkout files.

## Review focus

Forged preview/approval, stale identity or versions, retries after revision change,
unknown exchange content, mock capabilities mistaken for production algorithms.
Each has a named contract test. Existing review and version tests remain the
compatibility gate; production transaction wiring and QGIS smoke are later gates.

## Progress

- Read root instructions and handoff documents 00 through 04 in full.
- Verified shared local baseline and created isolated worktree through Git wrapper.
- Baseline full pytest started with the existing project venv (system Python lacks
  ezdxf). Logs and temporary test data are local verification artifacts.
- 73 final G0 tests pass; standalone gate passes on Pydantic 2.5.3 and 2.13.4.
- Independent JSON Schema validation: 13 schemas, 25 command examples and 8
  shared invalid examples pass. Regeneration and unknown-content round trips pass.
- Independent review found payload-phase, receipt consistency, schema-parity and
  typed-reference gaps. Added reproducing tests before fixing all four.
- Verified existing engineering workspace session and option-scoped review/draft
  services. G0 preserves their intent shapes without copying their state machine.
- Ruling: use the repository Git wrapper for isolated worktree creation rather
  than native worktree creation, following explicit repository instructions.
  Cost: this manual worktree is not registered as an app-managed attachment.
- Ruling: use one in-memory project revision in Mock; defer real workspace/option
  UUID and revision translation to the G1 adapter. Cost: Mock is not proof of
  production transaction integration; the README states this boundary.
- First local commit candidate: `72aced5` (contract/runtime/assets/unit tests).
- Current engineering adapter/review/draft compatibility: 22 passed; the earlier
  legacy review/version/API/adapter run: 104 passed, one OS-permission skip.
- Full regression: 2708 passed, two invocation-layout failures, nine skips. The
  two failures passed on targeted retry from repository root with temp outside
  Git (0.43 seconds). Full result and limitations are in verification-report.md.
- Final independent review findings addressed; G0 acceptance passes. Keep the
  branch/worktree as local commit candidates; no merge, push or publication.
- Final consumer correction: scene previews have their own typed scene/admin/
  context payload, AOI preview and admin/mapping confirmation intent. They do not
  reuse cable design candidates. Initial 1.0 is frozen after both local commits.
