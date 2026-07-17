from pathlib import Path

from cad2gis.settings import AppSettings


def test_load_default_settings() -> None:
    settings = AppSettings.load(Path(__file__).resolve().parents[1] / "config" / "default_config.yaml", crs="EPSG:4326")
    assert settings.profile_dir.name == "ftth"
    assert settings.crs == "EPSG:4326"
    assert settings.llm.enabled is False
