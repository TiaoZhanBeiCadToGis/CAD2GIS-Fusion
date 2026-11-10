"""Explicit research activation overlays for single-service Homepass points.

An activation is a simulated order, not a new survey observation, a national
engineering rule, or evidence that an existing/planned FAT has spare ports.
"""

from __future__ import annotations

import hashlib
import math
from numbers import Integral, Real

import geopandas as gpd
import pandas as pd

from scripts.freeze_design_input import BUSINESS_LAYERS

RULE = "HOMEPASS_SYNTHETIC_ACTIVATION_V1"
_SHARED = ("CODE", "HANDLE", "TYPE", "STATUT", "X", "Y", "geometry")
_PREMISE = (
    "CODE", "HANDLE", "SOURCE_HANDLE", "SOURCE_PREMISE_LABEL", "TYPE_BATIMENT",
    "TYPE_CLIENT", "NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT", "RACCORDEMENT",
    "STATUT", "X", "Y", "SOURCE_NB_LOC_RES", "SOURCE_NB_LOC_PRO",
    "SOURCE_NB_LOC_TOT", "DEMAND_STATUS", "DEMAND_RULE", "ACTIVATION_PERCENT",
    "REVIEW_REQUIRED", "PREMISE_MODEL", "geometry",
)


def _single(value):
    return (
        isinstance(value, Real) and not isinstance(value, bool)
        and math.isfinite(float(value)) and float(value) in (0.0, 1.0)
    )


def activation_demands(frame: gpd.GeoDataFrame, percent: int, seed: int = 20261023):
    """Return a detached 0/1 activation overlay, rounded once over all premises.

    Hash ranking is independent of row order, geometry, and the old FAT design.
    A missing formal CODE is allowed; an immutable unique HANDLE is required.
    """
    if isinstance(percent, bool) or not isinstance(percent, Integral) or not 0 <= percent <= 100:
        raise ValueError("ACTIVATION_RATE_INVALID")
    if frame.empty or "HANDLE" not in frame:
        raise ValueError("HOMEPASS_ID_INVALID")
    handles = frame.HANDLE
    if handles.isna().any() or not handles.map(lambda x: isinstance(x, str) and bool(x.strip())).all():
        raise ValueError("HOMEPASS_ID_INVALID")
    keys = handles.str.strip()
    if keys.duplicated().any():
        raise ValueError("HOMEPASS_ID_INVALID")
    if frame.crs is None or frame.geometry.isna().any() or not frame.geom_type.eq("Point").all():
        raise ValueError("HOMEPASS_GEOMETRY_INVALID")
    if not frame.geometry.map(lambda p: not p.is_empty and math.isfinite(p.x) and math.isfinite(p.y)).all():
        raise ValueError("HOMEPASS_GEOMETRY_INVALID")
    fields = ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT")
    if any(name not in frame for name in fields):
        raise ValueError("HOMEPASS_DEMAND_INVALID")
    for res, pro, total in frame[list(fields)].itertuples(index=False, name=None):
        if not all(_single(x) for x in (res, pro, total)) or total != 1 or res + pro != total:
            raise ValueError("HOMEPASS_DEMAND_INVALID")
    ranking = sorted(
        keys,
        key=lambda key: (hashlib.sha256(f"{seed}:{key}".encode()).digest(), key),
    )
    count = (len(frame) * int(percent) + 50) // 100
    active = keys.isin(ranking[:count]).astype(int)
    result = frame.copy(deep=True)
    for name in fields:
        result["SOURCE_" + name] = pd.to_numeric(frame[name]).astype(int)
        result[name] = result["SOURCE_" + name] * active
    result["DEMAND_STATUS"] = "SYNTHETIC"
    result["DEMAND_RULE"] = RULE
    result["ACTIVATION_PERCENT"] = int(percent)
    result["REVIEW_REQUIRED"] = 1
    result["PREMISE_MODEL"] = "HOMEPASS_FAT"
    return result


def new_design_layers(layers):
    """Keep only public premise/root attributes; no old service/route answers.

    Whitelisting also removes nested FIELD_EVIDENCE_JSON, provenance, raw CAD
    attributes, service areas, and derived zone ownership. Geometry is exact.
    """
    result = {}
    for layer in BUSINESS_LAYERS:
        frame = layers[layer]
        columns = _PREMISE if layer == "IMB" else _SHARED
        selected = frame[[name for name in columns if name in frame]].copy(deep=True)
        result[layer] = selected if layer in {"SITE", "IMB"} else selected.iloc[:0].copy()
    return result
