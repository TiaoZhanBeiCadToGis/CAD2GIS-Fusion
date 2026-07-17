"""Deterministic endpoint and reference enrichment for FTTH cable features."""

from __future__ import annotations

from shapely.geometry import Point, shape

from cad2gis.contracts import Evidence, GISFeature, ValidationFinding
from cad2gis.settings import TopologySettings


class FTTHTopologyBuilder:
    def __init__(self, settings: TopologySettings) -> None:
        self.settings = settings

    def enrich(self, features: list[GISFeature]) -> list[ValidationFinding]:
        assets = [feature for feature in features if feature.target_layer in {"BOITE", "SITE"}]
        findings: list[ValidationFinding] = []
        for cable in (feature for feature in features if feature.target_layer == "CABLE"):
            line = shape(cable.geometry)
            if line.geom_type != "LineString" or len(line.coords) < 2:
                findings.append(ValidationFinding("cable_geometry", "error", "CABLE 不是有效线几何。", "CABLE", cable.feature_id))
                continue
            endpoints = [Point(line.coords[0]), Point(line.coords[-1])]
            for field, endpoint in zip(("ORIGINE", "EXTREMITE"), endpoints):
                if cable.attributes.get(field):
                    continue
                match = _nearest_asset(endpoint, assets, self.settings.endpoint_tolerance)
                if match and match.attributes.get("CODE"):
                    cable.attributes[field] = match.attributes["CODE"]
                    cable.evidence.append(Evidence("endpoint_match", match.feature_id, "endpoint_reference", tuple(ref.handle for ref in cable.source_refs)))
        return findings


def _nearest_asset(point: Point, assets: list[GISFeature], tolerance: float) -> GISFeature | None:
    matches = [(point.distance(shape(asset.geometry)), asset) for asset in assets]
    matches = [item for item in matches if item[0] <= tolerance]
    return min(matches, key=lambda item: item[0])[1] if matches else None
