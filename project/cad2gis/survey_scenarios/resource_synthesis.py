from __future__ import annotations

import math
import re
from collections.abc import Mapping

import geopandas as gpd
import pandas as pd
from scripts.freeze_design_input import BUSINESS_LAYERS
from shapely.geometry import LineString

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
    site_index = min(sites.index, key=lambda index: str(sites.loc[index].get("CODE") or index))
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


def _source_resource_subset(
    layers: Mapping[str, gpd.GeoDataFrame],
    policy: SurveySynthesisPolicy,
) -> tuple[dict[str, gpd.GeoDataFrame], list[EvidenceRecord], list[TransformationRecord]]:
    """Retain a small, deterministic connected underground source-resource subgraph.

    Source attributes remain source facts.  The decision to expose a particular
    source object in a reusable survey scenario is recorded separately as a
    synthetic test assumption.
    """
    result = {layer: layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    rule = policy.resources
    assert rule is not None
    if rule.anchor_count <= 0:
        raise ScenarioError(
            "SYNTHESIS_RESOURCE_INPUT_INVALID",
            "source resource subset requires a positive edge limit",
        )
    ptech = result["PTECH"]
    infra = result["INFRASTRUCTURE"]
    required_ptech = {"CODE", "TYPE", "STATUT"}
    required_infra = {"CODE", "TYPE", "STATUT", "ORIGINE", "EXTREMITE"}
    if not required_ptech.issubset(ptech.columns) or not required_infra.issubset(infra.columns):
        raise ScenarioError(
            "SYNTHESIS_RESOURCE_INPUT_INVALID",
            "source resource subset requires typed, stated resources with explicit endpoints",
        )

    accepted = {value.strip().upper() for value in rule.accepted_statuses}
    ptech_status = ptech["STATUT"].map(
        lambda value: str(value).strip().upper() if _present(value) else ""
    )
    ptech_type = ptech["TYPE"].map(
        lambda value: str(value).strip().upper() if _present(value) else ""
    )
    ptech_candidates = ptech.loc[
        ptech_status.isin(accepted) & ptech_type.eq("CHAMBRE")
    ].copy(deep=True)
    ptech_by_code = {
        str(row["CODE"]).strip(): index
        for index, row in ptech_candidates.iterrows()
        if _present(row["CODE"]) and str(row["CODE"]).strip()
    }

    infra_status = infra["STATUT"].map(
        lambda value: str(value).strip().upper() if _present(value) else ""
    )
    infra_type = infra["TYPE"].map(
        lambda value: str(value).strip().upper() if _present(value) else ""
    )
    edge_candidates: list[tuple[str, object, str, str]] = []
    for index, row in infra.loc[
        infra_status.isin(accepted) & infra_type.eq("SOUTERRAIN")
    ].iterrows():
        code = str(row.get("CODE") or "").strip()
        origin = str(row.get("ORIGINE") or "").strip()
        extremity = str(row.get("EXTREMITE") or "").strip()
        if code and origin in ptech_by_code and extremity in ptech_by_code:
            edge_candidates.append((code, index, origin, extremity))
    edge_candidates.sort(key=lambda item: item[0])

    selected_edges: list[tuple[str, object, str, str]] = []
    selected_nodes: set[str] = set()
    remaining = list(edge_candidates)
    if remaining:
        first = remaining.pop(0)
        selected_edges.append(first)
        selected_nodes.update(first[2:])
    while remaining and len(selected_edges) < rule.anchor_count:
        connected_position = next(
            (
                position
                for position, (_, _, origin, extremity) in enumerate(remaining)
                if origin in selected_nodes or extremity in selected_nodes
            ),
            None,
        )
        if connected_position is None:
            break
        edge = remaining.pop(connected_position)
        selected_edges.append(edge)
        selected_nodes.update(edge[2:])

    selected_infra_indices = [item[1] for item in selected_edges]
    selected_ptech_indices = [ptech_by_code[code] for code in sorted(selected_nodes)]
    result["PTECH"] = ptech_candidates.loc[selected_ptech_indices].copy(deep=True)
    result["PTECH"] = result["PTECH"].sort_values("CODE", kind="stable")
    result["INFRASTRUCTURE"] = infra.loc[selected_infra_indices].copy(deep=True)
    result["INFRASTRUCTURE"] = result["INFRASTRUCTURE"].sort_values("CODE", kind="stable")

    evidence: list[EvidenceRecord] = []
    transformations: list[TransformationRecord] = []
    assumption_rule = "TEST_ASSUMPTION:SOURCE_RESOURCE_SUBSET"
    for layer in ("PTECH", "INFRASTRUCTURE"):
        frame = result[layer]
        evidence.extend(
            _evidence_for_frame(layer, frame, FactStatus.SOURCE, rule.strategy, f"full-design:{layer}")
        )
        for index, row in frame.iterrows():
            code = str(row.get("CODE") or f"ROW:{index}")
            evidence.append(
                EvidenceRecord(
                    layer,
                    code,
                    "__SELECTION__",
                    FactStatus.SYNTHETIC,
                    f"policy:{policy.scenario_id}",
                    assumption_rule,
                    "PUBLIC",
                )
            )
            transformations.append(
                TransformationRecord(
                    layer,
                    code,
                    "RETAIN_SOURCE_RESOURCE_TEST_ASSUMPTION",
                    rule.strategy,
                    (("selection_basis", "DEPLOYE+TYPE+EXPLICIT_ENDPOINT+STABLE_CODE"),),
                )
            )
    return result, evidence, transformations


def _normalized(value: object) -> str:
    return str(value).strip() if _present(value) else ""


def _source_deployed_network_closure(
    layers: Mapping[str, gpd.GeoDataFrame],
    policy: SurveySynthesisPolicy,
) -> tuple[dict[str, gpd.GeoDataFrame], list[EvidenceRecord], list[TransformationRecord]]:
    """Expose deployed source resources only when their explicit references resolve.

    The input IMB layer remains complete for demand planning.  Only deployed IMB
    identities are eligible as endpoints of an already-built resource, preventing
    a deployed edge from leaking a route to a planned building.
    """
    result = {layer: layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    rule = policy.resources
    assert rule is not None
    accepted = {value.strip().upper() for value in rule.accepted_statuses}

    def status_subset(layer: str) -> gpd.GeoDataFrame:
        frame = result[layer]
        if "STATUT" not in frame.columns:
            raise ScenarioError(
                "SYNTHESIS_RESOURCE_INPUT_INVALID",
                f"{layer} status field is missing",
            )
        status = frame["STATUT"].map(lambda value: _normalized(value).upper())
        return frame.loc[status.isin(accepted)].copy(deep=True)

    candidates = {
        layer: status_subset(layer)
        for layer in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
    }
    required = {
        "BOITE": {"CODE", "CODE_PTC"},
        "PTECH": {"CODE"},
        "CABLE": {"CODE", "ORIGINE", "EXTREMITE"},
        "INFRASTRUCTURE": {"CODE", "ORIGINE", "EXTREMITE"},
    }
    for layer, fields in required.items():
        if not fields.issubset(candidates[layer].columns):
            raise ScenarioError(
                "SYNTHESIS_RESOURCE_INPUT_INVALID",
                f"{layer} explicit-reference fields are missing",
            )

    site_codes = {_normalized(value) for value in result["SITE"].get("CODE", ()) if _normalized(value)}
    deployed_imb = status_subset("IMB")
    imb_codes = {_normalized(value) for value in deployed_imb.get("CODE", ()) if _normalized(value)}

    ptech = candidates["PTECH"]
    boite = candidates["BOITE"]
    cable = candidates["CABLE"]
    infra = candidates["INFRASTRUCTURE"]

    # Resolve the mutually dependent BOITE/CABLE set to a stable fixed point.
    while True:
        ptech_codes = {_normalized(value) for value in ptech["CODE"] if _normalized(value)}
        mount_codes = boite["CODE_PTC"].map(_normalized)
        boite_types = boite.get("TYPE", pd.Series("", index=boite.index)).map(
            lambda value: _normalized(value).upper()
        )
        mount_modes = boite.get("MODE_POSE", pd.Series("", index=boite.index)).map(
            lambda value: _normalized(value).upper()
        )
        ptech_mount = mount_codes.isin(ptech_codes)
        evidenced_building_mount = (
            boite_types.eq("PBO")
            & mount_modes.eq("IMMEUBLE")
            & mount_codes.isin(imb_codes)
        )
        boite = boite.loc[ptech_mount | evidenced_building_mount].copy(deep=True)
        boite_codes = {_normalized(value) for value in boite["CODE"] if _normalized(value)}
        cable_endpoints = site_codes | imb_codes | ptech_codes | boite_codes
        cable = cable.loc[
            cable["ORIGINE"].map(_normalized).isin(cable_endpoints)
            & cable["EXTREMITE"].map(_normalized).isin(cable_endpoints)
        ].copy(deep=True)
        cable_codes = {_normalized(value) for value in cable["CODE"] if _normalized(value)}
        if "CABLE_AMON" in boite.columns:
            upstream_codes = boite["CABLE_AMON"].map(_normalized)
            boite_next = boite.loc[
                upstream_codes.eq("")
                | upstream_codes.str.upper().eq("NR")
                | upstream_codes.isin(cable_codes)
            ].copy(deep=True)
        else:
            boite_next = boite
        if set(boite_next.index) == set(boite.index):
            boite = boite_next
            break
        boite = boite_next

    boite_codes = {_normalized(value) for value in boite["CODE"] if _normalized(value)}
    ptech_codes = {_normalized(value) for value in ptech["CODE"] if _normalized(value)}
    cable_endpoints = site_codes | imb_codes | ptech_codes | boite_codes
    cable = cable.loc[
        cable["ORIGINE"].map(lambda value: _normalized(value) in cable_endpoints)
        & cable["EXTREMITE"].map(lambda value: _normalized(value) in cable_endpoints)
    ].copy(deep=True)

    infra_endpoints = site_codes | imb_codes | boite_codes | ptech_codes
    infra = infra.loc[
        infra["ORIGINE"].map(lambda value: _normalized(value) in infra_endpoints)
        & infra["EXTREMITE"].map(lambda value: _normalized(value) in infra_endpoints)
    ].copy(deep=True)

    referenced_ptech = {
        _normalized(value) for value in boite["CODE_PTC"] if _normalized(value)
    }
    referenced_ptech.update(
        _normalized(value)
        for field in ("ORIGINE", "EXTREMITE")
        for value in infra[field]
        if _normalized(value) in ptech_codes
    )
    referenced_ptech.update(
        _normalized(value)
        for field in ("ORIGINE", "EXTREMITE")
        for value in cable[field]
        if _normalized(value) in ptech_codes
    )
    ptech = ptech.loc[ptech["CODE"].map(lambda value: _normalized(value) in referenced_ptech)].copy(deep=True)

    retained = {
        "BOITE": boite.sort_values("CODE", kind="stable"),
        "PTECH": ptech.sort_values("CODE", kind="stable"),
        "CABLE": cable.sort_values("CODE", kind="stable"),
        "INFRASTRUCTURE": infra.sort_values("CODE", kind="stable"),
    }
    evidence: list[EvidenceRecord] = []
    transformations: list[TransformationRecord] = []
    assumption_rule = "TEST_ASSUMPTION:SOURCE_DEPLOYED_NETWORK_CLOSURE"
    for layer, frame in retained.items():
        result[layer] = frame
        evidence.extend(
            _evidence_for_frame(layer, frame, FactStatus.SOURCE, rule.strategy, f"full-design:{layer}")
        )
        retained_codes = {_normalized(value) for value in frame["CODE"] if _normalized(value)}
        for index, row in frame.iterrows():
            code = _normalized(row.get("CODE")) or f"ROW:{index}"
            evidence.append(
                EvidenceRecord(
                    layer,
                    code,
                    "__SELECTION__",
                    FactStatus.SYNTHETIC,
                    f"policy:{policy.scenario_id}",
                    assumption_rule,
                    "PUBLIC",
                )
            )
            transformations.append(
                TransformationRecord(
                    layer,
                    code,
                    "RETAIN_SOURCE_RESOURCE_TEST_ASSUMPTION",
                    rule.strategy,
                    (("selection_basis", "DEPLOYE+EXPLICIT_REFERENCE_CLOSURE"),),
                )
            )
        for index, row in candidates[layer].iterrows():
            code = _normalized(row.get("CODE")) or f"ROW:{index}"
            if code not in retained_codes:
                transformations.append(
                    TransformationRecord(
                        layer,
                        code,
                        "OMIT_UNRESOLVED_RESOURCE_REFERENCE",
                        rule.strategy,
                        (("selection_basis", "DEPLOYE+EXPLICIT_REFERENCE_CLOSURE"),),
                    )
                )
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
    elif policy.resources.strategy == "SOURCE_RESOURCE_SUBSET":
        result, evidence, transformations = _source_resource_subset(layers, policy)
    elif policy.resources.strategy == "SOURCE_DEPLOYED_NETWORK_CLOSURE":
        result, evidence, transformations = _source_deployed_network_closure(layers, policy)
    else:
        raise ScenarioError("SYNTHESIS_RESOURCE_STRATEGY_INVALID", "unsupported resource strategy")
    return (
        result,
        tuple(sorted(evidence, key=lambda item: (item.layer, item.object_code, item.field))),
        tuple(sorted(transformations, key=lambda item: (item.layer, item.object_code, item.operation))),
    )


__all__ = ["add_partial_resources"]
