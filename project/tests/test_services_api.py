# -*- coding: utf-8 -*-
"""
test_services_api.py — services/conversion_api.py FastAPI 薄壳测试

用 FastAPI TestClient(httpx)测:
  - /health 健康检查
  - /convert 上传 DXF(不依赖真实 DWG/ODA)
  - /convert 本地路径模式
  - /files/{job_id}/{filename} 产物下载 + 路径穿越防护
  - 参数校验(非法 format / 缺输入)

OUTPUT_ROOT monkeypatch 到 tmp_path,不污染 data/output/。
"""

from __future__ import annotations

import json
from pathlib import Path
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    """TestClient + OUTPUT_ROOT 指向 tmp_path(隔离产物)。"""
    from services import conversion_api
    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    return TestClient(conversion_api.app)


def _read(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


# ── /health ──────────────────────────────────────────

def test_health_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["service"] == "cad2gis"
    manifest = Path(__file__).resolve().parents[2] / "web" / "package.json"
    version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    assert body["version"] == version
    assert client.get("/openapi.json").json()["info"]["version"] == version


def test_runtime_endpoint_is_public_safe_and_truthful(client, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "collect_runtime_status", lambda *args, **kwargs: {
        "schema_version": "1.0",
        "ready": False,
        "components": {
            "model": {"state": "NOT_FOUND", "path": r"C:\\private\\model.bin"},
        },
        "private_token": "must-not-leak",
    })

    response = client.get("/runtime")

    assert response.status_code == 200
    assert response.json()["components"]["model"]["state"] == "NOT_FOUND"
    assert "C:\\" not in response.text
    assert "must-not-leak" not in response.text


def test_index_has_form(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "CAD2GIS" in r.text
    assert "<form" in r.text


# ── /convert 上传模式 ────────────────────────────────

def test_convert_upload_dxf(client, small_dxf):
    """上传 DXF → 返回 summary + 产物清单 + 下载链接。"""
    r = client.post(
        "/convert",
        files={"file": ("small.dxf", _read(small_dxf), "application/octet-stream")},
        data={"output_format": "geojson"},
    )
    assert r.status_code == 200, r.text
    body = r.json()

    # 接口契约:聚合字段齐全,不含原始对象
    assert body["job_id"]
    assert body["job_id"].startswith("small_")
    assert body["output_format"] == "geojson"
    assert body["total_primitives"] >= 1
    assert body["output_files"]                   # 有产物
    assert body["download_base"] == f"/files/{body['job_id']}"
    assert body["contract_version"] == "1.0"
    assert body["conversion_manifest"] == "conversion_manifest.json"
    assert "conversion_manifest.json" in body["output_files"]
    manifest = client.get(
        f"/files/{body['job_id']}/conversion_manifest.json"
    ).json()
    assert "conversion_manifest.json" not in manifest["artifacts"].values()
    assert "capabilities" in body
    assert "strategy_plan" in body
    assert body["publication_status"] == "STAGING"
    # health 可能 None(无 design_checker 数据),但键存在
    assert "health" in body
    # summary 的 9 个 key 都在
    for k in ("total_primitives", "total_annotations", "total_cleaned",
              "total_semantic_results", "total_gis_features",
              "total_network_nodes", "total_network_edges", "stats"):
        assert k in body


def test_convert_local_path(client, small_dxf):
    """input_path 本地路径模式(省上传)。"""
    r = client.post(
        "/convert",
        data={"input_path": small_dxf, "output_format": "geojson"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_primitives"] >= 1
    assert body["output_files"]


# ── /files 下载 ─────────────────────────────────────

def test_download_file(client, small_dxf):
    """转换后下载产物成功。"""
    r = client.post(
        "/convert",
        files={"file": ("small.dxf", _read(small_dxf), "application/octet-stream")},
        data={"output_format": "geojson"},
    )
    body = r.json()
    job_id = body["job_id"]
    fname = body["output_files"][0]
    r2 = client.get(f"/files/{job_id}/{fname}")
    assert r2.status_code == 200
    assert r2.content  # 非空


def test_download_not_found(client):
    r = client.get("/files/nope/missing.geojson")
    assert r.status_code == 404


def test_download_path_traversal_blocked(client):
    """.. 路径穿越防护。

    TestClient/httpx 会 normalize URL 里的字面 ..,故用 %2e 编码绕过,
    让请求到达服务端,验证 download_file 的 .. 检查返回 400。
    """
    r = client.get("/files/job/%2e%2e/%2e%2e/etc/passwd")
    assert r.status_code == 400


# ── 参数校验 ────────────────────────────────────────

def test_convert_bad_format(client, small_dxf):
    r = client.post(
        "/convert",
        files={"file": ("small.dxf", _read(small_dxf), "application/octet-stream")},
        data={"output_format": "csv"},
    )
    assert r.status_code == 400


def test_convert_bad_suffix(client):
    """上传非 dxf/dwg 被拒。"""
    r = client.post(
        "/convert",
        files={"file": ("a.txt", b"hello", "text/plain")},
        data={"output_format": "geojson"},
    )
    assert r.status_code == 400


def test_convert_no_input(client):
    """既无 file 也无 input_path → 400。"""
    r = client.post("/convert", data={"output_format": "geojson"})
    assert r.status_code == 400


def test_convert_missing_local_path(client):
    r = client.post(
        "/convert",
        data={"input_path": "/no/such/file.dxf", "output_format": "geojson"},
    )
    assert r.status_code == 400


# ── /jobs 真实后台任务状态 ──────────────────────────

def test_background_job_lifecycle(client, monkeypatch):
    from services import conversion_api

    def fake_run(input_path, job_id, output_format, enable_llm, **kwargs):
        kwargs["on_progress"]("[层1] 解析 CAD")
        kwargs["on_progress"]("[层5b] 输出 GIS 文件")
        return {
            "job_id": job_id,
            "output_format": output_format,
            "total_gis_features": 8,
            "output_files": ["gpkg/sample.gpkg"],
            "download_base": f"/files/{job_id}",
        }

    monkeypatch.setattr(conversion_api, "_run_pipeline", fake_run)
    response = client.post(
        "/jobs",
        files={"file": ("sample.dxf", b"0\nEOF\n", "application/octet-stream")},
        data={
            "output_format": "gpkg",
            "profile": "morocco",
            "source_epsg": "26192",
            "target_epsg": "4326",
        },
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]

    snapshot = response.json()
    for _ in range(100):
        snapshot = client.get(f"/jobs/{job_id}").json()
        if snapshot["status"] in {"completed", "failed"}:
            break
        time.sleep(0.01)

    assert snapshot["status"] == "completed"
    assert snapshot["progress"] == 100
    assert snapshot["source_epsg"] == 26192
    assert snapshot["target_epsg"] == 4326
    assert snapshot["result"]["total_gis_features"] == 8
    assert any("输出 GIS" in row["message"] for row in snapshot["logs"])


def test_background_job_rejects_bad_profile(client):
    response = client.post(
        "/jobs",
        files={"file": ("sample.dxf", b"0\nEOF\n", "application/octet-stream")},
        data={"profile": "invented"},
    )
    assert response.status_code == 400


def test_persisted_job_review_and_fresh_download(client, tmp_path, monkeypatch):
    """A reopened job must retain its outputs and include later human reviews."""
    import hashlib
    import io
    import json
    import zipfile
    from services import conversion_api
    from cad2gis.review_workbench import _json
    monkeypatch.setattr(conversion_api, "_JOBS", {})
    folder = tmp_path / "persisted"
    audit = folder / "audit"
    audit.mkdir(parents=True)
    (folder / "job.json").write_text(json.dumps({"job_id": "persisted", "status": "completed",
                                               "elapsed_seconds": 10.5}), encoding="utf-8")
    manifest = {"source_sha256": "synthetic-test-only", "samples": [{"id": "a", "stratum": "IMB"}]}
    manifest["manifest_sha256"] = hashlib.sha256(_json(manifest).encode()).hexdigest()
    (audit / "review_manifest.json").write_text(_json(manifest), encoding="utf-8")
    assert client.get("/jobs/persisted").json()["elapsed_seconds"] == 10.5
    before = client.get("/jobs/persisted/bundle")
    assert before.status_code == 200
    labels = {"manifest_sha256": manifest["manifest_sha256"], "reviewer": "test reviewer",
              "labels": [{"id": "a", "verdict": "incorrect", "evidence": "synthetic fixture mismatch"}]}
    response = client.post("/jobs/persisted/evaluate", files={"file": ("labels.json", _json(labels))})
    assert response.status_code == 200, response.text
    assert response.json()["whole_drawing_accuracy"] is None
    assert response.json()["strata"]["IMB"]["sample_conformance"] == 0
    after = client.get("/jobs/persisted/bundle")
    with zipfile.ZipFile(io.BytesIO(before.content)) as z:
        assert not any("evaluation_" in name for name in z.namelist())
    with zipfile.ZipFile(io.BytesIO(after.content)) as z:
        assert any("evaluation_" in name for name in z.namelist())
    invalid = client.post("/jobs/persisted/evaluate", files={"file": ("labels.json", "[]")})
    assert invalid.status_code == 400


def test_inspect_invalid_local_path_is_actionable(client):
    assert client.post("/inspect", data={"input_path": "/not-a-drawing.dxf"}).status_code == 400
