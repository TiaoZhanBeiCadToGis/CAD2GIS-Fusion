# BOITE Nested Zero-Count Legend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep every standard BOITE legend class, including `[0]` entries, while presenting PBO and FAT as parent groups with concise installation-position children.

**Architecture:** The YAML catalog remains the source of legend taxonomy. `observed_legend_entries()` keeps actual counts and parent metadata; the existing QGIS rule renderer turns `parent_label` into expandable groups. No business feature, semantic field, geometry, identifier, or boundary is changed.

**Tech Stack:** Python, PyYAML, pytest, PyQGIS/QGIS rule-based rendering.

**Spec:** `project/docs/progress/ISSUES.md`

## Global Constraints

- Preserve all zero-count BOITE categories when `retain_zero_count_categories` is enabled.
- Use `PBO` and `FAT` as parent groups; do not repeat the parent name in child labels.
- Keep actual counts: PBO 37 = IMMEUBLE 17 + placement pending 20; BPE 9; all other BOITE classes 0 for the current Morocco artifact.
- Do not modify BOITE features, identifiers, geometries, semantic fields, CRS, ZPM, or ZNRO.

---

### Task 1: Lock the BOITE legend contract

**Files:**
- Modify: `project/tests/test_qgis_style_catalog.py`

**Interfaces:**
- Consumes: `observed_legend_entries(layer, records, include_empty=True)`
- Produces: a behavioral test for leaf labels, counts, and `parent_label` values.

- [x] **Step 1: Replace the old zero-clutter test with a failing nested-catalog test**

```python
def test_boite_full_catalog_keeps_zero_count_children_in_nested_groups():
    entries = observed_legend_entries(
        "BOITE",
        [
            {"TYPE": "PBO", "MODE_POSE": "IMMEUBLE"},
            {"TYPE": "PBO", "MODE_POSE": None},
            {"TYPE": "BPE", "MODE_POSE": None},
        ],
        include_empty=True,
    )
    assert [(e["label"], e["matching_count"], e.get("parent_label")) for e in entries] == [
        ("IMMEUBLE", 1, "PBO"),
        ("CHAMBRE", 0, "PBO"),
        ("FACADE", 0, "PBO"),
        ("APPUI", 0, "PBO"),
        ("NICHE", 0, "PBO"),
        ("Placement pending", 1, "PBO"),
        ("BPE", 1, None),
        ("Pole-mounted", 0, "FAT"),
        ("Placement pending", 0, "FAT"),
        ("Unknown BOITE type", 0, None),
    ]
```

- [x] **Step 2: Run the focused test and confirm it fails against the old behavior**

Run: `pytest project/tests/test_qgis_style_catalog.py::test_boite_full_catalog_keeps_zero_count_children_in_nested_groups -q`

Expected: FAIL because BOITE currently suppresses zero-count entries and repeats `PBO` in leaf labels.

### Task 2: Implement the nested catalog

**Files:**
- Modify: `project/config/qgis/telecom_legend_catalog.yaml`
- Modify: `project/cad2gis/qgis_style_catalog.py`

**Interfaces:**
- Consumes: catalog category `label` and optional `parent_label`.
- Produces: complete BOITE entries consumed unchanged by `build_qgis_project.py::_catalog_renderer()`.

- [x] **Step 1: Rename PBO child labels and group FAT children**

Set PBO leaves to `IMMEUBLE`, `CHAMBRE`, `FACADE`, `APPUI`, `NICHE`, and `Placement pending`, all with `parent_label: PBO`. Set `FAT_APPUI` and generic `FAT` leaves to `Pole-mounted` and `Placement pending`, both with `parent_label: FAT`. Keep BPE and unknown as top-level entries.

- [x] **Step 2: Restore normal `include_empty` handling for BOITE**

Replace the BOITE-specific suppression with `retain_empty = bool(include_empty)` so the global zero-count display policy applies consistently.

- [x] **Step 3: Run focused catalog tests**

Run: `pytest project/tests/test_qgis_style_catalog.py -q`

Expected: PASS.

### Task 3: Rebuild and verify the formal Morocco QGIS project

**Files:**
- Regenerate: `project/data/output/final/Morocco/Shape/AGA_Morocco.qgz`
- Regenerate: `project/data/output/final/Morocco/Shape/AGA_Morocco_preview.png`
- Modify: `project/docs/progress/ISSUES.md`
- Modify: `project/docs/progress/CHANGELOG.md`

**Interfaces:**
- Consumes: formal Morocco Shapefile/GPKG business layers and shared legend catalog.
- Produces: a QGZ whose BOITE tree contains PBO/FAT parents and all zero-count leaves.

- [x] **Step 1: Rebuild the formal QGZ with the repository's existing build command**

Use the same formal Morocco build invocation recorded by the project scripts and current output workflow.

- [x] **Step 2: Validate the QGZ renderer tree and counts**

Confirm PBO children count as 17/0/0/0/0/20, BPE is 9, FAT children are 0/0, unknown is 0, and all business layers reopen validly.

- [x] **Step 3: Run the full regression suite**

Run: `pytest project/tests -q`

Expected: all tests pass, with only repository-documented skips.

- [x] **Step 4: Update progress documentation**

Replace the obsolete statement that BOITE zero-count classes are hidden with the verified nested zero-count behavior and formal artifact location.
