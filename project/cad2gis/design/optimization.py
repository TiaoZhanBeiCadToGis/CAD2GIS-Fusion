"""Conservative review candidates for cables with explicit suspect evidence.

The optimizer never fabricates a replacement geometry or labels a route
optimal when operator thresholds or a comparable supported route are absent.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from pyproj import CRS, Transformer
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform

from .constraints import evaluate_structural_constraints
from .crs_evidence import confirmed_output_crs
from .gap_analysis import design_profile_digest
from .gaps import (
    GapDecision,
    GapInventory,
    GapKind,
    gap_decision_context,
    normalize_gap_decisions,
)
from .input_package import DesignInputPackage
from .models import (
    CandidateKind,
    CandidateObject,
    ConstraintResult,
    ConstraintStatus,
    DesignMode,
    Scenario,
    SpatialStatus,
)
from .provenance import portable_manifest_reference


OPTIMIZATION_GENERATION_RULE = "CONSERVATIVE_CABLE_OPTIMIZATION_V1"


class OptimizationError(ValueError):
    """Selected facts cannot form a version-safe optimization scenario."""

    def __init__(self, code: str, message: str = "", **context: Any) -> None:
        self.code = code
        self.message = message or code
        self.context = dict(context)
        super().__init__(f"{code}: {self.message}")


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if value != value:
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _fact_id(layer: str, row: Mapping[str, Any]) -> str:
    identity = _text(row.get("CODE")) or _text(row.get("HANDLE"))
    if not identity:
        raise OptimizationError(
            "FACT_ID_MISSING", f"{layer} object has neither CODE nor HANDLE", layer=layer
        )
    return f"{layer}:{identity}"


def _cable_rows(package: DesignInputPackage) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for _, feature in package.layers["CABLE"].iterrows():
        row = feature.to_dict()
        object_id = _fact_id("CABLE", row)
        if object_id in result:
            raise OptimizationError(
                "FACT_ID_AMBIGUOUS", "cable identity is duplicated", object_id=object_id
            )
        result[object_id] = row
    return result


def _canonical_id(payload: Mapping[str, Any], prefix: str) -> str:
    encoded = json.dumps(
        dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return prefix + hashlib.sha256(encoded).hexdigest()[:20].upper()


def _metric_geometry(
    geometry: BaseGeometry | None,
    package: DesignInputPackage,
) -> tuple[BaseGeometry | None, str | None]:
    if geometry is None:
        return None, None
    source_crs = confirmed_output_crs(package)
    if source_crs is None:
        return None, None
    axes = source_crs.axis_info
    if source_crs.is_projected and axes and all(
        axis.unit_name.lower() in {"metre", "meter"}
        and math.isclose(float(axis.unit_conversion_factor), 1.0)
        for axis in axes[:2]
    ):
        epsg = source_crs.to_epsg()
        return geometry, f"EPSG:{epsg}" if epsg else source_crs.to_string()
    center = geometry.centroid
    try:
        longitude, latitude = Transformer.from_crs(
            source_crs, CRS.from_epsg(4326), always_xy=True
        ).transform(center.x, center.y)
    except Exception:
        return None, None
    if not (-180.0 <= longitude <= 180.0 and -80.0 <= latitude <= 84.0):
        return None, None
    zone = min(60, max(1, int((longitude + 180.0) // 6.0) + 1))
    epsg = (32600 if latitude >= 0 else 32700) + zone
    transformer = Transformer.from_crs(source_crs, CRS.from_epsg(epsg), always_xy=True)
    return transform(transformer.transform, geometry), f"EPSG:{epsg}"


def _detour_constraint(
    candidate_id: str,
    geometry: BaseGeometry | None,
    package: DesignInputPackage,
    profile: Mapping[str, Any],
) -> ConstraintResult:
    optimization = profile.get("optimization")
    threshold = (
        optimization.get("detour_ratio_threshold")
        if isinstance(optimization, Mapping) else None
    )
    metric_geometry, working_crs = _metric_geometry(geometry, package)
    observed_length = (
        None if metric_geometry is None else float(metric_geometry.length)
    )
    if threshold is None:
        return ConstraintResult(
            rule_id="DETOUR_THRESHOLD_EVIDENCE",
            status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=True,
            message="No drawing-scoped detour ratio threshold was supplied.",
            candidate_ids=[candidate_id],
            details={
                "missing_input": "PROFILE_DETOUR_RATIO_THRESHOLD",
                "observed_length_m": observed_length,
            },
        )
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(float(threshold)) or float(threshold) <= 0:
        raise OptimizationError(
            "OPTIMIZATION_PROFILE_INVALID",
            "detour_ratio_threshold must be a positive finite number or null",
        )
    return ConstraintResult(
        rule_id="DETOUR_THRESHOLD_EVIDENCE",
        status=ConstraintStatus.UNVERIFIABLE,
        hard_constraint=True,
        message="A comparable profile-authorized alternative route is not available.",
        candidate_ids=[candidate_id],
        details={
            "threshold": float(threshold),
            "observed_length_m": observed_length,
            "working_crs": working_crs,
            "missing_input": "COMPARABLE_SUPPORTED_ROUTE",
        },
    )


def _pass(
    rule_id: str, candidate_id: str, message: str, details: Mapping[str, Any]
) -> ConstraintResult:
    return ConstraintResult(
        rule_id=rule_id,
        status=ConstraintStatus.PASS,
        hard_constraint=True,
        message=message,
        candidate_ids=[candidate_id],
        details=dict(details),
    )


def _unverifiable(
    rule_id: str, candidate_id: str, message: str, missing_input: str
) -> ConstraintResult:
    return ConstraintResult(
        rule_id=rule_id,
        status=ConstraintStatus.UNVERIFIABLE,
        hard_constraint=True,
        message=message,
        candidate_ids=[candidate_id],
        details={"missing_input": missing_input},
    )


def generate_optimization_scenario(
    package: DesignInputPackage,
    inventory: GapInventory,
    selected_gap_ids: Sequence[str],
    profile: Mapping[str, Any],
    *,
    gap_decisions: Mapping[str, GapDecision | Mapping[str, Any]] | None = None,
    ai_context: Mapping[str, Any] | None = None,
) -> Scenario:
    """Create non-publishing review records for selected suspect cables."""

    if not isinstance(package, DesignInputPackage):
        raise TypeError("package must be a DesignInputPackage")
    if not isinstance(inventory, GapInventory):
        raise TypeError("inventory must be a GapInventory")
    if package.manifest.conversion_run_id != inventory.input_version:
        raise OptimizationError(
            "INPUT_VERSION_MISMATCH", "gap inventory does not belong to the input package"
        )
    if not isinstance(profile, Mapping):
        raise TypeError("profile must be a mapping")
    if _text(profile.get("rule_version")) != inventory.rule_version:
        raise OptimizationError(
            "RULE_VERSION_MISMATCH", "profile does not match the gap inventory"
        )
    try:
        profile_digest = design_profile_digest(profile)
    except (TypeError, ValueError) as exc:
        raise OptimizationError("OPTIMIZATION_PROFILE_INVALID", str(exc)) from exc
    if not inventory.profile_digest or profile_digest != inventory.profile_digest:
        raise OptimizationError(
            "PROFILE_DIGEST_MISMATCH",
            "normalized profile content does not match the gap inventory",
        )
    try:
        decisions = normalize_gap_decisions(inventory, gap_decisions)
        decision_records, decision_digest, decision_revision = gap_decision_context(
            decisions
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise OptimizationError("GAP_DECISIONS_INVALID", str(exc)) from exc
    selected = inventory.select(selected_gap_ids, kind=GapKind.SUSPECT_CABLE)
    scenario_identity = {
            "input_version": inventory.input_version,
            "rule_version": inventory.rule_version,
            "profile": inventory.profile,
            "profile_digest": profile_digest,
            "inventory_business_digest": inventory.business_digest,
            "selected_gap_ids": [gap.gap_id for gap in selected],
            "gap_decision_digest": decision_digest,
            "generation_rule": OPTIMIZATION_GENERATION_RULE,
        }
    if ai_context is not None:
        scenario_identity["ai_context"] = dict(ai_context)
    scenario_id = _canonical_id(scenario_identity, "SCN-OPT-")
    cables = _cable_rows(package)
    candidates: list[CandidateObject] = []
    for gap in selected:
        cable_ids = [item for item in gap.object_ids if item.startswith("CABLE:")]
        if len(cable_ids) != 1 or cable_ids[0] not in cables:
            raise OptimizationError(
                "SUSPECT_CABLE_GAP_INVALID",
                "suspect cable gap must bind one existing CABLE",
                gap_id=gap.gap_id,
            )
        cable_id = cable_ids[0]
        source_geometry = cables[cable_id].get("geometry")
        if source_geometry is not None and not isinstance(source_geometry, BaseGeometry):
            raise OptimizationError(
                "SOURCE_GEOMETRY_INVALID", "source cable geometry is not a Shapely geometry"
            )
        geometry_issue = _text(gap.metrics.get("geometry_issue"))
        correction_review = bool(geometry_issue)
        proposed_geometry = None if correction_review else source_geometry
        candidate_id = _canonical_id(
            {
                "scenario_id": scenario_id,
                "gap_id": gap.gap_id,
                "cable_id": cable_id,
                "source_geometry_wkb": (
                    None if source_geometry is None else source_geometry.wkb_hex
                ),
            },
            "CAND-OPT-",
        )
        constraints = [
            _pass(
                "SOURCE_CABLE_EXISTS",
                candidate_id,
                "Candidate is pinned to one existing source cable.",
                {"source_object_id": cable_id, "source_gap_id": gap.gap_id},
            )
        ]
        if correction_review:
            constraints.append(_unverifiable(
                "REPLACEMENT_GEOMETRY_EVIDENCE",
                candidate_id,
                "Invalid source geometry requires a human-supplied correction geometry.",
                "HUMAN_CORRECTION_GEOMETRY",
            ))
        else:
            constraints.extend([
                _pass(
                    "NO_AUTOMATIC_GEOMETRY_CHANGE",
                    candidate_id,
                    "Input qualification preserves the source cable geometry exactly.",
                    {"geometry_wkb": None if source_geometry is None else source_geometry.wkb_hex},
                ),
                _detour_constraint(candidate_id, source_geometry, package, profile),
            ])
        candidates.append(CandidateObject(
            scenario_id=scenario_id,
            candidate_id=candidate_id,
            candidate_kind=CandidateKind.CORRECTION_CANDIDATE,
            feature_type="CABLE",
            source_objects=sorted({
                cable_id,
                *(() if ai_context is None else tuple(ai_context.get("source_refs") or ())),
            }),
            generation_rule=OPTIMIZATION_GENERATION_RULE,
            design_reason=(
                "Source cable has explicit suspect evidence; this record exposes the evidence "
                "for review and does not assert an automatic replacement."
            ),
            input_version=inventory.input_version,
            rule_version=inventory.rule_version,
            confidence=0.0,
            review_required=True,
            constraint_results=constraints,
            original_geometry=source_geometry,
            proposed_geometry=proposed_geometry,
            code=None,
            attributes={
                "review_target": cable_id,
                **({} if ai_context is None else {
                    "AI_INTENT_ID": ai_context["intent_id"],
                    "AI_RUN_ID": ai_context["run_id"],
                    "ROUTE_POLICY": ai_context["route_policy"],
                    "STANDARD_REFS": list(ai_context["standard_refs"]),
                    "EVIDENCE_REFS": list(ai_context["evidence_refs"]),
                    "ACTUAL_MODEL_INFERENCE": bool(ai_context["actual_model_inference"]),
                    "MODEL_DIGEST": ai_context["model_digest"],
                    "KNOWLEDGE_INDEX_DIGEST": ai_context["knowledge_index_digest"],
                }),
            },
            extensions={
                "source_gap_id": gap.gap_id,
                "target_source_object": cable_id,
                "purpose": (
                    "TOPOLOGY_CORRECTION_REVIEW"
                    if correction_review else "INPUT_QUALIFICATION"
                ),
                "replacement_geometry_status": (
                    "REQUIRES_HUMAN_INPUT" if correction_review else "NOT_PROPOSED"
                ),
                "confidence_status": "NOT_CALIBRATED",
                "publication_status": "NOT_PUBLISHED",
                "observed_gap_metrics": dict(gap.metrics),
            },
        ))

    scenario = Scenario(
        scenario_id=scenario_id,
        mode=DesignMode.UPGRADE_OPTIMIZATION,
        spatial_status=inventory.spatial_status,
        input_version=inventory.input_version,
        rule_version=inventory.rule_version,
        input_manifest_ref=portable_manifest_reference(package.manifest.path),
        profile=inventory.profile,
        candidate_objects=candidates,
        candidate_relations=[],
        metadata={
            "generation_rule": OPTIMIZATION_GENERATION_RULE,
            "selected_gap_ids": [gap.gap_id for gap in selected],
            "candidate_count": len(candidates),
            "standards": list(profile.get("standards") or []),
            "automatic_replacement_count": 0,
            "source_gpkg_sha256": inventory.source_gpkg_sha256,
            "inventory_business_digest": inventory.business_digest,
            "profile_digest": profile_digest,
            "gap_decision_snapshot": decision_records,
            "gap_decision_digest": decision_digest,
            "gap_decision_revision": decision_revision,
            **({} if ai_context is None else {"ai_context": dict(ai_context)}),
        },
    )
    known_ids = {
        _fact_id(layer, feature.to_dict())
        for layer, frame in package.layers.items()
        for _, feature in frame.iterrows()
    }
    structural = evaluate_structural_constraints(
        scenario,
        known_object_ids=known_ids,
        metric_outputs_requested=inventory.spatial_status is SpatialStatus.GEOREFERENCED,
    )
    for candidate in candidates:
        candidate.constraint_results.extend(
            item for item in structural if candidate.candidate_id in item.candidate_ids
        )
    scenario.metadata["scenario_constraints"] = [
        item.to_record() for item in structural if not item.candidate_ids
    ]
    return scenario


__all__ = [
    "OPTIMIZATION_GENERATION_RULE",
    "OptimizationError",
    "generate_optimization_scenario",
]
