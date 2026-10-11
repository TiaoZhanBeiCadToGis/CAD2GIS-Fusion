# EJA01 Reverse Engineering Knowledge Package Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a reproducible, evidence-preserving EJA01 reverse-engineering knowledge package containing one DOCX, one XLSX, and two machine-readable JSON files for CAD2GIS development.

**Architecture:** A Python extraction module reads the frozen survey/full-design Shapefiles and eight optical-delivery workbooks into one normalized knowledge model. Separate document and workbook builders consume that model, so presentation formatting cannot change evidence or rule semantics. A final validator independently checks source controls, conflicts, identifiers, JSON schemas, workbook content, and rendered DOCX pages.

**Tech Stack:** Python 3, GeoPandas/Pyogrio, OpenPyXL for read-only source extraction, python-docx for DOCX generation, `@oai/artifact-tool` for XLSX generation and rendering, pytest, Codex workspace document renderer.

**Spec:** `docs/superpowers/specs/2026-10-11-eja01-reverse-engineering-knowledge-package-design.md`

## Global Constraints

- Read sources only from `D:\挑战杯\2026年挑战杯\人工标注\GIS组提交成果\GIS组逆向工程参考`.
- Write final artifacts only under `project/docs/gis/eja01_reverse_engineering`.
- Use `完整设计图\Plan_de_récolement\Shape` as the complete-design baseline and the nested `场勘设计图` Shape directory as the survey baseline.
- Treat the root `Plan_de_récolement\Shape` copy as audit evidence only.
- Preserve every detected mismatch as `CONFLICT` or `UNRESOLVED`; never overwrite a source value to make totals agree.
- Use only `SOURCE_FACT`, `DETERMINISTIC_DERIVATION`, `REVIEWED_RULE`, `HYPOTHESIS`, `CONFLICT`, or `UNRESOLVED` as evidence states.
- Do not modify any reference file.
- Use the bundled workspace Python and Node runtimes for document and spreadsheet authoring.

## Review Focus

- Missing PBO0046/PBO0052 in the optical workbooks must remain explicit conflicts, not silently disappear from totals; Task 2 tests this.
- One IMB may relate to two PBOs while `IMB.BPE_CODE` stores one value; Task 2 tests preservation of the one-to-many relation.
- `NB_SPLICES` and Excel `EPISSURE` have different observed counts and must not be equated; Tasks 2 and 3 test the rule state.
- Duplicate complete-design folders differ in the ZPM `REF_PM`/`REF_SRO` field name; Task 1 records this version difference.
- Chinese paths, accents in `Plan_de_récolement`, and workbook sheet names must load without locale-dependent corruption; Task 1 exercises the exact source paths.

---

### Task 1: Source inventory and normalized controls

**Files:**
- Create: `project/cad2gis/eja01_reverse_engineering.py`
- Create: `project/tests/test_eja01_reverse_engineering.py`

**Interfaces:**
- Consumes: source root `Path`.
- Produces: `inventory_sources(source_root: Path) -> dict`, `extract_control_totals(source_root: Path) -> dict`, and `build_base_model(source_root: Path) -> dict`.

- [ ] **Step 1: Write failing source-control tests**

Add tests asserting survey controls `(SITE=1, IMB=51, residential=982, business=36, total=1018)` and full-design controls `(SITE=3, BOITE=118, PTECH=141, IMB=51, CABLE=120, INFRASTRUCTURE=193, ZPM=2, ZNRO=1)`.

- [ ] **Step 2: Run the focused tests and confirm they fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: FAIL because the extraction module does not exist.

- [ ] **Step 3: Implement source inventory and control extraction**

Read Shapefiles with GeoPandas, optical workbooks with OpenPyXL in read-only/data-only mode, calculate SHA-256 per source file, and return JSON-serializable dictionaries. Record both ZPM field-name variants without normalizing away the difference.

- [ ] **Step 4: Run the focused tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: PASS for source inventory and control totals.

- [ ] **Step 5: Commit**

```bash
git add project/cad2gis/eja01_reverse_engineering.py project/tests/test_eja01_reverse_engineering.py
git commit -m "feat: extract EJA01 source controls"
```

### Task 2: Relations, conflicts, and real-object traces

**Files:**
- Modify: `project/cad2gis/eja01_reverse_engineering.py`
- Modify: `project/tests/test_eja01_reverse_engineering.py`

**Interfaces:**
- Consumes: the dictionary returned by `build_base_model`.
- Produces: `derive_relations(model: dict) -> list[dict]`, `detect_known_conflicts(model: dict) -> list[dict]`, and `build_example_traces(model: dict) -> list[dict]`.

- [ ] **Step 1: Add failing relation and conflict tests**

Assert that 49 IMBs have two related PBOs, 2 IMBs have one PBO, grouped PBO demand equals every IMB `NB_LOC_TOT`, and only one related PBO is retained in each IMB `BPE_CODE`. Assert missing optical-workbook records for PBO0046/PBO0052, totals `1018/998/984`, the six plan-versus-route PBO mismatches, the PM conflict for PBO0046/PBO0052, and non-equivalence of `NB_SPLICES` and `EPISSURE`.

- [ ] **Step 2: Run tests and confirm the new assertions fail**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: FAIL on undefined relation/conflict functions.

- [ ] **Step 3: Implement deterministic relation and conflict extraction**

Use identifiers first, exact topology second, and projected nearest-distance only for the documented IMB-to-PBO reconstruction, preserving the distance and rule. Generate stable conflict IDs such as `EJA-CONFLICT-001` and never resolve them automatically.

- [ ] **Step 4: Implement three traces**

Return complete trace records for IMB0003, IMB0001, and IMB0044, including demand, coordinates, ZPM/PM, PBOs, BPEs, cables, tray/tube/fibre evidence, source references, and conflicts.

- [ ] **Step 5: Run tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add project/cad2gis/eja01_reverse_engineering.py project/tests/test_eja01_reverse_engineering.py
git commit -m "feat: derive EJA01 relations and conflicts"
```

### Task 3: Machine-readable baseline and test scenarios

**Files:**
- Create: `project/scripts/build_eja01_knowledge_json.py`
- Modify: `project/tests/test_eja01_reverse_engineering.py`
- Create: `project/docs/gis/eja01_reverse_engineering/EJA01开发基线.json`
- Create: `project/docs/gis/eja01_reverse_engineering/EJA01测试场景.json`

**Interfaces:**
- Consumes: Task 1 and Task 2 functions.
- Produces: `build_knowledge_baseline(source_root: Path) -> dict`, `build_test_scenarios(model: dict) -> list[dict]`, and the two JSON files.

- [ ] **Step 1: Add failing schema and scenario tests**

Assert required top-level keys, unique `rule_id`/`scenario_id`, evidence-state enum values, absolute source references, and scenarios for demand change, capacity shortage, missing second PBO, broken cable, missing endpoint, wrong PM, missing infrastructure, duplicate fibre occupation, occupied-versus-stocked conflict, workbook count conflict, duplicate identifier, and design-field leakage.

- [ ] **Step 2: Run tests and confirm failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: FAIL on missing builders.

- [ ] **Step 3: Implement JSON builders and CLI**

CLI signature: `build_eja01_knowledge_json.py SOURCE_ROOT OUTPUT_DIR`. Write UTF-8 JSON with two-space indentation and deterministic ordering.

- [ ] **Step 4: Generate both JSON files**

Run: `project/.venv/Scripts/python.exe project/scripts/build_eja01_knowledge_json.py "D:\挑战杯\2026年挑战杯\人工标注\GIS组提交成果\GIS组逆向工程参考" project/docs/gis/eja01_reverse_engineering`

Expected: both JSON files created without modifying inputs.

- [ ] **Step 5: Run tests and parse both JSON files independently**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add project/cad2gis/eja01_reverse_engineering.py project/scripts/build_eja01_knowledge_json.py project/tests/test_eja01_reverse_engineering.py project/docs/gis/eja01_reverse_engineering/EJA01开发基线.json project/docs/gis/eja01_reverse_engineering/EJA01测试场景.json
git commit -m "feat: export EJA01 development baseline"
```

### Task 4: Evidence workbook

**Files:**
- Create: `project/scripts/build_eja01_knowledge_workbook.mjs`
- Create: `project/docs/gis/eja01_reverse_engineering/EJA01字段来源与开发规则.xlsx`
- Modify: `project/tests/test_eja01_reverse_engineering.py`

**Interfaces:**
- Consumes: `EJA01开发基线.json` and `EJA01测试场景.json`.
- Produces: an XLSX with sheets `资料清单`, `图层统计`, `字段来源`, `对象关系`, `真实案例`, `冲突台账`, `测试场景`, and `开发规则`.

- [ ] **Step 1: Add failing workbook-content tests**

Use OpenPyXL only for verification. Assert exact sheet order, required headers, non-empty data rows, control totals, all conflict IDs, all scenario IDs, frozen panes, filters/tables, and absence of formula-error strings.

- [ ] **Step 2: Run tests and confirm failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: FAIL because the workbook is absent.

- [ ] **Step 3: Start the spreadsheet artifact operation once**

Run the bundled `mark_artifact_operation_started.mjs` for one XLSX creation before the first authoring command.

- [ ] **Step 4: Implement the Artifact Tool workbook builder**

Use the bundled Node runtime and `@oai/artifact-tool`. Apply black titles, dark-blue table headers, light borders, wrapped narrative columns, filters, intentional column widths, frozen header rows, and explicit text formatting for identifiers.

- [ ] **Step 5: Generate, recalculate, inspect, and render the workbook**

Inspect representative ranges in every sheet, scan for formula errors, and render every sheet or its full used range. Save previews under a temporary QA directory, not the delivery directory.

- [ ] **Step 6: Run workbook tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add project/scripts/build_eja01_knowledge_workbook.mjs project/tests/test_eja01_reverse_engineering.py project/docs/gis/eja01_reverse_engineering/EJA01字段来源与开发规则.xlsx
git commit -m "docs: add EJA01 evidence workbook"
```

### Task 5: Developer explanation document

**Files:**
- Create: `project/scripts/build_eja01_reverse_engineering_docx.py`
- Create: `project/docs/gis/eja01_reverse_engineering/EJA01设计逻辑逆向说明.docx`
- Modify: `project/tests/test_eja01_reverse_engineering.py`

**Interfaces:**
- Consumes: both JSON files and the frozen design specification.
- Produces: a developer-facing DOCX with eight required sections and three evidence tables.

- [ ] **Step 1: Add failing DOCX structure tests**

Assert title, section headings, three real-object subsections, known-conflict table rows, evidence-state definitions, and source appendix entries.

- [ ] **Step 2: Run tests and confirm failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: FAIL because the document is absent.

- [ ] **Step 3: Start the document artifact operation once**

Run the bundled `mark_artifact_operation_started.mjs` for one DOCX creation before the first authoring command.

- [ ] **Step 4: Implement the DOCX builder**

Use bundled Python and python-docx. Create a professional technical report with a black title, numbered headings, readable body text, compact evidence tables, repeated table headers, source captions, page numbers, and no unsupported claims or decorative callouts.

- [ ] **Step 5: Generate and render the DOCX**

Run the bundled `render_docx.py` with PDF output to a temporary QA directory. Inspect every page PNG at full size and revise until tables, Chinese text, captions, and page breaks are clean.

- [ ] **Step 6: Run DOCX tests**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add project/scripts/build_eja01_reverse_engineering_docx.py project/tests/test_eja01_reverse_engineering.py project/docs/gis/eja01_reverse_engineering/EJA01设计逻辑逆向说明.docx
git commit -m "docs: add EJA01 reverse-engineering guide"
```

### Task 6: End-to-end validation and handoff

**Files:**
- Create: `project/scripts/validate_eja01_knowledge_package.py`
- Create: `project/docs/gis/eja01_reverse_engineering/README.md`
- Modify: `project/tests/test_eja01_reverse_engineering.py`

**Interfaces:**
- Consumes: source root and all four final artifacts.
- Produces: zero exit status only when source controls, artifact schemas, trace completeness, conflict preservation, and file integrity pass.

- [ ] **Step 1: Add failing end-to-end validation test**

Assert the validator detects a disposable copy with a removed conflict, duplicate rule ID, invalid source path, changed control total, or missing workbook sheet.

- [ ] **Step 2: Implement validation CLI**

CLI signature: `validate_eja01_knowledge_package.py SOURCE_ROOT OUTPUT_DIR`. Print compact PASS/FAIL checks and return non-zero on any failure.

- [ ] **Step 3: Write README handoff**

Explain file roles, rebuild commands, validation commands, frozen baselines, known conflicts, and how developers should consume evidence states.

- [ ] **Step 4: Run focused and full repository checks**

Run:

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_eja01_reverse_engineering.py -q
project/.venv/Scripts/python.exe project/scripts/validate_eja01_knowledge_package.py "D:\挑战杯\2026年挑战杯\人工标注\GIS组提交成果\GIS组逆向工程参考" project/docs/gis/eja01_reverse_engineering
project/.venv/Scripts/python.exe -m pytest project/tests -q
```

Expected: all focused tests and validator checks PASS; record any unrelated pre-existing full-suite failure separately.

- [ ] **Step 5: Verify the delivery directory contains only intended deliverables**

Expected final files: DOCX, XLSX, two JSON files, and README. QA PNG/PDF renders stay outside the delivery directory.

- [ ] **Step 6: Commit**

```bash
git add project/scripts/validate_eja01_knowledge_package.py project/tests/test_eja01_reverse_engineering.py project/docs/gis/eja01_reverse_engineering/README.md
git commit -m "test: validate EJA01 knowledge package"
```
