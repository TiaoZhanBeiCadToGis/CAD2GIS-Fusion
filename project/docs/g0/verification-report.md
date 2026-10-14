# G0 verification report

Date: 2026-10-14 (Asia/Shanghai).
Base: `2c260a87b6d012dc27152fdeb1385c57c4a32c90`.
Branch: `codex/g0-contracts-20261014`, in the isolated G0 worktree.
Contract: initial 1.0 freeze candidate; no previous public G0 contract is changed.

## Delivered

Stable source identity/UUID helpers; independent versions; scene/engineering
interchange and typed side tables; strict command request/preview/execute/result,
errors and receipts; 25 P0 descriptors and command-specific payload schemas;
eight fixed synthetic fixtures; deterministic command goldens; 13 JSON Schemas;
standalone gate and consumer guide. All implementation labels remain MOCK_ONLY.

## Evidence

- `python -m pytest -q tests/g0`: 73 passed (existing project venv, final scene
  consumer refinements included).
- `python scripts/check_g0_contracts.py`: passes under system Pydantic 2.5.3 and
  project-venv Pydantic 2.13.4; no Qt/QGIS/GIS/Agent/domain-algorithm imports.
- `python scripts/validate_g0_json_schema.py`: 13 schemas, 25 command examples,
  eight invalid examples pass using independent jsonschema 4.19.2.
- Focused compatibility run before the final intent/fingerprint additions:
  104 passed, one skipped; covered G0, persistent review journal, immutable design
  versions, public design API and QGIS design adapter. The skip is Windows
  directory-symlink permission in `test_design_versioning.py:463`.
- Current engineering path compatibility: `test_qgis_engineering_adapter.py`,
  `test_engineering_workspace_review.py`, `test_engineering_workspace_versioning.py`:
  22 passed in 45.83 seconds. Existing option-scoped approval, replay, undo and
  immutable draft behavior remains intact.
- Complete regression on the isolated baseline plus G0: **2708 passed, two
  failed, nine skipped**, 71 warnings, 974.42 seconds. The two failures were
  caused by this verification command's working-directory/temp layout:
  - `tests/test_deployment_status.py::test_multidimensional_contract_gates_status_by_profile`
    reads `project/config/...` relative to the repository root; the run started
    in `project/`.
  - `tests/test_submission_validation_report.py::test_collect_git_snapshot_rejects_non_repository`
    expects a non-repository temporary directory; the run's basetemp was inside
    this Git checkout, so Git correctly discovered its parent repository.
- Re-ran both from the repository root with a unique temporary directory outside
  Git: **two passed in 0.43 seconds**. Relevant source/test files have zero diff
  from `2c260a8`; no unrelated business code was changed. This is split-run
  verification, **not a claim of one fully green whole-suite invocation**.
  This whole-suite run contained 67 G0 tests before the final scene preview
  refinements; the final 73-test G0 run verifies the resulting shared package.
- README's two Python examples executed successfully through read, preview,
  simulated execute and receipt; revision became 1, domain_write_performed false.

The first baseline attempt used a nonexistent parent of pytest basetemp and was
interrupted. Creating that parent fixed the setup issue. A later full collection
exposed a test-module name collision; adding `tests/g0/__init__.py` fixed it.
Full regression was restarted after the final contract edits to avoid mixed
module/asset versions. These attempts are not reported as passing runs.

The sandboxed full run stopped in
`test_topology_project_intake_registers_relative_role_paths` before application
dispatch: Windows asyncio's socketpair accept was blocked. The same test passed
in 2.81 seconds with local loopback permitted, without product changes. The
complete 2719-case run above used that execution environment.

The nine skips comprise three OS symlink-permission cases, four external
EJA01-MRJ01 reference cases, one optional large-DXF case and one launcher case
requiring a prebuilt website. Native QGIS smoke is not claimed.

Recommended future whole-suite invocation: run `python -m pytest -c
project/pytest.ini project/tests` from the repository root, use an explicitly
checked temporary directory outside any Git repository, and permit local
loopback for FastAPI/AnyIO tests.

## Independent review

Read-only reviewer found four contract issues, all addressed with reproducing
tests before fixes:

1. Separate successful request/preview and execute payload schemas.
2. Bind result/preview/receipt IDs, status, error and provenance.
3. Encode version/coordinate/result conditions in JSON Schema and validate shared
   invalid examples independently. Document semantic checks beyond JSON Schema.
4. Reject known wrong cable/carrier reference types; retain future unknown types
   for passthrough and permit fibre-level evidence references.

Also bound request IDs to intent, preserved preview identity/expiry on retry,
bound the engineering snapshot hash, and matched existing review action shapes.
Final scene-consumer checks added typed administrative areas/AOI/context previews,
admin confirmation/mapping intent, and import-failure recovery for AOI definition.
Each missing behavior was reproduced by a failing test before implementation.

## Compatibility boundary and next gate

No existing tracked implementation or user changes are modified. Source data,
private handoff documents, plugin metadata and dependency locks are excluded.
Real converters/algorithms, production writes, persistence, deployment and native
QGIS smoke are outside G0. Existing engineering review and draft services must
be reused; they were inspected, not replaced.

The next integration dependency is a read-only real Provider and an explicit
mapping from existing workspace/option/candidate identifiers and option-scoped
revisions to G0 UUID/context records. QGIS and Agent work can use Mock immediately.
Mock success only simulates transport state and always remains NOT_PUBLISHED.

Two choices are explicit: the Git wrapper created a manual isolated worktree
(not app-managed); Mock uses one project revision and leaves option-scoped real
transaction integration to G1. No review findings are knowingly deferred.
