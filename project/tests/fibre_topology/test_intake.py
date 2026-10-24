from io import BytesIO
import json
import zipfile

from fastapi.testclient import TestClient
from openpyxl import Workbook


def _workbook_bytes(title):
    stream = BytesIO()
    workbook = Workbook()
    workbook.active.title = title
    workbook.active["A1"] = title
    workbook.save(stream)
    return stream.getvalue()


def _gis_zip_bytes(member="Shape/CABLE.shp", payload=b"fake-shapefile"):
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(member, payload)
    return stream.getvalue()


def _files(*, gis=None, duplicate_names=False):
    routes_name = "Routes_Optiques.xlsx"
    plans_name = routes_name if duplicate_names else "Plans_de_Boite.xlsx"
    return {
        "gis": ("gis.zip", gis or _gis_zip_bytes(), "application/zip"),
        "routes_optiques": (routes_name, _workbook_bytes("Routes_Optiques"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        "plans_de_boite": (plans_name, _workbook_bytes("Plans_de_Boite"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        "plan_de_baie": ("Plan_de_Baie.xlsx", _workbook_bytes("Plan_de_Baie"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        "synoptique": ("Synoptique.xlsx", _workbook_bytes("Synoptique"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    }


def test_topology_project_intake_registers_relative_role_paths(tmp_path, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    conversion_api._JOBS.clear()
    client = TestClient(conversion_api.app)

    response = client.post(
        "/topology-projects",
        data={"project_code": "EJA01-MRJ01"},
        files=_files(),
    )

    assert response.status_code == 201, response.text
    payload = response.json()
    job_dir = tmp_path / payload["job_id"]
    manifest = json.loads((job_dir / "topology_inputs.json").read_text(encoding="utf-8"))
    assert manifest["project_code"] == "EJA01-MRJ01"
    assert set(manifest) == {
        "project_code",
        "gis_path",
        "routes_optiques",
        "plans_de_boite",
        "plan_de_baie",
        "synoptique",
    }
    assert all(not value.startswith(("/", "\\")) for key, value in manifest.items() if key != "project_code")
    assert all((job_dir / value).exists() for key, value in manifest.items() if key != "project_code")
    assert (job_dir / manifest['gis_path'] / 'CABLE.shp').is_file()
    assert client.get(f"/jobs/{payload['job_id']}/topology/status").json()["status"] == "REGISTERED"


def test_topology_project_intake_rejects_duplicate_names(tmp_path, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    conversion_api._JOBS.clear()
    response = TestClient(conversion_api.app).post(
        "/topology-projects",
        data={"project_code": "TEST"},
        files=_files(duplicate_names=True),
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "TOPOLOGY_DUPLICATE_FILENAME"
    assert list(tmp_path.iterdir()) == []


def test_topology_project_intake_rejects_wrong_workbook_role(tmp_path, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    conversion_api._JOBS.clear()
    files = _files()
    files["plan_de_baie"] = ("Plan_de_Baie.txt", b"not xlsx", "text/plain")

    response = TestClient(conversion_api.app).post(
        "/topology-projects", data={"project_code": "TEST"}, files=files
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "TOPOLOGY_INPUT_TYPE_INVALID"


def test_topology_project_intake_rejects_zip_path_traversal(tmp_path, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    conversion_api._JOBS.clear()
    response = TestClient(conversion_api.app).post(
        "/topology-projects",
        data={"project_code": "TEST"},
        files=_files(gis=_gis_zip_bytes("../CABLE.shp")),
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "TOPOLOGY_ARCHIVE_UNSAFE"
    assert not (tmp_path.parent / "CABLE.shp").exists()


def test_topology_project_intake_enforces_per_file_limit(tmp_path, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(conversion_api, "TOPOLOGY_INPUT_FILE_LIMIT", 10)
    conversion_api._JOBS.clear()
    response = TestClient(conversion_api.app).post(
        "/topology-projects",
        data={"project_code": "TEST"},
        files=_files(),
    )

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "TOPOLOGY_INPUT_TOO_LARGE"


def test_topology_status_reports_completed_non_topology_job(tmp_path, monkeypatch):
    from services import conversion_api

    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    conversion_api._JOBS.clear()
    job_dir = tmp_path / "conversion-only"
    job_dir.mkdir()
    (job_dir / "job.json").write_text(
        '{"job_id":"conversion-only","status":"completed"}', encoding="utf-8"
    )

    response = TestClient(conversion_api.app).get(
        "/jobs/conversion-only/topology/status"
    )

    assert response.status_code == 200
    assert response.json()["status"] == "NOT_CONFIGURED"
