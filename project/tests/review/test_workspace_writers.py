from __future__ import annotations

import json
from pathlib import Path

import pyogrio
import pytest

from cad2gis.review.workspace import ReviewWorkspace, ReviewWorkspaceError

from .conftest import sha256


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _gpkg_ids(path: Path) -> set[str]:
    result: set[str] = set()
    for layer, _geometry_type in pyogrio.list_layers(path):
        frame = pyogrio.read_dataframe(path, layer=layer, read_geometry=False)
        if "finding_id" in frame:
            result.update(str(value) for value in frame["finding_id"])
    return result


def test_workspace_writes_consistent_atomic_artifacts_and_preserves_source(review_job):
    source = review_job / "gpkg" / "facts.gpkg"
    before = sha256(source)

    workspace = ReviewWorkspace.open(review_job, profile_name="eight_layer")
    run = workspace.analyze("CONVERSION")
    root = review_job / "review" / "runs" / run.review_run_id
    payload = _json(root / "review.json")
    json_ids = {item["finding_id"] for item in payload["findings"]}

    assert json_ids == _gpkg_ids(root / "review.gpkg")
    assert set(pyogrio.list_layers(root / "review.gpkg")[:, 0]) == {
        "review_point", "review_line", "review_polygon", "review_table"
    }
    html = (root / "review.html").read_text(encoding="utf-8")
    assert all(finding_id in html for finding_id in json_ids)
    assert _json(root / "review_metrics.json")["accuracy"] is None
    assert _json(root / "decisions.json") == {
        "schema_version": "1.0", "review_run_id": run.review_run_id,
        "revision": 0, "entries": [],
    }
    manifest = _json(root / "run_manifest.json")
    assert manifest["publication_status"] == "VALIDATED"
    assert set(manifest["files"]) == {
        "review.json", "review.gpkg", "review.html", "review_metrics.json",
        "decisions.json",
    }
    assert len(run.evaluations) == 17
    assert sha256(source) == before


def test_analyze_is_idempotent_for_the_same_version(review_job):
    workspace = ReviewWorkspace.open(review_job, profile_name="eight_layer")
    first = workspace.analyze("CONVERSION")
    manifest_path = review_job / "review" / "runs" / first.review_run_id / "run_manifest.json"
    before = manifest_path.read_bytes()

    second = workspace.analyze("CONVERSION")

    assert second == first
    assert manifest_path.read_bytes() == before
    assert not list((review_job / "review" / "runs").glob("*.tmp"))


def test_decision_is_append_only_revision_checked_and_version_pinned(review_job):
    workspace = ReviewWorkspace.open(review_job, profile_name="eight_layer")
    run = workspace.analyze("CONVERSION")
    finding = run.findings[0]

    first = workspace.record_decision(
        run.review_run_id, finding.finding_id, "CONFIRMED", "TL",
        "checked source evidence", expected_revision=0,
    )
    assert first.revision == 1
    assert first.finding_id == finding.finding_id
    with pytest.raises(ReviewWorkspaceError, match="REVIEW_REVISION_CONFLICT"):
        workspace.record_decision(
            run.review_run_id, finding.finding_id, "RESOLVED", "TL",
            "stale update", expected_revision=0,
        )
    journal = _json(
        review_job / "review" / "runs" / run.review_run_id / "decisions.json"
    )
    assert journal["revision"] == 1
    assert [item["decision"] for item in journal["entries"]] == ["CONFIRMED"]


def test_summary_exposes_relative_artifacts_and_latest_decisions(review_job):
    workspace = ReviewWorkspace.open(review_job, profile_name="eight_layer")
    run = workspace.analyze("CONVERSION")
    finding = run.findings[0]
    workspace.record_decision(
        run.review_run_id, finding.finding_id, "NEEDS_INFORMATION", "TL",
        "awaiting field record", expected_revision=0,
    )

    summary = workspace.summary()

    assert summary["review_run_id"] == run.review_run_id
    assert summary["decision_revision"] == 1
    assert summary["latest_decisions"][finding.finding_id]["decision"] == "NEEDS_INFORMATION"
    assert summary["artifacts"]["json"].startswith("review/runs/")
    assert str(review_job) not in json.dumps(summary, ensure_ascii=False)


@pytest.mark.parametrize("decision", ["ACCEPT", "", "PASS"])
def test_decisions_reject_non_review_states(review_job, decision):
    workspace = ReviewWorkspace.open(review_job, profile_name="eight_layer")
    run = workspace.analyze("CONVERSION")
    with pytest.raises(ReviewWorkspaceError, match="REVIEW_DECISION_INVALID"):
        workspace.record_decision(
            run.review_run_id, run.findings[0].finding_id, decision, "TL", "reason",
            expected_revision=0,
        )
