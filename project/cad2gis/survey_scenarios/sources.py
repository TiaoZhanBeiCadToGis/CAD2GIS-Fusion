from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import LayerAction, ScenarioError, SurveyScenarioPolicy

_SIDECAR_SUFFIXES = (".shp", ".shx", ".dbf", ".prj", ".cpg")


@dataclass(frozen=True)
class SourceFileFingerprint:
    logical_path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class LayerInventory:
    layer: str
    survey_count: int
    full_count: int
    fields: tuple[str, ...]
    crs: str
    shared_codes: int


@dataclass(frozen=True)
class SourcePairInventory:
    survey_counts: Mapping[str, int]
    full_counts: Mapping[str, int]
    fields: Mapping[str, tuple[str, ...]]
    crs: str
    shared_codes: Mapping[str, int]
    fingerprints: Mapping[str, SourceFileFingerprint]
    layers: Mapping[str, LayerInventory]


@dataclass(frozen=True)
class SurveySourcePair:
    survey_layers: Mapping[str, gpd.GeoDataFrame]
    full_layers: Mapping[str, gpd.GeoDataFrame]
    inventory: SourcePairInventory
    pre_read_sidecar_hashes: Mapping[str, str]


def _fail(code: str, message: str, **context: object) -> ScenarioError:
    return ScenarioError(code, message, context=context)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _check_path(path: Path, logical_path: str) -> None:
    if path.is_symlink():
        raise _fail("SOURCE_PATH_UNSAFE", "source paths cannot be symlinks", path=logical_path)


def _find_layers(directory: Path, side: str) -> Mapping[str, Path]:
    _check_path(directory, side)
    if not directory.is_dir():
        raise _fail("SOURCE_LAYER_MISSING", "source directory does not exist", side=side)
    found: dict[str, Path] = {}
    for path in directory.iterdir():
        if path.suffix.lower() != ".shp":
            continue
        layer = path.stem.upper()
        if layer in found:
            raise _fail("SOURCE_PATH_UNSAFE", "ambiguous source layer names", side=side, layer=layer)
        found[layer] = path
    missing = sorted(set(BUSINESS_LAYERS) - set(found))
    if missing:
        raise _fail(
            "SOURCE_LAYER_MISSING",
            "source must contain all eight canonical business layers",
            side=side,
            missing=missing,
        )
    return MappingProxyType({layer: found[layer] for layer in BUSINESS_LAYERS})


def _sidecars(layer_path: Path, side: str, layer: str) -> tuple[Path, ...]:
    by_suffix = {
        path.suffix.lower(): path
        for path in layer_path.parent.iterdir()
        if path.stem.lower() == layer_path.stem.lower() and path.suffix.lower() in _SIDECAR_SUFFIXES
    }
    missing = [suffix for suffix in _SIDECAR_SUFFIXES[:4] if suffix not in by_suffix]
    if missing:
        raise _fail(
            "SOURCE_LAYER_MISSING",
            "Shapefile source is missing a required sidecar",
            side=side,
            layer=layer,
            missing=missing,
        )
    result = tuple(by_suffix[suffix] for suffix in _SIDECAR_SUFFIXES if suffix in by_suffix)
    for path in result:
        _check_path(path, f"{side}/{path.name}")
    return result


def _fingerprint_sources(
    survey_paths: Mapping[str, Path], full_paths: Mapping[str, Path]
) -> Mapping[str, SourceFileFingerprint]:
    result: dict[str, SourceFileFingerprint] = {}
    for side, paths in (("survey", survey_paths), ("full", full_paths)):
        for layer, layer_path in paths.items():
            for path in _sidecars(layer_path, side, layer):
                logical_path = f"{side}/{path.name}"
                result[logical_path] = SourceFileFingerprint(
                    logical_path=logical_path,
                    sha256=_sha256(path),
                    size=path.stat().st_size,
                )
    return MappingProxyType(dict(sorted(result.items())))


def _crs_name(frame: gpd.GeoDataFrame) -> str:
    return "UNKNOWN" if frame.crs is None else frame.crs.to_string().upper()


def _read_layers(paths: Mapping[str, Path]) -> Mapping[str, gpd.GeoDataFrame]:
    return MappingProxyType({layer: gpd.read_file(paths[layer]).copy(deep=True) for layer in BUSINESS_LAYERS})


def _non_empty_codes(frame: gpd.GeoDataFrame) -> list[str]:
    if "CODE" not in frame.columns:
        return []
    return [str(value).strip() for value in frame["CODE"] if value is not None and str(value).strip()]


def _validate_codes(
    side: str,
    layers: Mapping[str, gpd.GeoDataFrame],
    *,
    allowed_duplicate_layers: set[str] | None = None,
) -> None:
    allowed = allowed_duplicate_layers or set()
    for layer, frame in layers.items():
        codes = _non_empty_codes(frame)
        duplicates = sorted({code for code in codes if codes.count(code) > 1})
        if duplicates and layer not in allowed:
            raise _fail(
                "SOURCE_CODE_DUPLICATE",
                "source layer contains duplicate non-empty CODE values",
                side=side,
                layer=layer,
                codes=duplicates,
            )


def _validate_counts(
    side: str,
    layers: Mapping[str, gpd.GeoDataFrame],
    expected: Mapping[str, int],
    *,
    validate_layers: set[str] | None = None,
) -> Mapping[str, int]:
    counts = {layer: len(layers[layer]) for layer in BUSINESS_LAYERS}
    checked = set(BUSINESS_LAYERS) if validate_layers is None else validate_layers
    mismatches = {
        layer: {"expected": expected[layer], "actual": counts[layer]}
        for layer in BUSINESS_LAYERS
        if layer in checked
        if counts[layer] != expected[layer]
    }
    if mismatches:
        raise _fail("SOURCE_COUNT_MISMATCH", "source row counts do not match policy", side=side, mismatches=mismatches)
    return MappingProxyType(counts)


def _validate_schemas(
    survey_layers: Mapping[str, gpd.GeoDataFrame], full_layers: Mapping[str, gpd.GeoDataFrame]
) -> Mapping[str, tuple[str, ...]]:
    fields: dict[str, tuple[str, ...]] = {}
    for layer in BUSINESS_LAYERS:
        survey_fields = tuple(survey_layers[layer].columns)
        full_fields = tuple(full_layers[layer].columns)
        if survey_fields != full_fields:
            raise _fail(
                "SOURCE_SCHEMA_MISMATCH",
                "survey and full layer schemas differ",
                layer=layer,
                survey_fields=survey_fields,
                full_fields=full_fields,
            )
        fields[layer] = survey_fields
    return MappingProxyType(fields)


def _validate_crs(
    survey_layers: Mapping[str, gpd.GeoDataFrame], full_layers: Mapping[str, gpd.GeoDataFrame]
) -> str:
    survey = {layer: _crs_name(frame) for layer, frame in survey_layers.items()}
    full = {layer: _crs_name(frame) for layer, frame in full_layers.items()}
    combined = set(survey.values()) | set(full.values())
    if len(combined) != 1:
        raise _fail("SOURCE_CRS_MISMATCH", "survey and full layers must use one identical CRS", survey=survey, full=full)
    return next(iter(combined))


def load_source_pair(
    survey_dir: Path, full_dir: Path, policy: SurveyScenarioPolicy
) -> SurveySourcePair:
    if tuple(policy.business_layers) != BUSINESS_LAYERS:
        raise _fail("SOURCE_LAYER_MISSING", "policy does not use the canonical business layer set")
    survey_paths = _find_layers(Path(survey_dir), "survey")
    full_paths = _find_layers(Path(full_dir), "full")
    fingerprints = _fingerprint_sources(survey_paths, full_paths)
    before = MappingProxyType({logical: item.sha256 for logical, item in fingerprints.items()})

    survey_layers = _read_layers(survey_paths)
    full_layers = _read_layers(full_paths)

    after = _fingerprint_sources(survey_paths, full_paths)
    after_hashes = {logical: item.sha256 for logical, item in after.items()}
    if dict(before) != after_hashes:
        raise _fail("SOURCE_MUTATED", "source sidecars changed while they were being read")

    copied_survey_layers = {
        layer
        for layer, action in policy.layer_actions.items()
        if action is LayerAction.COPY_SURVEY
    }
    survey_counts = _validate_counts(
        "survey",
        survey_layers,
        policy.expected_survey_counts,
        validate_layers=copied_survey_layers,
    )
    full_counts = _validate_counts("full", full_layers, policy.expected_full_counts)
    fields = _validate_schemas(survey_layers, full_layers)
    crs = _validate_crs(survey_layers, full_layers)
    _validate_codes("survey", survey_layers)
    _validate_codes("full", full_layers)

    shared_codes: dict[str, int] = {}
    layer_inventory: dict[str, LayerInventory] = {}
    for layer in BUSINESS_LAYERS:
        shared = len(set(_non_empty_codes(survey_layers[layer])) & set(_non_empty_codes(full_layers[layer])))
        shared_codes[layer] = shared
        layer_inventory[layer] = LayerInventory(
            layer=layer,
            survey_count=survey_counts[layer],
            full_count=full_counts[layer],
            fields=fields[layer],
            crs=crs,
            shared_codes=shared,
        )

    inventory = SourcePairInventory(
        survey_counts=survey_counts,
        full_counts=full_counts,
        fields=fields,
        crs=crs,
        shared_codes=MappingProxyType(shared_codes),
        fingerprints=fingerprints,
        layers=MappingProxyType(layer_inventory),
    )
    return SurveySourcePair(
        survey_layers=MappingProxyType({layer: frame.copy(deep=True) for layer, frame in survey_layers.items()}),
        full_layers=MappingProxyType({layer: frame.copy(deep=True) for layer, frame in full_layers.items()}),
        inventory=inventory,
        pre_read_sidecar_hashes=before,
    )


def inventory_source_pair(pair: SurveySourcePair) -> SourcePairInventory:
    return pair.inventory


__all__ = [
    "LayerInventory",
    "SourceFileFingerprint",
    "SourcePairInventory",
    "SurveySourcePair",
    "inventory_source_pair",
    "load_source_pair",
]
