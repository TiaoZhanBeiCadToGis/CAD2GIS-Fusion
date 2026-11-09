"""Immutable reference and coordinate review for an existing HCA03 design."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Any

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from cad2gis.survey_scenarios.projection import _canonical_frame
from scripts.freeze_design_input import BUSINESS_LAYERS

from .rule_authority import RuleExecutionMode
from .stages import StageContractError

_REVIEW_ROLE = "EXISTING_DESIGN_REVIEW"
_GEOMETRY_TOLERANCE_M = 1.0
_COORDINATE_WARNING_M = 1.0
_COORDINATE_HIGH_M = 10.0


class Hca03AnomalyClass(str, Enum):
    NO_CHANGE_REQUIRED = "NO_CHANGE_REQUIRED"
    UNASSIGNED_MARKER = "UNASSIGNED_MARKER"
    UNIQUE_SUPPORTED = "UNIQUE_SUPPORTED"
    MULTIPLE_CANDIDATES = "MULTIPLE_CANDIDATES"
    UNRESOLVED = "UNRESOLVED"


@dataclass(frozen=True)
class Hca03ReviewInput:
    project_id: str
    execution_mode: RuleExecutionMode
    source_role: str
    layers: Mapping[str, gpd.GeoDataFrame]
    input_digest: str

    @classmethod
    def from_layers(
        cls,
        layers: Mapping[str, gpd.GeoDataFrame],
        *,
        project_id: str,
        execution_mode: RuleExecutionMode | str,
        source_role: str,
    ) -> Hca03ReviewInput:
        if str(project_id).strip() != "HCA03":
            raise StageContractError("HCA03_REVIEW_SCOPE_INVALID")
        try:
            mode = (
                execution_mode
                if isinstance(execution_mode, RuleExecutionMode)
                else RuleExecutionMode(execution_mode)
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError("HCA03_REVIEW_MODE_INVALID") from exc
        if mode is not RuleExecutionMode.SCENARIO:
            raise StageContractError("HCA03_REVIEW_MODE_INVALID")
        role = str(source_role).strip().upper()
        if role != _REVIEW_ROLE:
            raise StageContractError("HCA03_REVIEW_ROLE_INVALID")
        if len(layers) != len(BUSINESS_LAYERS) or set(layers) != set(BUSINESS_LAYERS):
            raise StageContractError("HCA03_REVIEW_LAYER_SET_INVALID")
        copied = MappingProxyType({name: layers[name].copy(deep=True) for name in BUSINESS_LAYERS})
        digest = _digest({name: _canonical_frame(copied[name]) for name in BUSINESS_LAYERS})
        return cls("HCA03", mode, role, copied, digest)


@dataclass(frozen=True)
class Hca03RepairCandidate:
    candidate_id: str
    layer: str
    object_code: str
    field: str
    original_value: str
    proposed_value: str | None
    candidate_values: tuple[str, ...]
    anomaly_class: Hca03AnomalyClass
    evidence: tuple[str, ...]
    confidence: float
    manual_approval_required: bool = True
    auto_overwrite_source: bool = False


@dataclass(frozen=True)
class Hca03CoordinateConflict:
    conflict_id: str
    layer: str
    object_code: str
    distance_m: float | None
    priority: str
    geometry_wkt: str | None
    attribute_x: float | None
    attribute_y: float | None
    authoritative_source: str | None = None


@dataclass(frozen=True)
class Hca03ReviewResult:
    input_digest: str
    repair_candidates: tuple[Hca03RepairCandidate, ...]
    coordinate_conflicts: tuple[Hca03CoordinateConflict, ...]
    metrics: Mapping[str, object]
    result_digest: str
    generated_at: datetime


@dataclass(frozen=True)
class _ReferenceContract:
    layer: str
    field: str
    target_layers: tuple[str, ...]
    repair_allowed: bool
    geometry_kind: str


_CONTRACTS = (
    _ReferenceContract("IMB", "BPE_CODE", ("BOITE",), False, "NONE"),
    _ReferenceContract("BOITE", "CABLE_AMON", ("CABLE",), True, "LINE_TOUCHES_POINT"),
    _ReferenceContract("BOITE", "CODE_PTC", ("PTECH", "IMB"), True, "POINT_TO_POINT"),
    _ReferenceContract("CABLE", "ORIGINE", ("SITE", "BOITE", "IMB"), True, "LINE_START"),
    _ReferenceContract("CABLE", "EXTREMITE", ("SITE", "BOITE", "IMB"), True, "LINE_END"),
    _ReferenceContract("CABLE", "CODE_INFRA", ("INFRASTRUCTURE",), True, "LINE_TO_LINE"),
    _ReferenceContract(
        "INFRASTRUCTURE", "ORIGINE", ("SITE", "BOITE", "PTECH", "IMB"), True, "LINE_START"
    ),
    _ReferenceContract(
        "INFRASTRUCTURE", "EXTREMITE", ("SITE", "BOITE", "PTECH", "IMB"), True, "LINE_END"
    ),
)


def _digest(payload: Any) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _text(value: object) -> str:
    if value is None:
        return ""
    try:
        if bool(pd.isna(value)):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _levenshtein(left: str, right: str, maximum: int = 1) -> int:
    left = left.upper()
    right = right.upper()
    if abs(len(left) - len(right)) > maximum:
        return maximum + 1
    previous = list(range(len(right) + 1))
    for left_index, left_char in enumerate(left, start=1):
        current = [left_index]
        for right_index, right_char in enumerate(right, start=1):
            value = min(
                current[-1] + 1,
                previous[right_index] + 1,
                previous[right_index - 1] + (left_char != right_char),
            )
            current.append(value)
        previous = current
    return previous[-1]


def _metric_layers(review_input: Hca03ReviewInput) -> tuple[object, dict[str, gpd.GeoDataFrame]]:
    missing_crs = [
        name for name, frame in review_input.layers.items() if not frame.empty and frame.crs is None
    ]
    if missing_crs:
        raise StageContractError("HCA03_REVIEW_CRS_MISSING", layers=",".join(missing_crs))
    seed = review_input.layers["IMB"]
    metric_crs = seed.estimate_utm_crs() if seed.crs is not None and not seed.empty else None
    if metric_crs is None:
        raise StageContractError("HCA03_REVIEW_METRIC_CRS_UNAVAILABLE")
    return metric_crs, {
        name: frame.to_crs(metric_crs) if frame.crs is not None else frame.copy(deep=True)
        for name, frame in review_input.layers.items()
    }


def _target_rows(
    metric: Mapping[str, gpd.GeoDataFrame], target_layers: Sequence[str]
) -> dict[str, list[tuple[str, object]]]:
    rows: dict[str, list[tuple[str, object]]] = {}
    for layer in target_layers:
        frame = metric[layer]
        if "CODE" not in frame.columns:
            continue
        for _, row in frame.iterrows():
            code = _text(row.get("CODE"))
            if code:
                rows.setdefault(code, []).append((layer, row.geometry))
    return rows


def _target_type_compatible(
    contract: _ReferenceContract,
    source_row: pd.Series,
    target_layer: str,
) -> bool:
    if contract.layer != "BOITE" or contract.field != "CODE_PTC":
        return True
    boite_type = _text(source_row.get("TYPE")).upper()
    return (boite_type == "BPE" and target_layer == "PTECH") or (
        boite_type == "PBO" and target_layer in {"PTECH", "IMB"}
    )


def _line_endpoint_distance(line_geometry: object, point_geometry: object) -> float:
    parts = tuple(getattr(line_geometry, "geoms", (line_geometry,)))
    endpoints = [
        Point(coordinate)
        for part in parts
        for coordinate in (part.coords[0], part.coords[-1])
    ]
    return min(float(endpoint.distance(point_geometry)) for endpoint in endpoints)


def _source_geometry_support(
    source_row: pd.Series,
    target_geometry: object,
    *,
    kind: str,
) -> tuple[bool, float | None]:
    source_geometry = source_row.geometry
    if source_geometry is None or source_geometry.is_empty or target_geometry is None:
        return False, None
    if kind == "NONE":
        return False, None
    if kind == "LINE_TOUCHES_POINT":
        distance = _line_endpoint_distance(target_geometry, source_geometry)
    elif kind == "POINT_TO_POINT":
        distance = float(source_geometry.distance(target_geometry))
    elif kind == "LINE_START":
        if source_geometry.geom_type != "LineString":
            return False, None
        distance = float(Point(source_geometry.coords[0]).distance(target_geometry))
    elif kind == "LINE_END":
        if source_geometry.geom_type != "LineString":
            return False, None
        distance = float(Point(source_geometry.coords[-1]).distance(target_geometry))
    elif kind == "LINE_TO_LINE":
        distance = float(source_geometry.hausdorff_distance(target_geometry))
    else:
        raise StageContractError("HCA03_REVIEW_GEOMETRY_RULE_INVALID")
    return distance <= _GEOMETRY_TOLERANCE_M, distance


def _candidate_id(layer: str, object_code: str, field: str, original: str) -> str:
    return "HCA03-REPAIR-" + _digest([layer, object_code, field, original])[:20]


def _coordinate_conflicts(
    review_input: Hca03ReviewInput,
    metric_crs: object,
) -> tuple[tuple[Hca03CoordinateConflict, ...], int]:
    conflicts: list[Hca03CoordinateConflict] = []
    unresolved_count = 0
    for layer in ("SITE", "IMB", "BOITE", "PTECH"):
        frame = review_input.layers[layer]
        if frame.empty or not {"CODE", "X", "Y"}.issubset(frame.columns):
            continue
        metric = frame.to_crs(metric_crs)
        for position, (_, row) in enumerate(frame.iterrows()):
            code = _text(row.get("CODE")) or f"ROW:{position}"
            x = pd.to_numeric(pd.Series([row.get("X")]), errors="coerce").iloc[0]
            y = pd.to_numeric(pd.Series([row.get("Y")]), errors="coerce").iloc[0]
            if pd.isna(x) or pd.isna(y):
                unresolved_count += 1
                conflicts.append(
                    Hca03CoordinateConflict(
                        conflict_id="HCA03-COORD-" + _digest([layer, code, "UNRESOLVED"])[:20],
                        layer=layer,
                        object_code=code,
                        distance_m=None,
                        priority="UNRESOLVED",
                        geometry_wkt=row.geometry.wkt if row.geometry is not None else None,
                        attribute_x=None,
                        attribute_y=None,
                    )
                )
                continue
            attr = gpd.GeoSeries([Point(float(x), float(y))], crs=frame.crs).to_crs(metric_crs).iloc[0]
            distance = float(metric.geometry.iloc[position].distance(attr))
            if distance <= _COORDINATE_WARNING_M:
                continue
            priority = "HIGH" if distance > _COORDINATE_HIGH_M else "WARNING"
            conflicts.append(
                Hca03CoordinateConflict(
                    conflict_id="HCA03-COORD-" + _digest([layer, code, round(distance, 6)])[:20],
                    layer=layer,
                    object_code=code,
                    distance_m=round(distance, 6),
                    priority=priority,
                    geometry_wkt=row.geometry.wkt if row.geometry is not None else None,
                    attribute_x=float(x),
                    attribute_y=float(y),
                )
            )
    return tuple(sorted(conflicts, key=lambda item: (item.layer, item.object_code))), unresolved_count


def review_hca03_existing_design(
    review_input: Hca03ReviewInput,
    *,
    generated_at: datetime,
) -> Hca03ReviewResult:
    if not isinstance(review_input, Hca03ReviewInput):
        raise StageContractError("HCA03_REVIEW_INPUT_INVALID")
    metric_crs, metric = _metric_layers(review_input)
    repairs: list[Hca03RepairCandidate] = []
    valid_reference_count = 0
    for contract in _CONTRACTS:
        frame = metric[contract.layer]
        if frame.empty or contract.field not in frame.columns or "CODE" not in frame.columns:
            continue
        targets = _target_rows(metric, contract.target_layers)
        for _, row in sorted(
            frame.iterrows(), key=lambda item: (_text(item[1].get("CODE")), str(item[0]))
        ):
            object_code = _text(row.get("CODE"))
            original = _text(row.get(contract.field))
            if not original:
                continue
            exact_targets = [
                target
                for target in targets.get(original, ())
                if _target_type_compatible(contract, row, target[0])
            ]
            if len(exact_targets) == 1:
                valid_reference_count += 1
                continue
            if contract.layer == "IMB" and contract.field == "BPE_CODE" and original.upper() == "NR":
                repairs.append(
                    Hca03RepairCandidate(
                        candidate_id=_candidate_id(contract.layer, object_code, contract.field, original),
                        layer=contract.layer,
                        object_code=object_code,
                        field=contract.field,
                        original_value=original,
                        proposed_value=None,
                        candidate_values=(),
                        anomaly_class=Hca03AnomalyClass.UNASSIGNED_MARKER,
                        evidence=("SOURCE_VALUE:NR", "SEMANTICS:PENDING_CONFIRMATION"),
                        confidence=1.0,
                    )
                )
                continue
            supported: list[tuple[str, float]] = []
            duplicate_target_code_supported = False
            if contract.repair_allowed:
                for candidate_code, target_rows in sorted(targets.items()):
                    edit_distance = _levenshtein(original, candidate_code, 1)
                    if edit_distance > 1:
                        continue
                    compatible_rows = [
                        target
                        for target in target_rows
                        if _target_type_compatible(contract, row, target[0])
                    ]
                    candidate_supports: list[tuple[str, float]] = []
                    for _, geometry in compatible_rows:
                        geometry_ok, distance = _source_geometry_support(
                            row, geometry, kind=contract.geometry_kind
                        )
                        if geometry_ok:
                            candidate_supports.append((candidate_code, float(distance or 0.0)))
                    if candidate_supports and len(compatible_rows) > 1:
                        duplicate_target_code_supported = True
                    supported.extend(candidate_supports)
            candidate_values = tuple(dict.fromkeys(code for code, _ in supported))
            if len(supported) == 1 and not duplicate_target_code_supported:
                anomaly_class = Hca03AnomalyClass.UNIQUE_SUPPORTED
                proposed = supported[0][0]
                confidence = 0.9
                evidence = (
                    f"CODE_EDIT_DISTANCE:{_levenshtein(original, proposed, 1)}",
                    f"GEOMETRY_DISTANCE_M:{supported[0][1]:.6f}",
                    "TYPE_CONTRACT:PASS",
                )
            elif len(supported) > 1 or duplicate_target_code_supported:
                anomaly_class = Hca03AnomalyClass.MULTIPLE_CANDIDATES
                proposed = None
                confidence = 0.45
                evidence = (
                    "DUPLICATE_TARGET_CODE"
                    if duplicate_target_code_supported
                    else "MULTIPLE_CODE_AND_GEOMETRY_MATCHES",
                    "MANUAL_SELECTION_REQUIRED",
                )
            else:
                anomaly_class = Hca03AnomalyClass.UNRESOLVED
                proposed = None
                confidence = 0.0
                evidence = ("NO_UNIQUE_INDEPENDENT_EVIDENCE",)
            repairs.append(
                Hca03RepairCandidate(
                    candidate_id=_candidate_id(contract.layer, object_code, contract.field, original),
                    layer=contract.layer,
                    object_code=object_code,
                    field=contract.field,
                    original_value=original,
                    proposed_value=proposed,
                    candidate_values=candidate_values,
                    anomaly_class=anomaly_class,
                    evidence=evidence,
                    confidence=confidence,
                )
            )
    repairs_tuple = tuple(
        sorted(repairs, key=lambda item: (item.layer, item.object_code, item.field, item.original_value))
    )
    coordinates, coordinate_unresolved_count = _coordinate_conflicts(review_input, metric_crs)
    class_counts = {
        item.value: sum(candidate.anomaly_class is item for candidate in repairs_tuple)
        for item in Hca03AnomalyClass
    }
    metrics = MappingProxyType(
        {
            "valid_reference_count": valid_reference_count,
            "repair_candidate_count": len(repairs_tuple),
            "unassigned_marker_count": class_counts[Hca03AnomalyClass.UNASSIGNED_MARKER.value],
            "unique_supported_count": class_counts[Hca03AnomalyClass.UNIQUE_SUPPORTED.value],
            "multiple_candidate_count": class_counts[Hca03AnomalyClass.MULTIPLE_CANDIDATES.value],
            "unresolved_count": class_counts[Hca03AnomalyClass.UNRESOLVED.value],
            "coordinate_conflict_count": len(coordinates),
            "coordinate_high_count": sum(item.priority == "HIGH" for item in coordinates),
            "coordinate_unresolved_count": coordinate_unresolved_count,
            "source_mutation_count": 0,
            "auto_overwrite_source": False,
        }
    )
    digest_payload = {
        "input_digest": review_input.input_digest,
        "repairs": [
            {
                "candidate_id": item.candidate_id,
                "layer": item.layer,
                "object_code": item.object_code,
                "field": item.field,
                "original": item.original_value,
                "proposed": item.proposed_value,
                "candidates": list(item.candidate_values),
                "class": item.anomaly_class.value,
                "evidence": list(item.evidence),
            }
            for item in repairs_tuple
        ],
        "coordinates": [
            {
                "id": item.conflict_id,
                "layer": item.layer,
                "code": item.object_code,
                "distance_m": item.distance_m,
                "priority": item.priority,
            }
            for item in coordinates
        ],
        "metrics": dict(metrics),
    }
    return Hca03ReviewResult(
        input_digest=review_input.input_digest,
        repair_candidates=repairs_tuple,
        coordinate_conflicts=coordinates,
        metrics=metrics,
        result_digest=_digest(digest_payload),
        generated_at=generated_at,
    )


__all__ = [
    "Hca03AnomalyClass",
    "Hca03CoordinateConflict",
    "Hca03RepairCandidate",
    "Hca03ReviewInput",
    "Hca03ReviewResult",
    "review_hca03_existing_design",
]
