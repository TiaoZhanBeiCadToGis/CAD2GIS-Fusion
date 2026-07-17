"""Profile validation: schema, CODE uniqueness, references, containment and endpoints."""

from __future__ import annotations

from shapely.geometry import Point, shape

from cad2gis.contracts import GISFeature, ValidationFinding
from cad2gis.domain.ftth.profile import FTTHProfile
from cad2gis.settings import TopologySettings


class FTTHValidator:
    def __init__(self, profile: FTTHProfile, topology: TopologySettings) -> None:
        self.profile = profile
        self.topology = topology

    def validate(self, features: list[GISFeature]) -> list[ValidationFinding]:
        findings = self._schema(features)
        findings += self._unique_codes(features)
        findings += self._references(features)
        findings += self._spatial(features)
        return findings

    def _schema(self, features: list[GISFeature]) -> list[ValidationFinding]:
        result: list[ValidationFinding] = []
        for feature in features:
            spec = self.profile.layers[feature.target_layer]
            if shape(feature.geometry).geom_type != spec.geometry:
                result.append(_finding("geometry_type", "error", f"预期 {spec.geometry}。", feature))
            for field in spec.required_fields:
                if feature.attributes.get(field) in (None, ""):
                    result.append(_finding("required_field", "warning", f"缺少必填字段 {field}。", feature))
        return result

    def _unique_codes(self, features: list[GISFeature]) -> list[ValidationFinding]:
        seen: dict[tuple[str, str], GISFeature] = {}
        result: list[ValidationFinding] = []
        for feature in features:
            code = str(feature.attributes.get("CODE", ""))
            if not code:
                continue
            key = (feature.target_layer, code)
            if key in seen:
                result.append(_finding("code_unique", "error", f"CODE 重复: {code}。", feature))
            else:
                seen[key] = feature
        return result

    def _references(self, features: list[GISFeature]) -> list[ValidationFinding]:
        assets_by_code = {
            str(feature.attributes["CODE"]): feature
            for feature in features
            if feature.target_layer in {"SITE", "BOITE"} and feature.attributes.get("CODE")
        }
        site_codes = {
            str(feature.attributes["CODE"])
            for feature in features
            if feature.target_layer == "SITE" and feature.attributes.get("CODE")
        }
        zpm_codes = {
            str(feature.attributes["CODE"])
            for feature in features
            if feature.target_layer == "ZPM" and feature.attributes.get("CODE")
        }
        result: list[ValidationFinding] = []
        for feature in features:
            if feature.target_layer == "CABLE":
                origin, end = feature.attributes.get("ORIGINE"), feature.attributes.get("EXTREMITE")
                if origin and end and origin == end:
                    result.append(_finding("cable_endpoints_differ", "error", "CABLE 起点和终点不能相同。", feature))
                line = shape(feature.geometry)
                endpoints = [Point(line.coords[0]), Point(line.coords[-1])] if line.geom_type == "LineString" else []
                for index, value in enumerate((origin, end)):
                    if value and str(value) not in assets_by_code:
                        result.append(_finding("cable_endpoint_reference", "warning", f"端点引用不存在: {value}。", feature))
                    elif value and endpoints:
                        asset = assets_by_code[str(value)]
                        if endpoints[index].distance(shape(asset.geometry)) > self.topology.endpoint_tolerance:
                            result.append(_finding("cable_endpoint_geometry_matches_asset", "error", f"端点与引用对象 {value} 的几何位置不一致。", feature))
            if feature.target_layer in {"BOITE", "CABLE"}:
                ref_pm = feature.attributes.get("REF_PM")
                if ref_pm and str(ref_pm) not in site_codes:
                    result.append(_finding("ref_pm_exists", "warning", f"REF_PM 引用不存在: {ref_pm}。", feature))
            if feature.target_layer == "SITE" and feature.attributes.get("TYPE") == "PM":
                code = feature.attributes.get("CODE")
                if code and str(code) not in zpm_codes:
                    result.append(_finding("site_pm_matches_zpm", "warning", f"PM 站点没有同 CODE 的 ZPM: {code}。", feature))
        return result

    def _spatial(self, features: list[GISFeature]) -> list[ValidationFinding]:
        zones = [feature for feature in features if feature.target_layer == "ZPM"]
        if not zones:
            return []
        result: list[ValidationFinding] = []
        for feature in features:
            if feature.target_layer not in {"SITE", "BOITE", "CABLE"}:
                continue
            geometry = shape(feature.geometry)
            if not any(shape(zone.geometry).covers(geometry) for zone in zones):
                result.append(_finding("pm_assets_inside_zpm", "warning", "要素不在任何 ZPM 内。", feature))
        return result


def _finding(rule_id: str, severity: str, message: str, feature: GISFeature) -> ValidationFinding:
    return ValidationFinding(rule_id, severity, message, feature.target_layer, feature.feature_id, tuple(ref.handle for ref in feature.source_refs))
