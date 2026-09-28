from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
import yaml
from shapely.geometry import LineString, Point, Polygon

import cad2gis.design as design_api
from cad2gis.design.input_package import DesignInputError, load_design_input
from scripts.freeze_design_input import (
    BUSINESS_LAYERS,
    freeze_design_input,
    validate_manifest_dict,
)

EXPECTED_COUNTS = {
    "SITE": 1,
    "BOITE": 46,
    "PTECH": 0,
    "IMB": 17,
    "CABLE": 25,
    "INFRASTRUCTURE": 34,
    "ZPM": 1,
    "ZNRO": 0,
}


def _manifest(**updates):
    manifest = {
        "manifest_schema_version": "1.0",
        "freeze_status": "PROVISIONAL",
        "conversion_run_id": "aga-v31-provisional",
        "source_file_hash": "A" * 64,
        "converter_version": "NOT_RECORDED_BY_CONVERTER",
        "rule_version": "TELECOM-MULTIDIM-2.0.0",
        "field_source_registry_version": "2026-08-18",
        "code_dependency_rule_version": "2026-08-27-provisional",
        "project_profile": "morocco_aga",
        "source_crs": "EPSG:26192",
        "output_crs": "EPSG:4326",
        "crs_status": "SOURCE_CONFIRMED_OUTPUT_REPROJECTED",
        "layer_counts": EXPECTED_COUNTS.copy(),
        "absence_reasons": {
            "PTECH": "NOT_PRESENT_IN_SOURCE",
            "ZNRO": "NOT_PRESENT_IN_SOURCE",
        },
        "files": [{"role": "GPKG", "path": "sample.gpkg", "sha256": "A" * 64}],
        "quality_gate_result": "PASS_PROVISIONAL",
        "evidence_package_ref": ["report.json"],
        "direction_evidence_ref": "NOT_RECORDED_BY_CONVERTER",
        "geometry_history_ref": "NOT_RECORDED_BY_CONVERTER",
        "geometry_transform_count": None,
        "cable_wkb_digest": "B" * 64,
        "unresolved_items": [
            {
                "issue_id": "DIRECTION_EVIDENCE_INCOMPLETE",
                "status": "OPEN",
            },
            {
                "issue_id": "GEOMETRY_HISTORY_INCOMPLETE",
                "status": "OPEN",
            }
        ],
        "unresolved_count": 2,
        "created_at": "2026-08-27T00:00:00+00:00",
    }
    manifest.update(updates)
    return manifest


def _write_test_gpkg(path: Path, *, counts=None, srs_id: int = 4326) -> None:
    counts = counts or EXPECTED_COUNTS
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE gpkg_contents "
            "(table_name TEXT PRIMARY KEY, data_type TEXT, identifier TEXT, "
            "description TEXT, last_change TEXT, min_x REAL, min_y REAL, "
            "max_x REAL, max_y REAL, srs_id INTEGER)"
        )
        connection.execute(
            "CREATE TABLE gpkg_geometry_columns "
            "(table_name TEXT PRIMARY KEY, column_name TEXT, geometry_type_name TEXT, "
            "srs_id INTEGER, z INTEGER, m INTEGER)"
        )
        for layer in BUSINESS_LAYERS:
            connection.execute(f'CREATE TABLE "{layer}" (id INTEGER PRIMARY KEY, geom BLOB)')
            connection.execute(
                "INSERT INTO gpkg_contents(table_name, data_type, identifier, srs_id) "
                "VALUES (?, 'features', ?, ?)",
                (layer, layer, srs_id),
            )
            connection.execute(
                "INSERT INTO gpkg_geometry_columns "
                "(table_name, column_name, geometry_type_name, srs_id, z, m) "
                "VALUES (?, 'geom', 'GEOMETRY', ?, 0, 0)",
                (layer, srs_id),
            )
            connection.executemany(
                f'INSERT INTO "{layer}"(geom) VALUES (?)',
                [(f"{layer}-{index}".encode("ascii"),) for index in range(counts[layer])],
            )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _write_test_qgz(path: Path, counts=None, *, project_crs="EPSG:26192", layer_crs="EPSG:4326") -> None:
    counts = counts or EXPECTED_COUNTS
    project_layers = []
    for layer in BUSINESS_LAYERS:
        (path.parent / f"{layer}.shp").write_bytes(b"shp")
        header = bytearray(32)
        header[4:8] = struct.pack("<I", counts[layer])
        (path.parent / f"{layer}.dbf").write_bytes(header)
        project_layers.append(
            f"<maplayer><layername>{layer}</layername><datasource>./{layer}.shp</datasource>"
            f"<srs><spatialrefsys><authid>{layer_crs}</authid></spatialrefsys></srs></maplayer>"
        )
    xml = (
        "<qgis><projectCrs><spatialrefsys><authid>" + project_crs
        + "</authid></spatialrefsys></projectCrs><projectlayers>"
        + "".join(project_layers)
        + "</projectlayers></qgis>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("test.qgs", xml)


def test_manifest_rejects_missing_conversion_run_id():
    manifest = _manifest(conversion_run_id="")
    with pytest.raises(ValueError, match="conversion_run_id"):
        validate_manifest_dict(manifest)


def test_manifest_rejects_empty_layer_without_reason():
    manifest = _manifest(absence_reasons={"ZNRO": "NOT_PRESENT_IN_SOURCE"})
    with pytest.raises(ValueError, match="PTECH.*absence_reason"):
        validate_manifest_dict(manifest)


def test_manifest_rejects_untraceable_merged_cable():
    manifest = _manifest(direction_evidence_ref=None)
    with pytest.raises(ValueError, match="direction_evidence_ref"):
        validate_manifest_dict(manifest)


def test_not_recorded_direction_requires_unresolved_item():
    manifest = _manifest(
        unresolved_items=[{"issue_id": "GEOMETRY_HISTORY_INCOMPLETE", "status": "OPEN"}],
        unresolved_count=1,
    )
    with pytest.raises(ValueError, match="DIRECTION_EVIDENCE_INCOMPLETE"):
        validate_manifest_dict(manifest)


def test_not_recorded_geometry_requires_unresolved_item():
    manifest = _manifest(
        unresolved_items=[{"issue_id": "DIRECTION_EVIDENCE_INCOMPLETE", "status": "OPEN"}],
        unresolved_count=1,
    )
    with pytest.raises(ValueError, match="GEOMETRY_HISTORY_INCOMPLETE"):
        validate_manifest_dict(manifest)


def test_valid_provisional_manifest_passes():
    validate_manifest_dict(_manifest())


def test_freeze_rejects_missing_required_file(tmp_path):
    gpkg = tmp_path / "sample.gpkg"
    _write_test_gpkg(gpkg)
    with pytest.raises(FileNotFoundError, match="missing.json"):
        freeze_design_input(
            gpkg,
            [tmp_path / "missing.json"],
            None,
            None,
            tmp_path / "manifest.json",
            conversion_run_id="aga-v31-provisional",
            rule_version="TELECOM-MULTIDIM-2.0.0",
            absence_reasons={
                "PTECH": "NOT_PRESENT_IN_SOURCE",
                "ZNRO": "NOT_PRESENT_IN_SOURCE",
            },
            freeze_status="PROVISIONAL",
            profile={"layer_counts": EXPECTED_COUNTS, "output_crs": "EPSG:4326"},
        )


def test_freeze_rejects_layer_count_mismatch(tmp_path):
    gpkg = tmp_path / "sample.gpkg"
    counts = EXPECTED_COUNTS | {"BOITE": 45}
    _write_test_gpkg(gpkg, counts=counts)
    evidence = tmp_path / "report.json"
    evidence.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="BOITE.*45.*46"):
        freeze_design_input(
            gpkg,
            [evidence],
            None,
            None,
            tmp_path / "manifest.json",
            conversion_run_id="aga-v31-provisional",
            rule_version="TELECOM-MULTIDIM-2.0.0",
            absence_reasons={
                "PTECH": "NOT_PRESENT_IN_SOURCE",
                "ZNRO": "NOT_PRESENT_IN_SOURCE",
            },
            freeze_status="PROVISIONAL",
            profile={"layer_counts": EXPECTED_COUNTS, "output_crs": "EPSG:4326"},
        )


def test_freeze_rejects_output_crs_mismatch(tmp_path):
    gpkg = tmp_path / "sample.gpkg"
    _write_test_gpkg(gpkg, srs_id=26192)
    evidence = tmp_path / "report.json"
    evidence.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="output CRS"):
        freeze_design_input(
            gpkg,
            [evidence],
            None,
            None,
            tmp_path / "manifest.json",
            conversion_run_id="aga-v31-provisional",
            rule_version="TELECOM-MULTIDIM-2.0.0",
            absence_reasons={
                "PTECH": "NOT_PRESENT_IN_SOURCE",
                "ZNRO": "NOT_PRESENT_IN_SOURCE",
            },
            freeze_status="PROVISIONAL",
            profile={"layer_counts": EXPECTED_COUNTS, "output_crs": "EPSG:4326"},
        )


def test_freeze_writes_manifest_without_changing_source_gpkg(tmp_path):
    gpkg = tmp_path / "sample.gpkg"
    _write_test_gpkg(gpkg)
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps({"converter_version": "test-converter", "geometry_transform_count": 3}),
        encoding="utf-8",
    )
    output = tmp_path / "manifest.json"
    before = _sha256(gpkg)

    manifest = freeze_design_input(
        gpkg,
        [report],
        None,
        None,
        output,
        conversion_run_id="aga-v31-provisional",
        rule_version="TELECOM-MULTIDIM-2.0.0",
        absence_reasons={
            "PTECH": "NOT_PRESENT_IN_SOURCE",
            "ZNRO": "NOT_PRESENT_IN_SOURCE",
        },
        freeze_status="PROVISIONAL",
        profile={
            "name": "morocco_aga",
            "source_crs": "EPSG:26192",
            "output_crs": "EPSG:4326",
            "layer_counts": EXPECTED_COUNTS,
            "field_source_registry_version": "2026-08-18",
            "code_dependency_rule_version": "2026-08-27-provisional",
        },
    )

    assert output.is_file()
    assert _sha256(gpkg) == before
    assert manifest["layer_counts"] == EXPECTED_COUNTS
    assert manifest["output_crs"] == "EPSG:4326"
    assert manifest["direction_evidence_ref"] == "NOT_RECORDED_BY_CONVERTER"
    assert manifest["geometry_history_ref"] == "NOT_RECORDED_BY_CONVERTER"
    assert manifest["unresolved_count"] >= 1
    assert json.loads(output.read_text(encoding="utf-8")) == manifest


def test_qgz_primary_contract_accepts_matching_99_style_package(tmp_path):
    gpkg = tmp_path / "sample.gpkg"
    _write_test_gpkg(gpkg)
    qgz = tmp_path / "AGA_Morocco.qgz"
    _write_test_qgz(qgz)
    report = tmp_path / "report.json"
    report.write_text("{}", encoding="utf-8")

    manifest = freeze_design_input(
        gpkg,
        [qgz, report],
        None,
        None,
        tmp_path / "manifest.json",
        conversion_run_id="repro-final99",
        rule_version="TELECOM-MULTIDIM-2.0.0",
        absence_reasons={"PTECH": "NOT_YET_DESIGNED", "ZNRO": "NOT_PRESENT_IN_SOURCE"},
        freeze_status="PROVISIONAL",
        profile={
            "source_crs": "EPSG:26192",
            "output_crs": "EPSG:4326",
            "layer_counts": EXPECTED_COUNTS,
            "qgis_contract_required": True,
        },
    )

    assert manifest["primary_freeze_artifact"] == "QGZ"
    assert manifest["qgis_contract"]["layer_counts"] == EXPECTED_COUNTS


def test_qgz_primary_contract_rejects_count_mismatch(tmp_path):
    gpkg = tmp_path / "sample.gpkg"
    _write_test_gpkg(gpkg)
    qgz = tmp_path / "AGA_Morocco.qgz"
    _write_test_qgz(qgz, EXPECTED_COUNTS | {"BOITE": 45})
    report = tmp_path / "report.json"
    report.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="QGZ layer counts do not match GeoPackage"):
        freeze_design_input(
            gpkg,
            [qgz, report],
            None,
            None,
            tmp_path / "manifest.json",
            conversion_run_id="repro-final99",
            rule_version="TELECOM-MULTIDIM-2.0.0",
            absence_reasons={"PTECH": "NOT_YET_DESIGNED", "ZNRO": "NOT_PRESENT_IN_SOURCE"},
            freeze_status="PROVISIONAL",
            profile={
                "source_crs": "EPSG:26192",
                "output_crs": "EPSG:4326",
                "layer_counts": EXPECTED_COUNTS,
                "qgis_contract_required": True,
            },
        )


def test_final99_profile_uses_confirmed_ptech_reason_and_nonempty_znro():
    profile_path = Path(__file__).parents[2] / "tests" / "fixtures" / "design" / "final99.yaml"
    profile = yaml.safe_load(profile_path.read_text(encoding="utf-8"))

    assert sum(profile["layer_counts"].values()) == 99
    assert profile["layer_counts"]["PTECH"] == 0
    assert profile["absence_reasons"]["PTECH"] == "NOT_YET_DESIGNED"
    assert profile["absence_reason_status"]["PTECH"] == "GIS_CONFIRMED"
    assert profile["layer_counts"]["ZNRO"] == 1
    assert "ZNRO" not in profile["absence_reasons"]
    assert profile["primary_freeze_artifact"] == "QGZ"


def test_active_design_input_is_repository_resolvable_and_matches_manifest():
    project_root = Path(__file__).parents[2]
    repository_root = project_root.parent.resolve()
    regression_profiles = json.loads(
        (project_root / "config" / "regression_profiles.json").read_text(
            encoding="utf-8"
        )
    )
    active = regression_profiles["morocco"]["design_input"]
    profile_path = project_root / active["profile"]
    manifest_path = project_root / active["manifest"]

    profile = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    gpkg_reference = Path(profile["gpkg"])

    assert not gpkg_reference.is_absolute(), "active input cannot depend on a developer-local path"
    gpkg_path = (repository_root / gpkg_reference).resolve()
    assert gpkg_path.is_relative_to(repository_root)
    assert gpkg_path.is_file()
    assert profile["layer_counts"] == EXPECTED_COUNTS
    assert manifest["layer_counts"] == EXPECTED_COUNTS
    assert (
        active["freeze_status"]
        == profile["freeze_status"]
        == manifest["freeze_status"]
    )
    assert active["conversion_run_id"] == profile["conversion_run_id"]
    assert active["conversion_run_id"] == manifest["conversion_run_id"]

    for frozen_file in manifest["files"]:
        frozen_reference = Path(frozen_file["path"])
        assert not frozen_reference.is_absolute(), (
            f"active manifest file must be repository-relative: {frozen_reference}"
        )
        frozen_path = (repository_root / frozen_reference).resolve()
        assert frozen_path.is_relative_to(repository_root)
        assert frozen_path.is_file(), f"active manifest file is missing: {frozen_reference}"
        assert _sha256(frozen_path) == frozen_file["sha256"], (
            f"active manifest hash mismatch: {frozen_file['role']} ({frozen_reference})"
        )


def test_profile_refresh_uses_new_manifest_without_mutating_v31_history():
    project_root = Path(__file__).parents[2]
    regression_profiles = json.loads(
        (project_root / "config" / "regression_profiles.json").read_text(encoding="utf-8")
    )
    active = regression_profiles["morocco"]["design_input"]
    assert active["manifest"] == (
        "data/reference/design_inputs/aga-v31-profile-refresh/design_input_manifest.json"
    )

    old_manifest = json.loads(
        (
            project_root
            / "data/reference/design_inputs/aga-v31-provisional/design_input_manifest.json"
        ).read_text(encoding="utf-8")
    )
    old_profile_record = next(
        item for item in old_manifest["files"] if item["role"] == "PROJECT_PROFILE"
    )
    assert old_profile_record == {
        "path": "project/config/design/profiles/morocco_aga.yaml",
        "role": "PROJECT_PROFILE",
        "sha256": "C4099156ED9CF193881F0A0A63D7A15134F25BFEA64881AC131A0AC3C9E43881",
        "size_bytes": 2633,
    }


def test_frozen_registry_does_not_follow_live_converter_policy():
    repository_root = Path(__file__).parents[3]
    profile = yaml.safe_load(
        (repository_root / "project/config/design/profiles/morocco_aga.yaml").read_text(
            encoding="utf-8"
        )
    )
    frozen_registry = repository_root / profile["field_source_registry"]
    live_registry = repository_root / "project/config/field_source_registry.json"

    assert frozen_registry.resolve() != live_registry.resolve()
    assert _sha256(frozen_registry) == (
        "741F06828DBA02237535D952273E1602AB5FB6984545B0D3A4F46D8D6D02B2AF"
    )
    frozen = json.loads(frozen_registry.read_text(encoding="utf-8"))
    live = json.loads(live_registry.read_text(encoding="utf-8"))
    assert "PROJECT" not in frozen["SITE"]["PROPRIETAIRE"]
    assert "PROJECT" in live["SITE"]["PROPRIETAIRE"]


LOADER_COUNTS = {
    "SITE": 1,
    "BOITE": 2,
    "PTECH": 0,
    "IMB": 1,
    "CABLE": 1,
    "INFRASTRUCTURE": 1,
    "ZPM": 1,
    "ZNRO": 0,
}


def _write_loader_gpkg(
    path: Path,
    *,
    missing_layer: str | None = None,
    duplicate_code: bool = False,
    missing_code: bool = False,
    invalid_geometry: bool = False,
    dangling_relation: bool = False,
    crs: str | None = "EPSG:4326",
) -> None:
    boite_codes = ["BOX-001", "BOX-001" if duplicate_code else "BOX-002"]
    if missing_code:
        boite_codes[1] = None
    frames = {
        "SITE": gpd.GeoDataFrame(
            {"CODE": ["SITE-001"]}, geometry=[Point(0, 0)], crs=crs
        ),
        "BOITE": gpd.GeoDataFrame(
            {"CODE": boite_codes, "CABLE_AMONT": ["CAB-001", "CAB-001"]},
            geometry=[Point(1, 0), Point(2, 0)],
            crs=crs,
        ),
        "PTECH": gpd.GeoDataFrame(
            {"CODE": pd.Series(dtype="object")},
            geometry=gpd.GeoSeries([], crs=crs),
            crs=crs,
        ),
        "IMB": gpd.GeoDataFrame(
            {
                "CODE": ["IMB-001"],
                "BPE_CODE": ["MISSING-BOX" if dangling_relation else "BOX-002"],
            },
            geometry=[Point(3, 0)],
            crs=crs,
        ),
        "CABLE": gpd.GeoDataFrame(
            {
                "CODE": ["CAB-001"],
                "ORIGINE": ["SITE-001"],
                "EXTREMITE": ["BOX-001"],
            },
            geometry=[LineString([(0, 0), (1, 0)])],
            crs=crs,
        ),
        "INFRASTRUCTURE": gpd.GeoDataFrame(
            {"CODE": ["INF-001"]},
            geometry=[LineString([(0, 0), (3, 0)])],
            crs=crs,
        ),
        "ZPM": gpd.GeoDataFrame(
            {"CODE": ["ZPM-001"]},
            geometry=[
                Polygon([(0, 0), (2, 2), (0, 2), (2, 0), (0, 0)])
                if invalid_geometry
                else Polygon([(0, 0), (3, 0), (3, 3), (0, 3), (0, 0)])
            ],
            crs=crs,
        ),
        "ZNRO": gpd.GeoDataFrame(
            {"CODE": pd.Series(dtype="object")},
            geometry=gpd.GeoSeries([], crs=crs),
            crs=crs,
        ),
    }
    geometry_types = {
        "SITE": "Point",
        "BOITE": "Point",
        "PTECH": "Point",
        "IMB": "Point",
        "CABLE": "LineString",
        "INFRASTRUCTURE": "LineString",
        "ZPM": "Polygon",
        "ZNRO": "Polygon",
    }
    for layer in BUSINESS_LAYERS:
        if layer == missing_layer:
            continue
        pyogrio.write_dataframe(
            frames[layer],
            path,
            layer=layer,
            driver="GPKG",
            append=path.exists(),
            geometry_type=geometry_types[layer],
        )


def _write_loader_package(tmp_path: Path, **gpkg_options) -> Path:
    gpkg = tmp_path / "facts.gpkg"
    _write_loader_gpkg(gpkg, **gpkg_options)
    rules = tmp_path / "code_dependency_rules.yaml"
    rules.write_text(
        yaml.safe_dump(
            {
                "version": "test-provisional",
                "freeze_status": "PROVISIONAL",
                "rules": [
                    {
                        "id": "ENDPOINT-ORIGIN",
                        "source": "BOITE.CODE",
                        "target": "CABLE.ORIGINE",
                        "relation": "DIRECT_REFERENCE",
                        "confirmation_status": "PENDING_GIS_CONFIRMATION",
                    },
                    {
                        "id": "ENDPOINT-END",
                        "source": "BOITE.CODE",
                        "target": "CABLE.EXTREMITE",
                        "relation": "DIRECT_REFERENCE",
                        "confirmation_status": "PENDING_GIS_CONFIRMATION",
                    },
                    {
                        "id": "IMB-SERVICE",
                        "source": "BOITE.CODE",
                        "target": "IMB.BPE_CODE",
                        "relation": "DIRECT_REFERENCE",
                        "confirmation_status": "PENDING_GIS_CONFIRMATION",
                    },
                    {
                        "id": "UPSTREAM-CABLE",
                        "source": "CABLE.CODE",
                        "target": "BOITE.CABLE_AMONT",
                        "relation": "DIRECT_REFERENCE",
                        "confirmation_status": "PENDING_GIS_CONFIRMATION",
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    evidence = tmp_path / "evidence.json"
    evidence.write_text('{"kind":"synthetic-test-evidence"}', encoding="utf-8")
    manifest = _manifest(
        conversion_run_id="loader-test",
        source_file_hash="C" * 64,
        layer_counts=LOADER_COUNTS.copy(),
        files=[
            {
                "role": "GPKG",
                "path": gpkg.name,
                "sha256": _sha256(gpkg),
                "size_bytes": gpkg.stat().st_size,
            },
            {
                "role": "CODE_DEPENDENCY_RULES",
                "path": rules.name,
                "sha256": _sha256(rules),
                "size_bytes": rules.stat().st_size,
            },
            {
                "role": "FUTURE_EVIDENCE_ROLE",
                "path": evidence.name,
                "sha256": _sha256(evidence),
                "size_bytes": evidence.stat().st_size,
            },
        ],
        evidence_package_ref=[rules.name, evidence.name],
        future_task1_field={"preserve": True},
    )
    manifest_path = tmp_path / "design_input_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest_path


def test_design_public_api_exports_input_package_contract():
    assert design_api.DesignInputPackage.__name__ == "DesignInputPackage"
    assert design_api.load_design_input is load_design_input


def test_loader_prefers_nearest_relative_reference_in_linked_worktree_layout(
    tmp_path,
):
    main_evidence = tmp_path / "project" / "config" / "evidence.json"
    linked_root = tmp_path / ".worktrees" / "feature"
    linked_evidence = linked_root / "project" / "config" / "evidence.json"
    package_dir = linked_root / "project" / "data" / "output" / "design_inputs" / "sample"
    package_dir.mkdir(parents=True)
    main_evidence.parent.mkdir(parents=True)
    linked_evidence.parent.mkdir(parents=True)
    evidence_content = '{"kind":"shared-repository-evidence"}'
    main_evidence.write_text(evidence_content, encoding="utf-8")
    linked_evidence.write_text(evidence_content, encoding="utf-8")

    manifest_path = _write_loader_package(package_dir)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    reference = "project/config/evidence.json"
    for frozen_file in manifest["files"]:
        if frozen_file["role"] == "FUTURE_EVIDENCE_ROLE":
            frozen_file["path"] = reference
            frozen_file["sha256"] = _sha256(linked_evidence)
            frozen_file["size_bytes"] = linked_evidence.stat().st_size
    manifest["evidence_package_ref"] = [
        reference if item == "evidence.json" else item
        for item in manifest["evidence_package_ref"]
    ]
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    package = load_design_input(manifest_path)

    frozen_file = package.evidence_index.by_role["FUTURE_EVIDENCE_ROLE"][0]
    assert frozen_file.path == linked_evidence.resolve()


def test_loader_preserves_all_layers_empty_layers_and_source_hash(tmp_path):
    manifest_path = _write_loader_package(tmp_path)
    gpkg = tmp_path / "facts.gpkg"
    before = _sha256(gpkg)

    package = load_design_input(manifest_path)

    assert tuple(package.layers) == BUSINESS_LAYERS
    assert package.layers["PTECH"].empty
    assert package.layers["ZNRO"].empty
    assert package.manifest.absence_reasons["PTECH"] == "NOT_PRESENT_IN_SOURCE"
    assert package.manifest.extensions["future_task1_field"] == {"preserve": True}
    assert _sha256(gpkg) == before


def test_loader_rejects_changed_file_hash(tmp_path):
    manifest_path = _write_loader_package(tmp_path)
    evidence = tmp_path / "evidence.json"
    evidence.write_text("changed", encoding="utf-8")

    with pytest.raises(DesignInputError) as caught:
        load_design_input(manifest_path)

    assert caught.value.code == "FILE_HASH_MISMATCH"


def test_loader_rejects_missing_frozen_file(tmp_path):
    manifest_path = _write_loader_package(tmp_path)
    (tmp_path / "evidence.json").unlink()

    with pytest.raises(DesignInputError) as caught:
        load_design_input(manifest_path)

    assert caught.value.code == "FILE_NOT_FOUND"


def test_loader_rejects_missing_business_layer(tmp_path):
    manifest_path = _write_loader_package(tmp_path, missing_layer="ZNRO")

    with pytest.raises(DesignInputError) as caught:
        load_design_input(manifest_path)

    assert caught.value.code == "MISSING_BUSINESS_LAYER"


def test_loader_rejects_layer_count_mismatch(tmp_path):
    manifest_path = _write_loader_package(tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["layer_counts"]["BOITE"] = 3
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(DesignInputError) as caught:
        load_design_input(manifest_path)

    assert caught.value.code == "LAYER_COUNT_MISMATCH"


def test_loader_rejects_duplicate_nonempty_code(tmp_path):
    manifest_path = _write_loader_package(tmp_path, duplicate_code=True)

    with pytest.raises(DesignInputError) as caught:
        load_design_input(manifest_path)

    assert caught.value.code == "DUPLICATE_CODE"
    assert caught.value.context["layer"] == "BOITE"


def test_loader_rejects_known_crs_mismatch(tmp_path):
    manifest_path = _write_loader_package(tmp_path, crs="EPSG:3857")

    with pytest.raises(DesignInputError) as caught:
        load_design_input(manifest_path)

    assert caught.value.code == "CRS_MISMATCH"


def test_loader_reports_degradable_quality_issues(tmp_path):
    manifest_path = _write_loader_package(
        tmp_path, missing_code=True, invalid_geometry=True, crs=None
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["output_crs"] = None
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    package = load_design_input(manifest_path)
    issue_codes = {issue.code for issue in package.issues}

    assert {"PROVISIONAL_INPUT", "UNKNOWN_CRS", "MISSING_CODE", "INVALID_GEOMETRY"} <= issue_codes


def test_loader_indexes_future_file_roles_and_evidence_refs(tmp_path):
    package = load_design_input(_write_loader_package(tmp_path))

    assert len(package.evidence_index.by_role["FUTURE_EVIDENCE_ROLE"]) == 1
    assert "evidence.json" in package.evidence_index.by_reference
    assert package.evidence_index.unresolved_references == ()


def test_loader_extracts_exact_code_relations_without_spatial_guessing(tmp_path):
    package = load_design_input(_write_loader_package(tmp_path))
    relations = {(item.target_layer, item.target_field, item.reference_code, item.source_layer) for item in package.relations}

    assert ("CABLE", "ORIGINE", "SITE-001", "SITE") in relations
    assert ("CABLE", "EXTREMITE", "BOX-001", "BOITE") in relations
    assert ("IMB", "BPE_CODE", "BOX-002", "BOITE") in relations
    assert all(item.confirmation_status == "PENDING_GIS_CONFIRMATION" for item in package.relations)
    assert "RELATION_PENDING_CONFIRMATION" in {issue.code for issue in package.issues}


def test_loader_reports_dangling_relation_without_guessing(tmp_path):
    package = load_design_input(
        _write_loader_package(tmp_path, dangling_relation=True)
    )

    dangling = [
        item
        for item in package.relations
        if item.reference_code == "MISSING-BOX"
    ]
    assert len(dangling) == 1
    assert dangling[0].resolution_status == "DANGLING"
    assert dangling[0].source_layer is None
    assert "DANGLING_RELATION" in {issue.code for issue in package.issues}
