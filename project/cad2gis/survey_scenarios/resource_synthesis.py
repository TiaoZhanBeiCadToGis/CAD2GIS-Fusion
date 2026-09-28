from __future__ import annotations

import math
import re
from collections.abc import Mapping

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString

from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import (
    EvidenceRecord,
    FactStatus,
    ScenarioError,
    SurveySynthesisPolicy,
    TransformationRecord,
)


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


def _namespace(scenario_id: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "-", scenario_id.upper()).strip("-")


def _blank_row(frame: gpd.GeoDataFrame) -> dict[str, object]:
    return {field: None for field in frame.columns if field != frame.geometry.name}


def _evidence_for_frame(
    layer: str,
    frame: gpd.GeoDataFrame,
    status: FactStatus,
    rule_id: str,
    source_ref: str,
) -> list[EvidenceRecord]:
    records: list[EvidenceRecord] = []
    for index, row in frame.iterrows():
        code = str(row.get("CODE") or f"ROW:{index}")
        for field, value in row.items():
            if _present(value):
                records.append(
                    EvidenceRecord(layer, code, str(field), status, source_ref, rule_id, "PUBLIC")
                )
    return records


def _public_geometry_trunk(
    layers: Mapping[str, gpd.GeoDataFrame],
    policy: SurveySynthesisPolicy,
) -> tuple[dict[str, gpd.GeoDataFrame], list[EvidenceRecord], list[TransformationRecord]]:
    result = {layer: layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    sites = result["SITE"]
    premises = result["IMB"]
    if sites.empty or premises.empty:
        raise ScenarioError("SYNTHESIS_RESOURCE_INPUT_INVALID", "public trunk requires SITE and IMB geometry")
    if sites.crs is None or premises.crs is None or sites.crs != premises.crs:
        raise ScenarioError("SYNTHESIS_RESOURCE_INPUT_INVALID", "SITE and IMB must share a known CRS")
    rule = policy.resources
    assert rule is not None
    site_index = sorted(sites.index, key=lambda index: str(sites.loc[index].get("CODE") or index))[0]
    site_code = str(sites.loc[site_index].get("CODE") or "SITE")
    combined = gpd.GeoDataFrame(
        {"kind": ["SITE", *(["IMB"] * len(premises))]},
        geometry=[sites.loc[site_index].geometry, *premises.geometry.tolist()],
        crs=sites.crs,
    )
    metric_crs = combined.estimate_utm_crs()
    if metric_crs is None:
        raise ScenarioError("SYNTHESIS_RESOURCE_INPUT_INVALID", "cannot select a metric CRS for trunk generation")
    metric = combined.to_crs(metric_crs)
    root = metric.geometry.iloc[0]
    candidates: list[tuple[float, str, object]] = []
    for position, (index, row) in enumerate(premises.iterrows(), start=1):
        point = metric.geometry.iloc[position]
        angle = math.atan2(point.y - root.y, point.x - root.x)
        candidates.append((angle, str(row.get("CODE") or index), point))
    candidates.sort(key=lambda item: (item[0], item[1]))
    count = min(rule.anchor_count, len(candidates))
    if count <= 0:
        raise ScenarioError("SYNTHESIS_RESOURCE_INPUT_INVALID", "resource anchor count must be positive")
    if count == 1:
        selected = [candidates[0]]
    else:
        positions = sorted({round(index * (len(candidates) - 1) / (count - 1)) for index in range(count)})
        selected = [candidates[position] for position in positions]

    namespace = _namespace(policy.scenario_id)
    ptech_rows: list[dict[str, object]] = []
    infra_rows: list[dict[str, object]] = []
    ptech_sequence = 0
    transformations: list[TransformationRecord] = []
    plaque = sites.loc[site_index].get("REF_PLAQUE") if "REF_PLAQUE" in sites.columns else None
    for infra_sequence, (_, premise_code, anchor) in enumerate(selected, start=1):
        line = LineString([root, anchor])
        distances = list(range(int(rule.spacing_m), int(line.length), int(rule.spacing_m))) if rule.spacing_m >= 1 else []
        if not distances:
            distances = [line.length / 2]
        branch_ptech_codes: list[str] = []
        for distance in distances:
            ptech_sequence += 1
            code = f"SYN-{namespace}-PT-{ptech_sequence:04d}"
            branch_ptech_codes.append(code)
            row = _blank_row(result["PTECH"])
            row.update(
                {
                    "CODE": code,
                    "NOM": code,
                    "TYPE": "CHAMBRE",
                    "NATURE": "SYNTHETIQUE",
                    "STATUT": "DEPLOYE",
                    "REF_PLAQUE": plaque,
                    "geometry": line.interpolate(distance),
                }
            )
            ptech_rows.append(row)
            transformations.append(
                TransformationRecord("PTECH", code, "CREATE_SYNTHETIC_TRUNK_NODE", rule.strategy)
            )
        infra_code = f"SYN-{namespace}-INF-{infra_sequence:04d}"
        row = _blank_row(result["INFRASTRUCTURE"])
        row.update(
            {
                "CODE": infra_code,
                "NOM": infra_code,
                "TYPE": "SOUTERRAIN",
                "TYPE_LOG": "ARTERE",
                "STATUT": "DEPLOYE",
                "ORIGINE": site_code,
                "EXTREMITE": branch_ptech_codes[-1] if branch_ptech_codes else premise_code,
                "REF_PLAQUE": plaque,
                "geometry": line,
            }
        )
        infra_rows.append(row)
        transformations.append(
            TransformationRecord(
                "INFRASTRUCTURE",
                infra_code,
                "CREATE_SYNTHETIC_TRUNK_EDGE",
                rule.strategy,
                (("anchor_premise", premise_code),),
            )
        )

    metric_ptech = gpd.GeoDataFrame(ptech_rows, geometry="geometry", crs=metric_crs)
    metric_infra = gpd.GeoDataFrame(infra_rows, geometry="geometry", crs=metric_crs)
    result["PTECH"] = metric_ptech.to_crs(sites.crs)
    result["INFRASTRUCTURE"] = metric_infra.to_crs(sites.crs)
    evidence = _evidence_for_frame(
        "PTECH", result["PTECH"], FactStatus.SYNTHETIC, rule.strategy, f"policy:{policy.scenario_id}"
    )
    evidence.extend(
        _evidence_for_frame(
            "INFRASTRUCTURE",
            result["INFRASTRUCTURE"],
            FactStatus.SYNTHETIC,
            rule.strategy,
            f"policy:{policy.scenario_id}",
        )
    )
    return result, evidence, transformations


def _source_status_filter(
    layers: Mapping[str, gpd.GeoDataFrame],
    policy: SurveySynthesisPolicy,
) -> tuple[dict[str, gpd.GeoDataFrame], list[EvidenceRecord], list[TransformationRecord]]:
    result = {layer: layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    rule = policy.resources
    assert rule is not None
    ptech = result["PTECH"]
    if "STATUT" not in ptech.columns:
        raise ScenarioError("SYNTHESIS_RESOURCE_INPUT_INVALID", "PTECH status field is missing")
    accepted = {value.strip().upper() for value in rule.accepted_statuses}
    status = ptech["STATUT"].map(lambda value: str(value).strip().upper() if _present(value) else "")
    result["PTECH"] = ptech.loc[status.isin(accepted)].copy(deep=True)
    evidence = _evidence_for_frame(
        "PTECH", result["PTECH"], FactStatus.SOURCE, rule.strategy, "full-design:PTECH"
    )
    transformations = [
        TransformationRecord("PTECH", str(row.get("CODE") or index), "RETAIN_SOURCE_STATUS", rule.strategy)
        for index, row in result["PTECH"].iterrows()
    ]
    return result, evidence, transformations


def add_partial_resources(
    layers: Mapping[str, gpd.GeoDataFrame],
    policy: SurveySynthesisPolicy,
) -> tuple[Mapping[str, gpd.GeoDataFrame], tuple[EvidenceRecord, ...], tuple[TransformationRecord, ...]]:
    if policy.resources is None:
        return (
            {layer: layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS},
            (),
            (),
        )
    if policy.resources.strategy == "PUBLIC_GEOMETRY_TRUNK":
        result, evidence, transformations = _public_geometry_trunk(layers, policy)
    elif policy.resources.strategy == "SOURCE_STATUS_FILTER":
        result, evidence, transformations = _source_status_filter(layers, policy)
    else:
        raise ScenarioError("SYNTHESIS_RESOURCE_STRATEGY_INVALID", "unsupported resource strategy")
    return (
        result,
        tuple(sorted(evidence, key=lambda item: (item.layer, item.object_code, item.field))),
        tuple(sorted(transformations, key=lambda item: (item.layer, item.object_code, item.operation))),
    )


__all__ = ["add_partial_resources"]
