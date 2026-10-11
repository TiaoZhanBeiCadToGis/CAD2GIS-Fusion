# Unified Candidate Freeze Implementation Plan

**Goal:** Produce one deterministic, hidden-truth-free assignment snapshot for any supported Morocco assisted-design option.

**Spec:** `project/docs/superpowers/specs/2026-10-11-unified-candidate-freeze.md`

### Task 1: Immutable freeze contracts

- Create `project/cad2gis/design/candidate_freeze.py`.
- Export contracts from `project/cad2gis/design/__init__.py`.
- Add digest, enum, JSON serialization and immutability tests.
- Commit: `feat: add unified candidate freeze contracts`

### Task 2: Project assignment adapters

- Add explicit EJA02, HCA02, HCA03 base and HCA03 detailed extractors.
- Validate relation type, endpoint orientation, allocation and option uniqueness.
- Verify EJA02 one-building-to-many-PBO and HCA02 many-building-to-one-PBO cases.
- Verify detailed HCA03 routing objectives preserve service assignment identity.
- Commit: `feat: freeze unified building-box assignments`

### Task 3: Safety, demand conservation and documentation

- Reject blocked, digest-mismatched, duplicate and demand-incomplete snapshots.
- Verify serialization contains no hidden design codes, layers or native results.
- Update architecture, user guide, changelog and handoff.
- Run unified, project workflow, truth-evaluation and candidate-freeze tests plus Ruff.
- Commit: `docs: document immutable candidate freeze`
