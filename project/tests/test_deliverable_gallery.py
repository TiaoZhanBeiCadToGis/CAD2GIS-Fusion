"""Gallery project isolation and browser-to-desktop launch boundary."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cad2gis import deliverable_gallery as gallery
from services.gallery_api import router


@pytest.fixture
def client(tmp_path, monkeypatch):
    project = tmp_path / "project"
    delivery = project / "data/gallery/morocco-test"
    delivery.mkdir(parents=True)
    (delivery / "project.qgz").write_bytes(b"project")
    media = tmp_path / "web/public/media/gallery"
    media.mkdir(parents=True)
    (media / "morocco-test.zip").write_bytes(b"package")
    (project / "config").mkdir()
    (project / "config/deliverable_gallery.json").write_text(json.dumps({
        "schema_version": 1, "items": [{"id": "morocco-test", "title": "Test",
        "project_path": "data/gallery/morocco-test/project.qgz", "validated": True}]
    }))
    monkeypatch.setattr(gallery, "PROJECT_ROOT", project)
    monkeypatch.setattr(gallery, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gallery, "qgis_executable", lambda: Path("C:/QGIS/bin/qgis-ltr-bin.exe"))
    launch = Mock(return_value=Mock(pid=12345))
    monkeypatch.setattr(gallery.subprocess, "Popen", launch)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1234)) as api:
        yield api, launch, project


def test_list_is_read_only_and_downloads_resolve(client):
    api, launch, _ = client
    response = api.get("/gallery")
    assert response.status_code == 200
    assert response.json()["items"][0]["available"] is True
    assert api.get("/gallery/morocco-test/download").content == b"package"
    assert api.get("/gallery/morocco-test/open").status_code == 405
    launch.assert_not_called()


@pytest.mark.parametrize("headers", [
    {"Origin": "https://attacker.example"},
    {"Origin": "null"},
    {"Host": "attacker.example"},
    {"Origin": "http://127.0.0.1.attacker.example"},
    {"Origin": "http://localhost@attacker.example"},
    {"Sec-Fetch-Site": "cross-site"},
])
def test_remote_browser_cannot_launch(client, headers):
    api, launch, _ = client
    response = api.post("/gallery/morocco-test/open", headers={"X-FiberWeave-Action": "open-qgis", **headers})
    assert response.status_code == 403
    launch.assert_not_called()


def test_local_explicit_post_launches_allowlisted_project(client):
    api, launch, project = client
    response = api.post("/gallery/morocco-test/open", headers={
        "Origin": "http://127.0.0.1:5173", "X-FiberWeave-Action": "open-qgis"})
    assert response.status_code == 202
    assert response.json()["status"] == "launch_requested"
    args, kwargs = launch.call_args
    assert args[0][-1] == str((project / "data/gallery/morocco-test/project.qgz").resolve())
    assert kwargs["shell"] is False


def test_post_requires_intent_header_and_missing_projects_are_not_launched(client):
    api, launch, project = client
    assert api.post("/gallery/morocco-test/open").status_code == 403
    (project / "data/gallery/morocco-test/project.qgz").unlink()
    assert api.get("/gallery").json()["items"][0]["available"] is False
    assert api.post("/gallery/morocco-test/open", headers={"X-FiberWeave-Action": "open-qgis"}).status_code == 404
    launch.assert_not_called()


def test_unknown_and_escaping_catalog_paths_are_rejected(client):
    api, launch, project = client
    assert api.get("/gallery/unlisted").status_code == 404
    config = project / "config/deliverable_gallery.json"
    data = json.loads(config.read_text())
    data["items"][0]["project_path"] = "../secret.qgz"
    config.write_text(json.dumps(data))
    assert api.get("/gallery").status_code == 503
    launch.assert_not_called()


def test_network_peer_cannot_claim_local_origin(client):
    _, launch, _ = client
    app = FastAPI()
    app.include_router(router)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("192.0.2.50", 1234)) as api:
        assert api.get("/gallery").json()["desktop"]["available"] is False
        response = api.post("/gallery/morocco-test/open", headers={
            "Origin": "http://127.0.0.1:5173", "X-FiberWeave-Action": "open-qgis"})
        assert response.status_code == 403
    launch.assert_not_called()


def test_absent_qgis_has_download_fallback(client, monkeypatch):
    api, launch, _ = client
    monkeypatch.setattr(gallery, "qgis_executable", lambda: None)
    assert api.get("/gallery").json()["desktop"]["available"] is False
    assert api.get("/gallery/morocco-test/download").status_code == 200
    assert api.post("/gallery/morocco-test/open", headers={"X-FiberWeave-Action": "open-qgis"}).status_code == 503
    launch.assert_not_called()
