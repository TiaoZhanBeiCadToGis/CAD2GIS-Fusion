"""Allowlisted CRS evidence for engineering geometry and measurements."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pyproj import CRS

from .input_package import DesignInputPackage
from .models import SpatialStatus


CONFIRMED_OUTPUT_CRS_STATUSES = frozenset({
    "SOURCE_CONFIRMED",
    "SOURCE_CONFIRMED_OUTPUT_REPROJECTED",
    "SOURCE_AND_OUTPUT_CRS_RECORDED",
    "OUTPUT_CRS_RECORDED",
})

_TRACE_REQUIRED = frozenset({
    "SOURCE_CONFIRMED_OUTPUT_REPROJECTED",
    "SOURCE_AND_OUTPUT_CRS_RECORDED",
    "OUTPUT_CRS_RECORDED",
})


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _upper(value: Any) -> str:
    return _text(value).upper().replace(" ", "_").replace("-", "_")


def _has_manifest_trace(package: DesignInputPackage, status: str) -> bool:
    raw = package.manifest.raw
    if not isinstance(raw, Mapping):
        return False
    output = _text(raw.get("output_crs"))
    if output != _text(package.manifest.output_crs):
        return False
    if status in {
        "SOURCE_CONFIRMED_OUTPUT_REPROJECTED",
        "SOURCE_AND_OUTPUT_CRS_RECORDED",
    }:
        source = _upper(raw.get("source_crs"))
        return bool(source and source not in {"UNKNOWN", "NONE", "NULL"})
    return True


def confirmed_output_crs(package: DesignInputPackage) -> CRS | None:
    """Return an output CRS only for known confirmation states with trace."""

    if not isinstance(package, DesignInputPackage):
        raise TypeError("package must be a DesignInputPackage")
    status = _upper(package.manifest.crs_status)
    if status not in CONFIRMED_OUTPUT_CRS_STATUSES or not package.manifest.output_crs:
        return None
    if status in _TRACE_REQUIRED and not _has_manifest_trace(package, status):
        return None
    try:
        return CRS.from_user_input(package.manifest.output_crs)
    except Exception:
        return None


def spatial_status_for(package: DesignInputPackage) -> SpatialStatus:
    """Classify absent, unconfirmed, and confirmed output coordinates."""

    output = _upper(package.manifest.output_crs)
    if not output or output in {"UNKNOWN", "NONE", "NULL"}:
        return SpatialStatus.RELATIVE_SPACE
    if confirmed_output_crs(package) is None:
        return SpatialStatus.GEOREFERENCE_CANDIDATE
    return SpatialStatus.GEOREFERENCED


__all__ = [
    "CONFIRMED_OUTPUT_CRS_STATUSES",
    "confirmed_output_crs",
    "spatial_status_for",
]
