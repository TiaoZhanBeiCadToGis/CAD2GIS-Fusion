# -*- coding: utf-8 -*-
"""Object-level geometry, spatial-relation and topology candidate inference.

The engine is deliberately candidate-first.  It never changes a standard code
unless a future, versioned profile marks a rule as verified and promotion is
explicitly enabled.  This prevents an unlabelled decrease in UNCLASSIFIED from
being reported as an accuracy improvement.

Spatial indexing follows the Shapely 2.1 STRtree API:
https://shapely.readthedocs.io/en/latest/strtree.html
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from shapely.geometry import Point
from shapely.strtree import STRtree

from .models import CADPrimitive, Evidence, GISFeature, SemanticResult


UNCLASSIFIED_CODES = {"", "4101000", "4202012"}
POINT_DEVICE_CODES = {"4102011", "4103011", "4104011", "4105011"}
CABLE_ENDPOINT_CODES = {"4102011", "4103011", "4105011"}
TECHNICAL_POINT_CODE = "4104011"
CABLE_CODE = "4203011"
DUCT_CODE = "4204011"

PROFILE_PATTERNS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "indonesia": {
        "cable_layers": (
            r"\bSERVICE\s+CORE\b",
            r"\bEXPANSION\s+CORES?\b",
            r"\bFO\s*\d+\s*CORE\b",
            r"\bSLING\s+WIRE\b",
        ),
    },
    "morocco": {
        "cable_layers": (
            r"\bMICRO\s+CABLE\b",
            r"\bLOOSE\s+CABLE\b",
        ),
    },
    "generic": {"cable_layers": ()},
}


@dataclass(frozen=True)
class InferenceCandidate:
    route: str
    code: str
    feature_type: str
    score: float
    reason: str
    supporting_object_ids: Tuple[str, ...] = ()
    conflicting_object_ids: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["score"] = round(float(self.score), 4)
        data["supporting_object_ids"] = list(self.supporting_object_ids)
        data["conflicting_object_ids"] = list(self.conflicting_object_ids)
        return data


def detect_profile(primitives: Iterable[CADPrimitive], configured: str = "auto") -> str:
    if configured and configured.lower() != "auto":
        return configured.lower()
    # Layer inventory is cheap compared with geometry parsing; sampling the first
    # N entities is order-dependent and missed Indonesia layers in real drawings.
    sample = " ".join((p.layer or "") for p in primitives if p.layer)
    upper = sample.upper()
    if any(token in upper for token in ("FDT STRUCTURE", "SERVICE CORE", "EXPANSION CORE")):
        return "indonesia"
    if any(token in upper for token in ("MICRO CABLE", "SLIMBOX", "BOEDER")):
        return "morocco"
    return "generic"


def _line_endpoints(geom: Any) -> Optional[Tuple[Point, Point]]:
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type == "LineString":
        coords = list(geom.coords)
    elif geom.geom_type == "MultiLineString":
        parts = list(geom.geoms)
        if not parts:
            return None
        coords = list(parts[0].coords) + list(parts[-1].coords)
    else:
        return None
    if len(coords) < 2:
        return None
    return Point(coords[0]), Point(coords[-1])


def _semantic_is_unresolved(result: SemanticResult) -> bool:
    return result.standard_code in UNCLASSIFIED_CODES or result.review_required


class ContextInferenceEngine:
    """Generate A/B/C candidates after initial mapping and topology."""

    def __init__(self, config):
        self.config = config
        settings = config.get("auto_rate") or {}
        self.settings = settings if isinstance(settings, dict) else {}

    def run(
        self,
        primitives: List[CADPrimitive],
        results: List[SemanticResult],
        features: List[GISFeature],
    ) -> Dict[str, Any]:
        profile = detect_profile(
            primitives, str(self.config.get("auto_rate_profile", "auto"))
        )
        by_prim = {p.handle: p for p in primitives}
        by_result = {r.handle: r for r in results}
        by_feature = {f.handle: f for f in features}
        route_counts: Counter[str] = Counter()
        candidate_handles = set()
        zero_distance_excluded = 0

        spatial_context = self._build_device_context(features)
        for handle, result in by_result.items():
            feature = by_feature.get(handle)
            primitive = by_prim.get(handle)
            if feature is None or primitive is None or not _semantic_is_unresolved(result):
                continue
            if primitive.attributes.get("object_role") == "component":
                continue

            candidates: List[InferenceCandidate] = []
            if self.settings.get("geometry_enabled", True):
                candidate = self._geometry_candidate(profile, primitive, feature)
                if candidate is not None:
                    candidates.append(candidate)
            if self.settings.get("spatial_enabled", True):
                candidate, excluded = self._spatial_candidate(
                    primitive, feature, spatial_context
                )
                zero_distance_excluded += excluded
                if candidate is not None:
                    candidates.append(candidate)
            if self.settings.get("topology_enabled", True):
                candidate = self._topology_candidate(feature, spatial_context)
                if candidate is not None:
                    candidates.append(candidate)

            candidates = self._deduplicate_candidates(candidates)
            if not candidates:
                continue
            candidate_handles.add(handle)
            result.attributes["auto_rate_candidates"] = [
                candidate.to_dict() for candidate in candidates
            ]
            for candidate in candidates:
                route_counts[candidate.route] += 1
                result.evidence.append(
                    Evidence(
                        f"{candidate.route}_candidate",
                        candidate.to_dict(),
                        f"auto_rate_{candidate.route}_v1",
                        tuple(primitive.attributes.get("source_handles", [handle])),
                    )
                )

        return {
            "profile": profile,
            "mode": "candidate_only",
            "candidate_objects": len(candidate_handles),
            "route_candidate_counts": dict(sorted(route_counts.items())),
            "zero_distance_neighbors_excluded": zero_distance_excluded,
            "promotion_enabled": False,
        }

    def _geometry_candidate(
        self, profile: str, primitive: CADPrimitive, feature: GISFeature
    ) -> Optional[InferenceCandidate]:
        geom = feature.geometry
        if geom is None or geom.is_empty or geom.geom_type not in (
            "LineString",
            "MultiLineString",
        ):
            return None
        patterns = PROFILE_PATTERNS.get(profile, PROFILE_PATTERNS["generic"])[
            "cable_layers"
        ]
        if not any(re.search(pattern, primitive.layer or "", re.IGNORECASE) for pattern in patterns):
            return None
        length = float(geom.length)
        if not math.isfinite(length) or length <= 0:
            return None
        return InferenceCandidate(
            route="geometry",
            code=CABLE_CODE,
            feature_type="光缆",
            score=0.62,
            reason=(
                f"{profile} profile图层签名命中且为非组件网络线；"
                f"length={length:.3f}。长度仅作证据，不单独晋级。"
            ),
            supporting_object_ids=(str(primitive.attributes.get("object_id", primitive.handle)),),
        )

    @staticmethod
    def _build_device_context(features: List[GISFeature]) -> Dict[str, Any]:
        devices: List[GISFeature] = []
        geoms = []
        by_business_id: Dict[str, GISFeature] = {}
        for feature in features:
            geom = feature.geometry
            if (
                geom is None
                or geom.is_empty
                or geom.geom_type != "Point"
                or feature.standard_code not in POINT_DEVICE_CODES
            ):
                continue
            devices.append(feature)
            geoms.append(geom)
            business_id = feature.fixed_props.get("CODE") or feature.instance_id
            if business_id:
                by_business_id[str(business_id)] = feature
        return {
            "devices": devices,
            "geoms": geoms,
            "tree": STRtree(geoms) if geoms else None,
            "by_business_id": by_business_id,
        }

    def _spatial_candidate(
        self,
        primitive: CADPrimitive,
        feature: GISFeature,
        context: Dict[str, Any],
    ) -> Tuple[Optional[InferenceCandidate], int]:
        endpoints = _line_endpoints(feature.geometry)
        tree = context["tree"]
        if endpoints is None or tree is None:
            return None, 0
        radius = float(self.settings.get("context_endpoint_radius", 25.0))
        endpoint_codes: List[str] = []
        supporting: List[str] = []
        excluded = 0
        for endpoint in endpoints:
            ranked = []
            for raw_index in tree.query(
                endpoint, predicate="dwithin", distance=max(radius, 0.0)
            ):
                index = int(raw_index)
                device = context["devices"][index]
                distance = float(endpoint.distance(context["geoms"][index]))
                if distance == 0 and device.handle in set(
                    primitive.attributes.get("source_handles", [])
                ):
                    excluded += 1
                    continue
                ranked.append((distance, device.handle, device))
            ranked.sort(key=lambda item: (item[0], item[1]))
            if not ranked:
                endpoint_codes.append("")
                continue
            best = ranked[0][2]
            endpoint_codes.append(best.standard_code)
            supporting.append(best.handle)

        candidate_code = self._relation_code(endpoint_codes)
        if not candidate_code:
            return None, excluded
        feature_type = "光缆" if candidate_code == CABLE_CODE else "管道"
        known_endpoints = sum(bool(code) for code in endpoint_codes)
        score = 0.58 if known_endpoints == 1 else 0.72
        return (
            InferenceCandidate(
                route="spatial",
                code=candidate_code,
                feature_type=feature_type,
                score=score,
                reason=f"真实端点关系={endpoint_codes}；不传播邻居自身类别。",
                supporting_object_ids=tuple(sorted(set(supporting))),
            ),
            excluded,
        )

    @staticmethod
    def _relation_code(endpoint_codes: List[str]) -> str:
        known = [code for code in endpoint_codes if code]
        if len(known) >= 2 and all(code == TECHNICAL_POINT_CODE for code in known):
            return DUCT_CODE
        if known and all(code in CABLE_ENDPOINT_CODES for code in known):
            return CABLE_CODE
        return ""

    def _topology_candidate(
        self, feature: GISFeature, context: Dict[str, Any]
    ) -> Optional[InferenceCandidate]:
        origin = feature.fixed_props.get("ORIGINE")
        extremity = feature.fixed_props.get("EXTREMITE")
        if not origin and not extremity:
            return None
        linked = [
            context["by_business_id"].get(str(value))
            for value in (origin, extremity)
            if value
        ]
        linked = [feature for feature in linked if feature is not None]
        codes = [device.standard_code for device in linked]
        candidate_code = self._relation_code(codes)
        if not candidate_code:
            return None
        feature_type = "光缆" if candidate_code == CABLE_CODE else "管道"
        return InferenceCandidate(
            route="topology",
            code=candidate_code,
            feature_type=feature_type,
            score=0.78 if len(codes) >= 2 else 0.60,
            reason=f"已提交端点引用={origin!r}/{extremity!r}，设备类型={codes}",
            supporting_object_ids=tuple(sorted(device.handle for device in linked)),
        )

    @staticmethod
    def _deduplicate_candidates(
        candidates: List[InferenceCandidate],
    ) -> List[InferenceCandidate]:
        best: Dict[Tuple[str, str], InferenceCandidate] = {}
        for candidate in candidates:
            key = (candidate.route, candidate.code)
            previous = best.get(key)
            if previous is None or candidate.score > previous.score:
                best[key] = candidate
        return sorted(best.values(), key=lambda item: (-item.score, item.route, item.code))
