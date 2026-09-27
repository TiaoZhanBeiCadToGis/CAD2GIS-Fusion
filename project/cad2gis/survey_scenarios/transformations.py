from __future__ import annotations

import math
from collections.abc import Mapping

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.affinity import translate

from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import (
    EvidenceRecord,
    FactStatus,
    ScenarioError,
    SurveySynthesisPolicy,
    TransformationRecord,
)


_PROTECTED_FIELDS = {"CODE", "NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"}


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        missing = pd.isna(value)
        if isinstance(missing, bool) and missing:
            return False
    except (TypeError, ValueError):
        pass
    return True


def _count(total: int, fraction: float) -> int:
    if total == 0 or fraction == 0:
        return 0
    return min(total, max(1, math.ceil(total * fraction)))


def _select(rng: np.random.Generator, values: list[object], count: int) -> list[object]:
    if count == 0:
        return []
    positions = sorted(int(value) for value in rng.choice(len(values), size=count, replace=False))
    return [values[position] for position in positions]


def _parameter_tuple(values: Mapping[str, object]) -> tuple[tuple[str, object], ...]:
    return tuple(sorted(values.items(), key=lambda item: item[0]))


def apply_controlled_degradation(
    layers: Mapping[str, gpd.GeoDataFrame],
    policy: SurveySynthesisPolicy,
) -> tuple[Mapping[str, gpd.GeoDataFrame], tuple[EvidenceRecord, ...], tuple[TransformationRecord, ...]]:
    if policy.degradation is None:
        return ({layer: layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}, (), ())
    result = {layer: layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    rule = policy.degradation
    rng = np.random.default_rng(policy.random_seed)
    transformations: list[TransformationRecord] = []
    evidence: list[EvidenceRecord] = []

    for field_ref in rule.nullable_fields:
        layer, separator, field = field_ref.partition(".")
        if not separator or layer not in result or field not in result[layer].columns:
            raise ScenarioError(
                "SYNTHESIS_DEGRADATION_FIELD_INVALID",
                "nullable degradation field is missing",
                context={"field": field_ref},
            )
        if field in _PROTECTED_FIELDS or field == result[layer].geometry.name:
            raise ScenarioError(
                "SYNTHESIS_DEGRADATION_FIELD_INVALID",
                "protected field cannot be degraded",
                context={"field": field_ref},
            )
        candidates = [index for index, value in result[layer][field].items() if _present(value)]
        for index in _select(rng, candidates, _count(len(candidates), rule.missing_fraction)):
            row = result[layer].loc[index]
            code = str(row.get("CODE") or f"ROW:{index}")
            original = row[field]
            result[layer].at[index, field] = None
            transformations.append(
                TransformationRecord(
                    layer,
                    code,
                    "MASK_OPTIONAL_FIELD",
                    "CONTROLLED_MISSING",
                    _parameter_tuple({"field": field, "original": str(original)}),
                )
            )

    imb = result["IMB"]
    if not imb.empty and rule.shift_fraction:
        if imb.crs is None:
            raise ScenarioError("SYNTHESIS_DEGRADATION_CRS_INVALID", "IMB shift requires a known CRS")
        metric_crs = imb.estimate_utm_crs()
        if metric_crs is None:
            raise ScenarioError("SYNTHESIS_DEGRADATION_CRS_INVALID", "cannot select metric CRS for IMB shift")
        metric = imb.to_crs(metric_crs)
        candidates = [index for index, geometry in metric.geometry.items() if geometry is not None and not geometry.is_empty]
        selected = _select(rng, candidates, _count(len(candidates), rule.shift_fraction))
        for index in selected:
            angle = float(rng.uniform(0.0, 2.0 * math.pi))
            distance = float(rng.uniform(max(rule.max_shift_m * 0.25, 0.001), rule.max_shift_m))
            original = metric.at[index, metric.geometry.name]
            moved = translate(original, xoff=math.cos(angle) * distance, yoff=math.sin(angle) * distance)
            metric.at[index, metric.geometry.name] = moved
            code = str(metric.loc[index].get("CODE") or f"ROW:{index}")
            transformations.append(
                TransformationRecord(
                    "IMB",
                    code,
                    "SHIFT_GEOMETRY",
                    "CONTROLLED_POSITION_ERROR",
                    _parameter_tuple(
                        {
                            "distance_m": round(distance, 9),
                            "original_wkt": original.wkt,
                        }
                    ),
                )
            )
            evidence.append(
                EvidenceRecord(
                    "IMB",
                    code,
                    "geometry",
                    FactStatus.SYNTHETIC,
                    f"policy:{policy.scenario_id}",
                    "CONTROLLED_POSITION_ERROR",
                    "PUBLIC",
                )
            )
        result["IMB"] = metric.to_crs(imb.crs)

    for field_ref in rule.conflict_fields:
        layer, separator, field = field_ref.partition(".")
        if not separator or layer not in result or field not in result[layer].columns:
            raise ScenarioError(
                "SYNTHESIS_DEGRADATION_FIELD_INVALID",
                "conflict field is missing",
                context={"field": field_ref},
            )
        if field in _PROTECTED_FIELDS:
            raise ScenarioError(
                "SYNTHESIS_DEGRADATION_FIELD_INVALID",
                "protected field cannot receive an alternate conflict",
                context={"field": field_ref},
            )
        candidates = [index for index, value in result[layer][field].items() if _present(value)]
        if not candidates:
            continue
        index = _select(rng, candidates, 1)[0]
        row = result[layer].loc[index]
        code = str(row.get("CODE") or f"ROW:{index}")
        accepted = str(row[field])
        alternate = f"{accepted}__ALT"
        transformations.append(
            TransformationRecord(
                layer,
                code,
                "ALTERNATE_VALUE_CONFLICT",
                "CONTROLLED_SOURCE_CONFLICT",
                _parameter_tuple({"field": field, "accepted": accepted, "alternate": alternate}),
            )
        )
        evidence.append(
            EvidenceRecord(
                layer,
                code,
                f"CONFLICT:{field}",
                FactStatus.UNRESOLVED,
                f"policy:{policy.scenario_id}",
                "CONTROLLED_SOURCE_CONFLICT",
                "PUBLIC",
            )
        )

    return (
        result,
        tuple(sorted(evidence, key=lambda item: (item.layer, item.object_code, item.field))),
        tuple(sorted(transformations, key=lambda item: (item.layer, item.object_code, item.operation, item.rule_id))),
    )


__all__ = ["apply_controlled_degradation"]
