import json

import pytest
from openpyxl import Workbook

from cad2gis.exceptions import ProjectProfileError
from cad2gis.regression_ground_truth import compile_locked_workbook


HEADERS = [
    "BATCH", "HANDLE", "PARENT_HANDLE", "FEATURE_TYPE", "STANDARD_CODE",
    "CONFIDENCE", "SOURCE", "LAYER", "GEOMETRY_TYPE", "GEOMETRY_WKT",
    "TEXT_CONTENT", "INSTANCE_CODE", "CONFLICT_HINT", "LLM_HINT", "EVIDENCE",
    "IS_CORRECT", "CORRECT_TYPE", "CORRECT_CODE", "NOTE", "CODE_回填",
]


def _workbook(path, business_rows, candidate_rows=(), topology_rows=()):
    wb = Workbook()
    business = wb.active
    business.title = "业务对象"
    business.append(HEADERS)
    for row in business_rows:
        business.append(row)
    candidate = wb.create_sheet("待复核候选")
    candidate.append(HEADERS)
    for row in candidate_rows:
        candidate.append(row)
    topology = wb.create_sheet("拓扑")
    topology.append(["HANDLE", "类型", "连接对象", "连接类型", "连接状态", "证据", "IS_CORRECT", "NOTE"])
    for row in topology_rows:
        topology.append(row)
    wb.save(path)


def _object(handle, standard_code, status, suggested_code, note="分类正确"):
    return [
        "auto", handle, "22", "箱体", standard_code, 0.9, "RULE", "FDT",
        "Point", "POINT (1 2)", "22", "22", "22", "22", "source evidence",
        status, "22", "22", note, suggested_code,
    ]


def test_compiler_selects_confirmed_rows_and_keeps_suggested_code_separate(tmp_path):
    path = tmp_path / "locked.xlsx"
    _workbook(path, [
        _object("A1", "4103011", 1, "FDT-IDN-0001"),
        _object("A2", "4103011", 2, "FDT-IDN-0002", "图例对象"),
    ])

    result = compile_locked_workbook("indonesia", path, {})

    assert result.summary["accepted_objects"] == 1
    assert result.summary["excluded_objects"] == 1
    assert len(result.records) == 1
    record = result.records[0]
    assert record["stable_key"] == "indonesia|object|BOITE|A1"
    assert record["expected_layer"] == "BOITE"
    assert record["expected_code"] is None
    assert record["suggested_code"] == "FDT-IDN-0001"
    assert record["provenance"]["sheet"] == "业务对象"
    assert record["provenance"]["row"] == 2


def test_compiler_applies_versioned_override_without_erasing_original_truth(tmp_path):
    path = tmp_path / "morocco.xlsx"
    _workbook(path, [_object("10070803", "4103011", 1, "FDT-AGA-ALB-0001")])
    overrides = {
        "morocco|业务对象|10070803": {
            "expected_layer": "SITE",
            "expected_standard_code": "4102011",
            "expected_code": "AGA-ALB-TR2",
            "reason": "2026-08-22 temporary standard: unique root Rack/FDT",
        }
    }

    result = compile_locked_workbook("morocco", path, overrides)

    record = result.records[0]
    assert record["expected_layer"] == "SITE"
    assert record["expected_code"] == "AGA-ALB-TR2"
    assert record["original_review"]["expected_layer"] == "BOITE"
    assert record["original_review"]["suggested_code"] == "FDT-AGA-ALB-0001"
    assert record["override_reason"].startswith("2026-08-22")


def test_compiler_keeps_topology_zero_as_known_incorrect_and_two_as_unresolved(tmp_path):
    path = tmp_path / "indonesia.xlsx"
    _workbook(path, [_object("A1", "4103011", 1, "FAT-IDN-0001")], topology_rows=[
        ("A1", "箱体", "WRONG", "光缆", "ON_CABLE", "NEAREST_POINT_FALLBACK", 0, "连接对象是RIGHT"),
        ("A2", "箱体", "22", "光缆", "ON_CABLE", "SOURCE_SYMBOL_BOUNDARY_CONTACT", 1, "22"),
        ("A3", "箱体", "X", "光缆", "ON_CABLE", "NEAREST_POINT_FALLBACK", 2, "交汇处"),
    ])

    result = compile_locked_workbook("indonesia", path, {})

    topology = [record for record in result.records if record["record_type"] == "topology"]
    assert [record["review_status"] for record in topology] == ["KNOWN_INCORRECT", "VERIFIED"]
    assert topology[0]["forbidden_connection"] == "WRONG"
    assert topology[0]["correction_note"] == "连接对象是RIGHT"
    assert topology[1]["expected_connection"] is None
    assert result.summary["unresolved_topology"] == 1


def test_compiler_rejects_conflicting_duplicate_identity(tmp_path):
    path = tmp_path / "duplicate.xlsx"
    _workbook(path, [
        _object("A1", "4103011", 1, "FDT-IDN-0001"),
        _object("A1", "4102011", 1, "SITE-IDN-0001"),
    ])

    with pytest.raises(ProjectProfileError, match="重复真值定位"):
        compile_locked_workbook("indonesia", path, {})


def test_writer_creates_versioned_manifest_and_jsonl(tmp_path):
    from cad2gis.regression_ground_truth import write_ground_truth_version

    source = tmp_path / "locked.xlsx"
    _workbook(source, [_object("A1", "4103011", 1, "FDT-IDN-0001")])
    result = compile_locked_workbook("indonesia", source, {})

    manifest = write_ground_truth_version(
        "indonesia", "v1", source, result, tmp_path / "ground_truth",
    )

    version_dir = tmp_path / "ground_truth" / "indonesia" / "v1"
    rows = [json.loads(line) for line in (version_dir / "objects.jsonl").read_text(encoding="utf-8").splitlines()]
    saved_manifest = json.loads((version_dir / "manifest.json").read_text(encoding="utf-8"))
    assert rows == result.records
    assert saved_manifest == manifest
    assert saved_manifest["record_count"] == 1
    assert len(saved_manifest["source_sha256"]) == 64
