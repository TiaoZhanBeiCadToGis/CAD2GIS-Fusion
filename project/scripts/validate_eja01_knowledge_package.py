"""Independent validation for the EJA01 reverse-engineering package."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.eja01_reverse_engineering import extract_control_totals  # noqa: E402


EXPECTED_FILES = {
    "EJA01设计逻辑逆向说明.docx",
    "EJA01字段来源与开发规则.xlsx",
    "EJA01开发基线.json",
    "EJA01测试场景.json",
    "README.md",
}
EXPECTED_SHEETS = [
    "资料清单",
    "图层统计",
    "字段来源",
    "对象关系",
    "真实案例",
    "冲突台账",
    "测试场景",
    "开发规则",
]
EVIDENCE_STATES = {
    "SOURCE_FACT",
    "DETERMINISTIC_DERIVATION",
    "REVIEWED_RULE",
    "HYPOTHESIS",
    "CONFLICT",
    "UNRESOLVED",
}


def _hash_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_json(path: Path, errors: list[str]):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        errors.append(f"invalid JSON {path.name}: {exc}")
        return None


def _validate_docx(path: Path, errors: list[str]) -> None:
    required_text = [
        "EJA01 光纤入户设计逻辑逆向说明",
        "1. 结论与适用边界",
        "8. 面向开发的落地要求",
        "JAD-MAR-BAT-0003",
        "EJA-CONFLICT-006",
    ]
    try:
        with ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
        root = ElementTree.fromstring(xml)
        namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        text = "\n".join(node.text or "" for node in root.findall(".//w:t", namespace))
        missing = [item for item in required_text if item not in text]
        if missing:
            errors.append(f"DOCX missing required text: {missing}")
        if len(root.findall(".//w:tbl", namespace)) < 3:
            errors.append("DOCX contains fewer than three evidence tables")
    except (OSError, BadZipFile, KeyError, ElementTree.ParseError) as exc:
        errors.append(f"invalid DOCX: {exc}")


def _validate_workbook(path: Path, conflicts: set[str], scenarios: set[str], errors: list[str]) -> None:
    try:
        book = load_workbook(path, read_only=False, data_only=False)
    except Exception as exc:  # pragma: no cover - openpyxl raises format-specific exceptions
        errors.append(f"invalid workbook: {exc}")
        return
    if book.sheetnames != EXPECTED_SHEETS:
        errors.append(f"workbook sheets mismatch: {book.sheetnames}")
    else:
        workbook_conflicts = {
            row[0]
            for row in book["冲突台账"].iter_rows(min_row=3, values_only=True)
            if row[0]
        }
        workbook_scenarios = {
            row[0]
            for row in book["测试场景"].iter_rows(min_row=3, values_only=True)
            if row[0]
        }
        if workbook_conflicts != conflicts:
            errors.append("workbook conflict IDs do not match baseline JSON")
        if workbook_scenarios != scenarios:
            errors.append("workbook scenario IDs do not match scenario JSON")
        for sheet in book.worksheets:
            if sheet.freeze_panes != "A3" or len(sheet.tables) != 1:
                errors.append(f"workbook sheet formatting incomplete: {sheet.title}")
            for row in sheet.iter_rows():
                for cell in row:
                    if cell.data_type == "e" or cell.value in {"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A"}:
                        errors.append(f"workbook formula error at {sheet.title}!{cell.coordinate}")
    book.close()


def validate_package(source_root: Path, output_dir: Path) -> list[str]:
    """Return validation errors; an empty list means the package is valid."""

    errors: list[str] = []
    source_root = Path(source_root).resolve()
    output_dir = Path(output_dir).resolve()
    if not source_root.is_dir():
        return [f"source root does not exist: {source_root}"]
    if not output_dir.is_dir():
        return [f"output directory does not exist: {output_dir}"]

    actual_files = {path.name for path in output_dir.iterdir() if path.is_file()}
    missing_files = EXPECTED_FILES - actual_files
    unexpected_files = actual_files - EXPECTED_FILES
    if missing_files:
        errors.append(f"missing deliverables: {sorted(missing_files)}")
    if unexpected_files:
        errors.append(f"unexpected delivery files: {sorted(unexpected_files)}")
    if missing_files:
        return errors

    baseline = _load_json(output_dir / "EJA01开发基线.json", errors)
    scenarios = _load_json(output_dir / "EJA01测试场景.json", errors)
    if baseline is None or scenarios is None:
        return errors

    expected_top_keys = [
        "source_manifest",
        "control_totals",
        "entity_types",
        "relations",
        "field_provenance_rules",
        "reviewed_rules",
        "known_conflicts",
        "example_traces",
    ]
    if list(baseline) != expected_top_keys:
        errors.append("baseline top-level schema mismatch")

    actual_controls = extract_control_totals(source_root)
    if baseline.get("control_totals") != actual_controls:
        errors.append("control totals do not match frozen source data")

    manifest = baseline.get("source_manifest", {})
    if Path(manifest.get("source_root", "")).resolve() != source_root:
        errors.append("source manifest root does not match validator source root")
    for item in manifest.get("files", []):
        source_path = Path(item.get("path", ""))
        if not source_path.is_absolute() or not source_path.is_file():
            errors.append(f"invalid source manifest path: {source_path}")
            continue
        if _hash_file(source_path) != item.get("sha256"):
            errors.append(f"source hash mismatch: {source_path}")

    conflicts = baseline.get("known_conflicts", [])
    conflict_ids = {item.get("conflict_id") for item in conflicts}
    expected_conflicts = {f"EJA-CONFLICT-{index:03d}" for index in range(1, 7)}
    if conflict_ids != expected_conflicts or len(conflicts) != 6:
        errors.append(f"conflict set mismatch: {sorted(str(item) for item in conflict_ids)}")

    rule_ids = [item.get("rule_id") for item in baseline.get("field_provenance_rules", [])]
    rule_ids += [item.get("rule_id") for item in baseline.get("reviewed_rules", [])]
    if None in rule_ids or len(rule_ids) != len(set(rule_ids)):
        errors.append("rule_id values are missing or duplicated")

    for collection_name in ("relations", "field_provenance_rules", "reviewed_rules", "known_conflicts"):
        for item in baseline.get(collection_name, []):
            if item.get("status") not in EVIDENCE_STATES:
                errors.append(f"invalid evidence status in {collection_name}: {item.get('status')}")
    for item in conflicts:
        for reference in item.get("source_references", []):
            reference_path = Path(reference)
            if not reference_path.is_absolute() or not reference_path.exists():
                errors.append(f"invalid source reference: {reference}")

    traces = baseline.get("example_traces", [])
    trace_ids = {item.get("imb_id") for item in traces}
    if trace_ids != {"JAD-MAR-BAT-0003", "JAD-MAR-BAT-0001", "JAD-MAR-BAT-0044"}:
        errors.append("example trace set is incomplete")
    for trace in traces:
        if not trace.get("pbo_ids") or not trace.get("cable_ids") or not trace.get("optical_paths"):
            errors.append(f"example trace incomplete: {trace.get('imb_id')}")
        if any(not cable.startswith(("CDI-", "CTR-")) for cable in trace.get("cable_ids", [])):
            errors.append(f"example trace has invalid cable ID: {trace.get('imb_id')}")

    scenario_ids = [item.get("scenario_id") for item in scenarios]
    if len(scenario_ids) != 12 or len(scenario_ids) != len(set(scenario_ids)):
        errors.append("scenario IDs are missing or duplicated")
    scenario_id_set = set(scenario_ids)

    _validate_workbook(
        output_dir / "EJA01字段来源与开发规则.xlsx",
        conflict_ids,
        scenario_id_set,
        errors,
    )
    _validate_docx(output_dir / "EJA01设计逻辑逆向说明.docx", errors)
    if (output_dir / "README.md").stat().st_size < 500:
        errors.append("README handoff is unexpectedly short")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source_root", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    errors = validate_package(args.source_root, args.output_dir)
    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        return 1
    for label in (
        "delivery file set",
        "source hashes and control totals",
        "baseline schema and evidence states",
        "conflicts and example traces",
        "twelve mutation scenarios",
        "workbook structure and IDs",
        "DOCX structure and evidence",
    ):
        print(f"[PASS] {label}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
