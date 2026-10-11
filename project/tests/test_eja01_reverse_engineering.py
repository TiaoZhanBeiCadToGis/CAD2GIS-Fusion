from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import load_workbook

from cad2gis.eja01_reverse_engineering import (
    build_base_model,
    build_example_traces,
    build_knowledge_baseline,
    build_test_scenarios,
    derive_relations,
    detect_known_conflicts,
    extract_control_totals,
    inventory_sources,
)
from scripts.validate_eja01_knowledge_package import validate_package


SOURCE_ROOT = Path(
    r"D:\挑战杯\2026年挑战杯\人工标注\GIS组提交成果\GIS组逆向工程参考"
)
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "gis" / "eja01_reverse_engineering"
EVIDENCE_STATES = {
    "SOURCE_FACT",
    "DETERMINISTIC_DERIVATION",
    "REVIEWED_RULE",
    "HYPOTHESIS",
    "CONFLICT",
    "UNRESOLVED",
}


@pytest.fixture(scope="module")
def source_root() -> Path:
    if not SOURCE_ROOT.exists():
        pytest.skip(f"EJA01 reference bundle is unavailable: {SOURCE_ROOT}")
    return SOURCE_ROOT


@pytest.fixture(scope="module")
def base_model(source_root: Path) -> dict:
    return build_base_model(source_root)


def test_source_inventory_preserves_distinct_design_copies(source_root: Path) -> None:
    """Catch collapsing the audit copy into the chosen design baseline."""
    inventory = inventory_sources(source_root)

    assert inventory["source_root"] == str(source_root.resolve())
    assert inventory["selected_paths"]["survey_shape"].endswith(
        r"场勘设计图\场勘设计图\Plan_de_récolement\Shape"
    )
    assert inventory["selected_paths"]["design_shape"].endswith(
        r"完整设计图\Plan_de_récolement\Shape"
    )
    assert inventory["selected_paths"]["audit_shape"].endswith(
        r"Plan_de_récolement\Shape"
    )
    assert len(inventory["optical_workbooks"]) == 8
    assert {item["field_name"] for item in inventory["zpm_field_variants"]} == {
        "REF_PM",
        "REF_SRO",
    }
    assert all(len(item["sha256"]) == 64 for item in inventory["files"])


def test_extract_control_totals_matches_frozen_eja01_counts(source_root: Path) -> None:
    """Catch reading the wrong Shape folder or dropping a GIS layer."""
    controls = extract_control_totals(source_root)

    assert controls["survey"] == {
        "layers": {"SITE": 1, "IMB": 51},
        "demand": {
            "residential": 982,
            "business": 36,
            "total": 1018,
        },
    }
    assert controls["design"]["layers"] == {
        "SITE": 3,
        "BOITE": 118,
        "PTECH": 141,
        "IMB": 51,
        "CABLE": 120,
        "INFRASTRUCTURE": 193,
        "ZPM": 2,
        "ZNRO": 1,
    }
    assert controls["design"]["demand"] == {
        "residential": 982,
        "business": 36,
        "total": 1018,
    }


def test_build_base_model_is_json_serializable_and_keeps_records(base_model: dict) -> None:
    """Catch returning GeoPandas/numpy objects that downstream JSON cannot consume."""
    import json

    assert base_model["controls"]["design"]["layers"]["CABLE"] == 120
    assert len(base_model["records"]["survey"]["IMB"]) == 51
    assert len(base_model["records"]["design"]["BOITE"]) == 118
    json.dumps(base_model, ensure_ascii=False)


def test_imbs_keep_one_to_many_pbo_relations_without_rewriting_bpe_code(
    base_model: dict,
) -> None:
    """Catch loss of the second PBO or replacement of the source BPE_CODE."""
    relations = derive_relations(base_model)
    imb_relations = [item for item in relations if item["relation_type"] == "IMB_TO_PBO"]

    counts = [len(item["target_ids"]) for item in imb_relations]
    assert counts.count(2) == 49
    assert counts.count(1) == 2
    assert all(item["allocated_demand"] == item["imb_total_demand"] for item in imb_relations)
    assert all(
        item["source_bpe_code"] in item["target_ids"]
        and len([item["source_bpe_code"]]) == 1
        for item in imb_relations
    )


def test_known_conflicts_preserve_all_three_demand_totals(base_model: dict) -> None:
    """Catch silent reconciliation of GIS, box-plan, and routed-fibre totals."""
    conflicts = detect_known_conflicts(base_model)
    by_kind = {item["kind"]: item for item in conflicts}

    assert by_kind["DEMAND_TOTAL_DIVERGENCE"]["values"] == {
        "gis_imb_demand": 1018,
        "box_plan_pbo_capacity": 998,
        "routed_abonne_fibres": 984,
    }
    assert by_kind["MISSING_PBO_WORKBOOK_RECORDS"]["object_ids"] == [
        "PBO-JAD-MAR-0046",
        "PBO-JAD-MAR-0052",
    ]
    assert by_kind["PLAN_ROUTE_PBO_MISMATCH"]["differences"] == {
        "PBO-JAD-MAR-0031": {"plan": 14, "route": 12},
        "PBO-JAD-MAR-0032": {"plan": 14, "route": 12},
        "PBO-JAD-MAR-0036": {"plan": 14, "route": 12},
        "PBO-JAD-MAR-0054": {"plan": 14, "route": 12},
        "PBO-JAD-MAR-0062": {"plan": 16, "route": 12},
        "PBO-JAD-MAR-0088": {"plan": 14, "route": 12},
    }


def test_pm_and_splice_semantics_remain_explicit_conflicts(base_model: dict) -> None:
    """Catch unsafe equality assumptions across GIS and optical workbooks."""
    conflicts = detect_known_conflicts(base_model)
    by_kind = {item["kind"]: item for item in conflicts}

    assert by_kind["PBO_CABLE_PM_MISMATCH"]["object_ids"] == [
        "PBO-JAD-MAR-0046",
        "PBO-JAD-MAR-0052",
    ]
    assert by_kind["NB_SPLICES_NOT_EPISSURE"]["evidence"] == {
        "object_id": "BPE-JAD-MAR-1007",
        "gis_nb_splices": 38,
        "workbook_epissure_cells": 96,
    }
    assert all(item["status"] == "CONFLICT" for item in conflicts)


def test_three_real_object_traces_cover_complete_and_conflicted_cases(base_model: dict) -> None:
    """Catch traces that omit demand, topology, fibre evidence, or conflicts."""
    traces = build_example_traces(base_model)
    by_id = {item["imb_id"]: item for item in traces}

    assert list(by_id) == [
        "JAD-MAR-BAT-0003",
        "JAD-MAR-BAT-0001",
        "JAD-MAR-BAT-0044",
    ]
    assert by_id["JAD-MAR-BAT-0003"]["demand"]["total"] == 20
    assert by_id["JAD-MAR-BAT-0003"]["pbo_ids"] == [
        "PBO-JAD-MAR-0026",
        "PBO-JAD-MAR-0025",
    ]
    assert by_id["JAD-MAR-BAT-0003"]["optical_paths"][0]["tray"] == "TDI02-MRJ01"
    assert by_id["JAD-MAR-BAT-0001"]["conflict_ids"] == ["EJA-CONFLICT-003"]
    assert "EJA-CONFLICT-002" in by_id["JAD-MAR-BAT-0044"]["conflict_ids"]
    assert all(item["coordinates"] and item["cable_ids"] for item in traces)
    assert all(
        cable_id.startswith(("CDI-", "CTR-"))
        for item in traces
        for cable_id in item["cable_ids"]
    )


def test_knowledge_baseline_has_stable_schema_and_evidence_states(source_root: Path) -> None:
    """Catch schema drift and unsupported certainty labels in developer data."""
    baseline = build_knowledge_baseline(source_root)

    assert list(baseline) == [
        "source_manifest",
        "control_totals",
        "entity_types",
        "relations",
        "field_provenance_rules",
        "reviewed_rules",
        "known_conflicts",
        "example_traces",
    ]
    rule_ids = [item["rule_id"] for item in baseline["field_provenance_rules"]]
    rule_ids += [item["rule_id"] for item in baseline["reviewed_rules"]]
    assert len(rule_ids) == len(set(rule_ids))
    states = {
        item["status"]
        for key in ("relations", "field_provenance_rules", "reviewed_rules", "known_conflicts")
        for item in baseline[key]
    }
    assert states <= EVIDENCE_STATES
    assert all(
        Path(reference).is_absolute()
        for item in baseline["known_conflicts"]
        for reference in item["source_references"]
    )


def test_scenarios_cover_required_design_and_review_failures(base_model: dict) -> None:
    """Catch omission of a required artificial test family."""
    scenarios = build_test_scenarios(base_model)

    required_types = {
        "DEMAND_CHANGE",
        "PBO_CAPACITY_SHORTAGE",
        "MISSING_SECOND_PBO",
        "BROKEN_CABLE",
        "MISSING_ENDPOINT",
        "WRONG_PM_REFERENCE",
        "MISSING_INFRASTRUCTURE",
        "DUPLICATE_FIBRE_OCCUPATION",
        "OCCUPIED_STOCKED_CONFLICT",
        "WORKBOOK_COUNT_CONFLICT",
        "DUPLICATE_IDENTIFIER",
        "DESIGN_FIELD_LEAKAGE",
    }
    assert {item["scenario_type"] for item in scenarios} == required_types
    assert len({item["scenario_id"] for item in scenarios}) == len(scenarios)
    assert all(item["status"] in EVIDENCE_STATES for item in scenarios)
    assert all(item["expected_findings"] for item in scenarios)


def test_generated_json_files_parse_independently_after_build() -> None:
    """Catch truncated or incorrectly encoded machine-readable deliverables."""
    import json

    baseline_path = OUTPUT_DIR / "EJA01开发基线.json"
    scenarios_path = OUTPUT_DIR / "EJA01测试场景.json"
    if not baseline_path.exists() or not scenarios_path.exists():
        pytest.fail("Run build_eja01_knowledge_json.py before artifact verification")
    with baseline_path.open("r", encoding="utf-8") as handle:
        baseline = json.load(handle)
    with scenarios_path.open("r", encoding="utf-8") as handle:
        scenarios = json.load(handle)
    assert baseline["control_totals"]["design"]["layers"]["BOITE"] == 118
    assert len(scenarios) == 12


def test_evidence_workbook_has_required_sheets_and_controls() -> None:
    """Catch missing sheets, filters, control totals, or developer evidence rows."""
    from openpyxl import load_workbook

    workbook_path = OUTPUT_DIR / "EJA01字段来源与开发规则.xlsx"
    if not workbook_path.exists():
        pytest.fail("Run build_eja01_knowledge_workbook.mjs before workbook verification")
    book = load_workbook(workbook_path, read_only=False, data_only=False)
    expected_sheets = [
        "资料清单",
        "图层统计",
        "字段来源",
        "对象关系",
        "真实案例",
        "冲突台账",
        "测试场景",
        "开发规则",
    ]
    assert book.sheetnames == expected_sheets
    for sheet in book.worksheets:
        assert sheet.freeze_panes == "A3"
        assert len(sheet.tables) == 1
        assert next(iter(sheet.tables.values())).autoFilter is not None
        assert sheet.max_row >= 3
        assert all(sheet.cell(2, column).value for column in range(1, sheet.max_column + 1))
    stats = book["图层统计"]
    rows = list(stats.iter_rows(min_row=3, values_only=True))
    row_by_key = {(row[0], row[1]): row for row in rows}
    assert row_by_key[("场勘", "IMB")][2] == 51
    assert row_by_key[("完整设计", "BOITE")][2] == 118
    assert row_by_key[("完整设计", "CABLE")][2] == 120
    conflict_ids = {
        row[0]
        for row in book["冲突台账"].iter_rows(min_row=3, values_only=True)
        if row[0]
    }
    scenario_ids = {
        row[0]
        for row in book["测试场景"].iter_rows(min_row=3, values_only=True)
        if row[0]
    }
    assert conflict_ids == {f"EJA-CONFLICT-{index:03d}" for index in range(1, 7)}
    assert scenario_ids == {f"EJA-SCENARIO-{index:03d}" for index in range(1, 13)}
    error_tokens = {"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A"}
    assert not [
        cell.value
        for sheet in book.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if isinstance(cell.value, str) and cell.value in error_tokens
    ]
    book.close()


def test_developer_docx_contains_required_sections_and_evidence() -> None:
    """Catch a visually polished document that omits required engineering evidence."""
    from xml.etree import ElementTree
    from zipfile import ZipFile

    document_path = OUTPUT_DIR / "EJA01设计逻辑逆向说明.docx"
    if not document_path.exists():
        pytest.fail("Run build_eja01_reverse_engineering_docx.py before document verification")
    with ZipFile(document_path) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    all_text = "\n".join(node.text or "" for node in root.findall(".//w:t", namespace))
    for expected in (
        "EJA01 光纤入户设计逻辑逆向说明",
        "1. 结论与适用边界",
        "2. 文件关系、职责与主键",
        "3. 从 IMB 需求到 PM、BPE、PBO、光缆和纤芯",
        "4. 八大 GIS 图层与关联表的边界",
        "5. 光纤交付状态术语",
        "6. 三个真实对象的完整拆解",
        "7. 冲突与不可直接对应项",
        "8. 面向开发的落地要求",
        "附录 A：证据状态与来源",
        "JAD-MAR-BAT-0003",
        "JAD-MAR-BAT-0001",
        "JAD-MAR-BAT-0044",
        "SOURCE_FACT",
        "DETERMINISTIC_DERIVATION",
        "REVIEWED_RULE",
        "HYPOTHESIS",
        "CONFLICT",
        "UNRESOLVED",
        "EJA01_MRJ01_Routes_Optiques.xlsx",
        "ZPM.shp",
    ):
        assert expected in all_text
    assert len(root.findall(".//w:tbl", namespace)) >= 3
    for index in range(1, 7):
        assert f"EJA-CONFLICT-{index:03d}" in all_text


def test_validator_accepts_complete_package_and_rejects_five_corruptions(
    source_root: Path,
) -> None:
    """Catch validators that only check file existence instead of evidence integrity."""
    import json
    import shutil
    from tempfile import TemporaryDirectory

    assert validate_package(source_root, OUTPUT_DIR) == []
    temp_parent = Path(__file__).resolve().parents[1] / ".tmp"
    temp_parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="eja01-validator-", dir=temp_parent) as temporary:
        temp_root = Path(temporary)

        def copied_case(name: str) -> Path:
            target = temp_root / name
            shutil.copytree(OUTPUT_DIR, target)
            return target

        def rewrite_baseline(target: Path, mutate) -> None:
            path = target / "EJA01开发基线.json"
            payload = json.loads(path.read_text(encoding="utf-8"))
            mutate(payload)
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        missing_conflict = copied_case("missing-conflict")
        rewrite_baseline(missing_conflict, lambda payload: payload["known_conflicts"].pop())
        assert any("conflict" in error.lower() for error in validate_package(source_root, missing_conflict))

        duplicate_rule = copied_case("duplicate-rule")
        rewrite_baseline(
            duplicate_rule,
            lambda payload: payload["reviewed_rules"].__setitem__(
                1, {**payload["reviewed_rules"][1], "rule_id": payload["reviewed_rules"][0]["rule_id"]}
            ),
        )
        assert any("rule_id" in error for error in validate_package(source_root, duplicate_rule))

        invalid_source = copied_case("invalid-source")
        rewrite_baseline(
            invalid_source,
            lambda payload: payload["known_conflicts"][0].__setitem__("source_references", ["relative/missing.xlsx"]),
        )
        assert any("source reference" in error.lower() for error in validate_package(source_root, invalid_source))

        changed_control = copied_case("changed-control")
        rewrite_baseline(
            changed_control,
            lambda payload: payload["control_totals"]["design"]["layers"].__setitem__("BOITE", 117),
        )
        assert any("control totals" in error.lower() for error in validate_package(source_root, changed_control))

        missing_sheet = copied_case("missing-sheet")
        workbook_path = missing_sheet / "EJA01字段来源与开发规则.xlsx"
        book = load_workbook(workbook_path)
        del book["开发规则"]
        book.save(workbook_path)
        book.close()
        assert any("workbook sheets" in error.lower() for error in validate_package(source_root, missing_sheet))
