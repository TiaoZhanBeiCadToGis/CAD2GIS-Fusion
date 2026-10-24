from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cad2gis.fibre_topology.models import (
    Cable,
    ConnectionState,
    Fibre,
    FibreEndpoint,
    RelationStatus,
    ServiceState,
    Splice,
    TopologyDataset,
    make_fibre_id,
)
from cad2gis.fibre_topology.package import write_topology_package


@pytest.fixture
def topology_client(tmp_path, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    conversion_api._JOBS.clear()
    return TestClient(conversion_api.app)


@pytest.fixture
def topology_job(tmp_path):
    job_id = "topology-job"
    job_dir = tmp_path / job_id
    job_dir.mkdir()
    (job_dir / "job.json").write_text(
        '{"job_id":"topology-job","status":"completed"}', encoding="utf-8"
    )
    upstream_id = make_fibre_id("CDI-JAD-MAR-01-1006", 1, 1)
    downstream_id = make_fibre_id("CDI-JAD-MAR-01-0001", 1, 1)
    fibres = tuple(
        Fibre(
            fibre_id=fibre_id,
            cable_code=cable_code,
            tube_no=1,
            fibre_no=1,
            global_no=1,
            service_state=ServiceState.IN_SERVICE,
            connection_state=ConnectionState.SPLICED,
            certainty=RelationStatus.CONFIRMED,
        )
        for fibre_id, cable_code in (
            (upstream_id, "CDI-JAD-MAR-01-1006"),
            (downstream_id, "CDI-JAD-MAR-01-0001"),
        )
    )
    endpoints = (
        FibreEndpoint(f"{upstream_id}:A", upstream_id, "ORIGIN", "JAD-MAR-0001", RelationStatus.CONFIRMED),
        FibreEndpoint(f"{upstream_id}:B", upstream_id, "EXTREMITY", "BPE-JAD-MAR-1006", RelationStatus.CONFIRMED),
        FibreEndpoint(f"{downstream_id}:A", downstream_id, "ORIGIN", "BPE-JAD-MAR-1006", RelationStatus.CONFIRMED),
        FibreEndpoint(f"{downstream_id}:B", downstream_id, "EXTREMITY", "PBO-JAD-MAR-0001", RelationStatus.CONFIRMED),
    )
    dataset = TopologyDataset(
        dataset_id="api-dataset",
        schema_version="1.0",
        project_code="EJA01-MRJ01",
        source_digest="api-source",
        cables=(
            Cable("CDI-JAD-MAR-01-1006", "JAD-MAR-0001", "BPE-JAD-MAR-1006", 144, ref_pm="JAD-MAR-0001"),
            Cable("CDI-JAD-MAR-01-0001", "BPE-JAD-MAR-1006", "PBO-JAD-MAR-0001", 24, ref_pm="JAD-MAR-0001"),
        ),
        fibres=fibres,
        endpoints=endpoints,
        splices=(
            Splice(
                "api-splice",
                "BPE-JAD-MAR-1006",
                f"{upstream_id}:B",
                f"{downstream_id}:A",
                status=RelationStatus.CONFIRMED,
            ),
        ),
    )
    write_topology_package(dataset, job_dir / "topology")
    return job_id


def test_topology_overview_and_trace_are_read_only(topology_client, topology_job):
    overview = topology_client.get(
        f"/jobs/{topology_job}/topology?pm=JAD-MAR-0001"
    )
    trace = topology_client.get(
        f"/jobs/{topology_job}/topology/fibres/"
        "CDI-JAD-MAR-01-1006%3AT01%3AF01/trace?direction=DOWNSTREAM"
    )

    assert overview.status_code == 200
    assert overview.json()["project_code"] == "EJA01-MRJ01"
    assert trace.status_code == 200
    assert trace.json()["status"] == "COMPLETE"
    assert topology_client.post(f"/jobs/{topology_job}/topology").status_code == 405


def test_topology_search_matrix_and_quality(topology_client, topology_job):
    search = topology_client.get(
        f"/jobs/{topology_job}/topology/search", params={"q": "1006"}
    )
    matrix = topology_client.get(
        f"/jobs/{topology_job}/topology/cables/CDI-JAD-MAR-01-1006/fibres"
    )
    quality = topology_client.get(f"/jobs/{topology_job}/topology/quality")

    assert search.status_code == 200
    assert search.json()[0]["object_code"] == "CDI-JAD-MAR-01-1006"
    assert matrix.status_code == 200
    assert matrix.json()["cable_code"] == "CDI-JAD-MAR-01-1006"
    assert quality.status_code == 200
    assert quality.json() == []


def test_topology_status_segments_and_filtered_quality(topology_client, topology_job):
    status = topology_client.get(f"/jobs/{topology_job}/topology/status")
    segments = topology_client.get(
        f"/jobs/{topology_job}/topology/cables/CDI-JAD-MAR-01-1006/segments"
    )
    filtered = topology_client.get(
        f"/jobs/{topology_job}/topology/quality",
        params={"severity": "ERROR", "blocks_design": "true"},
    )

    assert status.status_code == 200
    assert status.json()["status"] == "READY"
    assert segments.status_code == 200
    assert segments.json() == []
    assert filtered.status_code == 200
    assert filtered.json() == []


def test_topology_build_rejects_untrusted_server_path(topology_client, topology_job):
    response = topology_client.post(
        f"/jobs/{topology_job}/topology/build",
        json={"source_path": "C:/secret"},
    )
    assert response.status_code == 422


def test_registered_project_builds_real_package_and_reports_ready(topology_client, tmp_path, monkeypatch):
    from services import conversion_api as api
    job = tmp_path / 'registered'
    job.mkdir()
    (job / 'job.json').write_text('{"job_id":"registered","status":"completed"}')
    dataset = TopologyDataset(dataset_id='built', schema_version='1.0',
        project_code='REAL', source_digest='test')
    monkeypatch.setattr(api, '_topology_source_paths', lambda _: (None, 'REAL'))
    monkeypatch.setattr(api, 'parse_source_bundle', lambda _: None)
    monkeypatch.setattr(api, 'assemble_topology', lambda *args, **kwargs: dataset)
    response = topology_client.post('/jobs/registered/topology/build', json={})
    assert response.status_code == 201, response.text
    assert topology_client.get('/jobs/registered/topology/status').json()['status'] == 'READY'
    assert topology_client.get('/jobs/registered').json()['topology_status'] == 'READY'


def test_desktop_spa_serves_topology_deep_link(tmp_path, monkeypatch):
    from services import conversion_api

    project_root = tmp_path / "project"
    dist = tmp_path / "web" / "dist"
    project_root.mkdir()
    dist.mkdir(parents=True)
    (dist / "index.html").write_text('<div id="root"></div>', encoding="utf-8")
    monkeypatch.setattr(conversion_api, "_PROJECT_ROOT", project_root)

    response = TestClient(conversion_api.desktop_app).get("/topology/demo-job")

    assert response.status_code == 200
    assert '<div id="root">' in response.text
