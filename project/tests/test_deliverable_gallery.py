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


def publish_corpus(project, revision='one', delivery='deliveries/ID-Test'):
    root = project / 'data/cad_input'
    folder = root / delivery
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'FiberWeave.qgz').write_bytes(revision.encode())
    (folder / 'qgis-preview.png').write_bytes(('preview-' + revision).encode())
    (folder / 'conversion_manifest.json').write_text(json.dumps({'source': {'name': 'Test.dwg', 'sha256': 'a'*64}}))
    (folder / 'qgis-validation.json').write_text(json.dumps({'passed': True, 'source_sha256': 'a'*64, 'layer_count': 8}))
    (root / 'current.json').write_text(json.dumps({'phase': revision, 'drawings': [
        {'id': 'ID-Test', 'delivery': delivery, 'source_sha256': 'a'*64}]}))
    return root, folder


def test_current_publication_replaces_legacy_gallery_and_refreshes_every_action(client):
    import io
    import zipfile
    api, launch, project = client
    _, folder = publish_corpus(project)
    response = api.get('/gallery')
    assert response.headers['cache-control'] == 'no-store'
    item = response.json()['items'][0]
    assert item['id'] == 'id-test'
    assert item['review_url'].endswith('/corpus/ID-Test/ui')
    assert api.get('/gallery/id-test/preview').content == b'preview-one'
    with zipfile.ZipFile(io.BytesIO(api.get('/gallery/id-test/download').content)) as package:
        assert package.read('id-test/FiberWeave.qgz') == b'one'
    publish_corpus(project, 'two')
    newer = api.get('/gallery').json()['items'][0]
    assert item['preview_url'] != newer['preview_url']
    assert api.get('/gallery/id-test/preview').content == b'preview-two'
    assert api.get('/gallery/morocco-test').status_code == 404
    assert api.post('/gallery/id-test/open', headers={'X-FiberWeave-Action': 'open-qgis'}).status_code == 202
    assert launch.call_args.args[0][-1] == str((folder / 'FiberWeave.qgz').resolve())


def test_current_binding_failure_does_not_fall_back_to_old_gallery(client):
    api, _, project = client
    _, folder = publish_corpus(project)
    (folder / 'qgis-validation.json').write_text(json.dumps({'passed': True, 'source_sha256': 'b'*64}))
    assert api.get('/gallery').status_code == 503


def test_current_paths_cannot_escape_deliveries(client):
    api, _, project = client
    root, _ = publish_corpus(project)
    current = json.loads((root / 'current.json').read_text())
    current['drawings'][0]['delivery'] = '../gallery/morocco-test'
    (root / 'current.json').write_text(json.dumps(current))
    assert api.get('/gallery').status_code == 503


def test_distribution_snapshot_expands_on_demand_with_checksum_and_path_checks(client):
    import hashlib
    import zipfile
    api, _, project = client
    package = project.parent / 'web/public/media/gallery/morocco-test.zip'
    with zipfile.ZipFile(package, 'w') as archive:
        archive.writestr('morocco-test/FiberWeave.qgz', b'latest')
        archive.writestr('morocco-test/Shape/data.gpkg', b'data')
    item = {'id': 'morocco-test', 'drawing_id': 'MA-Test',
            'project_path': 'data/gallery/morocco-test/revision/FiberWeave.qgz',
            'package_sha256': hashlib.sha256(package.read_bytes()).hexdigest()}
    assert gallery.public_item(item)['available']
    assert gallery.prepare_project(item).read_bytes() == b'latest'
    assert (gallery.project_path(item).parent / 'Shape/data.gpkg').read_bytes() == b'data'
    item['project_path'] = 'data/gallery/morocco-test/second/FiberWeave.qgz'
    with zipfile.ZipFile(package, 'w') as archive:
        archive.writestr('morocco-test/../../escape.txt', b'bad')
    with pytest.raises(ValueError, match='checksum'):
        gallery.prepare_project(item)
    item['package_sha256'] = hashlib.sha256(package.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='escapes'):
        gallery.prepare_project(item)
