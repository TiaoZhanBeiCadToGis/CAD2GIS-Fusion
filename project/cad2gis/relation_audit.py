"""Read-only audits for relationships between formal telecom features.

This module deliberately does not materialize business fields.  It extracts
relation evidence from the current formal feature set and returns JSON-safe
audit records for reports and preview packages.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from itertools import combinations
from typing import Any, Iterable, Sequence

from shapely.geometry import GeometryCollection, LineString, MultiLineString
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge, unary_union

from .models import GISFeature, NetworkEdge


_LAYER_BY_STANDARD_CODE = {
    "4101011": "IMB",
    "4102011": "SITE",
    "4103011": "BOITE",
    "4104011": "PTECH",
    "4203011": "CABLE",
    "4204011": "INFRASTRUCTURE",
    "4304011": "ZPM",
    "4305011": "ZNRO",
}


@dataclass(frozen=True)
class PhysicalCableAudit:
    physical_cable_id: str
    source_handles: tuple[str, ...]
    geometry_wkt: str


@dataclass(frozen=True)
class CarrierAudit:
    cable_id: str
    infrastructure_id: str
    overlap_wkt: str
    status: str = "SHARED_CARRIER"


@dataclass(frozen=True)
class CoincidenceAudit:
    first_cable_id: str
    second_cable_id: str
    overlap_wkt: str
    status: str = "DUPLICATE_GEOMETRY_CANDIDATE"


@dataclass(frozen=True)
class RelationAuditResult:
    physical_cables: tuple[PhysicalCableAudit, ...]
    carriers: tuple[CarrierAudit, ...]
    coincidences: tuple[CoincidenceAudit, ...]
    issues: tuple[dict[str, Any], ...]
    topology_edge_count: int = 0

    def to_stats(self) -> dict[str, Any]:
        return {
            "physical_cables": [asdict(item) for item in self.physical_cables],
            "carriers": [asdict(item) for item in self.carriers],
            "coincidences": [asdict(item) for item in self.coincidences],
            "issues": [dict(item) for item in self.issues],
            "topology_edge_count": self.topology_edge_count,
        }


def _text(value: Any) -> str:
    return str(value or "").strip()


def _props(feature: GISFeature) -> dict[str, Any]:
    if feature.fixed_props is None:
        return {}
    return feature.fixed_props


def _layer(feature: GISFeature) -> str:
    return _LAYER_BY_STANDARD_CODE.get(
        _text(feature.standard_code),
        _text(feature.feature_type or feature.layer).upper(),
    )


def _source_handle(feature: GISFeature) -> str:
    return _text(_props(feature).get("SOURCE_HANDLE") or feature.handle)


def _object_id(feature: GISFeature) -> str:
    return f"{_layer(feature)}:{_source_handle(feature)}"


def _physical_cable_id(feature: GISFeature) -> str:
    explicit = _text(_props(feature).get("PHYSICAL_CABLE_ID"))
    return f"CABLE:{explicit or _source_handle(feature)}"


def _validated_features(
    features: Sequence[GISFeature],
) -> tuple[list[GISFeature], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    by_identity: dict[tuple[str, str], list[GISFeature]] = {}
    for feature in features:
        layer = _layer(feature)
        if layer not in {"CABLE", "INFRASTRUCTURE"}:
            continue
        handle = _source_handle(feature)
        if not handle:
            issues.append({
                "issue_type": "MISSING_STABLE_OBJECT_ID",
                "layer": layer,
                "source_handles": [],
                "reason": "SOURCE_HANDLE and feature.handle are empty",
            })
            continue
        by_identity.setdefault((layer, handle), []).append(feature)

    valid: list[GISFeature] = []
    for (layer, handle), members in sorted(by_identity.items()):
        if len(members) != 1:
            issues.append({
                "issue_type": "DUPLICATE_STABLE_OBJECT_ID",
                "layer": layer,
                "source_handles": [handle],
                "reason": f"{len(members)} features share one stable identity",
            })
            continue
        valid.append(members[0])
    return valid, issues


def _linework(geometry: BaseGeometry | None) -> list[LineString]:
    if geometry is None or geometry.is_empty:
        return []
    if isinstance(geometry, LineString):
        return [geometry] if geometry.length > 0 else []
    if isinstance(geometry, MultiLineString):
        return [part for part in geometry.geoms if part.length > 0]
    if isinstance(geometry, GeometryCollection):
        result: list[LineString] = []
        for part in geometry.geoms:
            result.extend(_linework(part))
        return result
    return []


def _merged_linework(features: Sequence[GISFeature]) -> BaseGeometry:
    lines = [
        line
        for feature in features
        for line in _linework(feature.geometry)
    ]
    if not lines:
        return GeometryCollection()
    unioned = unary_union(lines)
    try:
        return linemerge(unioned)
    except ValueError:
        return unioned


def _linear_overlap(
    first: BaseGeometry, second: BaseGeometry, tolerance: float,
) -> BaseGeometry | None:
    parts = [
        part for part in _linework(first.intersection(second))
        if part.length > tolerance
    ]
    if not parts:
        return None
    return unary_union(parts)


def _identity_evidence(features: Sequence[GISFeature]) -> set[str]:
    evidence: set[str] = set()
    for feature in features:
        props = _props(feature)
        for field_name in ("CODE", "PHYSICAL_CABLE_ID", "ORIGINAL_ID"):
            value = _text(props.get(field_name))
            if value:
                evidence.add(f"{field_name}:{value}")
    return evidence


def audit_network_relations(
    features: Iterable[GISFeature],
    topology_edges: Sequence[NetworkEdge],
    tolerance: float,
) -> RelationAuditResult:
    """Return deterministic relationship evidence without mutating features."""
    if tolerance < 0:
        raise ValueError("tolerance must be non-negative")

    source = list(features)
    valid, issues = _validated_features(source)
    cable_members: dict[str, list[GISFeature]] = {}
    for feature in valid:
        if _layer(feature) == "CABLE":
            cable_members.setdefault(_physical_cable_id(feature), []).append(feature)

    cable_geometries: dict[str, BaseGeometry] = {}
    physical_cables: list[PhysicalCableAudit] = []
    for cable_id, members in sorted(cable_members.items()):
        ordered = sorted(members, key=_source_handle)
        geometry = _merged_linework(ordered)
        cable_geometries[cable_id] = geometry
        physical_cables.append(PhysicalCableAudit(
            physical_cable_id=cable_id,
            source_handles=tuple(_source_handle(item) for item in ordered),
            geometry_wkt=geometry.wkt,
        ))

    infrastructures = sorted(
        (item for item in valid if _layer(item) == "INFRASTRUCTURE"),
        key=_source_handle,
    )
    carriers: list[CarrierAudit] = []
    for cable_id, geometry in sorted(cable_geometries.items()):
        for infrastructure in infrastructures:
            overlap = _linear_overlap(geometry, infrastructure.geometry, tolerance)
            if overlap is None:
                continue
            carriers.append(CarrierAudit(
                cable_id=cable_id,
                infrastructure_id=_object_id(infrastructure),
                overlap_wkt=overlap.wkt,
            ))

    coincidences: list[CoincidenceAudit] = []
    for first_id, second_id in combinations(sorted(cable_geometries), 2):
        first_geometry = cable_geometries[first_id]
        second_geometry = cable_geometries[second_id]
        overlap = _linear_overlap(first_geometry, second_geometry, tolerance)
        if overlap is None:
            continue
        full_first = abs(overlap.length - first_geometry.length) <= tolerance
        full_second = abs(overlap.length - second_geometry.length) <= tolerance
        if not (full_first and full_second):
            continue
        first_evidence = _identity_evidence(cable_members[first_id])
        second_evidence = _identity_evidence(cable_members[second_id])
        status = (
            "COINCIDENT_BUT_DISTINCT"
            if first_evidence and second_evidence and first_evidence != second_evidence
            else "DUPLICATE_GEOMETRY_CANDIDATE"
        )
        coincidences.append(CoincidenceAudit(
            first_cable_id=first_id,
            second_cable_id=second_id,
            overlap_wkt=overlap.wkt,
            status=status,
        ))

    ordered_issues = tuple(sorted(
        issues,
        key=lambda item: (
            str(item.get("issue_type", "")),
            str(item.get("layer", "")),
            tuple(item.get("source_handles", [])),
        ),
    ))
    return RelationAuditResult(
        physical_cables=tuple(physical_cables),
        carriers=tuple(carriers),
        coincidences=tuple(coincidences),
        issues=ordered_issues,
        topology_edge_count=len(tuple(topology_edges)),
    )


__all__ = [
    "CarrierAudit",
    "CoincidenceAudit",
    "PhysicalCableAudit",
    "RelationAuditResult",
    "audit_network_relations",
]
