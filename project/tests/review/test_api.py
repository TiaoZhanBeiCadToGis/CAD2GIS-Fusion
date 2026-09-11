from __future__ import annotations

from fastapi.testclient import TestClient
import pytest


@pytest.fixture
def review_client(review_job, monkeypatch):
    from services import conversion_api

    job_id = review_job.name
    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", review_job.parent)
    monkeypatch.setattr(conversion_api, "_JOBS", {
        job_id: {
            "job_id": job_id,
            "status": "completed",
            "profile": "auto",
            "elapsed_seconds": 1.0,
        }
    })
    return TestClient(conversion_api.app), job_id


def test_review_api_analyzes_and_returns_relative_artifacts(review_client):
    client, job_id = review_client

    response = client.post(
        f"/jobs/{job_id}/review/analyze",
        json={"target_type": "CONVERSION"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target_type"] == "CONVERSION"
    assert len(body["evaluations"]) == 17
    assert body["artifacts"]["html"].startswith("review/runs/")
    assert body["artifacts"]["html"].endswith("/review.html")
    assert body["metrics"]["accuracy"] is None


def test_review_get_requires_an_existing_run(review_client):
    client, job_id = review_client

    response = client.get(f"/jobs/{job_id}/review")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "REVIEW_NOT_ANALYZED"


def test_review_decision_uses_revision_and_returns_fresh_summary(review_client):
    client, job_id = review_client
    analyzed = client.post(
        f"/jobs/{job_id}/review/analyze", json={"target_type": "CONVERSION"}
    ).json()
    finding_id = analyzed["findings"][0]["finding_id"]

    applied = client.post(
        f"/jobs/{job_id}/review/findings/{finding_id}/decision",
        json={
            "decision": "CONFIRMED", "actor": "TL",
            "reason": "checked source evidence", "expected_revision": 0,
        },
    )

    assert applied.status_code == 200, applied.text
    assert applied.json()["decision_revision"] == 1
    assert applied.json()["review_decision"]["finding_id"] == finding_id
    conflict = client.post(
        f"/jobs/{job_id}/review/findings/{finding_id}/decision",
        json={
            "decision": "RESOLVED", "actor": "TL",
            "reason": "stale", "expected_revision": 0,
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "REVIEW_REVISION_CONFLICT"


@pytest.mark.parametrize("payload", [
    {"target_type": "CONVERSION", "version_id": "../escape"},
    {"target_type": "UNKNOWN"},
    {"target_type": "CONVERSION", "extra": True},
])
def test_review_analysis_rejects_invalid_contract(review_client, payload):
    client, job_id = review_client
    response = client.post(f"/jobs/{job_id}/review/analyze", json=payload)
    assert response.status_code == 400


def test_review_decision_rejects_unknown_fields(review_client):
    client, job_id = review_client
    analyzed = client.post(
        f"/jobs/{job_id}/review/analyze", json={"target_type": "CONVERSION"}
    ).json()
    finding_id = analyzed["findings"][0]["finding_id"]

    response = client.post(
        f"/jobs/{job_id}/review/findings/{finding_id}/decision",
        json={
            "decision": "CONFIRMED", "actor": "TL", "reason": "checked",
            "expected_revision": 0, "unexpected": True,
        },
    )

    assert response.status_code == 400
