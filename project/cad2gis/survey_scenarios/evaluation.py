from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from numbers import Real
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
from pyogrio.errors import DataSourceError

from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import ScenarioError
from .writers import load_evaluation_truth


@dataclass(frozen=True)
class LayerComparison:
    truth_count: int
    result_count: int
    code_precision: float
    code_recall: float
    code_f1: float


@dataclass(frozen=True)
class MetricDetail:
    value: float | None
    classification: str
    basis: str
    unavailable_reason: str | None = None


@dataclass(frozen=True)
class BenchmarkReport:
    schema_version: str
    eligible: bool
    hard_failures: list[str]
    warnings: list[str]
    layers: dict[str, LayerComparison]
    metrics: dict[str, float]
    metric_details: dict[str, MetricDetail]
    unavailable_metrics: list[str]
    scenario_id: str
    semantic_digest: str
    limitations: list[str]


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        missing = pd.isna(value)
        if isinstance(missing, bool) and missing:
            return False
    except (TypeError, ValueError):
        pass
    return bool(str(value).strip())


def _code_set(frame: gpd.GeoDataFrame | None) -> set[str]:
    if frame is None or "CODE" not in frame.columns:
        return set()
    return {str(value).strip() for value in frame["CODE"] if _present(value)}


def _comparison(truth: gpd.GeoDataFrame, result: gpd.GeoDataFrame | None) -> LayerComparison:
    truth_codes = _code_set(truth)
    result_codes = _code_set(result)
    matches = len(truth_codes & result_codes)
    precision = matches / len(result_codes) if result_codes else (1.0 if not truth_codes else 0.0)
    recall = matches / len(truth_codes) if truth_codes else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return LayerComparison(
        truth_count=len(truth),
        result_count=0 if result is None else len(result),
        code_precision=precision,
        code_recall=recall,
        code_f1=f1,
    )


def _read_result(path: Path) -> tuple[dict[str, gpd.GeoDataFrame], set[str]]:
    if path.is_symlink() or not path.is_file():
        raise ScenarioError(
            "EVALUATION_RESULT_INVALID",
            "evaluation result is missing or is an unsafe symlink",
        )
    try:
        available = {str(name) for name, _ in pyogrio.list_layers(path)}
        layers = {
            layer: gpd.read_file(path, layer=layer).copy(deep=True)
            for layer in BUSINESS_LAYERS
            if layer in available
        }
    except (DataSourceError, OSError, ValueError) as exc:
        raise ScenarioError(
            "EVALUATION_RESULT_INVALID",
            "evaluation result is not a readable GeoPackage",
        ) from exc
    return layers, available


def _crs_name(frame: gpd.GeoDataFrame) -> str:
    return "UNKNOWN" if frame.crs is None else frame.crs.to_string().upper()


def _valid_demand(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    numeric = float(value)
    return math.isfinite(numeric) and numeric >= 0 and numeric.is_integer()


def _append_once(items: list[str], code: str) -> None:
    if code not in items:
        items.append(code)


def evaluate_completed_design(result_gpkg: Path, package_root: Path) -> BenchmarkReport:
    truth = load_evaluation_truth(package_root)
    result_layers, available = _read_result(Path(result_gpkg))
    hard_failures: list[str] = []
    warnings: list[str] = []
    expected = set(BUSINESS_LAYERS)
    if available != expected:
        _append_once(hard_failures, "RESULT_LAYER_SET_INVALID")

    comparisons = {
        layer: _comparison(truth.layers[layer], result_layers.get(layer))
        for layer in BUSINESS_LAYERS
    }

    for layer, frame in result_layers.items():
        if "CODE" in frame.columns:
            codes = [str(value).strip() for value in frame["CODE"] if _present(value)]
            if any(count > 1 for count in Counter(codes).values()):
                _append_once(hard_failures, "RESULT_CODE_DUPLICATE")
        if _crs_name(frame) != _crs_name(truth.layers[layer]):
            _append_once(hard_failures, "RESULT_CRS_MISMATCH")

    result_boites = _code_set(result_layers.get("BOITE"))
    result_sites = _code_set(result_layers.get("SITE"))
    valid_endpoints = result_boites | result_sites
    unresolved_references = 0

    result_imb = result_layers.get("IMB")
    if result_imb is not None:
        demand_fields = ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT")
        if not set(demand_fields).issubset(result_imb.columns):
            _append_once(hard_failures, "DEMAND_FIELD_MISSING")
        else:
            for _, row in result_imb.iterrows():
                values = [row[field] for field in demand_fields]
                if not all(_valid_demand(value) for value in values):
                    _append_once(hard_failures, "DEMAND_VALUE_INVALID")
                    continue
                residential, business, total = (int(value) for value in values)
                if residential + business != total:
                    _append_once(hard_failures, "DEMAND_BALANCE_FAILED")
        if "BPE_CODE" in result_imb.columns:
            for value in result_imb["BPE_CODE"]:
                if _present(value) and str(value).strip() not in result_boites:
                    unresolved_references += 1
                    _append_once(hard_failures, "IMB_BOITE_REFERENCE_MISSING")

    result_cable = result_layers.get("CABLE")
    if result_cable is not None:
        for endpoint_field in ("ORIGINE", "EXTREMITE"):
            if endpoint_field not in result_cable.columns:
                _append_once(hard_failures, "CABLE_ENDPOINT_FIELD_MISSING")
                continue
            for value in result_cable[endpoint_field]:
                if _present(value) and str(value).strip() not in valid_endpoints:
                    unresolved_references += 1
                    _append_once(hard_failures, "CABLE_ENDPOINT_REFERENCE_MISSING")

    raw_capacity_rules = truth.manifest.get("capacity_rules", [])
    if isinstance(raw_capacity_rules, list):
        for rule in raw_capacity_rules:
            if not isinstance(rule, dict):
                continue
            layer = str(rule.get("layer", ""))
            frame = result_layers.get(layer)
            capacity_field = str(rule.get("capacity_field", ""))
            allocation_fields = tuple(str(item) for item in rule.get("allocation_fields", []))
            required_fields = {capacity_field, *allocation_fields}
            if frame is None:
                continue
            if not required_fields.issubset(frame.columns):
                _append_once(hard_failures, "CAPACITY_FIELD_MISSING")
                continue
            for _, row in frame.iterrows():
                values = [row[capacity_field], *(row[field] for field in allocation_fields)]
                if not all(isinstance(value, Real) and math.isfinite(float(value)) for value in values):
                    _append_once(hard_failures, "CAPACITY_VALUE_INVALID")
                    continue
                if sum(float(row[field]) for field in allocation_fields) > float(row[capacity_field]):
                    _append_once(hard_failures, f"{layer}_CAPACITY_EXCEEDED")

    truth_imb = truth.layers["IMB"]
    truth_demand = (
        float(truth_imb["NB_LOC_TOT"].sum())
        if "NB_LOC_TOT" in truth_imb.columns and len(truth_imb)
        else 0.0
    )
    served_demand = 0.0
    if result_imb is not None and {"NB_LOC_TOT", "BPE_CODE"}.issubset(result_imb.columns):
        for _, row in result_imb.iterrows():
            if (
                _valid_demand(row["NB_LOC_TOT"])
                and _present(row["BPE_CODE"])
                and str(row["BPE_CODE"]).strip() in result_boites
            ):
                served_demand += float(row["NB_LOC_TOT"])
    demand_coverage = min(served_demand / truth_demand, 1.0) if truth_demand else 1.0

    assignment_match = 1.0
    if result_imb is not None and {"CODE", "BPE_CODE"}.issubset(result_imb.columns) and {"CODE", "BPE_CODE"}.issubset(truth_imb.columns):
        truth_assignments = {
            str(row["CODE"]).strip(): str(row["BPE_CODE"]).strip()
            for _, row in truth_imb.iterrows()
            if _present(row["CODE"]) and _present(row["BPE_CODE"])
        }
        result_assignments = {
            str(row["CODE"]).strip(): str(row["BPE_CODE"]).strip()
            for _, row in result_imb.iterrows()
            if _present(row["CODE"]) and _present(row["BPE_CODE"])
        }
        common = set(truth_assignments) & set(result_assignments)
        assignment_match = (
            sum(truth_assignments[code] == result_assignments[code] for code in common) / len(truth_assignments)
            if truth_assignments
            else 1.0
        )

    metrics: dict[str, float] = {
        "demand_coverage": demand_coverage,
        "service_assignment_match": assignment_match,
        "unresolved_reference_count": float(unresolved_references),
    }
    for layer, item in comparisons.items():
        metrics[f"object_count_ratio_{layer.lower()}"] = (
            item.result_count / item.truth_count if item.truth_count else (1.0 if item.result_count == 0 else 0.0)
        )

    metric_details: dict[str, MetricDetail] = {
        "demand_coverage": MetricDetail(
            metrics["demand_coverage"],
            "HARD_GATE",
            "VALID_DEMAND_WITH_RESOLVED_RESULT_BOITE_REFERENCE",
        ),
        "service_assignment_match": MetricDetail(
            metrics["service_assignment_match"],
            "SOFT_TRUTH",
            "HISTORICAL_IMB_BPE_CODE",
        ),
        "unresolved_reference_count": MetricDetail(
            metrics["unresolved_reference_count"],
            "HARD_GATE",
            "RESULT_REFERENCE_INTEGRITY",
        ),
    }
    for layer in BUSINESS_LAYERS:
        name = f"object_count_ratio_{layer.lower()}"
        metric_details[name] = MetricDetail(
            metrics[name],
            "SOFT_TRUTH",
            f"{layer}_OBJECT_COUNT_RATIO",
        )
    metric_details = dict(sorted(metric_details.items()))

    return BenchmarkReport(
        schema_version="2.0",
        eligible=not hard_failures,
        hard_failures=hard_failures,
        warnings=warnings,
        layers=comparisons,
        metrics=metrics,
        metric_details=metric_details,
        unavailable_metrics=[],
        scenario_id=str(truth.manifest.get("scenario_id", "")),
        semantic_digest=str(truth.manifest.get("semantic_digest", "")),
        limitations=[
            "Code and count similarity are soft comparisons; they do not define the only valid network design.",
            "Exact geometry equality is intentionally not a hard acceptance requirement.",
        ],
    )


__all__ = [
    "BenchmarkReport",
    "LayerComparison",
    "MetricDetail",
    "evaluate_completed_design",
]
