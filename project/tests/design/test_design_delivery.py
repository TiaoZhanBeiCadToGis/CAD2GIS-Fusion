"""Candidate handoff checks use synthetic packages, never formal GIS facts."""
from importlib import import_module
import json
from pathlib import Path
import subprocess
import sys

import pytest
from shapely.geometry import LineString, Point, Polygon

from cad2gis.design.models import (
    CandidateObject, CandidateRelation, ConstraintResult, DesignStatus, Scenario, ScoreBreakdown,
)
from cad2gis.design.writers import write_candidate_package


def scenario():
    common = dict(scenario_id="demo", candidate_kind="DESIGN_CANDIDATE",
                  source_objects=["synthetic-source"], generation_rule="synthetic-rule",
                  design_reason="Synthetic fixture only", input_version="input-v1", rule_version="rules-v1",
                  confidence=0.5)
    return Scenario(scenario_id="demo", mode="COMPLETION", spatial_status="RELATIVE_SPACE",
                    input_version="input-v1", rule_version="rules-v1", input_manifest_ref="synthetic/manifest",
                    profile="SYNTHETIC_TEST", candidate_objects=[CandidateObject(
                        candidate_id="box", feature_type="BOITE", proposed_geometry=Point(1, 2),
                        constraint_results=[ConstraintResult("TEST_EVIDENCE", "PASS", True,
                                                             candidate_ids=["box"])],
                        attributes={"construction_method": None}, **common)])


def package(tmp_path, value=None, **kwargs):
    path = tmp_path / "package"
    write_candidate_package([value if value is not None else scenario()], path, **kwargs)
    return path


@pytest.fixture
def validate():
    def run(path):
        try:
            api = import_module("cad2gis.design.validation")
        except ModuleNotFoundError:
            pytest.fail("candidate delivery validator is not implemented")
        return api.validate_design_delivery(path)
    return run


def codes(report):
    return {item["code"] for item in report["errors"]}


def test_valid_package_report_is_readonly_and_does_not_certify_source_facts(validate, tmp_path):
    path = package(tmp_path)
    before = {p.name: p.read_bytes() for p in path.iterdir()}
    report = validate(path)
    assert report["ok"] and report["all_candidates_acceptable"]
    assert report["scope"] == "CANDIDATE_PACKAGE"
    assert report["sample_kind"] == "SYNTHETIC_TEST"
    assert report["publication_status"] == "NOT_PUBLISHED"
    assert report["counts"] == {"scenarios": 1, "objects": 1, "relations": 0, "candidates": 1}
    assert report["status_counts"] == {"CANDIDATE": 1}
    assert report["scenarios"][0]["input_version"] == "input-v1"
    for check in ("source_facts", "external_references", "fdt_ports", "qgis_project", "review_history", "publication_diff"):
        assert report["external_checks"][check] == "NOT_CHECKED"
    assert before == {p.name: p.read_bytes() for p in path.iterdir()}
    assert report == validate(path)


@pytest.mark.parametrize("kind", ["hash", "missing", "malformed", "source_objects"])
def test_malformed_packages_are_structured_failures(validate, tmp_path, kind):
    path = package(tmp_path)
    if kind == "missing":
        (path / "proposed_design.gpkg").unlink()
    elif kind == "hash":
        (path / "design_summary.json").write_text("{}", encoding="utf-8")
    elif kind == "malformed":
        (path / "run_manifest.json").write_text("{", encoding="utf-8")
    else:
        import hashlib
        summary_file = path / "design_summary.json"
        summary = json.loads(summary_file.read_text(encoding="utf-8"))
        del summary["scenarios"][0]["candidate_objects"][0]["source_objects"]
        payload = json.dumps(summary).encode("utf-8")
        summary_file.write_bytes(payload)
        manifest_file = path / "run_manifest.json"
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        manifest["files"]["design_summary.json"] = {"sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}
        manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    report = validate(path)
    assert not report["ok"] and not report["all_candidates_acceptable"]
    assert "INVALID_PACKAGE" in codes(report)
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize(("feature_type", "geometry"), [
    ("CABLE", Polygon([(0, 0), (1, 0), (0, 1)])),
    ("SITE", LineString([(0, 0), (1, 1)])),
    ("ZPM", Point(1, 2)), ("UNKNOWN", Point(1, 2)),
])
def test_wrong_proposed_geometry_is_rejected(validate, tmp_path, feature_type, geometry):
    value = scenario()
    value.candidate_objects[0].feature_type = feature_type
    value.candidate_objects[0].proposed_geometry = geometry
    report = validate(package(tmp_path, value))
    assert not report["ok"] and not report["all_candidates_acceptable"]
    assert codes(report) & {"GEOMETRY_TYPE_MISMATCH", "UNKNOWN_FEATURE_TYPE"}


@pytest.mark.parametrize("mutation", ["empty", "fail", "invalidated", "ambiguous", "published"])
def test_approval_contradictions_are_errors(validate, tmp_path, mutation):
    value = scenario()
    candidate = value.candidate_objects[0]
    candidate.design_status = DesignStatus.APPROVED
    kwargs = {}
    if mutation == "empty":
        candidate.constraint_results = []
    elif mutation == "fail":
        candidate.constraint_results = [ConstraintResult("TEST", "FAIL", True)]
    elif mutation == "invalidated":
        candidate.constraint_results[0].details = {"review_invalidation": {"reason": "edited"}}
    elif mutation == "ambiguous":
        other = CandidateObject.from_record(candidate.to_record())
        other.candidate_id = "other"
        value.candidate_objects.append(other)
        kwargs["alternatives"] = {"demo": {"box": ["other"]}}
    else:
        candidate.design_status = DesignStatus.PUBLISHED
    report = validate(package(tmp_path, value, **kwargs))
    assert not report["ok"]
    assert codes(report) & {"APPROVAL_CONTRADICTION", "UNSUPPORTED_PUBLICATION"}


def test_blocked_candidate_can_be_a_valid_handoff_package(validate, tmp_path):
    value = scenario()
    value.candidate_objects[0].constraint_results = [ConstraintResult("CAPACITY", "UNVERIFIABLE", True)]
    report = validate(package(tmp_path, value))
    assert report["ok"] and not report["all_candidates_acceptable"]
    assert "HARD_CONSTRAINT:CAPACITY:UNVERIFIABLE" in report["scenarios"][0]["candidates"][0]["acceptance_blockers"]


@pytest.mark.parametrize("mutation", ["eligible_with_fail", "score_with_missing", "eligible_reasons"])
def test_contradictory_scores_fail(validate, tmp_path, mutation):
    value = scenario()
    score = ScoreBreakdown(components={"coverage": 0.8}, eligible=True, total_score=0.8)
    if mutation == "eligible_with_fail":
        value.candidate_objects[0].constraint_results = [ConstraintResult("TEST", "FAIL", True)]
    elif mutation == "score_with_missing":
        score.components["coverage"] = None
    else:
        score.ineligible_reasons = ["blocked"]
    report = validate(package(tmp_path, value, scores={"demo": score}))
    assert not report["ok"] and "SCORE_CONTRADICTION" in codes(report)


def test_constraint_cannot_reference_unknown_candidate(validate, tmp_path):
    value = scenario()
    value.candidate_objects[0].constraint_results[0].candidate_ids = ["not-present"]
    report = validate(package(tmp_path, value))
    assert not report["ok"] and "UNKNOWN_CONSTRAINT_CANDIDATE" in codes(report)


def test_external_relation_is_explicitly_unverified_not_inferred_from_source_list(validate, tmp_path):
    value = scenario()
    common = value.candidate_objects[0].to_record()
    value.candidate_relations.append(CandidateRelation(
        **{k: common[k] for k in ("scenario_id", "candidate_kind", "source_objects", "generation_rule",
                                 "design_reason", "input_version", "rule_version", "confidence")},
        candidate_id="relation", relation_type="FEEDS", source_object_id="box", target_object_id="synthetic-source",
        constraint_results=[ConstraintResult("TEST", "PASS", True)]))
    report = validate(package(tmp_path, value))
    assert report["ok"] and not report["all_candidates_acceptable"]
    relation = report["scenarios"][0]["candidates"][1]
    assert relation["external_object_ids"] == ["synthetic-source"]
    assert "EXTERNAL_REFERENCES_NOT_CHECKED" in relation["acceptance_blockers"]


def test_empty_and_geometry_missing_remain_visible(validate, tmp_path):
    empty = tmp_path / "empty"
    write_candidate_package([], empty)
    report = validate(empty)
    assert report["ok"] and report["counts"]["candidates"] == 0
    assert not report["all_candidates_acceptable"]
    value = scenario()
    value.candidate_objects[0].proposed_geometry = None
    report = validate(package(tmp_path, value))
    assert report["ok"] and not report["all_candidates_acceptable"]
    assert "MISSING_GEOMETRY" in report["scenarios"][0]["candidates"][0]["acceptance_blockers"]


@pytest.mark.parametrize("status", [DesignStatus.APPROVED, DesignStatus.REJECTED])
def test_terminal_snapshot_is_valid_without_claiming_accept_action_available(validate, tmp_path, status):
    value = scenario()
    value.candidate_objects[0].design_status = status
    report = validate(package(tmp_path, value))
    assert report["ok"] and not report["all_candidates_acceptable"]
    assert f"TERMINAL_STATE:{status.value}" in report["scenarios"][0]["candidates"][0]["acceptance_blockers"]


def test_missing_external_evidence_is_not_a_proven_approval_contradiction(validate, tmp_path):
    value = scenario()
    common = value.candidate_objects[0].to_record()
    value.candidate_relations.append(CandidateRelation(
        **{k: common[k] for k in ("scenario_id", "candidate_kind", "source_objects", "generation_rule",
                                 "design_reason", "input_version", "rule_version", "confidence")},
        candidate_id="relation", relation_type="FEEDS", source_object_id="box", target_object_id="external-fact",
        design_status=DesignStatus.APPROVED, constraint_results=[ConstraintResult("TEST", "PASS", True)]))
    report = validate(package(tmp_path, value))
    assert report["ok"] and not report["all_candidates_acceptable"]
    assert report["external_checks"]["external_references"] == "NOT_CHECKED"
    assert "APPROVAL_CONTRADICTION" not in codes(report)


def test_source_footprint_is_not_mistaken_for_proposed_point_geometry(validate, tmp_path):
    value = scenario()
    value.candidate_objects[0].original_geometry = Polygon([(0, 0), (1, 0), (0, 1)])
    report = validate(package(tmp_path, value))
    assert report["ok"]


def test_review_consumer_rejects_self_referential_alternatives(validate, tmp_path):
    report = validate(package(tmp_path, alternatives={"demo": {"box": ["box"]}}))
    assert not report["ok"] and "INVALID_PACKAGE" in codes(report)


@pytest.mark.parametrize("kind", ["self_loop", "relation_endpoint"])
def test_relation_structural_errors_fail_even_if_reported_constraint_passes(validate, tmp_path, kind):
    value = scenario()
    common = value.candidate_objects[0].to_record()
    value.candidate_relations.append(CandidateRelation(
        **{k: common[k] for k in ("scenario_id", "candidate_kind", "source_objects", "generation_rule",
                                 "design_reason", "input_version", "rule_version", "confidence")},
        candidate_id="relation", relation_type="FEEDS", source_object_id="box",
        target_object_id="box" if kind == "self_loop" else "relation",
        constraint_results=[ConstraintResult("TEST", "PASS", True)]))
    report = validate(package(tmp_path, value))
    assert not report["ok"]
    assert codes(report) & {"RELATION_SELF_LOOP", "RELATION_ENDPOINT_IS_RELATION"}


def cli(path, *args):
    script = Path(__file__).resolve().parents[2] / "scripts" / "validate_design_delivery.py"
    return subprocess.run([sys.executable, str(script), str(path), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8")


def test_cli_reports_pass_blocked_and_malformed_without_tracebacks(tmp_path):
    path = package(tmp_path)
    result = cli(path, "--require-acceptable")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["ok"]
    blocked = scenario()
    blocked.candidate_objects[0].constraint_results = []
    blocked_path = package(tmp_path / "blocked", blocked)
    result = cli(blocked_path, "--require-acceptable")
    assert result.returncode == 1 and json.loads(result.stdout)["ok"]
    assert cli(blocked_path).returncode == 0
    result = cli(tmp_path / "absent")
    assert result.returncode == 1 and not json.loads(result.stdout)["ok"]
    assert "Traceback" not in result.stderr


def test_cli_report_output_is_exclusive_and_outside_input(tmp_path):
    path = package(tmp_path)
    output = tmp_path / "报告.json"
    result = cli(path, "--output", output)
    assert result.returncode == 0, result.stderr
    original = output.read_bytes()
    assert cli(path, "--output", output).returncode == 2
    assert output.read_bytes() == original
    assert cli(path, "--output", path / "report.json").returncode == 2
    assert not (path / "report.json").exists()


def test_oversized_numeric_score_is_a_structured_package_error(validate, tmp_path):
    import hashlib
    path = package(tmp_path)
    summary_path = path / "design_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["scores"] = {"demo": {"eligible": True, "components": {"coverage": 10**1000}, "total_score": None}}
    payload = json.dumps(summary).encode("utf-8")
    summary_path.write_bytes(payload)
    manifest_path = path / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["design_summary.json"] = {"sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    report = validate(path)
    assert not report["ok"] and "INVALID_PACKAGE" in codes(report)
    result = cli(path)
    assert result.returncode == 1 and not json.loads(result.stdout)["ok"]
    assert "Traceback" not in result.stderr


def test_invalid_crs_returns_readonly_structured_api_and_cli_report(validate, tmp_path):
    import hashlib
    from cad2gis.design.models import SpatialStatus

    value = scenario()
    value.spatial_status = SpatialStatus.GEOREFERENCED
    path = package(tmp_path, value, output_crs="EPSG:4326")
    summary_path = path / "design_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["output_crs"] = "NOT_A_VALID_CRS"
    payload = json.dumps(summary).encode("utf-8")
    summary_path.write_bytes(payload)
    manifest_path = path / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["output_crs"] = summary["output_crs"]
    manifest["files"]["design_summary.json"] = {
        "sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    before = {p.name: p.read_bytes() for p in path.iterdir()}

    report = validate(path)
    assert not report["ok"] and not report["all_candidates_acceptable"]
    assert "INVALID_PACKAGE" in codes(report)
    assert "CRSError" in report["errors"][0]["message"]
    json.dumps(report, allow_nan=False)
    output = tmp_path / "invalid-crs-report.json"
    result = cli(path, "--output", output)
    assert result.returncode == 1 and json.loads(result.stdout) == report
    assert json.loads(output.read_text(encoding="utf-8")) == report
    assert "Traceback" not in result.stderr
    assert before == {p.name: p.read_bytes() for p in path.iterdir()}
