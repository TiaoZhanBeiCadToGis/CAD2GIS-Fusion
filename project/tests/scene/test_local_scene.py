import hashlib
import json
import sqlite3
from uuid import UUID

import geopandas as gpd
import pytest
from shapely.geometry import LineString, box

PROJECT, SCENE, SOURCE = UUID(int=801), UUID(int=802), UUID(int=803)


def api():
    try:
        from cad2gis.scene.package import load_scene_package
        from cad2gis.scene.service import (
            ContextResource,
            CRSDecision,
            SceneError,
            SceneService,
        )
    except ImportError:
        pytest.fail("local context/scene service is not implemented")
    return CRSDecision, ContextResource, SceneService, SceneError, load_scene_package


def write_source(
    root,
    *,
    role="roads",
    crs="EPSG:3857",
    suffix=".gpkg",
    duplicate=False,
    hidden=False,
):
    root.mkdir(exist_ok=True)
    path = root / ("input" + suffix)
    geometry = [LineString([(0, 0), (2, 0)])] if role == "roads" else [box(0, 0, 2, 2)]
    values = {
        "stable_id": ["source-1"],
        "label": ["Original"],
        "vendor": ["FUTURE_ENUM"],
    }
    if hidden:
        values["bpe_code"] = ["HIDDEN-ANSWER"]
    frame = gpd.GeoDataFrame(values, geometry=geometry, crs=crs)
    if duplicate:
        import pandas as pd

        frame = gpd.GeoDataFrame(
            pd.concat([frame, frame], ignore_index=True), crs=frame.crs
        )
    frame.to_file(
        path,
        layer="input" if suffix == ".gpkg" else None,
        driver="GPKG" if suffix == ".gpkg" else "ESRI Shapefile",
    )
    return path


def service(
    root,
    *,
    role="roads",
    path="input.gpkg",
    license="CC-BY-4.0",
    captured_at="NOT_RECORDED",
    aoi=None,
):
    _, resource, model, _, _ = api()
    entry = resource(
        source_ref="registered-input",
        source_id=SOURCE,
        path=path,
        role=role,
        identity_field="stable_id",
        input_role="PUBLIC_CONTEXT",
        license=license,
        captured_at=captured_at,
    )
    return model(
        PROJECT,
        SCENE,
        root,
        [entry],
        project_crs="EPSG:3857",
        sample_kind="SYNTHETIC_TEST",
        actor_id="test-designer",
        aoi=aoi,
        scratch_root=root.parent / "scratch",
    )


def prepare(svc, *, role="roads", confirmed=True, source_crs=None):
    decision = api()[0](
        project_crs="EPSG:3857", source_crs=source_crs, confirmed=confirmed
    )
    mapping = {"name": "label", "vendor_type": "vendor"}
    if role == "admin":
        mapping["admin_name"] = "label"
    return svc.prepare_context("registered-input", role, mapping, decision)


def tree_hashes(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def test_local_import_retains_raw_unknowns_and_does_not_make_business_objects(tmp_path):
    root = tmp_path / "source"
    path = write_source(root, role="buildings", crs="EPSG:4326")
    before = tree_hashes(root)
    preview = prepare(service(root, role="buildings"), role="buildings")
    assert preview.can_import is True
    raw = next(x for x in preview.features if x.stage == "RAW")
    normalized = next(x for x in preview.features if x.stage == "NORMALIZED")
    assert raw.geometry.coordinates[0][0] == [2.0, 0.0]
    assert normalized.geometry.coordinates[0][0][0] == pytest.approx(
        222638.981586, rel=1e-6
    )
    assert normalized.properties["vendor_type"] == "FUTURE_ENUM"
    assert raw.properties["vendor"] == "FUTURE_ENUM"
    assert normalized.role == "buildings"
    assert preview.source.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert preview.evidence
    assert tree_hashes(root) == before


def test_missing_crs_is_inspectable_but_cannot_be_packaged_without_decision(tmp_path):
    root = tmp_path / "source"
    write_source(root, crs=None)
    svc = service(root)
    preview = prepare(svc, confirmed=False)
    assert preview.can_import is False
    assert all(x.stage == "RAW" for x in preview.features)
    with pytest.raises(api()[3]) as exc:
        svc.build_scene_package([preview], tmp_path / "scene")
    assert exc.value.code == "CRS_REQUIRED"
    fixed = prepare(svc, source_crs="EPSG:3857")
    assert fixed.can_import is True
    assert next(x for x in fixed.features if x.stage == "RAW").crs is None


def test_registered_resources_and_mapping_guards(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    with pytest.raises(api()[3]):
        svc.prepare_context(
            "unregistered",
            "roads",
            {},
            api()[0](project_crs="EPSG:3857", confirmed=True),
        )
    with pytest.raises(api()[3]) as exc:
        svc.prepare_context(
            "registered-input",
            "roads",
            {"name": "absent"},
            api()[0](project_crs="EPSG:3857", confirmed=True),
        )
    assert exc.value.details["reason"] == "MAPPING_FIELD_MISSING"
    with pytest.raises(api()[3]):
        prepare(service(root, path="../outside.gpkg"))


def test_duplicate_native_ids_and_hidden_building_assignments_are_rejected(tmp_path):
    root = tmp_path / "duplicate"
    write_source(root, duplicate=True)
    with pytest.raises(api()[3]) as exc:
        prepare(service(root))
    assert exc.value.details["reason"] == "DUPLICATE_SOURCE_ID"
    hidden = tmp_path / "hidden"
    write_source(hidden, role="buildings", hidden=True)
    with pytest.raises(api()[3]) as exc:
        prepare(service(hidden, role="buildings"), role="buildings")
    assert exc.value.details["reason"] == "PUBLIC_TRUTH_LEAKAGE"


@pytest.mark.parametrize("suffix", [".gpkg", ".shp"])
def test_offline_scene_roundtrip_deduplicates_imports_and_preserves_sources(
    tmp_path, suffix
):
    root = tmp_path / "source"
    path = write_source(root, suffix=suffix)
    before = tree_hashes(root)
    svc = service(root, path=path.name)
    preview = prepare(svc)
    result = svc.build_scene_package([preview, preview], tmp_path / "scene")
    assert len(result.package.context) == 2
    assert result.package.objects == []
    assert len(result.package.manifest.sources) == 1
    assert (result.path / "context.gpkg").is_file()
    assert (result.path / "scene_manifest.json").is_file()
    reopened = api()[4](result.path)
    assert reopened.business_digest == result.business_digest
    assert reopened.package.to_record() == result.package.to_record()
    assert tree_hashes(root) == before
    with pytest.raises(api()[3]):
        svc.build_scene_package([preview], result.path)


def test_renamed_business_label_and_source_location_preserve_feature_uuid(tmp_path):
    first = tmp_path / "first"
    write_source(first)
    a = prepare(service(first))
    second = tmp_path / "second"
    write_source(second)
    frame = gpd.read_file(second / "input.gpkg")
    frame["label"] = "Renamed"
    frame.to_file(second / "input.gpkg", layer="input", driver="GPKG")
    b = prepare(service(second))
    assert [x.fw_uuid for x in a.features] == [x.fw_uuid for x in b.features]


def test_stale_or_modified_preview_cannot_build_partial_output(tmp_path):
    root = tmp_path / "source"
    path = write_source(root)
    svc = service(root)
    preview = prepare(svc)
    changed = preview.model_copy(deep=True)
    changed.features[0].properties["label"] = "Forged"
    with pytest.raises(api()[3]) as exc:
        svc.build_scene_package([changed], tmp_path / "forged")
    assert exc.value.code == "PREVIEW_MISMATCH"
    with path.open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(api()[3]) as exc:
        svc.build_scene_package([preview], tmp_path / "stale")
    assert exc.value.code == "VERSION_CONFLICT"
    assert not (tmp_path / "stale").exists()


def test_scene_package_hashes_and_cross_table_refs_are_verified(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc)], tmp_path / "scene")
    with (result.path / "context.gpkg").open("ab") as stream:
        stream.write(b"tampered")
    with pytest.raises(api()[3]):
        api()[4](result.path)


def test_unknown_license_and_admin_confirmation_remain_explicit(tmp_path):
    root = tmp_path / "source"
    write_source(root, role="admin")
    svc = service(root, role="admin", license="NOT_RECORDED")
    preview = prepare(svc, role="admin")
    result = svc.build_scene_package([preview], tmp_path / "scene")
    assert "SOURCE_LICENSE_NOT_RECORDED" in result.package.manifest.missing_items
    assert "ADMIN_CONFIRMATION_REQUIRED" in result.package.manifest.missing_items
    assert result.package.manifest.admin_areas[0].confirmed is False


def test_repeat_frozen_inputs_have_same_business_digest_and_cancel_is_atomic(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    preview = prepare(svc)
    first = svc.build_scene_package([preview], tmp_path / "first")
    second = svc.build_scene_package([preview], tmp_path / "second")
    assert first.business_digest == second.business_digest
    with pytest.raises(api()[3]) as exc:
        svc.build_scene_package(
            [preview], tmp_path / "cancelled", cancelled=lambda: True
        )
    assert exc.value.code == "CANCELLED"
    assert not (tmp_path / "cancelled").exists()


def repin(root):
    from cad2gis.scene.models import EngineeringPackage
    from cad2gis.scene.package import business_digest

    path = root / "scene_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    package = EngineeringPackage.model_validate_json(
        (root / "scene.json").read_text(encoding="utf-8")
    )
    manifest["business_digest"] = business_digest(package)
    for name, row in manifest["files"].items():
        target = root / name
        row.update(
            sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
            size=target.stat().st_size,
        )
    path.write_text(json.dumps(manifest), encoding="utf-8")


def test_gpkg_srs_cannot_disagree_with_declared_feature_crs(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc)], tmp_path / "scene")
    with sqlite3.connect(result.path / "context.gpkg") as connection:
        connection.execute(
            "UPDATE gpkg_geometry_columns SET srs_id=4326 WHERE table_name='context_roads_normalized'"
        )
        connection.execute(
            "UPDATE gpkg_contents SET srs_id=4326 WHERE table_name='context_roads_normalized'"
        )
    repin(result.path)
    with pytest.raises(api()[3]):
        api()[4](result.path)


def test_bundled_source_hash_and_raw_lineage_cannot_be_forged(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc)], tmp_path / "scene")
    path = result.path / "scene.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["manifest"]["sources"][0]["sha256"] = "f" * 64
    path.write_text(json.dumps(record), encoding="utf-8")
    repin(result.path)
    with pytest.raises(api()[3]):
        api()[4](result.path)


def test_raw_context_must_match_bundled_source_even_with_valid_hashes(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc)], tmp_path / "scene")
    path = result.path / "scene.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    raw = next(x for x in record["context"] if x["stage"] == "RAW")
    raw["properties"]["label"] = "FORGED"
    frame = gpd.read_file(result.path / "context.gpkg", layer="context_roads_raw")
    frame.loc[frame.fw_uuid == raw["fw_uuid"], "properties_json"] = json.dumps(
        raw["properties"]
    )
    frame.to_file(
        result.path / "context.gpkg", layer="context_roads_raw", driver="GPKG"
    )
    path.write_text(json.dumps(record), encoding="utf-8")
    repin(result.path)
    with pytest.raises(api()[3]):
        api()[4](result.path)


def test_inventory_and_project_decision_changes_invalidate_preview(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    preview = prepare(svc)
    svc.resources["registered-input"].license = "changed-license"
    with pytest.raises(api()[3]) as exc:
        svc.build_scene_package([preview], tmp_path / "changed-registry")
    assert exc.value.code == "VERSION_CONFLICT"
    svc.resources["registered-input"].license = "CC-BY-4.0"
    svc.project_crs = "EPSG:4326"
    with pytest.raises(api()[3]) as exc:
        svc.build_scene_package([preview], tmp_path / "changed-crs")
    assert exc.value.code == "CONTEXT_MISMATCH"


def test_overlapping_admin_candidates_need_explicit_actor_confirmation(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    frame = gpd.GeoDataFrame(
        {"stable_id": ["A", "B"], "label": ["Area A", "Area B"], "vendor": ["X", "X"]},
        geometry=[box(0, 0, 2, 2), box(1, 1, 3, 3)],
        crs="EPSG:3857",
    )
    frame.to_file(root / "input.gpkg", layer="input", driver="GPKG")
    svc = service(root, role="admin")
    preview = prepare(svc, role="admin")
    assert any(x.rule_id == "ADMIN_BOUNDARY_OVERLAP" for x in preview.issues)
    from cad2gis.scene.service import AdminConfirmation

    choice = AdminConfirmation(
        admin_area_uuid=preview.admin_areas[0].fw_uuid,
        actor_id="test-designer",
        confirmed=True,
        reason="Synthetic boundary review",
    )
    result = svc.build_scene_package(
        [preview], tmp_path / "scene", admin_confirmation=choice
    )
    assert sum(x.confirmed for x in result.package.manifest.admin_areas) == 1
    assert "ADMIN_CONFIRMATION_REQUIRED" not in result.package.manifest.missing_items


def test_aoi_filter_preserves_raw_and_reports_empty_context(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    from cad2gis.scene.models import Geometry

    aoi = Geometry.model_validate(
        json.loads(json.dumps(box(10, 10, 20, 20).__geo_interface__))
    )
    preview = prepare(service(root, aoi=aoi))
    assert len(preview.features) == 1 and preview.features[0].stage == "RAW"
    assert "NO_CONTEXT_FEATURES_IN_AOI" in preview.missing_items


def test_invalid_geometry_and_reserved_mapping_are_refused(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    with pytest.raises(api()[3]):
        svc.prepare_context(
            "registered-input",
            "roads",
            {"source_properties": "label"},
            api()[0](project_crs="EPSG:3857", confirmed=True),
        )
    from shapely.geometry import Polygon

    bad = tmp_path / "bad"
    bad.mkdir()
    frame = gpd.GeoDataFrame(
        {"stable_id": ["bad"], "label": ["bad"], "vendor": ["X"]},
        geometry=[Polygon([(0, 0), (2, 2), (0, 2), (2, 0), (0, 0)])],
        crs="EPSG:3857",
    )
    frame.to_file(bad / "input.gpkg", layer="input", driver="GPKG")
    with pytest.raises(api()[3]) as exc:
        prepare(service(bad, role="buildings"), role="buildings")
    assert exc.value.details["reason"] == "SOURCE_GEOMETRY_INVALID"


@pytest.mark.parametrize(
    "artifact", ["scene.json", "context.gpkg", "mapping/context.json"]
)
def test_required_artifact_cannot_be_omitted_from_hash_manifest(tmp_path, artifact):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc)], tmp_path / "scene")
    path = result.path / "scene_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    del manifest["files"][artifact]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(api()[3]):
        api()[4](result.path)


def test_duplicate_manifest_keys_are_rejected(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc)], tmp_path / "scene")
    path = result.path / "scene_manifest.json"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace(
            '"format_version": "1.0"',
            '"format_version": "0.0", "format_version": "1.0"',
        ),
        encoding="utf-8",
    )
    with pytest.raises(api()[3]):
        api()[4](result.path)


def test_independently_prepared_identical_imports_deduplicate(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc), prepare(svc)], tmp_path / "scene")
    assert len(result.package.manifest.sources) == 1


def test_actual_source_capture_time_is_part_of_business_fingerprint(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    first = service(root, captured_at="2026-10-01T00:00:00Z")
    second = service(root, captured_at="2026-10-02T00:00:00Z")
    a = first.build_scene_package([prepare(first)], tmp_path / "first")
    b = second.build_scene_package([prepare(second)], tmp_path / "second")
    assert a.business_digest != b.business_digest


@pytest.mark.parametrize("change", ["scope", "input_role", "objects", "export_status"])
def test_context_container_cannot_claim_engineering_scope(tmp_path, change):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc)], tmp_path / "scene")
    path = result.path / "scene.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    if change == "objects":
        record["objects"] = [
            {"fw_uuid": str(UUID(int=900)), "object_type": "IMB", "state": "CONFIRMED"}
        ]
    elif change != "export_status":
        record["manifest"][change] = (
            "ENGINEERING" if change == "scope" else "PUBLIC_SURVEY"
        )
    path.write_text(json.dumps(record), encoding="utf-8")
    repin(result.path)
    if change == "export_status":
        manifest_path = result.path / "scene_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["export_status"] = "COMPLETE_ENGINEERING"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(api()[3]):
        api()[4](result.path)


@pytest.mark.parametrize("match_copies", [False, True])
def test_field_evidence_is_checked_against_copies_and_source_mapping(
    tmp_path, match_copies
):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    result = svc.build_scene_package([prepare(svc)], tmp_path / "scene")
    path = result.path / "evidence/context.json"
    records = json.loads(path.read_text(encoding="utf-8"))
    records[0]["normalized_value"] = "FORGED"
    path.write_text(json.dumps(records), encoding="utf-8")
    if match_copies:
        scene = result.path / "scene.json"
        record = json.loads(scene.read_text(encoding="utf-8"))
        record["evidence"] = records
        scene.write_text(json.dumps(record), encoding="utf-8")
    repin(result.path)
    with pytest.raises(api()[3]):
        api()[4](result.path)


def test_windows_anchored_relative_paths_are_rejected_before_parent_walk(tmp_path):
    import os

    if os.name != "nt":
        pytest.skip("Windows path semantics")
    root = tmp_path / "source"
    write_source(root)
    # Guard the parent walker during RED so the known bug cannot hang the suite.
    from unittest.mock import PropertyMock, patch

    for path in ("C:input.gpkg", "\\input.gpkg"):
        svc = service(root, path=path)
        with (
            patch.object(
                type(root),
                "parent",
                new_callable=PropertyMock,
                side_effect=AssertionError("unsafe parent walk"),
            ),
            pytest.raises(api()[3]),
        ):
            svc.source_files("registered-input")
