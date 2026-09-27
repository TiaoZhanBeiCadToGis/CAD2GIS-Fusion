from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest

from cad2gis.survey_scenarios import ScenarioError
from scripts.freeze_design_input import BUSINESS_LAYERS


def _write(root: Path, projected, policy):
    from cad2gis.survey_scenarios import write_survey_scenario_package

    return write_survey_scenario_package(projected, policy, root)


def _assert_code(code: str, action) -> None:
    with pytest.raises(ScenarioError) as exc_info:
        action()
    assert exc_info.value.code == code


def test_writer_separates_public_input_and_hidden_truth(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_evaluation_truth, load_public_survey_input

    root = tmp_path / "scenario"
    manifest = _write(root, projected, policy)
    public = load_public_survey_input(root / "input" / "manifest.json")
    truth = load_evaluation_truth(root)

    assert set(public.layers) == set(BUSINESS_LAYERS)
    assert public.layers["IMB"]["BPE_CODE"].isna().all()
    assert truth.layers["BOITE"].empty is False
    assert manifest["semantic_digest"] == projected.semantic_digest
    assert set(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()) == {
        "README.md",
        "expected_checks.json",
        "hidden_truth/full_design.gpkg",
        "hidden_truth/object_correspondence.json",
        "input/evidence.jsonl",
        "input/manifest.json",
        "input/survey_input.gpkg",
        "manifest.json",
    }


def test_empty_layers_keep_schema_and_crs_round_trip(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    public = load_public_survey_input(root / "input" / "manifest.json")

    for layer in set(BUSINESS_LAYERS) - {"SITE", "IMB"}:
        assert public.layers[layer].empty
        assert tuple(public.layers[layer].columns) == tuple(projected.public_layers[layer].columns)
        assert public.layers[layer].crs.to_string().upper() == "EPSG:4326"


def test_existing_destination_is_rejected(tmp_path, projected, policy) -> None:
    root = tmp_path / "scenario"
    root.mkdir()
    _assert_code("PACKAGE_EXISTS", lambda: _write(root, projected, policy))


def test_scenario_mutation_during_write_is_rejected(tmp_path, projected, policy, monkeypatch) -> None:
    import cad2gis.survey_scenarios.writers as writers

    original = writers._write_geopackage
    calls = 0

    def mutate_after_write(path, layers):
        nonlocal calls
        original(path, layers)
        calls += 1
        if calls == 1:
            projected.public_layers["IMB"].loc[0, "CODE"] = "MUTATED-DURING-WRITE"

    monkeypatch.setattr(writers, "_write_geopackage", mutate_after_write)
    _assert_code(
        "SOURCE_CHANGED_DURING_WRITE",
        lambda: writers.write_survey_scenario_package(projected, policy, tmp_path / "scenario"),
    )


def test_payload_hash_mismatch_is_rejected(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    with (root / "input" / "evidence.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("{}\n")
    _assert_code(
        "PACKAGE_HASH_MISMATCH",
        lambda: load_public_survey_input(root / "input" / "manifest.json"),
    )


@pytest.mark.parametrize("reference", ["C:/outside/survey_input.gpkg", "../hidden_truth/full_design.gpkg"])
def test_unsafe_public_reference_is_rejected(tmp_path, projected, policy, reference) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    manifest_path = root / "input" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0]["path"] = reference
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _assert_code("PUBLIC_REFERENCE_UNSAFE", lambda: load_public_survey_input(manifest_path))


def test_symlinked_public_payload_is_rejected(tmp_path, projected, policy, monkeypatch) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    target = root / "input" / "survey_input.gpkg"
    original = Path.is_symlink

    def reports_payload_as_symlink(path: Path) -> bool:
        return path == target or original(path)

    monkeypatch.setattr(Path, "is_symlink", reports_payload_as_symlink)
    _assert_code(
        "PUBLIC_REFERENCE_UNSAFE",
        lambda: load_public_survey_input(root / "input" / "manifest.json"),
    )


def test_public_manifest_hidden_truth_role_is_rejected(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    manifest_path = root / "input" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0]["role"] = "HIDDEN_TRUTH"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _assert_code("PUBLIC_TRUTH_LEAKAGE", lambda: load_public_survey_input(manifest_path))


def test_public_manifest_requires_exactly_two_unique_roles(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    manifest_path = root / "input" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"].append(dict(manifest["files"][0]))
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    _assert_code("PACKAGE_HASH_MISMATCH", lambda: load_public_survey_input(manifest_path))


def test_geopackage_preserves_source_field_named_fid(tmp_path, projected) -> None:
    from cad2gis.survey_scenarios.writers import _write_geopackage

    layers = {}
    for layer, source in projected.public_layers.items():
        frame = source.copy()
        frame.insert(0, "fid", pd.Series(range(1, len(frame) + 1), index=frame.index, dtype="int64"))
        layers[layer] = frame

    path = tmp_path / "fid-field.gpkg"
    _write_geopackage(path, layers)

    for layer in BUSINESS_LAYERS:
        loaded = gpd.read_file(path, layer=layer)
        assert "fid" in loaded.columns
