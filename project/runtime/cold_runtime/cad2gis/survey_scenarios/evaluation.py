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


def _endpoint_pairs(frame: gpd.GeoDataFrame | None) -> set[tuple[str, str]]:
    if frame is None or not {"ORIGINE", "EXTREMITE"}.issubset(frame.columns):
        return set()
    pairs: set[tuple[str, str]] = set()
    for _, row in frame.iterrows():
        if not _present(row["ORIGINE"]) or not _present(row["EXTREMITE"]):
            continue
        origin = str(row["ORIGINE"]).strip()
        extremity = str(row["EXTREMITE"]).strip()
        if origin != extremity:
            pairs.add(tuple(sorted((origin, extremity))))
    return pairs


def _topology(
    site: gpd.GeoDataFrame | None,
    boite: gpd.GeoDataFrame | None,
    cable: gpd.GeoDataFrame | None,
) -> tuple[set[str], int]:
    roots = _code_set(site)
    nodes = roots | _code_set(boite)
    adjacency = {node: set() for node in nodes}
    edges = {
        pair
        for pair in _endpoint_pairs(cable)
        if pair[0] in nodes and pair[1] in nodes
    }
    for left, right in edges:
        adjacency[left].add(right)
        adjacency[right].add(left)
    reachable = set(roots)
    pending = sorted(roots, reverse=True)
    while pending:
        node = pending.pop()
        for neighbor in sorted(adjacency.get(node, ())):
            if neighbor not in reachable:
                reachable.add(neighbor)
                pending.append(neighbor)
    unseen = set(nodes)
    component_count = 0
    while unseen:
        component_count += 1
        component = [min(unseen)]
        unseen.remove(component[0])
        while component:
            node = component.pop()
            for neighbor in adjacency[node]:
                if neighbor in unseen:
                    unseen.remove(neighbor)
                    component.append(neighbor)
    cycle_rank = max(len(edges) - len(nodes) + component_count, 0)
    return reachable, cycle_rank


def _precision_recall_f1(
    result_values: set[object], truth_values: set[object]
) -> tuple[float, float, float]:
    matches = len(result_values & truth_values)
    precision = (
        matches / len(result_values)
        if result_values
        else (1.0 if not truth_values else 0.0)
    )
    recall = matches / len(truth_values) if truth_values else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1


def _geometry_rows(frame: gpd.GeoDataFrame | None) -> list[object]:
    if frame is None:
        return []
    return [
        geometry
        for geometry in frame.geometry
        if geometry is not None and not geometry.is_empty
    ]


def _metric_geometry_pair(
    result: gpd.GeoDataFrame | None,
    truth: gpd.GeoDataFrame,
) -> tuple[list[object], list[object], str | None]:
    result_geometries = _geometry_rows(result)
    truth_geometries = _geometry_rows(truth)
    if not result_geometries:
        return [], [], "RESULT_GEOMETRY_EMPTY"
    if not truth_geometries:
        return [], [], "TRUTH_GEOMETRY_EMPTY"
    if result is None or result.crs is None or truth.crs is None:
        return [], [], "GEOMETRY_CRS_UNKNOWN"
    try:
        metric_crs = truth.estimate_utm_crs()
        if metric_crs is None:
            return [], [], "METRIC_CRS_UNAVAILABLE"
        result_metric = result.to_crs(metric_crs)
        truth_metric = truth.to_crs(metric_crs)
    except (ValueError, RuntimeError, TypeError):
        return [], [], "METRIC_CRS_UNAVAILABLE"
    return _geometry_rows(result_metric), _geometry_rows(truth_metric), None


def _nearest_distance_metric(
    result: gpd.GeoDataFrame | None,
    truth: gpd.GeoDataFrame,
    *,
    hausdorff: bool = False,
) -> tuple[float | None, str | None]:
    result_geometries, truth_geometries, reason = _metric_geometry_pair(result, truth)
    if reason is not None:
        return None, reason
    distances = []
    for geometry in result_geometries:
        if hausdorff:
            distance = min(
                float(geometry.hausdorff_distance(reference))
                for reference in truth_geometries
            )
        else:
            distance = min(float(geometry.distance(reference)) for reference in truth_geometries)
        distances.append(distance)
    return sum(distances) / len(distances), None


def _best_iou_metric(
    result: gpd.GeoDataFrame | None,
    truth: gpd.GeoDataFrame,
) -> tuple[float | None, str | None]:
    result_geometries, truth_geometries, reason = _metric_geometry_pair(result, truth)
    if reason is not None:
        return None, reason
    values = []
    for geometry in result_geometries:
        best = 0.0
        for reference in truth_geometries:
            union = geometry.union(reference).area
            if union > 0:
                best = max(best, float(geometry.intersection(reference).area / union))
        values.append(best)
    return sum(values) / len(values), None


def _numeric_total(
    frame: gpd.GeoDataFrame | None,
    field: str,
    *,
    side: str,
) -> tuple[float | None, str | None]:
    if frame is None or field not in frame.columns:
        return None, f"{side}_{field}_MISSING"
    values = pd.to_numeric(frame[field], errors="coerce")
    if values.isna().any():
        return None, f"{side}_{field}_INVALID"
    return float(values.sum()), None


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
    capacity_total_count = 0
    capacity_evaluable_count = 0
    capacity_unknown_count = 0
    capacity_exceeded_count = 0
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
                capacity_total_count += 1
                capacity = row[capacity_field]
                if (
                    isinstance(capacity, bool)
                    or not isinstance(capacity, Real)
                    or not math.isfinite(float(capacity))
                    or float(capacity) < 0
                ):
                    _append_once(hard_failures, "CAPACITY_VALUE_INVALID")
                    continue
                allocations = [row[field] for field in allocation_fields]
                if any(not _present(value) for value in allocations):
                    capacity_unknown_count += 1
                    _append_once(warnings, f"{layer}_CAPACITY_ALLOCATION_UNKNOWN")
                    continue
                if any(
                    isinstance(value, bool)
                    or not isinstance(value, Real)
                    or not math.isfinite(float(value))
                    or float(value) < 0
                    for value in allocations
                ):
                    _append_once(hard_failures, "CAPACITY_VALUE_INVALID")
                    continue
                capacity_evaluable_count += 1
                if sum(float(value) for value in allocations) > float(capacity):
                    capacity_exceeded_count += 1
                    _append_once(hard_failures, f"{layer}_CAPACITY_EXCEEDED")
    capacity_evaluable_ratio = (
        capacity_evaluable_count / capacity_total_count
        if capacity_total_count
        else 1.0
    )

    truth_imb = truth.layers["IMB"]
    truth_demand = (
        float(truth_imb["NB_LOC_TOT"].sum())
        if "NB_LOC_TOT" in truth_imb.columns and len(truth_imb)
        else 0.0
    )
    result_demand, result_demand_reason = _numeric_total(
        result_imb, "NB_LOC_TOT", side="RESULT"
    )
    demand_total_difference = (
        result_demand - truth_demand if result_demand is not None else None
    )
    if demand_total_difference is not None and abs(demand_total_difference) > 1e-9:
        _append_once(hard_failures, "DEMAND_TOTAL_MISMATCH")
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
    reachable_nodes, cycle_rank = _topology(
        result_layers.get("SITE"),
        result_layers.get("BOITE"),
        result_layers.get("CABLE"),
    )
    reachable_boites = result_boites & reachable_nodes
    root_reachable_boite_ratio = (
        len(reachable_boites) / len(result_boites) if result_boites else 1.0
    )
    root_reachable_demand = 0.0
    if result_imb is not None and {"NB_LOC_TOT", "BPE_CODE"}.issubset(
        result_imb.columns
    ):
        for _, row in result_imb.iterrows():
            if (
                _valid_demand(row["NB_LOC_TOT"])
                and _present(row["BPE_CODE"])
                and str(row["BPE_CODE"]).strip() in reachable_boites
            ):
                root_reachable_demand += float(row["NB_LOC_TOT"])
    root_reachable_demand_ratio = (
        min(root_reachable_demand / truth_demand, 1.0) if truth_demand else 1.0
    )
    if demand_coverage < 1.0:
        _append_once(hard_failures, "DEMAND_NOT_FULLY_COVERED")
    if root_reachable_demand + 1e-9 < served_demand:
        _append_once(hard_failures, "SERVED_DEMAND_NOT_ROOT_REACHABLE")

    result_edges = _endpoint_pairs(result_layers.get("CABLE"))
    truth_edges = _endpoint_pairs(truth.layers["CABLE"])
    edge_precision, edge_recall, edge_f1 = _precision_recall_f1(
        set(result_edges), set(truth_edges)
    )

    spatial_values: dict[str, tuple[float | None, str | None, str]] = {
        "mean_nearest_boite_distance_m": (
            *_nearest_distance_metric(
                result_layers.get("BOITE"), truth.layers["BOITE"]
            ),
            "MEAN_RESULT_TO_NEAREST_TRUTH_GEOMETRY_IN_ESTIMATED_UTM",
        ),
        "mean_nearest_ptech_distance_m": (
            *_nearest_distance_metric(
                result_layers.get("PTECH"), truth.layers["PTECH"]
            ),
            "MEAN_RESULT_TO_NEAREST_TRUTH_GEOMETRY_IN_ESTIMATED_UTM",
        ),
        "mean_nearest_cable_hausdorff_m": (
            *_nearest_distance_metric(
                result_layers.get("CABLE"), truth.layers["CABLE"], hausdorff=True
            ),
            "MEAN_RESULT_TO_NEAREST_TRUTH_HAUSDORFF_IN_ESTIMATED_UTM",
        ),
        "zpm_best_match_iou": (
            *_best_iou_metric(result_layers.get("ZPM"), truth.layers["ZPM"]),
            "MEAN_RESULT_BEST_TRUTH_POLYGON_IOU_IN_ESTIMATED_UTM",
        ),
        "znro_best_match_iou": (
            *_best_iou_metric(result_layers.get("ZNRO"), truth.layers["ZNRO"]),
            "MEAN_RESULT_BEST_TRUTH_POLYGON_IOU_IN_ESTIMATED_UTM",
        ),
    }
    result_capacity, result_capacity_reason = _numeric_total(
        result_layers.get("CABLE"), "CAPACITE", side="RESULT"
    )
    truth_capacity, truth_capacity_reason = _numeric_total(
        truth.layers["CABLE"], "CAPACITE", side="TRUTH"
    )
    capacity_reason = result_capacity_reason or truth_capacity_reason
    cable_capacity_difference = (
        result_capacity - truth_capacity
        if result_capacity is not None and truth_capacity is not None
        else None
    )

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
        "capacity_evaluable_ratio": capacity_evaluable_ratio,
        "capacity_exceeded_count": float(capacity_exceeded_count),
        "capacity_unknown_count": float(capacity_unknown_count),
        "demand_coverage": demand_coverage,
        "root_reachable_boite_ratio": root_reachable_boite_ratio,
        "root_reachable_demand_ratio": root_reachable_demand_ratio,
        "service_assignment_match": assignment_match,
        "topology_cycle_rank": float(cycle_rank),
        "topology_edge_f1": edge_f1,
        "topology_edge_precision": edge_precision,
        "topology_edge_recall": edge_recall,
        "unresolved_reference_count": float(unresolved_references),
    }
    if demand_total_difference is not None:
        metrics["demand_total_difference"] = demand_total_difference
    if cable_capacity_difference is not None:
        metrics["cable_capacity_total_difference"] = cable_capacity_difference
    for name, (value, _, _) in spatial_values.items():
        if value is not None:
            metrics[name] = value
    for layer, item in comparisons.items():
        metrics[f"object_count_ratio_{layer.lower()}"] = (
            item.result_count / item.truth_count if item.truth_count else (1.0 if item.result_count == 0 else 0.0)
        )

    metric_details: dict[str, MetricDetail] = {
        "capacity_evaluable_ratio": MetricDetail(
            metrics["capacity_evaluable_ratio"],
            "DIAGNOSTIC",
            "DECLARED_CAPACITY_ROWS_WITH_COMPLETE_ALLOCATION_FIELDS",
        ),
        "capacity_exceeded_count": MetricDetail(
            metrics["capacity_exceeded_count"],
            "HARD_GATE",
            "EXPLICIT_ALLOCATION_SUM_GREATER_THAN_DECLARED_CAPACITY",
        ),
        "capacity_unknown_count": MetricDetail(
            metrics["capacity_unknown_count"],
            "DIAGNOSTIC",
            "DECLARED_CAPACITY_ROWS_WITH_UNKNOWN_ALLOCATION",
        ),
        "cable_capacity_total_difference": MetricDetail(
            cable_capacity_difference,
            "SOFT_TRUTH",
            "SUM_RESULT_CABLE_CAPACITE_MINUS_SUM_TRUTH_CABLE_CAPACITE",
            capacity_reason,
        ),
        "demand_coverage": MetricDetail(
            metrics["demand_coverage"],
            "HARD_GATE",
            "VALID_DEMAND_WITH_RESOLVED_RESULT_BOITE_REFERENCE",
        ),
        "demand_total_difference": MetricDetail(
            demand_total_difference,
            "HARD_GATE",
            "SUM_RESULT_IMB_DEMAND_MINUS_SUM_TRUTH_IMB_DEMAND",
            result_demand_reason,
        ),
        "root_reachable_boite_ratio": MetricDetail(
            metrics["root_reachable_boite_ratio"],
            "HARD_GATE",
            "UNDIRECTED_SITE_BOITE_CABLE_GRAPH",
        ),
        "root_reachable_demand_ratio": MetricDetail(
            metrics["root_reachable_demand_ratio"],
            "HARD_GATE",
            "SERVED_IMB_TO_ANY_SITE_UNDIRECTED_REACHABILITY",
        ),
        "service_assignment_match": MetricDetail(
            metrics["service_assignment_match"],
            "SOFT_TRUTH",
            "HISTORICAL_IMB_BPE_CODE",
        ),
        "topology_cycle_rank": MetricDetail(
            metrics["topology_cycle_rank"],
            "DIAGNOSTIC",
            "UNDIRECTED_SIMPLE_GRAPH_CYCLE_RANK",
        ),
        "topology_edge_f1": MetricDetail(
            metrics["topology_edge_f1"],
            "SOFT_TRUTH",
            "EXACT_UNDIRECTED_ENDPOINT_CODE_PAIR",
        ),
        "topology_edge_precision": MetricDetail(
            metrics["topology_edge_precision"],
            "SOFT_TRUTH",
            "EXACT_UNDIRECTED_ENDPOINT_CODE_PAIR",
        ),
        "topology_edge_recall": MetricDetail(
            metrics["topology_edge_recall"],
            "SOFT_TRUTH",
            "EXACT_UNDIRECTED_ENDPOINT_CODE_PAIR",
        ),
        "unresolved_reference_count": MetricDetail(
            metrics["unresolved_reference_count"],
            "HARD_GATE",
            "RESULT_REFERENCE_INTEGRITY",
        ),
    }
    for name, (value, reason, basis) in spatial_values.items():
        metric_details[name] = MetricDetail(
            value,
            "SOFT_TRUTH",
            basis,
            reason,
        )
    for layer in BUSINESS_LAYERS:
        name = f"object_count_ratio_{layer.lower()}"
        metric_details[name] = MetricDetail(
            metrics[name],
            "SOFT_TRUTH",
            f"{layer}_OBJECT_COUNT_RATIO",
        )
    metric_details = dict(sorted(metric_details.items()))
    unavailable_metrics = sorted(
        name for name, detail in metric_details.items() if detail.value is None
    )

    return BenchmarkReport(
        schema_version="2.0",
        eligible=not hard_failures,
        hard_failures=hard_failures,
        warnings=warnings,
        layers=comparisons,
        metrics=metrics,
        metric_details=metric_details,
        unavailable_metrics=unavailable_metrics,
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
