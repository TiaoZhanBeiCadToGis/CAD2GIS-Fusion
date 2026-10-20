from pathlib import Path
from uuid import UUID

import geopandas as gpd
import pytest
from tests.scene.test_local_scene import api, prepare, service, write_source


def test_preview_reads_verified_copy_even_if_source_changes_and_changes_back(
    tmp_path, monkeypatch
):
    import pyogrio

    root = tmp_path / "source"
    path = write_source(root)
    good = path.read_bytes()
    forged = write_source(tmp_path / "forged")
    frame = gpd.read_file(forged)
    frame["label"] = "FORGED"
    frame.to_file(forged, layer="input", driver="GPKG")
    bad = forged.read_bytes()
    real_read = pyogrio.read_dataframe

    def swap_source(read_path, **kwargs):
        path.write_bytes(bad)
        try:
            return real_read(read_path, **kwargs)
        finally:
            path.write_bytes(good)

    monkeypatch.setattr(pyogrio, "read_dataframe", swap_source)
    preview = prepare(service(root))
    assert (
        next(x for x in preview.features if x.stage == "RAW").properties["label"]
        == "Original"
    )
    assert path.read_bytes() == good


def test_active_sqlite_sidecars_are_refused_instead_of_silently_losing_data(tmp_path):
    root = tmp_path / "source"
    path = write_source(root)
    Path(str(path) + "-wal").write_bytes(b"uncheckpointed-data")
    with pytest.raises(api()[3]) as exc:
        prepare(service(root))
    assert exc.value.details["reason"] == "SOURCE_DATABASE_ACTIVE"


@pytest.mark.parametrize("target", ["context", "source"])
def test_offline_loader_rejects_unlisted_database_sidecars(tmp_path, target):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc)], tmp_path / "scene")
    path = (
        result.path / "context.gpkg"
        if target == "context"
        else next((result.path / "sources").rglob("*.gpkg"))
    )
    Path(str(path) + "-wal").write_bytes(b"unlisted-database-state")
    with pytest.raises(api()[3]):
        api()[4](result.path)


def test_cross_source_admin_overlap_is_reported_and_order_independent(tmp_path):
    from cad2gis.scene.service import ContextResource, SceneService
    from shapely.geometry import box
    from tests.scene.test_local_scene import PROJECT, SCENE

    root = tmp_path / "source"
    root.mkdir()
    for name, geom in (("first", box(0, 0, 2, 2)), ("second", box(1, 1, 3, 3))):
        gpd.GeoDataFrame(
            {"id": [name], "label": [name]}, geometry=[geom], crs="EPSG:3857"
        ).to_file(root / f"{name}.gpkg", layer="input", driver="GPKG")
    resources = [
        ContextResource(
            source_ref=name,
            source_id=UUID(int=100 + i),
            path=f"{name}.gpkg",
            layer="input",
            role="admin",
            identity_field="id",
            input_role="PUBLIC_CONTEXT",
        )
        for i, name in enumerate(("first", "second"))
    ]
    svc = SceneService(
        PROJECT,
        SCENE,
        root,
        resources,
        project_crs="EPSG:3857",
        sample_kind="SYNTHETIC_TEST",
        actor_id="test-designer",
        scratch_root=tmp_path / "scratch",
    )
    previews = [
        svc.prepare_context(
            x.source_ref,
            "admin",
            {"admin_name": "label"},
            api()[0](project_crs="EPSG:3857", confirmed=True),
        )
        for x in resources
    ]
    a = svc.build_scene_package(previews, tmp_path / "a")
    b = svc.build_scene_package(list(reversed(previews)), tmp_path / "b")
    conflicts = [x for x in a.package.issues if x.rule_id == "ADMIN_BOUNDARY_OVERLAP"]
    assert len(conflicts) == 1 and len(conflicts[0].object_uuids) == 2
    assert conflicts[0].map_geometry is not None
    assert a.business_digest == b.business_digest
    assert "ADMIN_CONFIRMATION_REQUIRED" in a.package.manifest.missing_items
