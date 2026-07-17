"""Associate nearby CAD labels with non-text geometry without changing geometry."""

from __future__ import annotations

from dataclasses import replace

from shapely.geometry import shape

from cad2gis.contracts import CADPrimitive
from cad2gis.settings import TextAssociationSettings


class TextAssociator:
    def __init__(self, settings: TextAssociationSettings) -> None:
        self.settings = settings

    def run(self, primitives: list[CADPrimitive]) -> list[CADPrimitive]:
        labels = [item for item in primitives if item.text and item.geometry]
        result: list[CADPrimitive] = []
        for primitive in primitives:
            if primitive.text or primitive.geometry is None:
                result.append(primitive)
                continue
            geometry = shape(primitive.geometry)
            anchor = geometry.interpolate(0.5, normalized=True) if geometry.geom_type == "LineString" else geometry.representative_point()
            nearest: list[tuple[float, str]] = []
            for label in labels:
                distance = anchor.distance(shape(label.geometry))
                if distance <= self.settings.max_distance:
                    nearest.append((distance, label.text or ""))
            nearest.sort(key=lambda item: item[0])
            refs = [text for _, text in nearest[: self.settings.max_texts_per_entity]]
            result.append(replace(primitive, text_refs=refs))
        return result
