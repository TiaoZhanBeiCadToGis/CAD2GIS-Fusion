import json

from qgis_plugin.fiberweave import migration


class Settings:
    def __init__(self, data):
        self.data = data

    def value(self, key, default=None, **kwargs):
        return self.data.get(key, default)

    def setValue(self, key, value):
        self.data[key] = value

    def contains(self, key):
        return key in self.data

    def allKeys(self):
        return list(self.data)

    def sync(self):
        pass


def test_settings_migration_preserves_user_choices_and_disables_retired_plugin(tmp_path, monkeypatch):
    monkeypatch.setattr(migration, "__file__", str(tmp_path / "migration.py"))
    (tmp_path / "installation.json").write_text(json.dumps({
        "package_sha256": "a" * 64,
        "previous_settings_prefixes": ["Legacy/CAD2GIS"],
        "previous_modules": ["previous_plugin", "fiberweave"],
    }), encoding="utf-8")
    settings = Settings({"Legacy/CAD2GIS/input": "drawing.dwg",
                         "Legacy/CAD2GIS/output": "old-output",
                         "FiberWeave/CAD2GIS/output": "chosen-output",
                         "PythonPlugins/previous_plugin": True,
                         "PythonPlugins/unrelated": True})
    assert migration.migrate_settings(settings)
    assert settings.data["FiberWeave/CAD2GIS/input"] == "drawing.dwg"
    assert settings.data["FiberWeave/CAD2GIS/output"] == "chosen-output"
    assert settings.data["PythonPlugins/previous_plugin"] is False
    assert settings.data["PythonPlugins/unrelated"] is True
    assert not migration.migrate_settings(settings)


def test_invalid_installation_receipt_does_not_change_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(migration, "__file__", str(tmp_path / "migration.py"))
    (tmp_path / "installation.json").write_text('{"package_sha256":"invalid"}', encoding="utf-8")
    settings = Settings({"keep": "value"})
    assert not migration.migrate_settings(settings)
    assert settings.data == {"keep": "value"}
