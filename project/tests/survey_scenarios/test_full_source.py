from __future__ import annotations

import hashlib
import shutil
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pyogrio
import pytest
from cad2gis import survey_scenarios
from cad2gis.survey_scenarios import (
    DemandSynthesisRule,
    PremiseModel,
    PublicLayerAction,
    ScenarioError,
    ScenarioVariant,
    SurveySynthesisPolicy,
    SynthesisOutputRule,
    load_full_design_source,
)
from scripts.freeze_design_input import BUSINESS_LAYERS
from shapely.geometry import LineString, Point, Polygon

_GEOMETRY = {
    "SITE": Point(0, 0),
    "BOITE": Point(1, 0),
    "PTECH": Point(2, 0),
    "IMB": Point(3, 0),
    "CABLE": LineString([(0, 0), (1, 0)]),
    "INFRASTRUCTURE": LineString([(0, 0), (2, 0)]),
    "ZPM": Polygon([(0, 0), (2, 0), (0, 2), (0, 0)]),
    "ZNRO": Polygon([(-1, -1), (4, -1), (-1, 4), (-1, -1)]),
}


def _write_gpkg(
    path: Path,
    *,
    layers: tuple[str, ...] = BUSINESS_LAYERS,
    mixed_crs_layer: str | None = None,
    extra_layer: bool = False,
) -> Path:
    for index, layer in enumerate(layers):
        crs = "EPSG:3857" if layer == mixed_crs_layer else "EPSG:4326"
        frame = gpd.GeoDataFrame(
            {"CODE": [f"{layer}-1"]},
            geometry=[_GEOMETRY[layer]],
            crs=crs,
        )
        pyogrio.write_dataframe(frame, path, layer=layer, driver="GPKG", append=index > 0)
    if extra_layer:
        frame = gpd.GeoDataFrame({"CODE": ["EXTRA-1"]}, geometry=[Point(0, 0)], crs="EPSG:4326")
        pyogrio.write_dataframe(frame, path, layer="EXTRA", driver="GPKG", append=True)
    return path


def _write_shape_bundle(
    directory: Path,
    *,
    layers: tuple[str, ...] = BUSINESS_LAYERS,
    mixed_crs_layer: str | None = None,
    extra_layer: bool = False,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for layer in layers:
        crs = "EPSG:3857" if layer == mixed_crs_layer else "EPSG:4326"
        frame = gpd.GeoDataFrame(
            {"CODE": [f"{layer}-1"]},
            geometry=[_GEOMETRY[layer]],
            crs=crs,
        )
        pyogrio.write_dataframe(
            frame,
            directory / f"{layer}.shp",
            driver="ESRI Shapefile",
            encoding="UTF-8",
        )
    if extra_layer:
        frame = gpd.GeoDataFrame(
            {"CODE": ["EXTRA-1"]}, geometry=[Point(0, 0)], crs="EPSG:4326"
        )
        pyogrio.write_dataframe(
            frame,
            directory / "EXTRA.shp",
            driver="ESRI Shapefile",
            encoding="UTF-8",
        )
    return directory


def _policy(**count_overrides: int) -> SurveySynthesisPolicy:
    counts = {layer: 1 for layer in BUSINESS_LAYERS}
    counts.update(count_overrides)
    actions = {
        layer: (PublicLayerAction.COPY_SOURCE if layer in {"SITE", "IMB"} else PublicLayerAction.EMPTY_SCHEMA)
        for layer in BUSINESS_LAYERS
    }
    return SurveySynthesisPolicy(
        schema_version="1.0",
        policy_version="1.0.0",
        scenario_id="fixture",
        profile_id="fixture-profile",
        variant=ScenarioVariant.MINIMAL,
        premise_model=PremiseModel.BUILDING_ACCESS,
        random_seed=1,
        expected_full_counts=MappingProxyType(counts),
        public_layer_actions=MappingProxyType(actions),
        masked_fields=("IMB.BPE_CODE",),
        demand=DemandSynthesisRule("BUILDING_TIERS", (12,), 0, 4, "IMMEUBLE"),
        resources=None,
        degradation=None,
        output=SynthesisOutputRule("Fixture"),
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _bundle_hashes(directory: Path) -> dict[str, str]:
    return {
        path.name: _sha256(path)
        for path in sorted(directory.iterdir(), key=lambda item: item.name)
        if path.is_file()
    }


def _assert_code(code: str, action) -> None:
    with pytest.raises(ScenarioError) as exc_info:
        action()
    assert exc_info.value.code == code


def test_loads_exact_eight_layers_without_mutating_source(tmp_path: Path) -> None:
    path = _write_gpkg(tmp_path / "full.gpkg")
    before = _sha256(path)

    source = load_full_design_source(path, _policy())

    assert tuple(source.layers) == BUSINESS_LAYERS
    assert dict(source.counts) == {layer: 1 for layer in BUSINESS_LAYERS}
    assert source.crs == "EPSG:4326"
    assert source.sha256 == before
    assert len(source.semantic_digest) == 64
    assert _sha256(path) == before
    with pytest.raises(TypeError):
        source.layers["EXTRA"] = gpd.GeoDataFrame()  # type: ignore[index]


@pytest.mark.parametrize("mode", ["missing", "extra"])
def test_rejects_missing_or_extra_business_layer(tmp_path: Path, mode: str) -> None:
    if mode == "missing":
        path = _write_gpkg(tmp_path / "missing.gpkg", layers=BUSINESS_LAYERS[:-1])
    else:
        path = _write_gpkg(tmp_path / "extra.gpkg", extra_layer=True)

    _assert_code("SYNTHESIS_LAYER_SET_INVALID", lambda: load_full_design_source(path, _policy()))


def test_rejects_expected_count_mismatch(tmp_path: Path) -> None:
    path = _write_gpkg(tmp_path / "full.gpkg")

    _assert_code("SYNTHESIS_COUNT_MISMATCH", lambda: load_full_design_source(path, _policy(IMB=2)))


def test_shapefile_loader_allows_declared_duplicate_code_layers_only(tmp_path: Path) -> None:
    directory = _write_shape_bundle(tmp_path / "full")
    duplicate = gpd.GeoDataFrame(
        {"CODE": ["PTECH-1", "PTECH-1"]},
        geometry=[Point(2, 0), Point(2.1, 0)],
        crs="EPSG:4326",
    )
    pyogrio.write_dataframe(
        duplicate,
        directory / "PTECH.shp",
        driver="ESRI Shapefile",
        encoding="UTF-8",
    )
    strict = _policy(PTECH=2)
    allowed = replace(strict, allowed_duplicate_code_layers=("PTECH",))

    _assert_code(
        "SOURCE_CODE_DUPLICATE",
        lambda: survey_scenarios.load_full_design_directory(directory, strict),
    )
    source = survey_scenarios.load_full_design_directory(directory, allowed)

    assert list(source.layers["PTECH"]["CODE"]) == ["PTECH-1", "PTECH-1"]


def test_rejects_mixed_layer_crs(tmp_path: Path) -> None:
    path = _write_gpkg(tmp_path / "mixed.gpkg", mixed_crs_layer="IMB")

    _assert_code("SYNTHESIS_CRS_MISMATCH", lambda: load_full_design_source(path, _policy()))


def test_rejects_unreadable_source(tmp_path: Path) -> None:
    _assert_code(
        "SYNTHESIS_SOURCE_INVALID",
        lambda: load_full_design_source(tmp_path / "missing.gpkg", _policy()),
    )


def test_loads_readonly_shapefile_bundle_with_path_independent_digest(
    tmp_path: Path,
) -> None:
    original = _write_shape_bundle(tmp_path / "original")
    copied = tmp_path / "renamed-copy"
    shutil.copytree(original, copied)
    before = _bundle_hashes(original)

    left = survey_scenarios.load_full_design_directory(original, _policy())
    right = survey_scenarios.load_full_design_directory(copied, _policy())

    assert tuple(left.layers) == BUSINESS_LAYERS
    assert dict(left.counts) == {layer: 1 for layer in BUSINESS_LAYERS}
    assert left.crs == "EPSG:4326"
    assert len(left.sha256) == 64
    assert left.sha256 == right.sha256
    assert left.semantic_digest == right.semantic_digest
    assert _bundle_hashes(original) == before


@pytest.mark.parametrize("mode", ["missing", "extra"])
def test_shapefile_bundle_requires_exact_business_layers(tmp_path: Path, mode: str) -> None:
    layers = BUSINESS_LAYERS[:-1] if mode == "missing" else BUSINESS_LAYERS
    directory = _write_shape_bundle(
        tmp_path / mode,
        layers=layers,
        extra_layer=mode == "extra",
    )

    _assert_code(
        "SYNTHESIS_LAYER_SET_INVALID",
        lambda: survey_scenarios.load_full_design_directory(directory, _policy()),
    )


@pytest.mark.parametrize("suffix", [".shx", ".dbf", ".prj"])
def test_shapefile_bundle_rejects_missing_required_sidecar(
    tmp_path: Path, suffix: str
) -> None:
    directory = _write_shape_bundle(tmp_path / "missing-sidecar")
    (directory / f"IMB{suffix}").unlink()

    _assert_code(
        "SOURCE_LAYER_MISSING",
        lambda: survey_scenarios.load_full_design_directory(directory, _policy()),
    )


def test_shapefile_bundle_rejects_expected_count_mismatch(tmp_path: Path) -> None:
    directory = _write_shape_bundle(tmp_path / "count")

    _assert_code(
        "SYNTHESIS_COUNT_MISMATCH",
        lambda: survey_scenarios.load_full_design_directory(directory, _policy(IMB=2)),
    )


def test_shapefile_bundle_rejects_mixed_layer_crs(tmp_path: Path) -> None:
    directory = _write_shape_bundle(tmp_path / "mixed", mixed_crs_layer="IMB")

    _assert_code(
        "SYNTHESIS_CRS_MISMATCH",
        lambda: survey_scenarios.load_full_design_directory(directory, _policy()),
    )


def test_shapefile_bundle_rejects_symlinked_sidecar(tmp_path: Path) -> None:
    directory = _write_shape_bundle(tmp_path / "symlink")
    original = directory / "IMB.dbf"
    target = tmp_path / "outside.dbf"
    shutil.copy2(original, target)
    original.unlink()
    try:
        original.symlink_to(target)
    except OSError:
        pytest.skip("OS does not grant file symlink creation permission")

    _assert_code(
        "SOURCE_PATH_UNSAFE",
        lambda: survey_scenarios.load_full_design_directory(directory, _policy()),
    )
