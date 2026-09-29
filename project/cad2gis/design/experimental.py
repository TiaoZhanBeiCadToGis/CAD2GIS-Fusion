"""Evidence-labelled, non-publishable customer-drop design suggestions.

This module never changes converted business layers. A proposed line is a
design question, not a source cable or an assertion that a premise is offline.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from shapely.geometry import LineString, Point

from .gap_analysis import design_profile_digest
from .gaps import GapInventory
from .input_package import DesignInputPackage
from .models import (
    CandidateKind,
    CandidateObject,
    ConstraintResult,
    ConstraintStatus,
    DesignMode,
    Scenario,
)
from .network_graph import EvidenceNetworkGraph, NetworkGraphError
from .provenance import portable_manifest_reference


EXPERIMENTAL_COMPLETION_RULE = "EXPERIMENTAL_CUSTOMER_DROP_V2"


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if value != value:
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _identity(layer: str, row: Mapping[str, Any]) -> str | None:
    value = _text(row.get("CODE")) or _text(row.get("HANDLE"))
    return f"{layer}:{value}" if value else None


def _point(value: Any) -> Point | None:
    if not isinstance(value, Point) or value.is_empty:
        return None
    if not (math.isfinite(value.x) and math.isfinite(value.y)):
        return None
    return value


def _digest(prefix: str, payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return prefix + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:24].upper()


def _explicit_drop_exists(
    cable_rows: list[dict[str, Any]],
    premise: Mapping[str, Any],
    endpoint: Mapping[str, Any],
    profile: Mapping[str, Any],
) -> bool:
    config = profile["drop_connection"]
    drop_types = {_text(item).upper() for item in config["drop_cable_types"]}
    premise_aliases = {_text(premise.get(name)) for name in ("CODE", "HANDLE")}
    endpoint_aliases = {_text(endpoint.get(name)) for name in ("CODE", "HANDLE")}
    premise_aliases.discard("")
    endpoint_aliases.discard("")
    for cable in cable_rows:
        if _text(cable.get(config["cable_type_field"])).upper() not in drop_types:
            continue
        ends = {_text(cable.get(field)) for field in config["endpoint_fields"]}
        if ends & premise_aliases and ends & endpoint_aliases:
            return True
    return False


def build_experimental_completion_scenario(
    package: DesignInputPackage,
    inventory: GapInventory,
    profile: Mapping[str, Any],
) -> Scenario:
    """Propose provenance-bound lines without relaxing formal review gates."""

    if not isinstance(package, DesignInputPackage) or not isinstance(inventory, GapInventory):
        raise TypeError("package and inventory must be frozen design inputs")
    if inventory.input_version != package.manifest.conversion_run_id:
        raise ValueError("inventory and design input versions differ")
    if _text(profile.get("rule_version")) != inventory.rule_version:
        raise ValueError("profile and inventory rule versions differ")
    if inventory.profile_digest != design_profile_digest(profile):
        raise ValueError("profile digest does not match the frozen inventory")

    source_sha = inventory.source_gpkg_sha256
    scenario_id = _digest("SCN-EXP-", {
        "input_version": inventory.input_version,
        "business_digest": inventory.business_digest,
        "source_gpkg_sha256": source_sha,
        "profile_digest": inventory.profile_digest,
        "generation_rule": EXPERIMENTAL_COMPLETION_RULE,
    })
    boites: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for _, item in package.layers["BOITE"].iterrows():
        row = item.to_dict()
        if _text(row.get("CODE")):
            boites[_text(row["CODE"])].append(row)
    sites = [item.to_dict() for _, item in package.layers["SITE"].iterrows()]
    cables = [item.to_dict() for _, item in package.layers["CABLE"].iterrows()]
    candidates: list[CandidateObject] = []
    blocked: list[dict[str, Any]] = []
    graph: EvidenceNetworkGraph | None = None
    graph_checked = False

    premises = sorted(
        (item.to_dict() for _, item in package.layers["IMB"].iterrows()),
        key=lambda row: _identity("IMB", row) or "",
    )
    for premise in premises:
        premise_id = _identity("IMB", premise)
        if premise_id is None:
            blocked.append({"premise": None, "reason": "MISSING_SOURCE_ID"})
            continue
        premise_point = _point(premise.get("geometry"))
        if premise_point is None:
            blocked.append({"premise": premise_id, "reason": "INVALID_GEOMETRY"})
            continue

        service_code = _text(premise.get("BPE_CODE"))
        matches = boites.get(service_code, []) if service_code else []
        if len(matches) == 1:
            endpoint_kind, endpoint, endpoint_basis = "BOITE", matches[0], "SOURCE_BPE_CODE"
        elif len(matches) > 1:
            blocked.append({"premise": premise_id, "reason": "AMBIGUOUS_ENDPOINT"})
            continue
        elif not package.layers["BOITE"].empty and service_code:
            blocked.append({"premise": premise_id, "reason": "MISSING_SERVICE_BOITE"})
            continue
        elif len(sites) == 1 and package.layers["BOITE"].empty:
            endpoint_kind, endpoint, endpoint_basis = "SITE", sites[0], "UNIQUE_SITE_CONCEPT"
        else:
            blocked.append({
                "premise": premise_id,
                "reason": "AMBIGUOUS_ENDPOINT" if len(sites) > 1 else "MISSING_ENDPOINT",
            })
            continue

        endpoint_id = _identity(endpoint_kind, endpoint)
        endpoint_point = _point(endpoint.get("geometry"))
        if endpoint_id is None or endpoint_point is None:
            blocked.append({"premise": premise_id, "reason": "INVALID_ENDPOINT"})
            continue
        if _explicit_drop_exists(cables, premise, endpoint, profile):
            continue
        straight = LineString([
            (endpoint_point.x, endpoint_point.y),
            (premise_point.x, premise_point.y),
        ])
        if straight.is_empty or not straight.is_valid or straight.length <= 0:
            blocked.append({"premise": premise_id, "reason": "INVALID_GEOMETRY"})
            continue

        geometry = straight
        route_basis = "GEOMETRY_ONLY"
        segment_sources: list[dict[str, Any]] = []
        source_objects = {premise_id, endpoint_id}
        risk_flags = {"CAPACITY_UNVERIFIED", "CONSTRUCTION_UNVERIFIED"}
        if endpoint_kind == "BOITE":
            if not graph_checked:
                graph_checked = True
                try:
                    graph = EvidenceNetworkGraph.from_input(package, profile)
                except (NetworkGraphError, ValueError):
                    graph = None
            if graph is not None:
                route = graph.shortest_supported_route(endpoint_id, premise_id)
                if route.geometry is not None and not route.blocking_inputs:
                    geometry = route.geometry
                    segment_sources = [dict(item) for item in route.segment_sources]
                    has_carrier = any(item["segment_kind"] == "EXISTING_CARRIER" for item in segment_sources)
                    proposed_span = any(
                        item["segment_kind"] == "PROPOSED_PREMISE_SPAN" and item["length_m"] > 0
                        for item in segment_sources
                    )
                    route_basis = (
                        "SUPPORTED_CARRIER_PLUS_PROPOSED_SPAN" if has_carrier and proposed_span
                        else "SUPPORTED_CARRIER" if has_carrier else "GEOMETRY_ONLY"
                    )
                    if proposed_span:
                        risk_flags.add("CARRIER_UNVERIFIED")
                    source_objects.update(route.source_object_ids)
        if route_basis == "GEOMETRY_ONLY":
            risk_flags.add("CARRIER_UNVERIFIED")
        if endpoint_kind == "SITE":
            risk_flags.add("SITE_DIRECT_CONCEPT")
        accepted_service = {
            _text(item).upper()
            for item in profile["drop_connection"]["accepted_service_statuses"]
        }
        status = _text(premise.get("BPE_CODE_STATUS") or premise.get("SERVICE_RELATION_STATUS"))
        if endpoint_kind == "BOITE" and status.upper() not in accepted_service:
            risk_flags.add("SERVICE_RELATION_UNVERIFIED")

        candidate_id = _digest("CAND-EXP-", {
            "scenario_id": scenario_id,
            "premise": premise_id,
            "endpoint": endpoint_id,
            "geometry_wkb": geometry.wkb_hex,
        })
        candidates.append(CandidateObject(
            scenario_id=scenario_id,
            candidate_id=candidate_id,
            candidate_kind=CandidateKind.DESIGN_CANDIDATE,
            feature_type="CABLE",
            source_objects=sorted(source_objects),
            generation_rule=EXPERIMENTAL_COMPLETION_RULE,
            design_reason="No explicit drawn customer drop; this is a design proposal, not a disconnection finding.",
            input_version=inventory.input_version,
            rule_version=inventory.rule_version,
            confidence=0.0,
            proposed_geometry=geometry,
            code=None,
            attributes={"premise": premise_id, "proposed_endpoint": endpoint_id},
            extensions={
                "experimental": True,
                "publication_status": "NOT_ENGINEERING_APPROVED",
                "endpoint_basis": endpoint_basis,
                "route_basis": route_basis,
                "segment_sources": segment_sources,
                "risk_flags": sorted(risk_flags),
                "source_gpkg_sha256": source_sha,
            },
            constraint_results=[ConstraintResult(
                rule_id="EXPERIMENTAL_ENGINEERING_APPROVAL",
                status=ConstraintStatus.UNVERIFIABLE,
                hard_constraint=True,
                message="Experimental geometry requires separate engineering approval before formal delivery.",
                candidate_ids=[candidate_id],
            )],
        ))

    return Scenario(
        scenario_id=scenario_id,
        mode=DesignMode.COMPLETION,
        spatial_status=inventory.spatial_status,
        input_version=inventory.input_version,
        rule_version=inventory.rule_version,
        input_manifest_ref=portable_manifest_reference(package.manifest.path),
        profile=inventory.profile,
        candidate_objects=candidates,
        candidate_relations=[],
        metadata={
            "experimental": True,
            "generation_rule": EXPERIMENTAL_COMPLETION_RULE,
            "source_gpkg_sha256": source_sha,
            "inventory_business_digest": inventory.business_digest,
            "profile_digest": inventory.profile_digest,
            "blocked_premises": blocked,
            "candidate_count": len(candidates),
        },
    )


__all__ = ["EXPERIMENTAL_COMPLETION_RULE", "build_experimental_completion_scenario"]
