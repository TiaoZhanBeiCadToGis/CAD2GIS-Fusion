"""Select telecom service-relation resolvers from source evidence contracts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Dict, List, Optional, Sequence

from .building_service_resolver import derive_building_service_imbs
from .homepass_service_resolver import derive_homepass_service_imbs
from .models import CADPrimitive, GISFeature
from .network_postprocessor import BUSINESS_LAYER_BY_CODE, physical_annotations


SERVICE_STRATEGIES = {
    "terminal_pbo_building",
    "homepass_fat_area",
    "hybrid",
    "conservative",
}

_BUILDING_LABEL_RE = re.compile(r"^\s*Imm\s*0*\d{1,4}\s*$", re.I)


def resolve_pipeline_capabilities(settings: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Resolve drawing capabilities without consulting a country/profile name."""
    config = dict(settings or {})
    return {
        "derive_immeubles_from_text": bool(
            config.get("derive_immeubles_from_text", False)
        ),
        "collapse_retraced_network_routes": bool(
            config.get("collapse_retraced_network_routes", False)
        ),
        "require_fat_ptech_colocation": bool(
            config.get("require_fat_ptech_colocation", False)
        ),
        "fat_ptech_distance": float(config.get("fat_ptech_distance", 15.0)),
        "emit_ptech_review_candidates": bool(
            config.get("emit_ptech_review_candidates", True)
        ),
    }


def _key(value: Any) -> str:
    return str(value or "").strip().casefold()


def detect_service_strategy(
    features: Sequence[GISFeature],
    annotations: Sequence[CADPrimitive],
    primitives: Sequence[CADPrimitive],
    *,
    configured: str = "auto",
    homepass_layers: Sequence[str] = ("Home Number",),
    fat_area_layers: Sequence[str] = ("FAT AREA FDT 1",),
    fat_boite_types: Sequence[str] = ("FAT",),
    building_boundary_layers: Sequence[str] = ("outline",),
    building_boite_types: Sequence[str] = ("PBO",),
) -> Dict[str, Any]:
    """Return a strategy decision based on complete structural evidence."""

    normalized_configured = _key(configured or "auto")
    if normalized_configured != "auto" and normalized_configured not in SERVICE_STRATEGIES:
        raise ValueError(
            f"Unsupported service resolution strategy: {configured}"
        )

    homepass_layer_keys = {_key(value) for value in homepass_layers}
    fat_area_layer_keys = {_key(value) for value in fat_area_layers}
    building_layer_keys = {_key(value) for value in building_boundary_layers}
    fat_types = {str(value).strip().upper() for value in fat_boite_types}
    building_types = {str(value).strip().upper() for value in building_boite_types}
    physical = physical_annotations(annotations)

    evidence = {
        "homepass_annotations": sum(
            _key(annotation.layer) in homepass_layer_keys
            and bool(str(annotation.text_content or "").strip())
            for annotation in annotations
        ),
        "fat_area_primitives": sum(
            _key(primitive.layer) in fat_area_layer_keys
            and primitive.geometry is not None
            and not primitive.geometry.is_empty
            for primitive in primitives
        ),
        "fat_boites": sum(
            BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code)) == "BOITE"
            and str((feature.fixed_props or {}).get("TYPE") or "").strip().upper()
            in fat_types
            for feature in features
        ),
        "building_labels": sum(
            bool(_BUILDING_LABEL_RE.match(str(annotation.text_content or "")))
            for annotation in physical
        ),
        "building_boundary_primitives": sum(
            _key(primitive.layer) in building_layer_keys
            and primitive.geometry is not None
            and not primitive.geometry.is_empty
            and primitive.geometry.geom_type in {"LineString", "MultiLineString", "Polygon"}
            for primitive in primitives
        ),
        "service_pbos": sum(
            BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code)) == "BOITE"
            and str((feature.fixed_props or {}).get("TYPE") or "").strip().upper()
            in building_types
            for feature in features
        ),
    }
    homepass_ready = all(
        evidence[key] > 0
        for key in ("homepass_annotations", "fat_area_primitives", "fat_boites")
    )
    building_ready = all(
        evidence[key] > 0
        for key in (
            "building_labels",
            "building_boundary_primitives",
            "service_pbos",
        )
    )

    if normalized_configured != "auto":
        return {
            "selected": normalized_configured,
            "configured": normalized_configured,
            "selection_source": "EXPLICIT_CONFIGURATION",
            "reason": "EXPLICIT_SERVICE_RESOLUTION_STRATEGY",
            "evidence": evidence,
        }
    if homepass_ready and building_ready:
        selected = "hybrid"
        reason = "BOTH_SERVICE_EVIDENCE_CONTRACTS_COMPLETE"
    elif homepass_ready:
        selected = "homepass_fat_area"
        reason = "HOMEPASS_FAT_AREA_EVIDENCE_CONTRACT_COMPLETE"
    elif building_ready:
        selected = "terminal_pbo_building"
        reason = "TERMINAL_PBO_BUILDING_EVIDENCE_CONTRACT_COMPLETE"
    else:
        selected = "conservative"
        reason = "NO_COMPLETE_SERVICE_EVIDENCE_CONTRACT"
    return {
        "selected": selected,
        "configured": "auto",
        "selection_source": "STRUCTURAL_EVIDENCE",
        "reason": reason,
        "evidence": evidence,
    }


def compare_service_execution(decision, plan, *, enforced=False):
    """Check what actually ran against the plan used to execute it.

    A legacy requested strategy may safely be refused by capability evidence.
    It is recorded separately and must not be mistaken for executed work.
    """
    actual = str(decision.get("executed_selected") or decision.get("selected") or "")
    planned = plan.service_strategy
    return {"actual": actual, "planned": planned, "match": actual == planned,
            "enforced": bool(enforced), "legacy_requested": decision.get("legacy_selected")}


def resolve_service_relationships(
    features: List[GISFeature],
    annotations: Sequence[CADPrimitive],
    primitives: Sequence[CADPrimitive],
    source_file: str,
    source_crs: Optional[int],
    *,
    review_features: Optional[List[GISFeature]] = None,
    settings: Optional[Mapping[str, Any]] = None,
    network_root_geometry: Any = None,
    building_primitives: Optional[Sequence[CADPrimitive]] = None,
    strategy_plan: Any = None,
) -> Dict[str, Any]:
    """Select and run service resolvers while preserving audit statistics.

    Homepass areas use source-ordered primitives, while polygonized building
    faces use the preprocessed primitive stream when the caller provides it.
    """

    config = dict(settings or {})
    homepass_layers = config.get("homepass_annotation_layers") or ["Home Number"]
    fat_area_layers = config.get("homepass_area_layers") or ["FAT AREA FDT 1"]
    fat_types = config.get("homepass_service_boite_types") or ["FAT"]
    building_layers = config.get("building_boundary_layers") or [
        str(config.get("building_boundary_layer") or "outline")
    ]
    building_types = config.get("building_service_boite_types") or ["PBO"]
    planned_strategy = (
        str(getattr(strategy_plan, "service_strategy", "") or "")
        if strategy_plan is not None else ""
    )
    if planned_strategy and planned_strategy not in SERVICE_STRATEGIES:
        raise ValueError(f"Unsupported planned service strategy: {planned_strategy}")
    legacy_decision = detect_service_strategy(
        features,
        annotations,
        primitives,
        configured=str(config.get("service_resolution_strategy") or "auto"),
        homepass_layers=homepass_layers,
        fat_area_layers=fat_area_layers,
        fat_boite_types=fat_types,
        building_boundary_layers=building_layers,
        building_boite_types=building_types,
    )
    if planned_strategy:
        decision = detect_service_strategy(
            features,
            annotations,
            primitives,
            configured=planned_strategy,
            homepass_layers=homepass_layers,
            fat_area_layers=fat_area_layers,
            fat_boite_types=fat_types,
            building_boundary_layers=building_layers,
            building_boite_types=building_types,
        )
        decision["selection_source"] = "CAPABILITY_PLAN"
        decision["reason"] = "CAPABILITY_DEPENDENCY_PLAN"
    else:
        decision = legacy_decision
    decision["legacy_selected"] = legacy_decision["selected"]
    decision["executed_selected"] = decision["selected"]
    selected = decision["selected"]
    reviews = review_features if review_features is not None else []
    review_before = len(reviews)
    imb_before = sum(
        BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code)) == "IMB"
        for feature in features
    )
    homepass_stats: Dict[str, Any] = {
        "matched_homepasses": 0,
        "service_areas": 0,
        "service_boites": 0,
        "added": 0,
        "review": 0,
        "status": "not_selected",
    }
    building_stats: Dict[str, Any] = {
        "matched_labels": 0,
        "building_faces": 0,
        "added": 0,
        "review": 0,
        "status": "not_selected",
    }

    if selected in {"homepass_fat_area", "hybrid"}:
        homepass_stats = derive_homepass_service_imbs(
            features,
            annotations,
            primitives,
            source_file,
            source_crs,
            review_features=reviews,
            homepass_layers=homepass_layers,
            area_layers=fat_area_layers,
            service_boite_types=fat_types,
            area_boite_tolerance=float(
                config.get("homepass_area_boite_tolerance", 8.0)
            ),
            allow_ordered_open_area_closure=bool(
                config.get("homepass_allow_ordered_open_area_closure", False)
            ),
            code_prefix=str(config.get("homepass_code_prefix") or ""),
            require_service_plan_extent=bool(config.get("homepass_require_service_plan_extent", False)),
        )
        homepass_stats.setdefault("status", "resolved")

    if selected in {"terminal_pbo_building", "hybrid"}:
        building_stats = derive_building_service_imbs(
            features,
            annotations,
            primitives if building_primitives is None else building_primitives,
            source_file,
            source_crs,
            review_features=reviews,
            boundary_layers=[str(value) for value in building_layers],
            boundary_precision_grid=float(
                config.get("building_boundary_precision_grid", 0.6)
            ),
            boite_route_tolerance=float(
                config.get("building_boite_route_tolerance", 0.25)
            ),
            terminal_margin=float(config.get("building_terminal_margin", 0.5)),
            service_boite_types=building_types,
            network_root_geometry=network_root_geometry,
            root_connection_tolerance=float(
                config.get("building_root_connection_tolerance", 0.75)
            ),
            label_boundary_tolerance=float(
                config.get("building_label_boundary_tolerance", 0.6)
            ),
            human_verified_assignments=(
                config.get("building_human_verified_assignments") or {}
            ),
        )
        building_stats.setdefault("status", "resolved")

    # Hybrid drawings may repeat a single source premise in two annotation
    # dialects.  A source HANDLE is immutable evidence, so only the first IMB
    # for that same HANDLE is retained; unrelated source objects are untouched.
    seen_source_handles: set[str] = set()
    deduplicated: List[GISFeature] = []
    removed_duplicates = 0
    for feature in features:
        if BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code)) != "IMB":
            deduplicated.append(feature)
            continue
        source_handle = str((feature.fixed_props or {}).get("SOURCE_HANDLE") or "")
        if source_handle and source_handle in seen_source_handles:
            removed_duplicates += 1
            continue
        if source_handle:
            seen_source_handles.add(source_handle)
        deduplicated.append(feature)
    features[:] = deduplicated

    imb_after = sum(
        BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code)) == "IMB"
        for feature in features
    )
    return {
        "selected": selected,
        "strategy": decision,
        "homepass": homepass_stats,
        "building": building_stats,
        "added": max(0, imb_after - imb_before),
        "review": len(reviews) - review_before,
        "deduplicated_imbs": removed_duplicates,
    }
