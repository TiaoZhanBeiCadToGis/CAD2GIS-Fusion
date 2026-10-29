"""Detect reusable CAD2GIS capabilities from evidence, never country names."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from .capability_model import (
    CapabilityFinding,
    CapabilityName,
    CapabilityPhase,
    CapabilityReport,
    CapabilityStatus,
)
from .models import CADPrimitive, GISFeature
from .network_postprocessor import BUSINESS_LAYER_BY_CODE


def _config_mapping(config: Any) -> Mapping[str, Any]:
    if isinstance(config, Mapping):
        return config
    raw = getattr(config, "_raw", None)
    if isinstance(raw, Mapping):
        return raw
    return {}


def _key(value: Any) -> str:
    return str(value or "").strip().casefold()


def _settings(config: Mapping[str, Any], name: CapabilityName) -> dict[str, Any]:
    capabilities = config.get("capabilities") or {}
    value = capabilities.get(name.value) or {}
    return dict(value) if isinstance(value, Mapping) else {}


def _enabled(settings: Mapping[str, Any]) -> bool:
    return _key(settings.get("mode", "auto")) not in {"disabled", "off", "false"}


def _authorized(settings: Mapping[str, Any]) -> bool:
    return bool(settings.get("authorized", False))


def _matches_layer(item: CADPrimitive, configured: Sequence[Any]) -> bool:
    wanted = {_key(value) for value in configured}
    return bool(wanted) and _key(item.layer) in wanted


def _matches_pattern(value: Any, patterns: Sequence[Any]) -> bool:
    text = str(value or "")
    return any(re.search(str(pattern), text, re.I) for pattern in patterns)


def _simple_finding(
    name: CapabilityName,
    settings: Mapping[str, Any],
    evidence: Sequence[str],
    *,
    complete_reason: str,
) -> CapabilityFinding:
    if not _enabled(settings):
        status = CapabilityStatus.ABSENT
        reasons = ("DISABLED_BY_CONFIGURATION",)
    elif evidence and _authorized(settings):
        status = CapabilityStatus.AVAILABLE
        reasons = (complete_reason,)
    elif evidence:
        status = CapabilityStatus.PARTIAL
        reasons = ("CAPABILITY_AUTHORIZATION_REQUIRED",)
    else:
        status = CapabilityStatus.ABSENT
        reasons = ("NO_MATCHING_SOURCE_EVIDENCE",)
    return CapabilityFinding(
        name=name,
        phase=CapabilityPhase.SOURCE,
        status=status,
        reason_codes=reasons,
        evidence_refs=tuple(evidence),
        settings=settings,
    )


def _service_finding(
    name: CapabilityName,
    primitives: Sequence[CADPrimitive],
    annotations: Sequence[CADPrimitive],
    settings: Mapping[str, Any],
    *,
    annotation_ref: str,
    area_ref: str,
    device_ref: str,
) -> CapabilityFinding:
    annotation_layers = settings.get("annotation_layers") or ()
    labels = [
        item for item in annotations
        if (not annotation_layers or _matches_layer(item, annotation_layers))
        and bool(str(item.text_content or "").strip())
    ]
    if settings.get("annotation_patterns"):
        labels = [
            item for item in labels
            if _matches_pattern(item.text_content, settings["annotation_patterns"])
        ]
    areas = [
        item for item in primitives
        if _matches_layer(item, settings.get("area_layers") or settings.get("boundary_layers") or ())
        and item.geometry is not None and not item.geometry.is_empty
    ]
    device_patterns = settings.get("service_device_patterns") or ()
    device_pattern_fields = tuple(
        settings.get("service_device_pattern_fields")
        or ("block_name", "block_type")
    )

    def matches_device_pattern(item: CADPrimitive) -> bool:
        values = {
            "layer": item.layer,
            "block_name": item.block_name,
            "block_type": (item.block_attrs or {}).get("TYPE"),
            "instance_code": item.instance_code,
            "text_content": item.text_content,
        }
        return any(
            field_name in values
            and _matches_pattern(values[field_name], device_patterns)
            for field_name in device_pattern_fields
        )

    devices = [
        item for item in primitives
        if item.geometry is not None
        and not item.geometry.is_empty
        and item.geometry.geom_type in {"Point", "MultiPoint"}
        and (
            _matches_layer(item, settings.get("service_device_layers") or ())
            or matches_device_pattern(item)
        )
    ]
    evidence = [
        *(f"{annotation_ref}:{item.handle}" for item in labels),
        *(f"{area_ref}:{item.handle}" for item in areas),
        *(f"{device_ref}:{item.handle}" for item in devices),
    ]

    if not _enabled(settings):
        status = CapabilityStatus.ABSENT
        reasons = ("DISABLED_BY_CONFIGURATION",)
    elif not labels and not areas and not devices:
        status = CapabilityStatus.ABSENT
        reasons = ("NO_MATCHING_SOURCE_EVIDENCE",)
    elif not labels or not areas or not devices:
        status = CapabilityStatus.PARTIAL
        reasons = ("INCOMPLETE_SERVICE_EVIDENCE",)
    else:
        tolerance = float(settings.get("area_device_tolerance", 0.0))
        # Only an actual area can disprove uniqueness here. Open linework may
        # be an authorized source representation whose ordered closure is
        # performed by the resolver; it is evidence of applicability, not a
        # resolved service polygon yet.
        spatial_areas = [
            area for area in areas
            if area.geometry.geom_type in {"Polygon", "MultiPolygon"}
        ]
        ambiguous_areas = []
        for area in spatial_areas:
            search = area.geometry.buffer(tolerance) if tolerance else area.geometry
            matches = [device for device in devices if search.covers(device.geometry)]
            if len(matches) != 1:
                ambiguous_areas.append((area, matches))
        unmatched_labels = [
            label for label in labels
            if sum(area.geometry.covers(label.geometry) for area in spatial_areas) != 1
        ]
        evidence.extend(
            f"SERVICE_AREA_CANDIDATES:{area.handle}:"
            + ",".join(sorted(str(device.handle) for device in matches))
            for area, matches in ambiguous_areas
        )
        evidence.extend(f"SERVICE_LABEL_RELATION_UNRESOLVED:{label.handle}" for label in unmatched_labels)
        defer_uniqueness = bool(settings.get("defer_relation_uniqueness_to_resolver", False))
        if any(len(matches) > 1 for _, matches in ambiguous_areas) and not defer_uniqueness:
            status = CapabilityStatus.CONFLICTING
            reasons = ("AREA_WITH_MULTIPLE_SERVICE_DEVICES",)
        elif (
            (ambiguous_areas or unmatched_labels)
            and not (
                bool(settings.get("allow_ordered_open_area_closure", False))
                or bool(settings.get("defer_relation_uniqueness_to_resolver", False))
            )
        ):
            status = CapabilityStatus.PARTIAL
            reasons = ("SERVICE_RELATION_NOT_UNIQUE",)
        elif not _authorized(settings):
            status = CapabilityStatus.PARTIAL
            reasons = ("CAPABILITY_AUTHORIZATION_REQUIRED",)
        else:
            status = CapabilityStatus.AVAILABLE
            reasons = (
                ("SOURCE_SERVICE_EVIDENCE_READY", "SERVICE_RELATION_UNIQUENESS_DEFERRED")
                if defer_uniqueness and (ambiguous_areas or unmatched_labels)
                else ("COMPLETE_UNIQUE_SERVICE_EVIDENCE",)
            )
    return CapabilityFinding(
        name=name,
        phase=CapabilityPhase.SOURCE,
        status=status,
        reason_codes=reasons,
        evidence_refs=tuple(evidence),
        settings=settings,
    )


def detect_source_capabilities(
    primitives: Sequence[CADPrimitive],
    annotations: Sequence[CADPrimitive],
    config: Any,
) -> CapabilityReport:
    """Inspect source structure using capability-local selectors and geometry."""

    root = _config_mapping(config)
    findings: list[CapabilityFinding] = []
    for name in CapabilityName:
        settings = _settings(root, name)
        if name is CapabilityName.HOMEPASS_AREA_SERVICE:
            finding = _service_finding(
                name, primitives, annotations, settings,
                annotation_ref="TEXT", area_ref="AREA", device_ref="BOITE",
            )
        elif name is CapabilityName.TERMINAL_BUILDING_SERVICE:
            finding = _service_finding(
                name, primitives, annotations, settings,
                annotation_ref="TEXT", area_ref="BUILDING", device_ref="BOITE",
            )
        else:
            source_layers = settings.get("source_layers") or settings.get("evidence_layers") or ()
            annotation_layers = settings.get("annotation_layers") or ()
            patterns = settings.get("evidence_patterns") or ()
            evidence = [
                *(f"PRIMITIVE:{item.handle}" for item in primitives if _matches_layer(item, source_layers)),
                *(f"TEXT:{item.handle}" for item in annotations if _matches_layer(item, annotation_layers)),
                *(
                    f"TEXT:{item.handle}" for item in annotations
                    if patterns and _matches_pattern(item.text_content, patterns)
                ),
            ]
            finding = _simple_finding(
                name, settings, tuple(dict.fromkeys(evidence)),
                complete_reason="MATCHING_SOURCE_EVIDENCE",
            )
        findings.append(finding)
    return CapabilityReport(tuple(findings))


def _feature_layer(feature: GISFeature) -> str:
    return BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code), "")


def detect_delivery_capabilities(
    features: Sequence[GISFeature],
    source_report: CapabilityReport,
    config: Any,
) -> CapabilityReport:
    """Confirm capabilities after formal topology and fields are available."""

    root = _config_mapping(config)
    by_layer: dict[str, list[GISFeature]] = defaultdict(list)
    for feature in features:
        layer = _feature_layer(feature)
        if layer:
            by_layer[layer].append(feature)

    findings: list[CapabilityFinding] = []
    for name in CapabilityName:
        settings = _settings(root, name)
        evidence: list[str] = []
        complete = False
        if name is CapabilityName.ROOTED_OPTICAL_NETWORK:
            roots = [feature for feature in by_layer["SITE"] if (feature.fixed_props or {}).get("CODE")]
            cables = [
                feature for feature in by_layer["CABLE"]
                if (feature.fixed_props or {}).get("ORIGINE")
                and (feature.fixed_props or {}).get("EXTREMITE")
            ]
            evidence = [*(f"SITE:{item.handle}" for item in roots), *(f"CABLE:{item.handle}" for item in cables)]
            complete = bool(roots and cables)
        elif name is CapabilityName.CARRIER_NETWORK:
            carriers = by_layer["INFRASTRUCTURE"]
            evidence = [f"INFRASTRUCTURE:{item.handle}" for item in carriers]
            complete = bool(carriers)
        elif name is CapabilityName.SERVICE_ZONE_HIERARCHY:
            zones = by_layer["ZPM"] + by_layer["ZNRO"]
            evidence = [f"ZONE:{item.handle}" for item in zones]
            complete = bool(by_layer["ZPM"] and by_layer["ZNRO"])
        elif name in {
            CapabilityName.HOMEPASS_AREA_SERVICE,
            CapabilityName.TERMINAL_BUILDING_SERVICE,
        }:
            imbs = [item for item in by_layer["IMB"] if (item.fixed_props or {}).get("BPE_CODE")]
            evidence = [f"IMB:{item.handle}" for item in imbs]
            complete = bool(imbs)
        elif name is CapabilityName.SUPPORT_COLOCATION:
            tolerance = float(settings.get("tolerance", 0.0))
            relation_types = set(
                settings.get("delivery_relation_types") or ["boite_ptech"]
            )
            pairs: list[tuple[GISFeature, GISFeature]] = []
            if "boite_ptech" in relation_types:
                pairs.extend(
                    (box, support)
                    for box in by_layer["BOITE"]
                    for support in by_layer["PTECH"]
                    if box.geometry is not None and support.geometry is not None
                    and box.geometry.distance(support.geometry) <= tolerance
                )
            if "site_cable_endpoint" in relation_types:
                for site in by_layer["SITE"]:
                    if site.geometry is None or site.geometry.is_empty:
                        continue
                    for cable in by_layer["CABLE"]:
                        geometry = cable.geometry
                        if geometry is None or geometry.is_empty:
                            continue
                        boundary = geometry.boundary
                        if site.geometry.distance(boundary) <= tolerance:
                            pairs.append((site, cable))
            evidence = [f"COLOCATION:{left.handle}:{right.handle}" for left, right in pairs]
            complete = bool(pairs)
        elif name is CapabilityName.SCHEMATIC_FIBRE_ALLOCATION:
            cables = [
                item for item in by_layer["CABLE"]
                if (item.fixed_props or {}).get("NB_FIBRE_UTIL") is not None
                or (item.fixed_props or {}).get("NB_FIBRE_DISP") is not None
            ]
            evidence = [f"CABLE:{item.handle}" for item in cables]
            complete = bool(cables)
        elif name is CapabilityName.MULTIDIMENSIONAL_CLASSIFICATION:
            classified = [
                item for items in by_layer.values() for item in items
                if any((item.fixed_props or {}).get(field) not in (None, "") for field in (
                    "TYPE_CABLE", "TYPE_BATIMENT", "TYPE", "MODE_POSE",
                ))
            ]
            evidence = [f"FEATURE:{item.handle}" for item in classified]
            complete = bool(classified)
        else:
            try:
                source = source_report.require(name)
            except ValueError:
                source = None
            if source is not None:
                evidence = list(source.evidence_refs)
                complete = source.status is CapabilityStatus.AVAILABLE

        if not _enabled(settings):
            status = CapabilityStatus.ABSENT
            reasons = ("DISABLED_BY_CONFIGURATION",)
        elif complete and _authorized(settings):
            status = CapabilityStatus.AVAILABLE
            reasons = ("DELIVERY_EVIDENCE_CONFIRMED",)
        elif evidence:
            status = CapabilityStatus.PARTIAL
            reasons = ("DELIVERY_EVIDENCE_PARTIAL_OR_UNAUTHORIZED",)
        else:
            status = CapabilityStatus.ABSENT
            reasons = ("NO_DELIVERY_EVIDENCE",)
        findings.append(CapabilityFinding(
            name=name,
            phase=CapabilityPhase.DELIVERY,
            status=status,
            reason_codes=reasons,
            evidence_refs=tuple(evidence),
            settings=settings,
        ))
    return CapabilityReport(tuple(findings))
