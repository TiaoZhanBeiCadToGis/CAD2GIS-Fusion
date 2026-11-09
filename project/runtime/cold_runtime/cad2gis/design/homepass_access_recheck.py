"""Proof-bound planning projections; retain original topology/asset attributes.

This is an explicit research-input adapter, not a conversion repair or an
engineering approval. Geometry, deployment, available ports and service
assignment are never changed. An effective local profile reads audited fields;
the original warning/status fields remain available verbatim.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from copy import deepcopy
from dataclasses import replace

import pandas as pd
from pyproj import CRS
from shapely.geometry import LineString, Point

from .gap_analysis import analyze_engineering_gaps, design_profile_digest
from .gaps import GapKind

RULE = "HOMEPASS_EXACT_BASELINE_RECHECK_V1"
AUTHORITY = "DETERMINISTIC_RESEARCH_INPUT_CHECK"
NUMERIC_TRACE_TOLERANCE_M = 0.000001


def _text(value):
    return "" if value is None or pd.isna(value) else str(value).strip()


def _refs(value):
    text = _text(value)
    if not text:
        return set()
    try:
        result = json.loads(text)
    except ValueError:
        return {text}
    return {_text(x) for x in result if _text(x)} if isinstance(result, list) else {text}


def _evidence(row, field, *, strict=False):
    try:
        entries = json.loads(_text(row.get("FIELD_EVIDENCE_JSON")) or "[]")
    except ValueError:
        return False
    return isinstance(entries, list) and any(
        isinstance(item, dict) and item.get("field") == field
        and item.get("value") == row.get(field)
        and item.get("decision_status") == "ACCEPTED"
        and item.get("evidence_level") in ({"SOURCE_STRICT", "TOPOLOGY_STRICT", "HUMAN_CONFIRMED"} if strict else {"SOURCE_STRICT", "TOPOLOGY_STRICT", "RULE_INFERRED", "HUMAN_CONFIRMED"})
        and isinstance(item.get("source_refs"), list) and item["source_refs"]
        and all(isinstance(ref, str) and ref.strip() for ref in item["source_refs"])
        for item in entries
    )


def _project_status(row, fields):
    values = {_text(row.get(name)) for name in fields if _text(row.get(name))}
    return next(iter(values)) if len(values) == 1 else ("RECHECK_CONFLICT" if values else "")


def recheck_access_baseline(package, profile):
    """Return detached layers, explicit effective profile, and source-bound proof.

    A source CABLE is eligible only with exact directed device endpoints, strict
    field evidence, one parent, one root, and no other pending warning. Existing
    derived carrier traces additionally require evidenced mode, source-handle
    binding, full cable coverage (1 micrometre numeric allowance, no snapping),
    one optical root and exact explicit support endpoints.
    """
    layers = {name: frame.copy(deep=True) for name, frame in package.layers.items()}
    effective = deepcopy(profile)
    report = {"rule": RULE, "authority": AUTHORITY, "construction_grade": False,
              "source_gpkg_sha256": next((x.sha256 for x in package.manifest.files if x.role == "GPKG"), ""),
              "source_profile_digest": design_profile_digest(profile),
              "qualified_cables": [], "qualified_carriers": [], "checks": [], "unresolved": []}
    aliases = defaultdict(list)
    nodes = {}
    for name in ("SITE", "BOITE"):
        for idx, row in layers[name].iterrows():
            key = name + ":" + (_text(row.get("CODE")) or _text(row.get("HANDLE")))
            nodes[key] = row
            for alias in {_text(row.get("CODE")), _text(row.get("HANDLE"))} - {""}:
                aliases[alias].append(key)
    inventory = analyze_engineering_gaps(package, profile)
    suspect = {key: gap for gap in inventory.gaps if gap.kind is GapKind.SUSPECT_CABLE for key in gap.object_ids}
    incoming, endpoints, valid, reasons = defaultdict(list), {}, {}, {}
    for idx, row in layers["CABLE"].iterrows():
        key = "CABLE:" + (_text(row.get("CODE")) or _text(row.get("HANDLE")))
        a, b = aliases.get(_text(row.get("ORIGINE")), []), aliases.get(_text(row.get("EXTREMITE")), [])
        if len(b) == 1:
            incoming[b[0]].append(idx)
        reason = ""
        if len(a) != 1 or len(b) != 1 or a == b or not b[0].startswith("BOITE:"):
            reason = "UNIQUE_DIRECTED_ENDPOINTS_REQUIRED"
        else:
            endpoints[idx] = (a[0], b[0])
            line = row.geometry
            if not isinstance(line, LineString) or line.is_empty or not line.is_valid or not line.is_simple or line.length <= 0:
                reason = "VALID_SIMPLE_CABLE_REQUIRED"
            elif any(not isinstance(nodes[x].geometry, Point) for x in (a[0], b[0])) or not (
                Point(line.coords[0]).equals(nodes[a[0]].geometry) and Point(line.coords[-1]).equals(nodes[b[0]].geometry)
            ):
                reason = "EXACT_DEVICE_GEOMETRY_REQUIRED"
            elif _text(row.get("DELIVERY_STATUS")) != "CONFIRMED" or _text(row.get("SEMANTIC_STATUS")) != "SOURCE_CONFIRMED":
                reason = "SOURCE_DELIVERY_EVIDENCE_REQUIRED"
            elif not all(_evidence(row, field, strict=True) for field in ("ORIGINE", "EXTREMITE", "TYPE_CABLE")):
                reason = "STRICT_FIELD_EVIDENCE_REQUIRED"
            elif _text(row.get("TYPE_CABLE")) not in {"DISTRIBUTION", "TRANSPORT", "RACCORDEMENT"}:
                reason = "OPTICAL_CABLE_ROLE_REQUIRED"
            elif _text(row.get("TOPOLOGY_STATUS")) not in {"PARTIAL", "SNAPPED", "CONNECTED"}:
                reason = "UNSUPPORTED_TOPOLOGY_STATUS"
            elif key in suspect and not all(
                item.get("field") == "TOPOLOGY_STATUS" and item.get("value") == "PARTIAL"
                for item in suspect[key].evidence
            ):
                reason = "OTHER_CABLE_WARNING_REMAINS"
        valid[idx] = not reason
        reasons[idx] = reason

    def root_chain(index):
        chain, seen, current = [], set(), index
        while current not in seen:
            seen.add(current)
            if not valid.get(current):
                return None, [], reasons.get(current) or "INVALID_UPSTREAM_CABLE"
            a, b = endpoints[current]
            if len(incoming[b]) != 1:
                return None, [], "MULTIPLE_INCOMING_CABLES"
            chain.append(current)
            if a.startswith("SITE:"):
                if incoming[a]:
                    return None, [], "ROOT_HAS_INCOMING_CABLE"
                root = _text(nodes[a].get("CODE")) or _text(nodes[a].get("HANDLE"))
                for item in chain:
                    cable = layers["CABLE"].loc[item]
                    ref = _text(cable.get("REF_PM"))
                    device_ref = _text(nodes[endpoints[item][1]].get("REF_PM"))
                    if any(value and value != root for value in (ref, device_ref)):
                        return None, [], "ROOT_REFERENCE_CONFLICT"
                return root, chain, ""
            if len(incoming[a]) != 1:
                return None, [], "UNIQUE_UPSTREAM_PARENT_REQUIRED"
            current = incoming[a][0]
        return None, [], "DIRECTED_CYCLE"

    roots = {}
    cables = layers["CABLE"]
    cables["ACCESS_ORIGINAL_TOPOLOGY_STATUS"] = cables.get("TOPOLOGY_STATUS", "")
    cables["ACCESS_CABLE_TOPOLOGY_STATUS"] = cables.get("TOPOLOGY_STATUS", "")
    for idx, row in cables.iterrows():
        root, chain, reason = root_chain(idx)
        roots[idx] = root
        if reason:
            report["unresolved"].append({"layer": "CABLE", "code": _text(row.get("CODE")), "reason": reason})
        elif _text(row.get("TOPOLOGY_STATUS")) == "PARTIAL":
            cables.at[idx, "ACCESS_CABLE_TOPOLOGY_STATUS"] = "EXACT_ROOT_CHAIN_VERIFIED"
            code = _text(row.get("CODE"))
            report["qualified_cables"].append(code)
            report["checks"].append({"layer": "CABLE", "code": code, "root": root,
                "root_chain": [_text(cables.loc[i].get("CODE")) for i in chain],
                "geometry_sha256": hashlib.sha256(row.geometry.wkb).hexdigest()})
    statuses = effective["suspect_cable"]["status_values"]
    if "TOPOLOGY_STATUS" not in statuses:
        raise ValueError("RECHECK_TOPOLOGY_PROFILE_REQUIRED")
    statuses["ACCESS_CABLE_TOPOLOGY_STATUS"] = statuses.pop("TOPOLOGY_STATUS")

    original_config = profile["carrier"]
    carriers = layers["INFRASTRUCTURE"]
    projected = {
        "ACCESS_CARRIER_CLASS": "source_subtype_fields",
        "ACCESS_CARRIER_STATUS": "semantic_status_fields",
        "ACCESS_CARRIER_TOPOLOGY": "topology_status_fields",
    }
    for field, key in projected.items():
        carriers[field] = [_project_status(row, original_config[key]) for _, row in carriers.iterrows()]
        effective["carrier"][key] = [field]
    supports = defaultdict(list)
    for _, row in layers["PTECH"].iterrows():
        for alias in {_text(row.get("CODE")), _text(row.get("HANDLE"))} - {""}:
            supports[alias].append(row)
    crs = CRS.from_user_input(layers["CABLE"].crs)
    metric_crs = layers["CABLE"].estimate_utm_crs() if crs.is_geographic else crs
    if metric_crs is None or any(axis.unit_conversion_factor != 1 for axis in CRS(metric_crs).axis_info[:2]):
        raise ValueError("RECHECK_METRIC_CRS_REQUIRED")
    metric_cables, metric_carriers = cables.to_crs(metric_crs), carriers.to_crs(metric_crs)
    for idx, row in carriers.iterrows():
        if _text(row.get("SEMANTIC_STATUS")) != "DERIVED_FROM_CABLE":
            continue
        reason = ""
        refs = _refs(row.get("SOURCE_CABLE_HANDLE")) | _refs(row.get("SOURCE_CABLE_HANDLES"))
        matched = [i for i, cable in cables.iterrows() if refs.intersection(_refs(cable.get("SOURCE_CABLE_HANDLES")))]
        line = row.geometry
        original_topology = _project_status(row, original_config["topology_status_fields"])
        original_class = _project_status(row, original_config["source_subtype_fields"])
        original_semantic = _project_status(row, original_config["semantic_status_fields"])
        if original_semantic != "DERIVED_FROM_CABLE" or original_class or (
            original_topology and original_topology not in original_config["accepted_topology_statuses"]
        ):
            reason = "EXPLICIT_OR_CONFLICTING_CARRIER_EVIDENCE_REMAINS"
        elif _project_status(row, original_config["type_fields"]) != "AERIEN" or not _evidence(row, "TYPE"):
            reason = "EVIDENCED_AERIAL_MODE_REQUIRED"
        elif len(refs) != 1 or not matched or any(not roots.get(i) for i in matched) or len({roots[i] for i in matched}) != 1:
            reason = "SINGLE_SOURCE_TRACE_AND_ROOT_REQUIRED"
        elif not isinstance(line, LineString) or line.is_empty or not line.is_valid or not line.is_simple or line.length <= 0:
            reason = "VALID_SIMPLE_CARRIER_REQUIRED"
        elif any(not metric_cables.loc[i].geometry.difference(metric_carriers.loc[idx].geometry.buffer(NUMERIC_TRACE_TOLERANCE_M)).is_empty for i in matched):
            reason = "SOURCE_CABLE_NOT_COVERED_BY_TRACE"
        else:
            for field, coordinate in (("ORIGINE", line.coords[0]), ("EXTREMITE", line.coords[-1])):
                found = supports.get(_text(row.get(field)), [])
                if len(found) != 1 or _text(found[0].get("TOPOLOGY_STATUS")) != "ON_INFRASTRUCTURE" or not isinstance(found[0].geometry, Point) or found[0].geometry.is_empty or not found[0].geometry.is_valid or not found[0].geometry.equals(Point(coordinate)):
                    reason = "EXACT_EXPLICIT_SUPPORT_ENDPOINT_REQUIRED"
                    break
        if reason:
            report["unresolved"].append({"layer": "INFRASTRUCTURE", "code": _text(row.get("CODE")), "reason": reason})
            continue
        carriers.at[idx, "ACCESS_CARRIER_CLASS"] = "AUDITED_SOURCE_AERIAL_TRACE"
        carriers.at[idx, "ACCESS_CARRIER_STATUS"] = "DERIVED_TRACE_EVIDENCE_VERIFIED"
        carriers.at[idx, "ACCESS_CARRIER_TOPOLOGY"] = "EXACT_TRACE_ENDPOINTS_VERIFIED"
        code = _text(row.get("CODE"))
        report["qualified_carriers"].append(code)
        report["checks"].append({"layer": "INFRASTRUCTURE", "code": code,
            "source_handles": sorted(refs), "root": roots[matched[0]],
            "carried_cables": [_text(cables.loc[i].get("CODE")) for i in matched],
            "numeric_tolerance_m": NUMERIC_TRACE_TOLERANCE_M,
            "geometry_sha256": hashlib.sha256(line.wkb).hexdigest()})
    for key, value in (("allowed_source_subtypes", "AUDITED_SOURCE_AERIAL_TRACE"),
                       ("accepted_semantic_statuses", "DERIVED_TRACE_EVIDENCE_VERIFIED"),
                       ("accepted_topology_statuses", "EXACT_TRACE_ENDPOINTS_VERIFIED")):
        effective["carrier"][key] = [*effective["carrier"][key], value]
    report["qualified_cables"].sort()
    report["qualified_carriers"].sort()
    digest = hashlib.sha256(json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()
    report["proof_digest"] = digest
    for name in ("CABLE", "INFRASTRUCTURE"):
        layers[name]["ACCESS_RECHECK_PROOF_DIGEST"] = digest
        layers[name]["ACCESS_RECHECK_AUTHORITY"] = AUTHORITY
    effective["access_recheck"] = {"rule": RULE, "proof_digest": digest, "construction_grade": False}
    effective["rule_version"] += "+ACCESS-RECHECK.1"
    return replace(package, layers=layers), effective, report
