# -*- coding: utf-8 -*-
"""Drawing-local telecom semantics shared by legends and topology stages.

The module intentionally describes *evidence*, not country-wide constants.
Morocco commonly writes fibre counts as ``48FO`` while the supplied Indonesia
drawing writes ``FIBER 48C/4T``.  Both forms are parsed without manufacturing an
asset identifier, cable role, CRS or service-zone boundary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

_FO_RE = re.compile(r"(?i)\b(?P<capacity>\d{1,4})\s*FO\b")
_FO_CORE_RE = re.compile(r"(?i)\bFO\s*(?P<capacity>[1-9]\d{0,3})\s*CORE\b")
_CORE_TUBE_RE = re.compile(
    r"(?i)\b(?:FIBER|FIBRE|CABLE)?\s*(?P<capacity>\d{1,4})\s*C"
    r"(?:\s*[/_]\s*(?P<tubes>\d{1,3})\s*T)?\b"
)


# User-facing labels are kept with the drawing semantics so the QGIS renderer
# cannot silently add explanatory suffixes which the source legend did not
# contain.  Optical/non-optical status belongs in attributes, not parentheses.
CABLE_LEGEND_LABELS = {
    "SLING_WIRE": "Sling Wire",
    "DROP_DUCT": "Drop Duct",
    "FEEDER_CABLE_ROUTE": "Feeder Cable Route",
}


@dataclass(frozen=True)
class CableSpecification:
    capacity: int
    tube_count: Optional[int] = None
    raw_text: str = ""
    notation: str = ""


@dataclass(frozen=True)
class LegendSemanticMapping:
    target_layer: str = ""
    subtype: str = ""
    confidence: float = 0.0
    attributes: Dict[str, Any] = field(default_factory=dict)
    evidence_rule: str = ""


def parse_cable_specification(text: str) -> Optional[CableSpecification]:
    """Parse explicit Morocco ``FO`` or Indonesia ``C/T`` notation.

    Indonesia layer names also use the CAD-safe underscore form ``48C_2T``;
    it is semantically identical to the table notation ``48C/2T``.  Parsing
    either separator is drawing-local evidence, not a country-wide colour
    assumption.

    Route/support legend rows such as DROP DUCT, SLING WIRE and FEEDER CABLE
    ROUTE deliberately return ``None`` because they contain no fibre count.
    They can still belong to the drawing-local CABLE family; classification
    and optical capacity are separate decisions.
    """
    value = " ".join(str(text or "").split())
    if not value:
        return None
    match = _FO_RE.search(value) or _FO_CORE_RE.search(value)
    if match:
        return CableSpecification(
            capacity=int(match.group("capacity")), raw_text=value, notation="FO"
        )
    match = _CORE_TUBE_RE.search(value)
    if not match:
        return None
    tubes = match.group("tubes")
    return CableSpecification(
        capacity=int(match.group("capacity")),
        tube_count=int(tubes) if tubes else None,
        raw_text=value,
        notation="C/T" if tubes else "C",
    )


def map_legend_text(text: str) -> LegendSemanticMapping:
    """Map an explicit legend label to the clean eight-layer data model.

    ZPM/ZNRO are accepted only when the source label itself names such a zone;
    they are never inferred from a generic frame or viewport.
    """
    raw = " ".join(str(text or "").split())
    up = raw.upper()
    if not up:
        return LegendSemanticMapping()

    # Deployment state is accepted only when the legend explicitly says so.
    # Keep both the normalized delivery value and the source wording so the
    # decision remains auditable.  "NEW" is intentionally not normalized: the
    # source drawings do not establish whether it means planned or in progress.
    status_attrs: Dict[str, Any] = {}
    if re.search(r"\bEXISTING\b", up):
        status_attrs = {
            "STATUT": "DEPLOYE",
            "SOURCE_STATUS_LABEL": "Existing",
            "STATUS_SOURCE": "LEGEND_EXPLICIT_STATUS",
        }

    spec = parse_cable_specification(raw)
    if spec and re.search(r"\b(?:FIBER|FIBRE|CABLE|MICRO|ADSS|LOOSE)\b", up):
        attrs: Dict[str, Any] = {
            "CAPACITE": spec.capacity,
            "CABLE_SPEC": spec.raw_text,
        }
        if spec.tube_count is not None:
            attrs["TUBE_COUNT"] = spec.tube_count
        attrs.update(status_attrs)
        return LegendSemanticMapping(
            "CABLE", "FIBER", 0.98, attrs, "LEGEND_EXPLICIT_CABLE_SPEC"
        )

    # Optical business devices.
    boite_patterns = (
        (r"\bFIBER DISTRIBUTION TERMINAL\b|\bFDT\b", "FDT"),
        (r"\bFIBER ACCESS TERMINAL\b|\bFAT\b", "FAT"),
        (r"\bPBO\b", "PBO"),
        (r"OPTICAL TERMINAL BOX|\bOTB\b", "OTB"),
        (r"FIBER OPTIC CLOSURE|\bCLOSURE\b|\bFSC\b", "CLOSURE"),
        (r"SPLITTER|BLACKBOX|SLIMBOX", "SPLITTER"),
    )
    for pattern, subtype in boite_patterns:
        if re.search(pattern, up):
            return LegendSemanticMapping(
                "BOITE", subtype, 0.98, dict(status_attrs), "LEGEND_EXPLICIT_DEVICE"
            )

    if re.search(r"HUB\s*/\s*(?:CENTRAL OFFICE|OPTICAL LINE TERMINAL)|\bOLT SITE\b|\bFTTS SITE\b", up):
        subtype = "FTTS" if "FTTS" in up else "OLT"
        return LegendSemanticMapping(
            "SITE", subtype, 0.98, dict(status_attrs), "LEGEND_EXPLICIT_SITE"
        )
    if "RUMAH KABEL TELKOM" in up:
        return LegendSemanticMapping(
            "SITE", "CABLE_HOUSE", 0.9, dict(status_attrs),
            "LEGEND_EXPLICIT_TELECOM_SITE"
        )

    if re.search(r"ONT[- ]?(?:RES|MDU)|RESIDENTIAL OPTICAL NETWORK TERMINAL|BUILDING OPTICAL NETWORK TERMINAL", up):
        subtype = "ONT_MDU" if "MDU" in up or "BUILDING" in up else "ONT_RES"
        return LegendSemanticMapping(
            "IMB", subtype, 0.95, dict(status_attrs), "LEGEND_EXPLICIT_PREMISE"
        )

    if re.search(r"(?:NEW|EXISTING) POLE|\bPOTEAU\b|\bAPPUI\b", up):
        return LegendSemanticMapping(
            "PTECH", "POLE", 0.98, dict(status_attrs),
            "LEGEND_EXPLICIT_SUPPORT_POINT"
        )
    if re.search(r"HANDHOLE|MANHOLE|CHAMBER|PEDESTAL", up):
        subtype = "PEDESTAL" if "PEDESTAL" in up else "CHAMBER"
        attrs = dict(status_attrs)
        if re.search(r"\bINWI\b", up):
            attrs["OPERATOR_LABEL"] = "INWI"
        return LegendSemanticMapping(
            "PTECH", subtype, 0.95, attrs, "LEGEND_EXPLICIT_TECH_POINT"
        )

    # The supplied Indonesia CABLE TYPE table explicitly groups these three
    # route/support classes with CABLE.  They stay in the CABLE layer while a
    # topology role prevents them from masquerading as optical fibres.
    if "SLING WIRE" in up:
        return LegendSemanticMapping(
            "CABLE", "SLING_WIRE", 0.99,
            {
                "TYPE_CABLE": "SLING_WIRE",
                "TOPOLOGY_ROLE": "NON_OPTICAL_SUPPORT",
                "CAPACITY_STATUS": "NOT_APPLICABLE",
                **status_attrs,
            },
            "LEGEND_EXPLICIT_NON_OPTICAL_CABLE_CLASS",
        )
    if "DROP DUCT" in up:
        return LegendSemanticMapping(
            "CABLE", "DROP_DUCT", 0.99,
            {
                "TYPE_CABLE": "DROP_DUCT",
                "TOPOLOGY_ROLE": "NON_OPTICAL_ROUTE",
                "CAPACITY_STATUS": "NOT_APPLICABLE",
                **status_attrs,
            },
            "LEGEND_EXPLICIT_NON_OPTICAL_CABLE_CLASS",
        )
    if "FEEDER CABLE ROUTE" in up:
        return LegendSemanticMapping(
            "CABLE", "FEEDER_CABLE_ROUTE", 0.99,
            {
                "TYPE_CABLE": "FEEDER_CABLE_ROUTE",
                "TOPOLOGY_ROLE": "NON_OPTICAL_ROUTE",
                "CAPACITY_STATUS": "NOT_APPLICABLE",
                **status_attrs,
            },
            "LEGEND_EXPLICIT_NON_OPTICAL_CABLE_CLASS",
        )

    # Other linear carrier/support assets remain INF.  INF is never a fallback
    # for an unrecognised cable: every promotion here needs explicit legend or
    # layer evidence for a carrier facility.
    if re.search(r"MICRO DUCT|GC EXISTING|GC TRADITION|BLOCKAGE|FACADE|ADDUCTION|BORING|TRENCHING|CABLE RISER|GALVANIS|STEEL PIPE|SIDEWALK GUY|DOWN GUY", up):
        subtype = (
            "SUPPORT_GUY" if "GUY" in up else
            "STEEL_PIPE" if "STEEL PIPE" in up else
            "CARRIER"
        )
        attrs = (
            {"TOPOLOGY_ROLE": "NON_ROUTING_SUPPORT"}
            if subtype == "SUPPORT_GUY" else {}
        )
        attrs.update(status_attrs)
        if "BLOCKAGE" in up:
            attrs.update({
                "CONDITION_STATUS": "BLOCKED",
                "COMMENT": "BLOCKAGE",
            })
        return LegendSemanticMapping(
            "INFRASTRUCTURE", subtype, 0.96, attrs, "LEGEND_EXPLICIT_INFRASTRUCTURE"
        )

    # Optical cable rows with no explicit fibre count remain valid CABLE
    # classes, but CAPACITE stays null until another source supplies it.
    if re.search(r"\bLOOSE CABLE\b|\bCABLE EXISTING\b", up):
        subtype = "EXISTING_FIBER" if "EXISTING" in up else "LOOSE_CABLE"
        return LegendSemanticMapping(
            "CABLE", subtype, 0.9,
            {
                "CAPACITY_STATUS": "NOT_EXPLICIT_IN_LEGEND",
                **status_attrs,
            },
            "LEGEND_EXPLICIT_CABLE_WITHOUT_CAPACITY",
        )

    if re.search(r"\bZPM\b|ZONE\s+PM", up):
        return LegendSemanticMapping("ZPM", "SERVICE_ZONE", 1.0, {}, "LEGEND_EXPLICIT_ZONE")
    if re.search(r"\bZNRO\b|ZONE\s+NRO", up):
        return LegendSemanticMapping("ZNRO", "NRO_ZONE", 1.0, {}, "LEGEND_EXPLICIT_ZONE")

    # These rows explain drafting or external context but must not create a
    # ninth layer or a geometry-incompatible business object.
    if re.search(r"GARDU PLN|FIGURE EIGHT|FIBER SPARE COIL|LARGE TEE RADIUS|LABEL CABLE", up):
        subtype = (
            "EXTERNAL_POWER_CONTEXT" if "GARDU PLN" in up else
            "FIBER_SPARE_COIL" if "FIGURE EIGHT" in up or "SPARE COIL" in up else
            "DRAFTING_REFERENCE"
        )
        return LegendSemanticMapping(
            "", subtype, 0.95,
            {"DELIVERY_ROLE": "EVIDENCE_ONLY"},
            "LEGEND_REFERENCE_ONLY",
        )
    return LegendSemanticMapping()


TARGET_CODE_BY_LAYER = {
    "SITE": "4102011",
    "BOITE": "4103011",
    "PTECH": "4104011",
    "IMB": "4101011",
    "CABLE": "4203011",
    "INFRASTRUCTURE": "4204011",
    "ZPM": "4304011",
    "ZNRO": "4305011",
}
