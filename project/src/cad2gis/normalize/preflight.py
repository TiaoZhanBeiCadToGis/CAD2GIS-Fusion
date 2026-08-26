"""Conservative CAD quality checks. Original geometries are never overwritten."""

from __future__ import annotations

from dataclasses import replace

from shapely import set_precision
from shapely.geometry import shape

from cad2gis.contracts import CADPrimitive, ValidationFinding
from cad2gis.settings import PreflightSettings


class PreflightNormalizer:
    def __init__(self, settings: PreflightSettings) -> None:
        self.settings = settings

    def run(self, primitives: list[CADPrimitive]) -> tuple[list[CADPrimitive], list[ValidationFinding]]:
        kept: list[CADPrimitive] = []
        findings: list[ValidationFinding] = []
        fingerprints: set[tuple[str, str, bytes]] = set()
        for primitive in primitives:
            if primitive.geometry is None:
                findings.append(_finding("empty_geometry", primitive, "warning", "实体没有可用几何，已跳过。"))
                continue
            geometry = shape(primitive.geometry)
            if geometry.is_empty:
                findings.append(_finding("empty_geometry", primitive, "warning", "实体几何为空，已跳过。"))
                continue
            if geometry.geom_type == "LineString" and geometry.length < self.settings.minimum_line_length:
                findings.append(_finding("short_line", primitive, "warning", "短碎线保留在源数据中，但不进入业务映射。"))
                continue
            fingerprint_geometry = (
                set_precision(geometry, self.settings.duplicate_tolerance)
                if self.settings.duplicate_tolerance > 0
                else geometry
            )
            fingerprint = (primitive.entity_type, primitive.layer, fingerprint_geometry.wkb)
            if fingerprint in fingerprints:
                findings.append(_finding("exact_duplicate", primitive, "warning", "发现精确重复实体，已忽略重复项。"))
                continue
            fingerprints.add(fingerprint)
            properties = dict(primitive.raw_properties)
            properties["preflight_valid"] = bool(geometry.is_valid)
            if not geometry.is_valid:
                findings.append(_finding("invalid_geometry", primitive, "warning", "几何无效；未自动修复，等待人工复核。"))
            kept.append(replace(primitive, raw_properties=properties))
        return kept, findings


def _finding(rule_id: str, primitive: CADPrimitive, severity: str, message: str) -> ValidationFinding:
    return ValidationFinding(rule_id, severity, message, source_handles=(primitive.source.handle,))
