import hashlib
import shutil
from pathlib import Path
from uuid import UUID

import pytest
from cad2gis.scene.models import EIGHT_LAYERS
from cad2gis.scene.service import SceneError


def service(tmp_path, small_dxf):
    from cad2gis.scene.conversion_bridge import CADResource, ConversionService

    root = tmp_path / "sources"
    root.mkdir(exist_ok=True)
    source = root / "input.dxf"
    shutil.copyfile(small_dxf, source)
    return ConversionService(
        project_uuid=UUID(int=501),
        scene_uuid=UUID(int=502),
        resource_root=root,
        resources=[
            CADResource(
                source_ref="cad",
                source_id=UUID(int=503),
                dataset_id="persisted-drawing",
                path="input.dxf",
                source_epsg=3857,
                crs_confirmed=True,
            )
        ],
        scratch_root=tmp_path / "scratch",
        actor_id="designer",
        sample_kind="SYNTHETIC_TEST",
    ), source


def prepare(value, **kwargs):
    return value.prepare(
        "cad", source_epsg=3857, target_epsg=3857, crs_confirmed=True, **kwargs
    )


def test_actual_dxf_conversion_roundtrips_eight_layers(tmp_path, small_dxf):
    value, source = service(tmp_path, small_dxf)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    result = prepare(value)
    reopened = value.open(result.preview_id)
    assert reopened.business_digest == result.business_digest
    assert reopened.snapshot.package.manifest.sample_kind == "SYNTHETIC_TEST"
    assert reopened.snapshot.package.manifest.publication_status == "NOT_PUBLISHED"
    assert reopened.snapshot.package.objects
    assert set(result.layer_counts) == set(EIGHT_LAYERS)
    assert sum(result.layer_counts.values()) == len(result.snapshot.package.objects)
    assert all(
        x.state == "DERIVED" and x.properties["source_handle"]
        for x in result.snapshot.package.objects
    )
    assert "DWG_DXF_FIDELITY_NOT_EVALUATED" in result.snapshot.cad_audit.losses
    assert result.snapshot.cad_audit.audit_status != "PASS"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert not list((tmp_path / "scratch" / "staging").iterdir())
    assert not any(
        str(tmp_path) in str(x.to_record()) for x in result.snapshot.package.objects
    )
    value.discard(result.preview_id)
    with pytest.raises(SceneError):
        value.open(result.preview_id)


def test_rerun_has_same_identities_and_business_digest(tmp_path, small_dxf):
    value, _ = service(tmp_path, small_dxf)
    first, second = prepare(value), prepare(value)
    assert first.preview_id != second.preview_id
    assert first.business_digest == second.business_digest
    assert {x.fw_uuid for x in first.snapshot.package.objects} == {
        x.fw_uuid for x in second.snapshot.package.objects
    }


def test_missing_crs_and_cancel_never_publish(tmp_path, small_dxf):
    value, _ = service(tmp_path, small_dxf)
    with pytest.raises(SceneError) as exc:
        value.prepare("cad", source_epsg=None, target_epsg=3857, crs_confirmed=False)
    assert exc.value.code == "CRS_REQUIRED"
    with pytest.raises(SceneError) as exc:
        prepare(value, cancelled=lambda: True)
    assert exc.value.code == "CANCELLED"
    assert not list((tmp_path / "scratch" / "previews").iterdir())


def test_timeout_and_midflight_cancel_cleanup(tmp_path, small_dxf):
    import time

    value, _ = service(tmp_path, small_dxf)
    with pytest.raises(SceneError) as exc:
        prepare(value, timeout_seconds=0.1)
    assert exc.value.code == "TIMEOUT"
    started = time.monotonic()
    with pytest.raises(SceneError) as exc:
        prepare(value, cancelled=lambda: time.monotonic() - started > 0.5)
    assert exc.value.code == "CANCELLED"
    assert not list((tmp_path / "scratch" / "staging").iterdir())
    assert not list((tmp_path / "scratch" / "previews").iterdir())


def test_source_change_invalidates_preview(tmp_path, small_dxf):
    value, source = service(tmp_path, small_dxf)
    result = prepare(value)
    source.write_bytes(source.read_bytes() + b"\n")
    with pytest.raises(SceneError) as exc:
        value.open(result.preview_id)
    assert exc.value.code == "VERSION_CONFLICT"


def test_tampered_projection_is_refused(tmp_path, small_dxf):
    value, _ = service(tmp_path, small_dxf)
    result = prepare(value)
    path = (
        Path(value.scratch_root)
        / "previews"
        / str(result.preview_id)
        / "engineering.gpkg"
    )
    with path.open("ab") as stream:
        stream.write(b"tampered")
    with pytest.raises(SceneError):
        value.open(result.preview_id)


def test_configuration_binding_ignores_reference_documents(tmp_path, small_dxf):
    value, _ = service(tmp_path, small_dxf)
    local_config = tmp_path / "local-config"
    shutil.copytree(value.config_root, local_config)
    value.config_root = local_config
    before = value.input_binding("cad")
    (local_config / "reference-not-input.pdf").write_bytes(b"not an algorithm input")
    assert value.input_binding("cad") == before
    (local_config / "default_rules.json").write_bytes(b"{}")
    assert value.input_binding("cad") != before


@pytest.mark.parametrize(
    "field, replacement",
    [
        ("sample_kind", "REAL"),
        ("input_role", "PUBLIC_SURVEY"),
        ("package_scope", "ENGINEERING_WORKSPACE"),
    ],
)
def test_rehashed_bundle_cannot_change_trusted_scope(
    tmp_path, small_dxf, field, replacement
):
    import json

    from cad2gis.scene.models import fingerprint

    value, _ = service(tmp_path, small_dxf)
    result = prepare(value)
    root = value.scratch_root / "previews" / str(result.preview_id)
    snapshot_path = root / "snapshot.json"
    data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    data["package"]["manifest"][field] = replacement
    snapshot_path.write_text(json.dumps(data), encoding="utf-8")
    manifest_path = root / "conversion_bundle.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["metadata"]["business_digest"] = fingerprint(data)
    pin = next(x for x in manifest["files"] if x["path"] == "snapshot.json")
    pin["sha256"] = hashlib.sha256(snapshot_path.read_bytes()).hexdigest()
    pin["size_bytes"] = snapshot_path.stat().st_size
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SceneError):
        value.open(result.preview_id)


def test_native_gpkg_rehashed_geometry_change_is_refused(tmp_path, small_dxf):
    import json

    import pyogrio
    from shapely.affinity import translate

    value, _ = service(tmp_path, small_dxf)
    result = prepare(value)
    root = value.scratch_root / "previews" / str(result.preview_id)
    native = root / "native" / "gpkg" / "input.gpkg"
    frame = pyogrio.read_dataframe(native, layer="CABLE")
    frame.geometry = frame.geometry.map(lambda geom: translate(geom, xoff=1))
    pyogrio.write_dataframe(frame, native, layer="CABLE", driver="GPKG")
    manifest_path = root / "conversion_bundle.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pin = next(x for x in manifest["files"] if x["path"] == "native/gpkg/input.gpkg")
    pin["sha256"] = hashlib.sha256(native.read_bytes()).hexdigest()
    pin["size_bytes"] = native.stat().st_size
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SceneError):
        value.open(result.preview_id)


def test_preview_expiry_is_checked_on_reopen(tmp_path, small_dxf, monkeypatch):
    from datetime import datetime, timedelta

    import cad2gis.scene.conversion_bridge as bridge

    value, _ = service(tmp_path, small_dxf)
    result = prepare(value, ttl_seconds=60)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(seconds=61)

    monkeypatch.setattr(bridge, "datetime", Later)
    with pytest.raises(SceneError) as exc:
        value.open(result.preview_id)
    assert exc.value.code == "PREVIEW_EXPIRED"


def test_runtime_temp_is_ascii_when_required(tmp_path):
    from cad2gis.scene.conversion_runtime import runtime_directory

    unicode_root = tmp_path / "中文目录"
    unicode_root.mkdir()
    with (
        pytest.raises(SceneError) as exc,
        runtime_directory(unicode_root, require_ascii=True),
    ):
        pass
    assert exc.value.details["reason"] == "CONVERSION_ASCII_TEMP_REQUIRED"


def test_explicit_profile_recipe_cannot_import_other_drawing_facts(tmp_path, small_dxf):
    import json

    from cad2gis.scene.conversion_bridge import CADResource

    value, _ = service(tmp_path, small_dxf)
    resource = value.resources["cad"].to_record()
    resource["semantic_profile_ref"] = "semantic_profiles/aga_alb_tr2.yaml"
    value.resources["cad"] = CADResource.model_validate(resource)
    result = prepare(value)
    manifest = (
        value.scratch_root
        / "previews"
        / str(result.preview_id)
        / "native"
        / "conversion_manifest.json"
    )
    native = json.loads(manifest.read_text(encoding="utf-8"))
    assert (
        native["converter"]["profile_resolution"]["project_facts"]["status"]
        != "AUTHORIZED"
    )
    assert all(
        not (x.code or "").startswith("AGA-") for x in result.snapshot.package.objects
    )


def test_embedded_qgis_host_requires_explicit_python_runtime(
    tmp_path, small_dxf, monkeypatch
):
    import cad2gis.scene.conversion_bridge as bridge

    monkeypatch.setattr(bridge.sys, "executable", str(tmp_path / "qgis-bin.exe"))
    with pytest.raises(SceneError) as exc:
        service(tmp_path, small_dxf)
    assert exc.value.details["reason"] == "PYTHON_RUNTIME_REQUIRED"
