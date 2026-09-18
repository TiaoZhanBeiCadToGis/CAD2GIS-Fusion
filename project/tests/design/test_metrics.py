"""Task 4 arithmetic/validation fixtures are synthetic, never human results."""

from __future__ import annotations

import csv
from copy import deepcopy
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


PROJECT = Path(__file__).resolve().parents[2]
CLI = PROJECT / "scripts" / "summarize_design_metrics.py"
TEMPLATE = PROJECT / "data/reference/design/measurement-template.csv"
FIELDS = (
    "comparison_id", "record_id", "workflow", "sample_kind", "actor",
    "input_version", "input_hash", "scope", "scenario", "rule_version",
    "evidence_ref", "seconds", "steps", "valid_demand", "covered_demand",
    "processed_candidates", "accepted_candidates", "modified_accepted_candidates",
    "revisions",
)
METRICS = (
    "time_improvement", "step_reduction", "coverage_rate", "acceptance_rate",
    "average_revisions",
)


def summarize(records):
    try:
        module = import_module("cad2gis.design.metrics")
    except ModuleNotFoundError as exc:
        if exc.name != "cad2gis.design.metrics":
            raise
        pytest.fail("Task 4 paired metrics module is not implemented")
    return module.summarize_design_metrics(records)


def pair(comparison_id="TEST-PAIR-1"):
    common = {
        "comparison_id": comparison_id,
        "sample_kind": "SYNTHETIC_TEST",
        "actor": "TEST-ACTOR-NOT-A-HUMAN-RECORD",
        "input_version": "TEST-INPUT-V1",
        "input_hash": "test-only-sha256-placeholder",
        "scope": "TEST-SCOPE",
        "scenario": "TEST-SCENARIO",
        "rule_version": "TEST-RULE-V1",
    }
    return [
        dict(common, record_id=f"{comparison_id}-M", workflow="MANUAL",
             evidence_ref="test-only/manual-log", seconds=100, steps=10),
        dict(common, record_id=f"{comparison_id}-A", workflow="ASSISTED",
             evidence_ref="test-only/assisted-log", seconds=40, steps=4,
             valid_demand=10, covered_demand=8, processed_candidates=10,
             accepted_candidates=3, modified_accepted_candidates=2, revisions=15),
    ]


def metric(result, name, kind="SYNTHETIC_TEST"):
    return result["groups"][kind]["metrics"][name]


def test_hand_calculated_pair_and_confirmed_candidate_revision_denominator():
    result = summarize(pair())
    for name, numerator, denominator, value in [
        ("time_improvement", 60, 100, 0.6),
        ("step_reduction", 6, 10, 0.6),
        ("coverage_rate", 8, 10, 0.8),
        ("acceptance_rate", 5, 10, 0.5),
        ("average_revisions", 15, 5, 3.0),
    ]:
        item = metric(result, name)
        assert item["value"] == pytest.approx(value)
        assert (item["numerator"], item["denominator"]) == (numerator, denominator)
        assert item["valid_pair_count"] == 1
        assert item["exclusions"] == []
        assert item["null_reason"] is None
    assert result["comparisons"][0]["comparable"] is True


@pytest.mark.parametrize("field", [
    "actor", "input_version", "input_hash", "scope", "scenario", "rule_version",
    "sample_kind",
])
def test_each_mismatched_comparability_field_excludes_whole_pair(field):
    records = pair()
    records[1][field] = "RULE_DEMO" if field == "sample_kind" else "TEST-DIFFERENT"
    result = summarize(records)
    comparison = result["comparisons"][0]
    assert comparison["comparable"] is False
    assert f"mismatch:{field}" in comparison["incomparability_reasons"]
    for kind in {row["sample_kind"] for row in records}:
        for name in METRICS:
            item = metric(result, name, kind)
            assert item["value"] is None
            assert item["valid_pair_count"] == 0
            assert item["null_reason"] == "no_valid_pairs"
            assert item["exclusions"][0]["record_ids"] == [row["record_id"] for row in records]
            assert f"mismatch:{field}" in item["exclusions"][0]["reasons"]


def test_pooled_totals_not_mean_percentages_and_metric_specific_exclusions():
    first, second, excluded = pair("TEST-1"), pair("TEST-2"), pair("TEST-3")
    second[0].update(seconds=900, steps=90)
    second[1].update(seconds=810, steps=81, covered_demand=None)
    excluded[0].update(seconds=0, steps=None)
    result = summarize(first + second + excluded)
    for name, numerator, denominator in [
        ("time_improvement", 150, 1000), ("step_reduction", 15, 100),
    ]:
        item = metric(result, name)
        assert item["value"] == pytest.approx(0.15)
        assert (item["numerator"], item["denominator"]) == (numerator, denominator)
        assert item["valid_pair_count"] == 2
        assert [entry["comparison_id"] for entry in item["exclusions"]] == ["TEST-3"]
    coverage = metric(result, "coverage_rate")
    assert (coverage["numerator"], coverage["denominator"]) == (16, 20)
    assert coverage["valid_pair_count"] == 2
    assert coverage["exclusions"][0]["comparison_id"] == "TEST-2"
    assert "missing:ASSISTED.covered_demand" in coverage["exclusions"][0]["reasons"]


@pytest.mark.parametrize("field,name", [("seconds", "time_improvement"), ("steps", "step_reduction")])
@pytest.mark.parametrize("value,reason", [(0, "zero_denominator"), (None, "missing_denominator"),
                                         ("", "missing_denominator"), ("NULL", "missing_denominator")])
def test_manual_zero_or_missing_is_null_with_auditable_reason(field, name, value, reason):
    records = pair()
    records[0][field] = value
    result = summarize(records)
    item = result["comparisons"][0]["metrics"][name]
    assert item["value"] is None
    assert item["null_reason"] == reason
    assert item["denominator"] == (0 if value == 0 else None)
    assert item["valid_pair_count"] == 0
    assert metric(result, name)["exclusions"][0]["reasons"]


def test_assisted_zero_is_valid_and_negative_improvement_is_not_clamped():
    records = pair()
    records[1].update(seconds=0, steps=0, covered_demand=0,
                      accepted_candidates=0, modified_accepted_candidates=0, revisions=0)
    result = summarize(records)
    assert metric(result, "time_improvement")["value"] == 1
    assert metric(result, "step_reduction")["value"] == 1
    assert metric(result, "coverage_rate")["value"] == 0
    assert metric(result, "acceptance_rate")["value"] == 0
    assert result["comparisons"][0]["metrics"]["average_revisions"]["null_reason"] == "zero_denominator"
    records[1].update(seconds=150, steps=15)
    result = summarize(records)
    assert metric(result, "time_improvement")["value"] == -0.5
    assert metric(result, "step_reduction")["value"] == -0.5


@pytest.mark.parametrize("index,reason", [(0, "missing_workflow:ASSISTED"), (1, "missing_workflow:MANUAL")])
def test_unpaired_records_remain_visible_without_fabricated_improvement(index, reason):
    result = summarize([pair()[index]])
    for name in METRICS:
        item = metric(result, name)
        assert item["value"] is None
        assert item["valid_pair_count"] == 0
        assert reason in item["exclusions"][0]["reasons"]


@pytest.mark.parametrize("name,updates,reason", [
    ("time_improvement", {"seconds": None}, "missing_numerator"),
    ("step_reduction", {"steps": None}, "missing_numerator"),
    ("coverage_rate", {"valid_demand": None}, "missing_denominator"),
    ("coverage_rate", {"valid_demand": 0, "covered_demand": 0}, "zero_denominator"),
    ("coverage_rate", {"covered_demand": None}, "missing_numerator"),
    ("acceptance_rate", {"processed_candidates": None}, "missing_denominator"),
    ("acceptance_rate", {"processed_candidates": 0, "accepted_candidates": 0,
                         "modified_accepted_candidates": 0}, "zero_denominator"),
    ("acceptance_rate", {"accepted_candidates": None}, "missing_numerator"),
    ("acceptance_rate", {"modified_accepted_candidates": None}, "missing_numerator"),
    ("average_revisions", {"accepted_candidates": None}, "missing_denominator"),
    ("average_revisions", {"modified_accepted_candidates": None}, "missing_denominator"),
    ("average_revisions", {"accepted_candidates": 0,
                          "modified_accepted_candidates": 0}, "zero_denominator"),
    ("average_revisions", {"revisions": None}, "missing_numerator"),
])
def test_missing_or_zero_components_do_not_become_zero_observations(name, updates, reason):
    records = pair()
    records[1].update(updates)
    result = summarize(records)
    item = result["comparisons"][0]["metrics"][name]
    assert item["value"] is None
    assert item["null_reason"] == reason
    assert item["exclusions"][0]["reasons"]
    assert metric(result, name)["valid_pair_count"] == 0


def test_empty_input_keeps_separate_empty_sample_groups_with_null_reasons():
    result = summarize([])
    assert result["record_count"] == 0
    assert result["comparisons"] == []
    assert set(result["groups"]) == {"REAL_CASE", "SYNTHETIC_TEST", "RULE_DEMO"}
    for group in result["groups"].values():
        assert group["record_count"] == group["comparison_count"] == 0
        for item in group["metrics"].values():
            assert item["value"] is None
            assert item["numerator"] is item["denominator"] is None
            assert item["null_reason"] == "no_valid_pairs"


def test_rule_demo_stays_separate_and_real_case_has_no_invented_records():
    synthetic, demo = pair("TEST-SYNTH"), pair("TEST-DEMO")
    for row in demo:
        row["sample_kind"] = "RULE_DEMO"
    demo[1].update(seconds=90, steps=9)
    result = summarize(synthetic + demo)
    assert metric(result, "time_improvement")["value"] == 0.6
    assert metric(result, "time_improvement", "RULE_DEMO")["value"] == 0.1
    assert result["groups"]["REAL_CASE"]["record_count"] == 0
    assert "metrics" not in result  # No cross-kind aggregate masquerading as accuracy.


@pytest.mark.parametrize("field", FIELDS[11:])
@pytest.mark.parametrize("value", [False, True, -1, "-1", float("nan"), float("inf"),
                                   float("-inf"), "NaN", "Infinity", "false", "true", "oops"])
def test_invalid_numbers_reject_dataset_instead_of_silently_shrinking_denominators(field, value):
    records = pair()
    records[1][field] = value
    with pytest.raises(ValueError, match=field):
        summarize(records)


@pytest.mark.parametrize("field", FIELDS[12:])
@pytest.mark.parametrize("value", [0.5, "1.25"])
def test_counts_are_integral_including_steps(field, value):
    records = pair()
    records[1][field] = value
    with pytest.raises(ValueError, match=field):
        summarize(records)


@pytest.mark.parametrize("updates", [
    {"covered_demand": 11}, {"accepted_candidates": 11},
    {"accepted_candidates": 9, "modified_accepted_candidates": 2},
    {"accepted_candidates": None, "modified_accepted_candidates": 11},
    {"accepted_candidates": 11, "modified_accepted_candidates": None},
])
def test_counts_cannot_exceed_known_totals_even_when_other_category_is_unknown(updates):
    records = pair()
    records[1].update(updates)
    with pytest.raises(ValueError, match="exceed"):
        summarize(records)


@pytest.mark.parametrize("field", FIELDS[:11])
@pytest.mark.parametrize("value", [None, "", "NULL", False])
def test_required_identity_and_evidence_are_not_unknown_or_false(field, value):
    records = pair()
    records[0][field] = value
    with pytest.raises(ValueError, match=field):
        summarize(records)


@pytest.mark.parametrize("field", FIELDS[:13])
def test_required_keys_cannot_be_omitted(field):
    records = pair()
    del records[0][field]
    with pytest.raises(ValueError, match=field):
        summarize(records)


@pytest.mark.parametrize("field,value", [("workflow", "AUTO"), ("sample_kind", "REAL")])
def test_unknown_enumerations_are_rejected(field, value):
    records = pair()
    records[0][field] = value
    with pytest.raises(ValueError, match=field):
        summarize(records)


@pytest.mark.parametrize("mode", ["record_id", "MANUAL", "ASSISTED", "two_pairs"])
def test_duplicate_identifiers_and_pair_workflows_are_rejected(mode):
    records = pair()
    if mode == "record_id":
        records[1]["record_id"] = records[0]["record_id"]
    else:
        extra = pair()
        for row in extra:
            row["record_id"] += "-DUPLICATE"
        records += extra if mode == "two_pairs" else [row for row in extra if row["workflow"] == mode]
    with pytest.raises(ValueError, match="duplicate"):
        summarize(records)


@pytest.mark.parametrize("records", [None, {}, [None], [False]])
def test_invalid_record_containers_raise_value_error(records):
    with pytest.raises(ValueError):
        summarize(records)


def test_numeric_strings_preserve_exact_integer_counts_and_fractional_seconds():
    records = pair()
    records[0].update(seconds="100.5", steps="9007199254740993")
    records[1].update(seconds="40.2", steps="0", accepted_candidates="3.0")
    result = summarize(records)
    assert metric(result, "time_improvement")["value"] == pytest.approx(0.6)
    assert metric(result, "step_reduction")["denominator"] == 9007199254740993
    assert metric(result, "step_reduction")["value"] == 1


def test_finite_inputs_cannot_produce_nonfinite_aggregate_or_ratio():
    records = pair("TEST-1") + pair("TEST-2")
    for row in records:
        row["seconds"] = 1e308 if row["workflow"] == "MANUAL" else 0
    with pytest.raises(ValueError, match="finite|overflow"):
        summarize(records)
    records = pair()
    records[0]["seconds"] = 5e-324
    records[1]["seconds"] = 1e308
    with pytest.raises(ValueError, match="finite|overflow"):
        summarize(records)


def test_pure_summary_keeps_source_provenance_and_does_not_alias_input():
    records = pair()
    before = deepcopy(records)
    result = summarize(records)
    assert records == before
    for source, saved in zip(records, result["records"]):
        for field in FIELDS[:11]:
            assert saved[field] == source[field]
    result["records"][0]["actor"] = "TEST-CHANGED"
    assert records == before
    json.dumps(summarize(records), allow_nan=False)


def write_csv(path, records, encoding="utf-8", fields=FIELDS):
    with path.open("w", encoding=encoding, newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


def run_cli(source, output):
    return subprocess.run(
        [sys.executable, str(CLI), "--input", str(source), "--output", str(output)],
        cwd=source.parent,
        env={**os.environ, "PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8"},
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
    )


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_real_cli_subprocess_reads_utf8_csv_and_writes_strict_json(tmp_path, encoding):
    source, output = tmp_path / "records.csv", tmp_path / "summary.json"
    records = pair()
    for row in records:
        row["scope"] = "合成测试范围"
    write_csv(source, records, encoding)
    before = source.read_bytes()
    completed = run_cli(source, output)
    assert completed.returncode == 0, completed.stderr
    result = json.loads(output.read_text(encoding="utf-8"), parse_constant=lambda value: pytest.fail(value))
    assert metric(result, "time_improvement")["value"] == 0.6
    assert result["records"][0]["scope"] == "合成测试范围"
    assert source.read_bytes() == before


@pytest.mark.parametrize("bad_input", ["nan", "false", "count", "duplicate", "header", "extra", "short", "quotes"])
@pytest.mark.parametrize("existing_output", [False, True])
def test_real_cli_input_errors_are_nonzero_and_never_create_or_overwrite_output(tmp_path, bad_input, existing_output):
    source, output = tmp_path / "records.csv", tmp_path / "summary.json"
    records = pair()
    if bad_input in {"nan", "false", "count"}:
        records[1]["seconds" if bad_input != "count" else "covered_demand"] = {
            "nan": "NaN", "false": "false", "count": 11,
        }[bad_input]
    if bad_input == "duplicate":
        records.append(records[1])
    write_csv(source, records)
    if bad_input == "header":
        source.write_text("comparison_id,comparison_id\nTEST-1,TEST-1\n", encoding="utf-8")
    elif bad_input == "extra":
        with source.open("a", encoding="utf-8") as handle:
            handle.write(",".join(["unexpected"] * (len(FIELDS) + 1)) + "\n")
    elif bad_input == "short":
        with source.open("a", encoding="utf-8") as handle:
            handle.write("TEST-SHORT\n")
    elif bad_input == "quotes":
        with source.open("a", encoding="utf-8") as handle:
            handle.write('"unterminated\n')
    if existing_output:
        output.write_bytes(b"existing output must survive")
    before = source.read_bytes()
    completed = run_cli(source, output)
    assert completed.returncode != 0
    assert "error" in completed.stderr.lower()
    assert source.read_bytes() == before
    if existing_output:
        assert output.read_bytes() == b"existing output must survive"
    else:
        assert not output.exists()


def test_real_cli_refuses_existing_output_and_same_input_path(tmp_path):
    source, output = tmp_path / "records.csv", tmp_path / "summary.json"
    write_csv(source, pair())
    output.write_bytes(b"do not replace")
    completed = run_cli(source, output)
    assert completed.returncode != 0
    assert "already exists" in completed.stderr.lower()
    assert output.read_bytes() == b"do not replace"
    before = source.read_bytes()
    assert run_cli(source, source).returncode != 0
    assert source.read_bytes() == before


def test_empty_header_template_has_no_human_records_and_runs_in_real_cli(tmp_path):
    assert TEMPLATE.is_file(), "Task 4 empty header template is not implemented"
    with TEMPLATE.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == list(FIELDS)
        assert list(reader) == []
    completed = run_cli(TEMPLATE, tmp_path / "empty-summary.json")
    assert completed.returncode == 0, completed.stderr
    result = json.loads((tmp_path / "empty-summary.json").read_text(encoding="utf-8"))
    assert result["record_count"] == 0
    assert metric(result, "time_improvement", "REAL_CASE")["value"] is None
