from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.unified_pipeline import (
    UnifiedDesignRequest,
    run_unified_assisted_design,
)
from tests.design.test_candidate_evidence import (
    CONFIG,
    NOW,
    eja02_reuse_scenario,
)
from tests.design.workspace_source_fixture import (
    bind_public_source,
    create_bound_public_source,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = PROJECT_ROOT / "config" / "design" / "eja02_candidate_scoring_v1.yaml"


def _workspace_api():
    try:
        from cad2gis.design.engineering_workspace import (
            EngineeringWorkspaceError,
            WorkspaceState,
            load_engineering_workspace,
            write_engineering_workspace,
        )
    except ModuleNotFoundError:
        pytest.fail("Task 2 engineering-workspace persistence is not implemented")
    return (
        EngineeringWorkspaceError,
        WorkspaceState,
        load_engineering_workspace,
        write_engineering_workspace,
    )


@pytest.fixture(scope="module")
def eja02_artifacts():
    result = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW)
    )
    options = build_engineering_options(
        result, load_candidate_scoring_policy(POLICY_PATH)
    )
    return result, options


def _source_gpkg(path: Path) -> Path:
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE survey_marker (code TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO survey_marker VALUES ('READ_ONLY_SOURCE')")
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _write(tmp_path: Path, eja02_artifacts, name: str = "workspace"):
    _, _, _, write_workspace = _workspace_api()
    result, options = eja02_artifacts
    result, source = create_bound_public_source(
        result, tmp_path / f"{name}_source.gpkg"
    )
    before = _sha256(source)
    package = write_workspace(
        result,
        options,
        source,
        tmp_path / name,
        output_crs="EPSG:4326",
        generated_at=datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc),
    )
    assert _sha256(source) == before
    return package, source


def test_workspace_rejects_bound_source_containing_hidden_bpe_assignment(
    tmp_path: Path, eja02_artifacts
) -> None:
    error_type, _, _, write_workspace = _workspace_api()
    result, options = eja02_artifacts
    result, source = create_bound_public_source(
        result,
        tmp_path / "leaked_source.gpkg",
        bpe_code="HIDDEN-BPE-001",
    )

    with pytest.raises(error_type, match="WORKSPACE_PUBLIC_TRUTH_LEAKAGE"):
        write_workspace(
            result,
            options,
            source,
            tmp_path / "leaked_workspace",
            output_crs="EPSG:4326",
            generated_at=NOW,
        )


def test_workspace_revalidates_frozen_source_copy_before_packaging(
    tmp_path: Path, eja02_artifacts, monkeypatch
) -> None:
    import cad2gis.design.engineering_workspace as workspace_module

    error_type, _, _, write_workspace = _workspace_api()
    result, options = eja02_artifacts
    result, source = create_bound_public_source(
        result, tmp_path / "stable_public_source.gpkg"
    )
    original_copy = workspace_module.shutil.copy2

    def copy_then_corrupt(source_path, destination_path):
        copied = original_copy(source_path, destination_path)
        if Path(destination_path).name == "source_facts.gpkg":
            connection = sqlite3.connect(destination_path)
            try:
                connection.execute(
                    'UPDATE "IMB" SET "BPE_CODE" = ?',
                    ("HIDDEN-BPE-AFTER-CHECK",),
                )
                connection.commit()
            finally:
                connection.close()
        return copied

    monkeypatch.setattr(workspace_module.shutil, "copy2", copy_then_corrupt)

    with pytest.raises(
        error_type, match="WORKSPACE_PUBLIC_SOURCE_BINDING_MISMATCH"
    ):
        write_workspace(
            result,
            options,
            source,
            tmp_path / "corrupted_copy_workspace",
            output_crs="EPSG:4326",
            generated_at=NOW,
        )


def test_workspace_roundtrip_directory_manifest_and_business_digest(
    tmp_path: Path, eja02_artifacts
) -> None:
    _, workspace_state, load_workspace, write_workspace = _workspace_api()
    first, source = _write(tmp_path, eja02_artifacts, "first")
    result, options = eja02_artifacts
    result = bind_public_source(result, source)
    second = write_workspace(
        result,
        options,
        source,
        tmp_path / "second",
        output_crs="EPSG:4326",
        generated_at=datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc),
    )

    expected = {
        "workspace_manifest.json",
        "facts/source_facts.gpkg",
        "candidates/candidate_preview.gpkg",
        "review/review_journal.jsonl",
        "review/review_state.json",
    }
    assert expected <= {
        path.relative_to(first.path).as_posix()
        for path in first.path.rglob("*")
        if path.is_file()
    }
    assert first.business_digest == second.business_digest
    assert first.workspace_id == second.workspace_id
    assert first.state is workspace_state.GENERATED
    assert first.manifest["publication_status"] == "NOT_PUBLISHED"
    assert first.manifest["construction_grade"] is False
    assert first.manifest["business_digest"] == first.business_digest
    assert len(first.options) == 3
    assert all(not Path(item).is_absolute() for item in first.manifest["files"])
    assert {
        "review/review_journal.jsonl",
        "review/review_state.json",
    }.isdisjoint(first.manifest["files"])
    for relative, fingerprint in first.manifest["files"].items():
        payload = first.path / relative
        assert fingerprint == {
            "sha256": _sha256(payload),
            "size": payload.stat().st_size,
        }

    reopened = load_workspace(first.path)
    assert reopened.workspace_id == first.workspace_id
    assert reopened.business_digest == first.business_digest
    assert [item.option_key for item in reopened.options] == [
        item.option_key for item in first.options
    ]
    assert reopened.map_allowed is True


def test_workspace_rejects_source_not_bound_to_design_request(
    tmp_path: Path, eja02_artifacts
) -> None:
    error_type, _, _, write_workspace = _workspace_api()
    result, options = eja02_artifacts
    _, source = create_bound_public_source(result, tmp_path / "unbound_source.gpkg")

    with pytest.raises(error_type, match="WORKSPACE_PUBLIC_SOURCE_BINDING_MISSING"):
        write_workspace(
            result,
            options,
            source,
            tmp_path / "unbound_workspace",
            output_crs="EPSG:4326",
            generated_at=NOW,
        )


def test_workspace_refuses_existing_targets_and_source_inside_destination(
    tmp_path: Path, eja02_artifacts
) -> None:
    error_type, _, _, write_workspace = _workspace_api()
    result, options = eja02_artifacts
    source = _source_gpkg(tmp_path / "source.gpkg")
    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(error_type, match="WORKSPACE_OUTPUT_EXISTS"):
        write_workspace(
            result,
            options,
            source,
            existing,
            output_crs="EPSG:4326",
            generated_at=NOW,
        )

    enclosing = tmp_path / "enclosing"
    enclosing.mkdir()
    nested_source = _source_gpkg(enclosing / "nested_source.gpkg")
    with pytest.raises(error_type, match="WORKSPACE_SOURCE_INSIDE_OUTPUT"):
        write_workspace(
            result,
            options,
            nested_source,
            enclosing,
            output_crs="EPSG:4326",
            generated_at=NOW,
        )


def test_candidate_geopackage_has_strict_layers_and_json_cross_links(
    tmp_path: Path, eja02_artifacts
) -> None:
    package, _ = _write(tmp_path, eja02_artifacts)
    gpkg = package.path / "candidates" / "candidate_preview.gpkg"
    with sqlite3.connect(f"file:{gpkg.as_posix()}?mode=ro", uri=True) as connection:
        layers = {
            row[0]
            for row in connection.execute(
                "SELECT table_name FROM gpkg_contents"
            ).fetchall()
        }
        assert layers == {
            "candidate_assignments",
            "candidate_boxes",
            "candidate_issues",
            "candidate_routes",
        }
        for layer in sorted(layers):
            columns = {
                row[1]
                for row in connection.execute(f"PRAGMA table_info({layer})")
            }
            assert {
                "stable_id",
                "option_key",
                "source_object_ids",
                "evidence_status",
                "review_status",
                "record_digest",
                "record_json",
            } <= columns
        route_rows = connection.execute(
            "SELECT stable_id, option_key, record_digest, geom "
            "FROM candidate_routes ORDER BY option_key, stable_id"
        ).fetchall()
        assert route_rows
        assert all(row[3] is not None for row in route_rows)
        issue_codes = {
            row[0]
            for row in connection.execute(
                "SELECT evidence_status FROM candidate_issues"
            ).fetchall()
        }
        assert "UNVERIFIABLE" in issue_codes

    domain_digests = {
        candidate.attributes.get("fact_digest")
        for option in package.options
        for candidate in option.scenario.candidate_objects
        if candidate.feature_type == "BOITE"
    }
    with sqlite3.connect(gpkg) as connection:
        gpkg_digests = {
            row[0]
            for row in connection.execute(
                "SELECT record_digest FROM candidate_boxes"
            ).fetchall()
        }
    assert domain_digests == gpkg_digests


@pytest.mark.parametrize("target", ["json", "gpkg", "crs"])
def test_workspace_tampering_blocks_load_without_partial_success(
    tmp_path: Path, eja02_artifacts, target: str
) -> None:
    error_type, workspace_state, load_workspace, _ = _workspace_api()
    package, _ = _write(tmp_path, eja02_artifacts)
    broken = tmp_path / f"broken_{target}"
    shutil.copytree(package.path, broken)

    if target == "json":
        payload = next((broken / "candidates" / "options").rglob("scorecard.json"))
        payload.write_text(payload.read_text(encoding="utf-8") + " ", encoding="utf-8")
    else:
        gpkg = broken / "candidates" / "candidate_preview.gpkg"
        with sqlite3.connect(gpkg) as connection:
            if target == "gpkg":
                connection.execute(
                    "UPDATE candidate_boxes SET review_status='TAMPERED' WHERE fid=(SELECT MIN(fid) FROM candidate_boxes)"
                )
            else:
                connection.execute(
                    "UPDATE gpkg_geometry_columns SET srs_id=3857 WHERE table_name='candidate_boxes'"
                )

    with pytest.raises(error_type) as exc:
        load_workspace(broken)
    assert exc.value.state is workspace_state.BLOCKED
    assert exc.value.code in {
        "WORKSPACE_FILE_FINGERPRINT_MISMATCH",
        "WORKSPACE_GPKG_CROSSCHECK_FAILED",
    }


def test_workspace_version_compatibility_and_unsafe_manifest_paths(
    tmp_path: Path, eja02_artifacts
) -> None:
    error_type, _, load_workspace, _ = _workspace_api()
    package, _ = _write(tmp_path, eja02_artifacts)

    compatible = tmp_path / "compatible"
    shutil.copytree(package.path, compatible)
    manifest_path = compatible / "workspace_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["schema_version"] = "1.9"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
    reopened = load_workspace(compatible, writable=True)
    assert reopened.writable is False
    assert "WORKSPACE_NEWER_MINOR_READ_ONLY" in reopened.warnings

    incompatible = tmp_path / "incompatible"
    shutil.copytree(package.path, incompatible)
    manifest_path = incompatible / "workspace_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["schema_version"] = "2.0"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
    with pytest.raises(error_type, match="WORKSPACE_SCHEMA_MAJOR_UNSUPPORTED"):
        load_workspace(incompatible)

    unsafe = tmp_path / "unsafe"
    shutil.copytree(package.path, unsafe)
    manifest_path = unsafe / "workspace_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    first_path = next(iter(manifest["files"]))
    manifest["files"][str((tmp_path / first_path).resolve())] = manifest["files"].pop(
        first_path
    )
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
    with pytest.raises(error_type, match="WORKSPACE_PATH_UNSAFE"):
        load_workspace(unsafe)

