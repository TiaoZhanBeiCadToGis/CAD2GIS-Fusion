"""Business source IDs must survive GeoPackage's internal row-ID handling."""

import pyogrio
import pytest

from cad2gis.scene.service import SceneError
from tests.commands.test_effective_generation_input import api, fixture


def test_business_fid_and_source_uuid_survive_effective_source_write(tmp_path):
    from cad2gis.commands.adapters.staged_artifacts import _source

    snapshot, template, bindings = fixture()
    target = next(x for x in snapshot.package.objects if x.object_type == "IMB")
    target.properties["fid"] = "SURVEY-ROW-ALPHA"
    target.properties["__fw_storage_fid"] = "ANOTHER-BUSINESS-FIELD"
    projected = api()(snapshot, template, bindings=bindings)
    path = tmp_path / "effective.gpkg"
    _source(projected, path)
    frame = pyogrio.read_dataframe(path, layer="IMB", fid_as_index=True)
    row = frame.loc[frame.CODE == target.code].iloc[0]
    assert row["fid"] == "SURVEY-ROW-ALPHA"
    assert row["__fw_storage_fid"] == "ANOTHER-BUSINESS-FIELD"
    assert row["FW_UUID"] == str(target.fw_uuid)
    assert len(frame) == 47


def test_source_write_failure_is_an_explicit_command_error(tmp_path, monkeypatch):
    from cad2gis.commands.adapters.staged_artifacts import _source

    snapshot, template, bindings = fixture()
    projected = api()(snapshot, template, bindings=bindings)

    def fail(*args, **kwargs):
        raise pyogrio.errors.FieldError("invalid source field")

    monkeypatch.setattr(pyogrio, "write_dataframe", fail)
    with pytest.raises(SceneError, match="INVALID_REQUEST"):
        _source(projected, tmp_path / "invalid.gpkg")
