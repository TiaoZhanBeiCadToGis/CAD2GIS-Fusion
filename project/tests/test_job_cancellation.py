"""Cooperative cancellation across the shared pipeline and HTTP job lifecycle.

All job persistence is isolated to tmp_path; no real drawing delivery is rerun.
"""

from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from cad2gis.application import ConversionRequest, convert
from cad2gis.context import PipelineCancelled, PipelineContext


@pytest.fixture
def api(tmp_path, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(conversion_api, "_JOBS", {})
    monkeypatch.setattr(conversion_api, "_JOBS_LOCK", threading.RLock())
    monkeypatch.setattr(conversion_api, "_PIPELINE_LOCK", threading.Lock())
    return conversion_api


def _seed(api, job_id="cancel-test"):
    api._JOBS[job_id] = {
        "job_id": job_id, "status": "queued", "progress": 0, "logs": [],
    }
    return job_id


def _execute(api, job_id):
    api._execute_job(job_id, "synthetic.dxf", "geojson", False, False, None, None, None)


@pytest.mark.parametrize("error", [RuntimeError("UI disconnected"), ValueError("bad display")])
def test_normal_progress_callback_failure_remains_nonfatal(error):
    def callback(message):
        raise error

    context = PipelineContext(on_progress=callback)
    context.report_progress("[层1] 解析 CAD")
    context.report_progress("[层2] 预处理")


def test_explicit_cancellation_propagates_from_progress_callback():
    cancellation = PipelineCancelled("operator cancelled")

    def callback(message):
        raise cancellation

    with pytest.raises(PipelineCancelled) as raised:
        PipelineContext(on_progress=callback).report_progress("[层1] 解析 CAD")
    assert raised.value is cancellation


def test_cancellation_survives_real_shared_application_boundary(tmp_path, small_dxf):
    """Use the real pipeline but stop on its first stage, before CAD parsing."""
    events = []

    def callback(message):
        events.append(message)
        raise PipelineCancelled("operator cancelled")

    output = tmp_path / "cancelled-delivery"
    with pytest.raises(PipelineCancelled, match="operator cancelled"):
        convert(ConversionRequest(small_dxf, str(output), output_format="geojson"), callback)
    assert len(events) == 1
    assert events[0].startswith("[层1]")
    assert not list(output.rglob("*"))


def test_queued_cancellation_before_worker_start_never_calls_pipeline(api, monkeypatch):
    job_id = _seed(api)
    calls = []
    monkeypatch.setattr(api, "_run_pipeline", lambda *args, **kwargs: calls.append(args))
    with TestClient(api.app) as client:
        response = client.post(f"/jobs/{job_id}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    _execute(api, job_id)
    assert calls == []
    assert api._job_snapshot(job_id)["status"] == "cancelled"
    assert api._job_snapshot(job_id)["elapsed_seconds"] == 0


def test_cancel_while_waiting_for_engine_is_immediate_and_skips_pipeline(api, monkeypatch):
    job_id = _seed(api)
    attempted = threading.Event()
    lock = threading.Lock()
    calls = []

    class BusyEngine:
        def __enter__(self):
            attempted.set()
            lock.acquire()

        def __exit__(self, *args):
            lock.release()

    monkeypatch.setattr(api, "_PIPELINE_LOCK", BusyEngine())
    monkeypatch.setattr(api, "_run_pipeline", lambda *args, **kwargs: calls.append(args))
    lock.acquire()
    worker = threading.Thread(target=_execute, args=(api, job_id), daemon=True)
    worker.start()
    try:
        assert attempted.wait(5), "worker did not reach the occupied engine"
        with TestClient(api.app) as client:
            response = client.post(f"/jobs/{job_id}/cancel")
        assert response.json()["status"] == "cancelled"
        assert worker.is_alive(), "test must cancel while the worker is waiting"
    finally:
        lock.release()
        worker.join(5)
    assert not worker.is_alive()
    assert calls == []
    snapshot = api._job_snapshot(job_id)
    assert snapshot["status"] == "cancelled"
    assert "started_at" not in snapshot
    assert snapshot["progress"] == 0
    saved = json.loads((api.OUTPUT_ROOT / job_id / "job.json").read_text(encoding="utf-8"))
    assert saved["status"] == "cancelled"


def test_running_cancel_stops_at_next_pipeline_progress_event(api, monkeypatch):
    job_id = _seed(api)
    later_stage = []

    def run(*args, on_progress, **kwargs):
        context = PipelineContext(on_progress=on_progress)
        context.report_progress("[层1] 解析 CAD")
        assert api.cancel_job(job_id)["cancel_requested"] is True
        context.report_progress("[层2] 预处理")
        later_stage.append("must not execute")

    monkeypatch.setattr(api, "_run_pipeline", run)
    _execute(api, job_id)
    snapshot = api._job_snapshot(job_id)
    assert later_stage == []
    assert snapshot["status"] == "cancelled"
    assert snapshot["stage"] == "转换已取消"
    assert snapshot["progress"] == 8
    assert "result" not in snapshot


def test_cancel_during_final_packaging_cannot_be_overwritten_by_completion(api, monkeypatch):
    job_id = _seed(api)

    def run(*args, on_progress, **kwargs):
        PipelineContext(on_progress=on_progress).report_progress("[pipeline] 完成")
        api.cancel_job(job_id)
        return {"total_gis_features": 4, "output_files": ["sample.geojson"]}

    monkeypatch.setattr(api, "_run_pipeline", run)
    _execute(api, job_id)
    snapshot = api._job_snapshot(job_id)
    assert snapshot["status"] == "cancelled"
    assert snapshot["progress"] == 99
    assert "result" not in snapshot


def test_successful_job_and_late_cancel_keep_completed_result(api, monkeypatch):
    job_id = _seed(api)

    def run(*args, on_progress, **kwargs):
        context = PipelineContext(on_progress=on_progress)
        context.report_progress("[层1] 解析 CAD")
        context.report_progress("[pipeline] 完成")
        return {"total_gis_features": 4, "output_files": ["sample.geojson"]}

    monkeypatch.setattr(api, "_run_pipeline", run)
    _execute(api, job_id)
    snapshot = api._job_snapshot(job_id)
    assert snapshot["status"] == "completed"
    assert snapshot["progress"] == 100
    assert snapshot["result"]["total_gis_features"] == 4
    with TestClient(api.app) as client:
        response = client.post(f"/jobs/{job_id}/cancel")
    assert response.json() == snapshot
