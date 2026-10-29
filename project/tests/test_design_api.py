from __future__ import annotations

import json
import os
import sqlite3
import subprocess

import pytest
import yaml
from fastapi.testclient import TestClient

from tests.design.test_network_graph import routing_profile, supported_package


@pytest.fixture
def design_api(tmp_path, monkeypatch):
    from cad2gis.design import workspace as workspace_module
    from services import conversion_api

    output_root = tmp_path / "output"
    job_id = "completed-design-job"
    job_root = output_root / job_id
    job_root.mkdir(parents=True)
    package = supported_package()
    gpkg = job_root / "facts.gpkg"
    for index, (layer, frame) in enumerate(package.layers.items()):
        frame.to_file(
            gpkg,
            layer=layer,
            driver="GPKG",
            mode="w" if index == 0 else "a",
        )
    (job_root / "audit_report.json").write_text(
        json.dumps({"converter_version": "test"}), encoding="utf-8"
    )
    conversion_manifest = {
        "contract_version": "1.0",
        "conversion_run_id": "input-v1",
        "source": {"name": "synthetic.dwg", "sha256": "B" * 64},
        "converter": {
            "engine": "test",
            "version": "test",
            "rule_version": "conversion-v1",
            "semantic_profile": "",
        },
        "crs": {"source_epsg": 32631, "target_epsg": 32631},
        "layer_counts": {
            name: len(frame) for name, frame in package.layers.items()
        },
        "layer_absence_reasons": {},
        "artifacts": {
            "geopackage": "facts.gpkg",
            "audit_report": "audit_report.json",
        },
        "quality_gate": {"passed": True, "error_count": 0},
        "unresolved": {"review_feature_count": 0, "review_queue_count": 0},
        "publication_status": "STAGING",
    }
    (job_root / "conversion_manifest.json").write_text(
        json.dumps(conversion_manifest), encoding="utf-8"
    )
    (job_root / "job.json").write_text(
        json.dumps({"job_id": job_id, "status": "completed"}), encoding="utf-8"
    )

    profile_root = tmp_path / "design-profiles"
    profile_root.mkdir()
    profile = routing_profile()
    profile["source_scope"] = {
        "reviewed_drawing_sha256": "B" * 64,
        "review_status": "REVIEWED_FOR_DESIGN",
        "reviewed_decisions": ["SYNTHETIC_SUPPORTED_ROUTE"],
    }
    (profile_root / "synthetic-supported-route.yaml").write_text(
        yaml.safe_dump(profile, sort_keys=False), encoding="utf-8"
    )

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", output_root)
    monkeypatch.setattr(workspace_module, "_DESIGN_PROFILE_ROOT", profile_root)
    conversion_api._JOBS.clear()
    with TestClient(conversion_api.app) as client:
        yield client, conversion_api, job_id
    conversion_api._JOBS.clear()


def _unconnected_gap(summary):
    return next(
        item for item in summary["gaps"] if item["kind"] == "UNCONNECTED_PREMISE"
    )


def test_completed_job_can_analyze_and_read_design_summary(design_api):
    client, _api, job_id = design_api

    created = client.post(f"/jobs/{job_id}/design/analyze")

    assert created.status_code == 200, created.text
    body = created.json()
    assert body["stage"] == "GAPS_ANALYZED"
    assert body["counts"]["UNCONNECTED_PREMISE"] == 1
    assert body["input_version"] == "input-v1"
    assert body["rule_version"] == "DESIGN-ROUTING-TEST-1"
    assert client.get(f"/jobs/{job_id}/design").json() == body


def test_drop_api_executes_route_options_and_exposes_candidate_costs(design_api):
    client, api, job_id = design_api
    summary = client.post(f"/jobs/{job_id}/design/analyze").json()
    gap = _unconnected_gap(summary)
    source = api.OUTPUT_ROOT / job_id / "facts.gpkg"
    import hashlib
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    response = client.post(f"/jobs/{job_id}/design/scenarios", json={
        "mode": "COMPLETION", "selected_gap_ids": [gap["gap_id"]],
        "routing_options": {"route_policy": "SHORTEST_VALID", "max_free_span_m": 6},
    })
    assert response.status_code == 200, response.text
    candidate = response.json()["generated_scenario"]["candidate_objects"][0]
    assert candidate["extensions"]["route_length_m"] == pytest.approx(5 + 29 ** .5)
    assert candidate["attributes"]["ROUTE_POLICY"] == "SHORTEST_VALID"
    assert candidate["extensions"]["route_cost"]["existing_carrier_m"] == pytest.approx(5)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_drop_api_rejects_unrecognized_or_nonfinite_constraints(design_api):
    client, _api, job_id = design_api
    gap = _unconnected_gap(client.post(f"/jobs/{job_id}/design/analyze").json())
    for options in [{"max_free_span_m": -1}, {"max_total_length_m": True}, {"max_free_span_m": "ten"}, {"unknown": 1}]:
        response = client.post(f"/jobs/{job_id}/design/scenarios", json={
            "mode": "COMPLETION", "selected_gap_ids": [gap["gap_id"]], "routing_options": options,
        })
        assert response.status_code == 400, response.text


def test_design_api_runs_scenario_review_version_and_gap_decision(design_api):
    client, _api, job_id = design_api
    summary = client.post(f"/jobs/{job_id}/design/analyze").json()
    gap = _unconnected_gap(summary)

    scenario_response = client.post(
        f"/jobs/{job_id}/design/scenarios",
        json={"mode": "COMPLETION", "selected_gap_ids": [gap["gap_id"]]},
    )
    assert scenario_response.status_code == 200
    scenario_body = scenario_response.json()
    scenario = scenario_body["generated_scenario"]
    candidate = scenario["candidate_objects"][0]
    assert scenario_body["stage"] == "SCENARIOS_GENERATED"

    review_payload = {
        "operation": "PREVIEW",
        "scenario_id": scenario["scenario_id"],
        "candidate_id": candidate["candidate_id"],
        "action": "ACCEPT",
        "actor": "TL",
        "reason": "Reviewed evidence, route, and available port budget.",
        "expected_input_version": scenario["input_version"],
        "expected_rule_version": scenario["rule_version"],
    }
    preview = client.post(
        f"/jobs/{job_id}/design/review", json=review_payload
    )
    assert preview.status_code == 200
    assert preview.json()["review_operation"] == "PREVIEW"
    assert preview.json()["review_result"]["revision"] == 0

    blocked_version = client.post(
        f"/jobs/{job_id}/design/versions",
        json={
            "selected_candidate_ids": [candidate["candidate_id"]],
            "actor": "TL",
        },
    )
    assert blocked_version.status_code == 409
    assert blocked_version.json()["detail"]["code"] == "DEPENDENCY_NOT_APPROVED"

    review_payload.update(operation="APPLY", expected_revision=0)
    applied = client.post(f"/jobs/{job_id}/design/review", json=review_payload)
    assert applied.status_code == 200
    assert applied.json()["review_session"]["approved"] == 1
    restored = client.get(f"/jobs/{job_id}/design")
    restored_scenario = next(
        item for item in restored.json()["scenarios"]
        if item["scenario_id"] == scenario["scenario_id"]
    )
    restored_candidate = restored_scenario["current_scenario"][
        "candidate_objects"
    ][0]
    assert restored_candidate["design_status"] == "APPROVED"
    assert restored_scenario["review_session"]["revisions"][
        scenario["scenario_id"]
    ] == 1
    assert restored_scenario["review_session"]["undoable_decisions"][
        scenario["scenario_id"]
    ]["decision_id"] == applied.json()["review_result"]["decision_id"]

    stale = client.post(f"/jobs/{job_id}/design/review", json=review_payload)
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "REVIEW_REVISION_CONFLICT"

    version = client.post(
        f"/jobs/{job_id}/design/versions",
        json={
            "selected_candidate_ids": [candidate["candidate_id"]],
            "actor": "TL",
        },
    )
    assert version.status_code == 200
    version_body = version.json()
    assert version_body["stage"] == "DESIGN_VERSION_CREATED"
    assert version_body["design_version"]["version_id"].startswith("DVER-")
    assert version_body["design_version"]["publication_status"] == "NOT_PUBLISHED"

    decision = client.post(
        f"/jobs/{job_id}/design/gaps/{gap['gap_id']}/decision",
        json={
            "status": "NEEDS_INFORMATION",
            "actor": "TL",
            "reason": "Field team must confirm the final customer entry point.",
            "missing_information": ["CUSTOMER_ENTRY_POINT"],
        },
    )
    assert decision.status_code == 200
    assert decision.json()["gap_decision"]["gap_id"] == gap["gap_id"]
    assert decision.json()["gap_decision"]["status"] == "NEEDS_INFORMATION"


def test_design_api_rejects_incomplete_job_and_path_escape(design_api):
    client, api, _job_id = design_api
    api._JOBS["queued"] = {"job_id": "queued", "status": "queued"}

    assert client.post("/jobs/queued/design/analyze").status_code == 409
    assert client.post("/jobs/%2e%2e/design/analyze").status_code in {400, 404}


def test_design_api_dispatches_suspect_cable_optimization(design_api):
    client, api, job_id = design_api
    with sqlite3.connect(api.OUTPUT_ROOT / job_id / "facts.gpkg") as connection:
        triggers = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'CABLE'"
        ).fetchall()
        for (trigger,) in triggers:
            connection.execute(f'DROP TRIGGER "{trigger}"')
        connection.execute('UPDATE "CABLE" SET "DELIVERY_STATUS" = ?', ("PARTIAL",))
    summary = client.post(f"/jobs/{job_id}/design/analyze").json()
    cable_gap = next(
        item for item in summary["gaps"] if item["kind"] == "SUSPECT_CABLE"
    )

    response = client.post(
        f"/jobs/{job_id}/design/scenarios",
        json={
            "mode": "UPGRADE_OPTIMIZATION",
            "selected_gap_ids": [cable_gap["gap_id"]],
        },
    )

    assert response.status_code == 200
    scenario = response.json()["generated_scenario"]
    assert scenario["mode"] == "UPGRADE_OPTIMIZATION"
    assert scenario["candidate_objects"][0]["extensions"]["purpose"] == (
        "INPUT_QUALIFICATION"
    )


def test_design_api_maps_missing_and_invalid_domain_inputs(design_api):
    client, api, job_id = design_api

    missing = client.get(f"/jobs/{job_id}/design")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "GAP_INVENTORY_NOT_FOUND"
    assert not (api.OUTPUT_ROOT / job_id / "design").exists()

    summary = client.post(f"/jobs/{job_id}/design/analyze").json()
    invalid_mode = client.post(
        f"/jobs/{job_id}/design/scenarios",
        json={"mode": "AUTOMATIC_REPLACEMENT", "selected_gap_ids": ["GAP-X"]},
    )
    assert invalid_mode.status_code == 400
    invalid_body = client.post(
        f"/jobs/{job_id}/design/scenarios", json=["COMPLETION"]
    )
    assert invalid_body.status_code == 400
    malformed_body = client.post(
        f"/jobs/{job_id}/design/scenarios",
        content="{",
        headers={"content-type": "application/json"},
    )
    assert malformed_body.status_code == 400
    assert malformed_body.json()["detail"]["code"] == "REQUEST_JSON_INVALID"

    unknown_gap = client.post(
        f"/jobs/{job_id}/design/gaps/GAP-UNKNOWN/decision",
        json={
            "status": "NEEDS_INFORMATION",
            "actor": "TL",
            "reason": "Unknown gap should not be accepted.",
            "missing_information": ["SOURCE_REFERENCE"],
        },
    )
    assert unknown_gap.status_code == 404
    assert unknown_gap.json()["detail"]["code"] == "GAP_NOT_FOUND"
    assert _unconnected_gap(summary)["gap_id"]


def test_design_api_distinguishes_invalid_review_from_state_conflict(design_api):
    client, _api, job_id = design_api
    summary = client.post(f"/jobs/{job_id}/design/analyze").json()
    gap = _unconnected_gap(summary)
    scenario = client.post(
        f"/jobs/{job_id}/design/scenarios",
        json={"mode": "COMPLETION", "selected_gap_ids": [gap["gap_id"]]},
    ).json()["generated_scenario"]
    candidate = scenario["candidate_objects"][0]
    response = client.post(
        f"/jobs/{job_id}/design/review",
        json={
            "operation": "PREVIEW",
            "scenario_id": scenario["scenario_id"],
            "candidate_id": candidate["candidate_id"],
            "action": "ACCEPT",
            "actor": "TL",
            "reason": "Invalid payload must remain a client error.",
            "expected_input_version": scenario["input_version"],
            "expected_rule_version": scenario["rule_version"],
            "proposed_changes": {"attributes": {"NOTE": "not allowed"}},
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "REVIEW_INVALID"


def test_design_api_rejects_nested_design_link_without_external_writes(design_api):
    client, api, job_id = design_api
    job_root = api.OUTPUT_ROOT / job_id
    outside = api.OUTPUT_ROOT.parent / "outside-design"
    outside.mkdir()
    linked = job_root / "design"
    if os.name == "nt":
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(linked), str(outside)],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        if result.returncode != 0:
            pytest.skip("Windows junction creation is unavailable")
    else:
        try:
            linked.symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip("directory symlink creation is unavailable")
    try:
        response = client.post(f"/jobs/{job_id}/design/analyze")
    finally:
        if os.name == "nt":
            os.rmdir(linked)
        else:
            linked.unlink()

    assert response.status_code == 400
    assert list(outside.iterdir()) == []


def test_design_error_mapping_is_code_based_and_hides_absolute_paths(design_api):
    client, api, _job_id = design_api
    from cad2gis.design import DesignVersionError, ReviewError

    source_conflict = api._design_http_exception(
        DesignVersionError(
            "SOURCE_GPKG_MISMATCH", f"unsafe source: {api.OUTPUT_ROOT / 'secret.gpkg'}"
        )
    )
    lock_conflict = api._design_http_exception(
        ReviewError(
            "Timed out acquiring review journal lock", code="REVIEW_LOCK_CONFLICT"
        )
    )
    resource_conflict = api._design_http_exception(
        ReviewError(
            "Candidate exceeds available port resource budget for BPE-1",
            code="REVIEW_RESOURCE_CONFLICT",
            resource_id="BPE-1",
        )
    )
    assert source_conflict.status_code == 409
    assert lock_conflict.status_code == 409
    assert resource_conflict.status_code == 409
    assert str(api.OUTPUT_ROOT) not in json.dumps(
        source_conflict.detail, ensure_ascii=False
    )

    broken_id = "broken-completed-job"
    (api.OUTPUT_ROOT / broken_id).mkdir()
    api._JOBS[broken_id] = {"job_id": broken_id, "status": "completed"}
    response = client.get(f"/jobs/{broken_id}/design")
    assert response.status_code == 404
    assert str(api.OUTPUT_ROOT) not in response.text
