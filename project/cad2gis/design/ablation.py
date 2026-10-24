"""Reproducible boundary ablations for the live FiberWeave engines.

The runner deliberately uses leave-one-component-out counterfactuals.  It is
an engineering dependency test over an evidence snapshot, not an accuracy
claim or a substitute for field acceptance.
"""

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

import geopandas as gpd
import pandas as pd

from cad2gis.agent.review_plan import plan_from_assurance
from .live_assurance import assess_design
from .live_network import build_network
from .live_operations import plan_reliability, trace_network
from .live_quantities import calculate_quantities


ROLES = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")
DEFAULT_INPUTS = {
    "Morocco": Path("project/data/output/final/Morocco/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg"),
    "Indonesia": Path("project/data/output/final/Indonesia/gpkg/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.gpkg"),
}
DEFAULT_UTM = {"Morocco": "EPSG:32629", "Indonesia": "EPSG:32651"}


def _clean(value):
    """Convert pandas/numpy scalars and NaN values to JSON-safe values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    try:
        missing = pd.isna(value)
        if isinstance(missing, bool) and missing:
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    try:
        return _clean(value.item())
    except (AttributeError, ValueError):
        return str(value)


def _jsonable(value):
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return _clean(value)


def _stable_token(role, properties, index):
    for key in ("fw_uuid", "HANDLE", "CODE", "ID", "OBJECTID"):
        value = _clean(properties.get(key))
        if value not in (None, ""):
            return str(value)
    return f"ROW-{index:06d}"


def load_gpkg_snapshot(path, target_crs, *, source_crs=None):
    """Load the eight business layers into the detached metric snapshot contract."""
    path = Path(path)
    available = {str(name) for name in gpd.list_layers(path)["name"]}
    objects, source_crs_by_role = [], {}
    for role in ROLES:
        if role not in available:
            continue
        frame = gpd.read_file(path, layer=role)
        source_crs_by_role[role] = str(frame.crs or source_crs or "UNKNOWN")
        if frame.crs is None:
            raise ValueError(f"{role}: missing source CRS in {path}")
        frame = frame.to_crs(target_crs)
        for index, record in frame.iterrows():
            properties = {str(key): _clean(value) for key, value in record.drop(labels=["geometry"]).to_dict().items()}
            token = _stable_token(role, properties, int(index))
            object_id = f"{role}:{token}"
            code = _clean(properties.get("CODE"))
            if code in (None, ""):
                code = None
                properties.setdefault("HANDLE", token)
                properties.setdefault("fw_origin", "CAD")
            properties.setdefault("CODE", code)
            geometry = record.geometry
            objects.append({
                "id": object_id,
                "role": role,
                "code": code,
                "geometry": None if geometry is None else _jsonable(geometry.__geo_interface__),
                "properties": properties,
            })
    return {
        "crs": target_crs,
        "source_crs": {role: source_crs_by_role.get(role, source_crs or "UNKNOWN") for role in ROLES},
        "objects": objects,
        "metadata": {"source_path": str(path), "loader": "fiberweave-ablation-1"},
    }


def _component(call):
    try:
        return {"available": True, "value": call()}
    except Exception as exc:  # Counterfactuals intentionally exercise broken inputs.
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}


def _first_site(snapshot):
    return next((row["id"] for row in snapshot["objects"] if row["role"] == "SITE"), None)


def summarize_snapshot(snapshot):
    """Run all live boundary components and retain only decision metrics."""
    network = _component(lambda: build_network(snapshot))
    assurance = _component(lambda: assess_design(snapshot))
    quantities = _component(lambda: calculate_quantities(snapshot, {"scope": "ALL"}))
    site = _first_site(snapshot)
    trace = _component(lambda: trace_network(snapshot, {"start_id": site, "direction": "BOTH"}) if site else (_ for _ in ()).throw(ValueError("NO_SITE")))
    reliability = _component(lambda: plan_reliability(snapshot, {}))
    agent = _component(lambda: plan_from_assurance(assurance["value"], limit=100) if assurance["available"] else (_ for _ in ()).throw(ValueError("ASSURANCE_UNAVAILABLE")))

    network_summary = network.get("value", {}).get("summary", {})
    review_summary = assurance.get("value", {}).get("summary", {})
    quantity_summary = quantities.get("value", {}).get("summary", {})
    trace_summary = trace.get("value", {}).get("summary", {})
    reliability_summary = reliability.get("value", {}).get("summary", {})
    agent_value = agent.get("value", {})
    return _jsonable({
        "network": {
            "available": network["available"],
            "objects": network_summary.get("objects"),
            "edges": network_summary.get("edges"),
            "components": network_summary.get("components"),
            "premises": network_summary.get("premises"),
            "connected_premises": network_summary.get("connected_premises"),
            "unconnected_premises": network_summary.get("unconnected_premises"),
            "issues": network_summary.get("issues"),
            "error": network.get("error"),
        },
        "review": {
            "available": assurance["available"],
            "status": assurance.get("value", {}).get("status"),
            "blockers": review_summary.get("blockers"),
            "findings": review_summary.get("findings"),
            "rules_pass": review_summary.get("rules_pass"),
            "rules_fail": review_summary.get("rules_fail"),
            "rules_unverifiable": review_summary.get("rules_unverifiable"),
            "rules_unassessed": review_summary.get("rules_unassessed"),
            "error": assurance.get("error"),
        },
        "quantities": {
            "available": quantities["available"],
            "cable_installation_length_m": quantity_summary.get("cable_installation_length_m"),
            "infrastructure_length_m": quantity_summary.get("infrastructure_length_m"),
            "equipment_counts": quantity_summary.get("equipment_counts"),
            "premises": quantity_summary.get("premises"),
            "connected_premises": quantity_summary.get("connected_premises"),
            "known_households": quantity_summary.get("known_households"),
            "shared_carriers": quantity_summary.get("shared_carriers"),
            "rows": quantity_summary.get("rows"),
            "quantities_complete": quantity_summary.get("quantities_complete"),
            "total_complete": quantity_summary.get("total_complete"),
            "error": quantities.get("error"),
        },
        "trace": {
            "available": trace["available"],
            "premises": trace_summary.get("premises"),
            "cable_count": trace_summary.get("cable_count"),
            "cable_length_m": trace_summary.get("cable_length_m"),
            "devices": trace_summary.get("devices"),
            "edges": trace_summary.get("edges"),
            "logical_service_count": trace_summary.get("logical_service_count"),
            "disconnected_nodes": len(trace_summary.get("disconnected_nodes", [])),
            "error": trace.get("error"),
        },
        "reliability": {
            "available": reliability["available"],
            "failure_id": reliability_summary.get("failure_id"),
            "baseline_connected_premises": reliability_summary.get("baseline_connected_premises"),
            "lost_premises": reliability_summary.get("lost_premises"),
            "lost_known_households": reliability_summary.get("lost_known_households"),
            "critical_cables": reliability_summary.get("critical_cables"),
            "mapping_verified": reliability_summary.get("mapping_verified"),
            "certification": reliability_summary.get("certification"),
            "error": reliability.get("error"),
        },
        "agent": {
            "available": agent["available"],
            "status": agent_value.get("status"),
            "total": agent_value.get("total"),
            "item_count": len(agent_value.get("items", [])),
            "plan_sha256": agent_value.get("plan_sha256"),
            "evidence_bound": agent_value.get("trust") == "source_content",
            "automatic_apply": any(item.get("automatic_apply") for item in agent_value.get("items", [])),
            "error": agent.get("error"),
        },
    })


def _counterfactual(snapshot, name):
    altered = deepcopy(snapshot)
    if name == "service_relations":
        for row in altered["objects"]:
            if row["role"] == "IMB":
                row["properties"]["BPE_CODE"] = None
    elif name == "topology_endpoints":
        for row in altered["objects"]:
            if row["role"] == "CABLE":
                row["properties"]["ORIGINE"] = None
                row["properties"]["EXTREMITE"] = None
    elif name == "carrier_evidence":
        altered["objects"] = [row for row in altered["objects"] if row["role"] != "INFRASTRUCTURE"]
        for row in altered["objects"]:
            if row["role"] == "CABLE":
                row["properties"]["CODE_INFRA"] = None
                row["properties"]["fw_route_ids"] = None
    elif name == "geometry":
        for row in altered["objects"]:
            if row["role"] in ("CABLE", "INFRASTRUCTURE"):
                row["geometry"] = None
    return altered


def _number_delta(before, after, path):
    left, right = before, after
    for key in path:
        left = left.get(key) if isinstance(left, dict) else None
        right = right.get(key) if isinstance(right, dict) else None
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return round(right - left, 6)
    return None


def run_snapshot_ablation(snapshot, *, country="snapshot", source_path=None):
    baseline = summarize_snapshot(snapshot)
    cases = {
        "service_relations": {"removed": "IMB.BPE_CODE service relation"},
        "topology_endpoints": {"removed": "CABLE.ORIGINE/EXTREMITE endpoint evidence"},
        "carrier_evidence": {"removed": "INFRASTRUCTURE objects and CABLE carrier references"},
        "geometry": {"removed": "CABLE/INFRASTRUCTURE geometry"},
        "quantities_module": {"removed": "quantity engine execution"},
        "reliability_module": {"removed": "single-fault reliability engine execution"},
        "agent_module": {"removed": "evidence-bound review-plan Agent adapter"},
    }
    results = {}
    for name, info in cases.items():
        if name.endswith("_module"):
            value = deepcopy(baseline)
            component = name[:-7]
            value[component] = {"available": False, "reason": "ABLATION_MODULE_OMITTED"}
        else:
            value = summarize_snapshot(_counterfactual(snapshot, name))
        info.update({
            "metrics": value,
            "deltas_vs_baseline": {
                "network_edges": _number_delta(baseline, value, ("network", "edges")),
                "connected_premises": _number_delta(baseline, value, ("network", "connected_premises")),
                "network_issues": _number_delta(baseline, value, ("network", "issues")),
                "cable_length_m": _number_delta(baseline, value, ("quantities", "cable_installation_length_m")),
                "shared_carriers": _number_delta(baseline, value, ("quantities", "shared_carriers")),
                "lost_premises": _number_delta(baseline, value, ("reliability", "lost_premises")),
                "agent_items": _number_delta(baseline, value, ("agent", "item_count")),
            },
        })
        results[name] = info
    payload = {
        "schema_version": "fiberweave-boundary-ablation-1",
        "country": country,
        "source_path": str(source_path or snapshot.get("metadata", {}).get("source_path", "")),
        "snapshot_crs": snapshot.get("crs"),
        "snapshot_sha256": hashlib.sha256(json.dumps(_jsonable(snapshot), sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest(),
        "method": "deterministic leave-one-component-out counterfactual; deltas are after-minus-baseline",
        "baseline": baseline,
        "ablations": results,
    }
    return _jsonable(payload)


def run_real_ablation(country, *, path=None, target_crs=None):
    path = Path(path or DEFAULT_INPUTS[country])
    target_crs = target_crs or DEFAULT_UTM[country]
    snapshot = load_gpkg_snapshot(path, target_crs)
    return run_snapshot_ablation(snapshot, country=country, source_path=path)
