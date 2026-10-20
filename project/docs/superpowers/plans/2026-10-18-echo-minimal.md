# ECHO minimal coupled design implementation plan

> **For agentic workers:** Use superpowers:executing-plans. The user has authorized continuous inline execution of the existing E1–E3 roadmap without routine approval stops.

**Goal:** Implement a genuine device/specification–assignment–shared corridor model, independently check tiny instances, and expose structurally distinct research candidates through the existing command workflow.

**Architecture:** Use the already installed SciPy/HiGHS MILP backend with integral service flow, finite candidate sites and discrete capacities. A separate exhaustive enumerator with an independent integer max-flow check supplies a tiny exact reference. Public-source projection and immutable preview artifacts bind inputs, policies and producer; human approval adds candidates to the existing WorkingState transaction, without inventing stage execution or replacing facts.

**Tech Stack:** Python, Pydantic, SciPy, existing scene and command contracts.

**Spec:** Owner plan section21.9 and private03/06/07 in the original plugin_demo_analysis directory. No private source or real project data is committed.

## Global Constraints

- Follow the latest three-person ownership split; no QGIS/Agent implementation.
- Original input and prior sealed acceptance artifacts remain unchanged; hidden design assignments cannot enter generation.
- Fixed charge is paid once per selected corridor. Cost cannot compensate for a hard violation.
- Numerical optimum claims apply only to the explicitly bounded model. Physical fibre, BOM, permits, reliability and construction approval remain outside this MVP.
- Three alternatives must differ in device, assignment or used corridor structure; missing alternatives are reported.
- Preserve old contracts. New command contracts require explicit negotiation, schemas, fixtures and failure-closed recovery.
- All Git calls use the repository wrapper and the repository-local author.

## Review Focus

1. Partial or forged solver outputs, numerical tolerances and timed-out incumbents must never become verified designs.
2. Missing/conflicting evidence and research assumptions must remain visible after acceptance and reopen.
3. Parallel corridors, cycles and sharing must preserve actual resource capacities and fixed charges.
4. Replayed/tampered preview artifacts and policy/source drift must fail before publication.
5. Existing manual protection and unsupported old-host operations must not silently disappear.

## Task 1: Coupled model and solver (E1)

**Files:** `cad2gis/design/echo/{models,solver}.py`; `tests/design/test_echo_solver.py`.

**Interfaces:** Produces `EchoProblem`, `EchoSolution`, `EchoPortfolio`; `solve_echo(problem, *, count=3, time_limit=30, cancelled=None)`.

- [x] Write behavioral tests for shared fixed charge, device/specification coupling, conserved service, forbidden/fixed decisions, invalid units/IDs/capacities and infeasible connectivity. Run RED.
- [x] Implement strict finite input models and one joint MILP with discrete equipment/corridor capacity, assignment and integral signed flow.
- [x] Check every incumbent independently before returning it; expose status, model scope, lower bound/gap and truncation.
- [x] Run focused tests GREEN and record the actual command/results.

## Task 2: Independent tiny oracle and conflict feedback (E2)

**Files:** `cad2gis/design/echo/oracle.py`; `tests/design/test_echo_oracle.py`.

**Interfaces:** Consumes Task1 models; produces `verify_echo(problem, solution)` and `enumerate_echo(problem, *, max_states=...)` with independent max-flow routing and costs.

- [x] Write tests rejecting cheap overloaded/disconnected/forged candidates and comparing genuinely different tiny instances against exhaustive optimum; run RED.
- [x] Enumerate finite decisions separately from MILP; bound enumeration before work, verify complete demand, opening/specification, capacity, continuity, fixed decisions and total cost.
- [x] Return explanatory conflict IDs and concrete cut capacity instead of an unexplained score.
- [x] Run E1/E2 tests GREEN; no large-project global optimum claim.

## Task 3: Real structures and common G2/G3 integration (E3)

**Files:** public-only ECHO projector, command adapter/negotiated additive contract, schemas and synthetic consumer fixtures; tests.

**Interfaces:** Consumes immutable current facts and trusted registered research policy; produces sealed portfolio preview and exact-approved WorkingState candidate additions.

- [x] Write RED tests for structural diversity, public input isolation, missing evidence, preview no-write authority, human-only exact transfer, drift/tampering, idempotency and independent reopen.
- [x] Project finite public demand/site/corridor candidates with explicit research assumptions, retaining unverified permits/prices/fibre scope.
- [x] Adapt selected objects/relations to the existing WorkingState transaction with deterministic identity, review evidence and immutable original facts. Refuse unsupported protected-design transitions.
- [x] Validate on real public EJA02 input; require three genuinely different supported model outcomes or report actual shortfall.
- [x] Run integration/contract checks, final whole-suite regression, one fresh whole-change review, any Important/Critical RED→GREEN fixes, original-input integrity checks and local checkpoint.

## Completion

Report actual completed scope, test evidence and limits, remaining fixed roadmap effort, ordered ledger rulings and deferred minors. Keep the ongoing worktree and evidence for the next owner round; no unrequested remote integration.

## Verified outcome

2026-10-18: E1–E3 completed within the documented research/WorkingState scope. Source checkpoint6fac1c178229a209246619fa115eac12c3f05ac3; producer85a144c58651b9ef8f3421e4ea82b3d06711b01f87ed737fc87717249aff2c7f.

Whole-project single-process regression:3598passed/5existing skips/73warnings,0failures/0errors,3603collected, all49new ECHO cases passed. Final source and all test hashes unchanged. FullB07:01:50–12:56:52UTC,21300.203seconds outer (pytest21295.30seconds). InitialA native crash and diagnostic investigation retained; exact native cause remains unproven.

Public47/804 research acceptance:3assignment-distinct candidates,18CANDIDATE additions,2completed/0pending transactions, independent post-full reopen with optimizer and legacy generator forbidden. Physical sites/corridors are identical in this sample; construction_grade=false. Protected643files and94configuration files unchanged.13contract gates and30changed-Python Ruff checks passed from the application directory.

Retain branch/worktree and archive evidence for the next client-integration milestone. No remote integration.
