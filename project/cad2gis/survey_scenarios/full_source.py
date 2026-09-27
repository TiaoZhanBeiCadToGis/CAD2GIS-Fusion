from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pyogrio

from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import FullDesignSource, ScenarioError, SurveySynthesisPolicy


def _fail(code: str, message: str, **context: object) -> ScenarioError:
    return ScenarioError(code, message, context=context)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _normal_crs(frame: gpd.GeoDataFrame) -> str:
    if frame.crs is None:
        return "UNKNOWN"
    return frame.crs.to_string().upper()


def load_full_design_source(gpkg: Path, policy: SurveySynthesisPolicy) -> FullDesignSource:
    path = Path(gpkg)
    if not path.is_file() or path.suffix.lower() != ".gpkg":
        raise _fail("SYNTHESIS_SOURCE_INVALID", "complete-design source must be a readable GeoPackage")
    try:
        before = _sha256(path)
        available = tuple(str(name) for name, _ in pyogrio.list_layers(path))
    except (OSError, ValueError, RuntimeError) as exc:
        raise _fail("SYNTHESIS_SOURCE_INVALID", "cannot inspect complete-design GeoPackage") from exc
    if set(available) != set(BUSINESS_LAYERS):
        raise _fail(
            "SYNTHESIS_LAYER_SET_INVALID",
            "complete-design GeoPackage must contain exactly the eight business layers",
            missing=sorted(set(BUSINESS_LAYERS) - set(available)),
            extra=sorted(set(available) - set(BUSINESS_LAYERS)),
        )

    layers: dict[str, gpd.GeoDataFrame] = {}
    crs_values: set[str] = set()
    try:
        for layer in BUSINESS_LAYERS:
            frame = gpd.read_file(path, layer=layer).copy(deep=True)
            layers[layer] = frame
            crs_values.add(_normal_crs(frame))
        after = _sha256(path)
    except (OSError, ValueError, RuntimeError) as exc:
        raise _fail("SYNTHESIS_SOURCE_INVALID", "cannot read complete-design GeoPackage") from exc
    if before != after:
        raise _fail("SYNTHESIS_SOURCE_CHANGED", "complete-design source changed while it was read")
    if len(crs_values) != 1:
        raise _fail("SYNTHESIS_CRS_MISMATCH", "business layers do not share one CRS", crs=sorted(crs_values))

    counts = {layer: len(layers[layer]) for layer in BUSINESS_LAYERS}
    expected = dict(policy.expected_full_counts)
    if counts != expected:
        raise _fail(
            "SYNTHESIS_COUNT_MISMATCH",
            "complete-design layer counts do not match policy",
            expected=expected,
            actual=counts,
        )
    crs = next(iter(crs_values))
    semantic_payload = json.dumps(
        {"sha256": before, "counts": counts, "crs": crs},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    semantic_digest = hashlib.sha256(semantic_payload).hexdigest().upper()
    return FullDesignSource(
        source_name=path.name,
        layers=MappingProxyType({layer: layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}),
        counts=MappingProxyType(counts),
        crs=crs,
        sha256=before,
        semantic_digest=semantic_digest,
    )


__all__ = ["load_full_design_source"]
