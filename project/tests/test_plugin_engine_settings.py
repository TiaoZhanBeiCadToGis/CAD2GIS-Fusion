import pytest

from qgis_plugin.fiberweave import bootstrap


def make_engine(path):
    for name in ("cad2gis/pipeline.py", "services/worker_cli.py", "config/default_config.yaml"):
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")
    return path.resolve()


@pytest.fixture
def installed_engine(tmp_path, monkeypatch):
    plugin = tmp_path / "plugins" / "fiberweave"
    monkeypatch.setattr(bootstrap, "__file__", str(plugin / "bootstrap.py"))
    monkeypatch.delenv("CAD2GIS_ENGINE_ROOT", raising=False)
    return make_engine(plugin / "engine")


def test_obsolete_saved_plugin_path_recovers_bundled_engine(installed_engine):
    retired = installed_engine.parent.parent / "retired_plugin" / "engine"
    assert bootstrap.restore_engine_root(str(retired)) == installed_engine


def test_incomplete_saved_engine_recovers_bundled_engine(tmp_path, installed_engine):
    incomplete = tmp_path / "incomplete"
    incomplete.mkdir()
    assert bootstrap.restore_engine_root(str(incomplete)) == installed_engine


def test_valid_custom_engine_is_preserved(tmp_path, installed_engine):
    custom = make_engine(tmp_path / "custom" / "project")
    assert bootstrap.restore_engine_root(str(custom)) == custom


def test_explicit_invalid_engine_is_not_silently_replaced(installed_engine):
    with pytest.raises(bootstrap.EngineNotFoundError):
        bootstrap.resolve_engine_root(str(installed_engine / "missing"))


def test_no_available_engine_reports_actionable_error(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "__file__", str(tmp_path / "empty" / "bootstrap.py"))
    monkeypatch.delenv("CAD2GIS_ENGINE_ROOT", raising=False)
    with pytest.raises(bootstrap.EngineNotFoundError, match="未找到 CAD2GIS 引擎"):
        bootstrap.restore_engine_root(str(tmp_path / "missing"))


def test_malformed_saved_path_recovers_bundled_engine(installed_engine):
    assert bootstrap.restore_engine_root("bad\0path") == installed_engine
