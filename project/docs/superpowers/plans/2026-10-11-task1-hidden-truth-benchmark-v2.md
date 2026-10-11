# Task 1 Hidden-Truth Benchmark V2 Implementation Plan

**Goal:** Add engineering-first topology, spatial, zone and capacity metrics to the Task 1 completed-design benchmark while preserving hidden-truth isolation and multiple-valid-answer semantics.

**Spec:** `project/docs/superpowers/specs/2026-10-11-task1-hidden-truth-benchmark-v2.md`

### Task 1: Structured metric contract

**Files:**
- Modify: `project/cad2gis/survey_scenarios/evaluation.py`
- Modify: `project/tests/survey_scenarios/test_evaluation.py`

- [ ] Add JSON-safe metric detail and unavailable-reason contracts.
- [ ] Preserve all existing scalar metric keys and CLI serialization.
- [ ] Test deterministic ordering and no hidden identifiers in report records.
- [ ] Commit: `feat: add structured benchmark metric contract`

### Task 2: Topology and engineering metrics

**Files:**
- Modify: `project/cad2gis/survey_scenarios/evaluation.py`
- Modify: `project/tests/survey_scenarios/test_evaluation.py`

- [ ] Add graph construction from SITE/BOITE/CABLE with explicit reference validation reuse.
- [ ] Add served-demand root reachability, network reachability and cycle-rank diagnostics.
- [ ] Add exact endpoint-pair precision/recall/F1 as soft metrics.
- [ ] Ensure alternate identifiers can remain eligible when hard engineering gates pass.
- [ ] Commit: `feat: evaluate completed-design topology`

### Task 3: Spatial, zone and capacity comparisons

**Files:**
- Modify: `project/cad2gis/survey_scenarios/evaluation.py`
- Modify: `project/tests/survey_scenarios/test_evaluation.py`
- Modify: `project/docs/architecture/赛题一场勘逆向基准说明.md`
- Modify: `project/docs/USER_GUIDE.md`
- Modify: `project/docs/progress/CHANGELOG.md`
- Modify: `project/docs/progress/HANDOFF.md`

- [ ] Add metric-CRS nearest BOITE/PTECH distance and nearest CABLE Hausdorff distance.
- [ ] Add best-match ZPM/ZNRO IoU and aggregate capacity/demand differences.
- [ ] Emit explicit unavailable reasons instead of invented zeroes.
- [ ] Run focused survey-scenario tests, design safety tests and Ruff.
- [ ] Commit: `docs: document task1 hidden-truth benchmark v2`

## Verification

Run from `project` with a fresh `--basetemp`:

```text
python -m pytest tests/survey_scenarios/test_evaluation.py tests/survey_scenarios/test_writers.py tests/design/test_unified_pipeline.py -q -p no:cacheprovider
python -m ruff check --no-cache cad2gis/survey_scenarios/evaluation.py tests/survey_scenarios/test_evaluation.py
```

The known frozen-manifest mismatch outside these files remains a separately tracked repository debt and must not be hidden by updating historical truth without review.
