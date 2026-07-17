from pathlib import Path

from fastapi.testclient import TestClient

from cad2gis.services.api import create_app


def test_health_endpoint() -> None:
    config = Path(__file__).resolve().parents[1] / "config" / "default_config.yaml"
    client = TestClient(create_app(config))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
