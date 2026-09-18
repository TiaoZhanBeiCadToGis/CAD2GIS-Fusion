from __future__ import annotations

from hashlib import sha256
import io
import json
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient
import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point, Polygon

from tests.review.test_insights_ground_truth import _Model, _Retriever, insight_chunk  # noqa: F401
from tests.review.test_pushpk_adapter import pushpk_fixture  # noqa: F401


@pytest.fixture
def full_review_client(tmp_path, monkeypatch):
    from services import conversion_api

    review_job = tmp_path / "full-review-job"
    gpkg = review_job / "gpkg" / "facts.gpkg"
    gpkg.parent.mkdir(parents=True)
    geometries = {
        "SITE": Point(0, 0), "BOITE": Point(10, 0), "PTECH": Point(5, 0),
        "IMB": Point(12, 0), "CABLE": LineString([(0, 0), (10, 0)]),
        "INFRASTRUCTURE": LineString([(0, 0), (10, 0)]),
        "ZPM": Polygon([(-1, -1), (20, -1), (20, 2), (-1, 2)]),
        "ZNRO": Polygon([(-2, -2), (21, -2), (21, 3), (-2, 3)]),
    }
    layers = tuple(geometries)
    for index, layer in enumerate(layers):
        gpd.GeoDataFrame([{
            "CODE": f"{layer}-1", "HANDLE": f"H-{layer}",
            "TYPE": "FAT" if layer == "BOITE" else layer,
            "REF_PM": "SITE-1", "ORIGINE": "SITE-1" if layer == "CABLE" else "",
            "EXTREMITE": "BOITE-1" if layer == "CABLE" else "",
            "BPE_CODE": "BOITE-1" if layer == "IMB" else "",
            "CAPACITE": 16 if layer == "BOITE" else 1,
            "NB_FIBRE_UTIL": 1, "geometry": geometries[layer],
        }], crs="EPSG:3857").to_file(
            gpkg, layer=layer, driver="GPKG", mode="w" if index == 0 else "a"
        )
    manifest = {
        "contract_version": "1.0", "conversion_run_id": "full-review-job",
        "converter": {"rule_version": "CONVERSION-1", "semantic_profile": "synthetic"},
        "crs": {"source_epsg": 3857, "target_epsg": 3857},
        "layer_counts": {layer: 1 for layer in layers}, "layer_absence_reasons": {},
        "artifacts": {"geopackage": "gpkg/facts.gpkg"},
        "files": {"geopackage": {"sha256": sha256(gpkg.read_bytes()).hexdigest().upper()}},
        "quality_gate": {"passed": True, "error_count": 0},
        "publication_status": "VALIDATED",
    }
    (review_job / "conversion_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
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


def test_soft_insight_api_keeps_local_llm_decisions_separate(
    full_review_client, insight_chunk, monkeypatch
):
    client, job_id = full_review_client
    from services import conversion_api

    analyzed = client.post(
        f"/jobs/{job_id}/review/analyze", json={"target_type": "CONVERSION"}
    ).json()
    monkeypatch.setattr(
        conversion_api,
        "_insight_dependencies",
        lambda model: (_Retriever(insight_chunk), _Model()),
    )

    generated = client.post(
        f"/jobs/{job_id}/review/insights", json={"model": "qwen3:4b"}
    )

    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["soft_insights"]["decision_authority"] == "LOCAL_LLM"
    assert body["soft_insight_decision_revision"] == 0
    insight_id = body["soft_insights"]["items"][0]["insight_id"]
    decided = client.post(
        f"/jobs/{job_id}/review/insights/{insight_id}/decision",
        json={
            "decision": "CONFIRMED",
            "actor": "TL",
            "reason": "Checked against the cited source.",
            "expected_revision": 0,
        },
    )
    assert decided.status_code == 200
    assert decided.json()["insight_decision"]["revision"] == 1
    assert decided.json()["soft_insight_decision_revision"] == 1
    assert decided.json()["findings"] == analyzed["findings"]


def test_ground_truth_api_accepts_only_a_hash_bound_manifest(full_review_client):
    client, job_id = full_review_client
    analyzed = client.post(
        f"/jobs/{job_id}/review/analyze", json={"target_type": "CONVERSION"}
    ).json()
    payload = {
        "schema_version": "1.0",
        "review_run_id": analyzed["review_run_id"],
        "dataset_sha256": analyzed["input_sha256"],
        "rule_version": analyzed["rule_version"],
        "reviewers": ["TL", "GIS-A"],
        "labels": [{
            "item_id": "fixture-positive",
            "finding_id": analyzed["findings"][0]["finding_id"],
            "ground_truth_positive": True,
        }],
    }
    payload["manifest_sha256"] = sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest().upper()

    response = client.post(
        f"/jobs/{job_id}/review/ground-truth/evaluate",
        files={"file": ("frozen-ground-truth.json", json.dumps(payload), "application/json")},
    )

    assert response.status_code == 200, response.text
    metrics = response.json()["metrics"]
    assert metrics["ground_truth_available"] is True
    assert metrics["denominator"] == 1


def _zip_tree(root: Path) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(item for item in root.rglob("*") if item.is_file()):
            archive.write(path, path.relative_to(root).as_posix())
    return output.getvalue()


def test_pushpk_web_api_accepts_archive_not_server_path(
    tmp_path, pushpk_fixture, monkeypatch
):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path / "output")
    client = TestClient(conversion_api.app)
    response = client.post(
        "/review/pushpk/jobs",
        files={"file": ("pushpk.zip", _zip_tree(pushpk_fixture), "application/zip")},
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert "path" not in body
    assert body["status"] == "IMPORTED"
    analyzed = client.post(
        f"/review/pushpk/jobs/{body['pushpk_job_id']}/analyze"
    )
    assert analyzed.status_code == 200, analyzed.text
    assert analyzed.json()["target_type"] == "PUSHPK"
    assert analyzed.json()["native_layers"] == ["Address"]
    assert all(not Path(path).is_absolute() for path in analyzed.json()["artifacts"].values())


def test_pushpk_web_api_rejects_paths_and_non_zip(tmp_path, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path / "output")
    client = TestClient(conversion_api.app)
    not_zip = client.post(
        "/review/pushpk/jobs",
        files={"file": ("project.zip", b"not a zip", "application/zip")},
    )
    assert not_zip.status_code == 400

    archive_bytes = io.BytesIO()
    with zipfile.ZipFile(archive_bytes, "w") as archive:
        archive.writestr("../escape.txt", "no")
    escaped = client.post(
        "/review/pushpk/jobs",
        files={"file": ("project.zip", archive_bytes.getvalue(), "application/zip")},
    )
    assert escaped.status_code == 400
    assert not (tmp_path / "escape.txt").exists()


def test_pushpk_web_api_rejects_duplicate_links_and_compression_bombs(
    tmp_path, monkeypatch
):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path / "output")
    client = TestClient(conversion_api.app)

    duplicate_bytes = io.BytesIO()
    with zipfile.ZipFile(duplicate_bytes, "w") as archive:
        archive.writestr("DATA.gpkg", "first")
        archive.writestr("data.gpkg", "second")
    duplicate = client.post(
        "/review/pushpk/jobs",
        files={"file": ("duplicate.zip", duplicate_bytes.getvalue(), "application/zip")},
    )
    assert duplicate.status_code == 400

    link_bytes = io.BytesIO()
    with zipfile.ZipFile(link_bytes, "w") as archive:
        link = zipfile.ZipInfo("project-link")
        link.create_system = 3
        link.external_attr = 0o120777 << 16
        archive.writestr(link, "target")
    linked = client.post(
        "/review/pushpk/jobs",
        files={"file": ("link.zip", link_bytes.getvalue(), "application/zip")},
    )
    assert linked.status_code == 400

    monkeypatch.setattr(conversion_api, "_PUSHPK_RATIO_LIMIT", 2)
    bomb_bytes = io.BytesIO()
    with zipfile.ZipFile(bomb_bytes, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("inflated.gpkg", b"0" * (1024 * 1024 + 1))
    bomb = client.post(
        "/review/pushpk/jobs",
        files={"file": ("bomb.zip", bomb_bytes.getvalue(), "application/zip")},
    )
    assert bomb.status_code == 400

    server_path = client.post(
        "/review/pushpk/jobs", json={"input_path": "C:/private/project"}
    )
    assert server_path.status_code in {400, 422}
