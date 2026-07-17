"""Deterministic FTTH semantic mapper with evidence-producing rules."""

from __future__ import annotations

import re
from collections import Counter

from shapely.geometry import Point, Polygon, shape

from cad2gis.contracts import CADPrimitive, ConfidenceLevel, DecisionSource, Evidence, GISFeature, SemanticCandidate
from cad2gis.domain.ftth.profile import FTTHProfile
from cad2gis.utils import normalise_text, stable_id


_CODE = re.compile(
    r"(?i)\b(?:NRO|PM|PBO|BPE|BPI|PTO|FDT|FAT|OTB|ONT|IMB|PT|ZPM|SITE|CABLE|INFRA)"
    r"(?:[-_ ]?[A-Z0-9]*\d[A-Z0-9]*)\b"
)
_CAPACITY = re.compile(r"(?i)\b(\d{1,4})\s*(?:F|FO|芯)\b")
_PM = re.compile(r"(?i)\bPM[-_ ]?[A-Z0-9]+\b")
_DIMENSIONS = re.compile(r"(?i)\b(\d+(?:\.\d+)?\s*[X×]\s*\d+(?:\.\d+)?(?:\s*[X×]\s*\d+(?:\.\d+)?)?)\b")
_HEIGHT = re.compile(r"(?i)\b(\d+(?:\.\d+)?)\s*M\b")

_TARGET_RULES: tuple[tuple[str, str], ...] = (
    (r"\bZPM\b", "ZPM"),
    (r"\bZNRO\b", "ZNRO"),
    (
        r"\b(?:FDT|FAT|OTB|PBO|BPE|BPI|PTO|ONT)\b|BOITE|BOX|CLOSURE|SPLITTER|"
        r"FIBER DISTRIBUTION TERMINAL|FIBER ACCESS TERMINAL|OPTICAL TERMINAL BOX",
        "BOITE",
    ),
    (r"\b(?:NRO|PM|OLT|HUB)\b|CENTRAL OFFICE|OPTICAL LINE TERMINAL", "SITE"),
    (r"POTEAU|CHAMBRE|REGARD|PTECH|\bPOLE\b|HANDHOLE|MANHOLE|PEDESTAL", "PTECH"),
    (r"INFRA|GAINE|FOURREAU|DUCT|AERIAL ROUTE|UNDERGROUND ROUTE|BURIED ROUTE", "INFRASTRUCTURE"),
    (r"CABLE|FIBER|FIBRE|OPTIC", "CABLE"),
    (r"IMB|BUILDING|BATIMENT|RESIDENCE|HOUSE", "IMB"),
)

_INSTALLATION_TYPES: tuple[tuple[str, str], ...] = (
    (r"BORING.*ASPHALT", "BORING_ASPHALT"),
    (r"BORING.*(?:SOIL|TANAH)", "BORING_SOIL"),
    (r"(?:GALIAN|TRENCHING).*ASPHALT", "TRENCHING_ASPHALT"),
    (r"(?:GALIAN|TRENCHING).*(?:SOIL|TANAH)", "TRENCHING_SOIL"),
    (r"UNDERGROUND|BURIED", "UNDERGROUND"),
    (r"AERIAL|OVERHEAD", "AERIAL"),
    (r"DROP DUCT", "DROP_DUCT"),
)


class FTTHMapper:
    def __init__(self, profile: FTTHProfile) -> None:
        self.profile = profile

    def map_all(self, primitives: list[CADPrimitive]) -> list[SemanticCandidate]:
        return [candidate for primitive in primitives if (candidate := self.map_one(primitive)) is not None]

    def map_one(self, primitive: CADPrimitive) -> SemanticCandidate | None:
        if primitive.text or primitive.geometry is None:
            return None
        target, evidence, confidence = self._target(primitive)
        if target is None:
            if evidence and evidence[0].kind == "ignored_layout_object":
                return None
            return SemanticCandidate(
                primitive.source, "UNRESOLVED", primitive.geometry, {}, evidence, ConfidenceLevel.UNRESOLVED,
                DecisionSource.RULE, True,
            )
        geometry = self._coerce_geometry(primitive, target)
        if geometry is None:
            evidence.append(Evidence("geometry_mismatch", primitive.geometry.get("type"), "geometry_coercion"))
            return SemanticCandidate(primitive.source, "UNRESOLVED", primitive.geometry, {}, evidence, ConfidenceLevel.UNRESOLVED, DecisionSource.RULE, True)
        attributes = self._attributes(primitive, target)
        return SemanticCandidate(primitive.source, target, geometry, attributes, evidence, confidence, DecisionSource.RULE, confidence != ConfidenceLevel.HIGH)

    def to_features(self, candidates: list[SemanticCandidate]) -> list[GISFeature]:
        features: list[GISFeature] = []
        occurrence: Counter[str] = Counter()
        for candidate in candidates:
            if candidate.target_layer not in self.profile.layers or candidate.geometry is None:
                continue
            occurrence[candidate.target_layer] += 1
            code = str(candidate.attributes.get("CODE", ""))
            feature_id = stable_id(candidate.target_layer, code, candidate.source.handle, str(occurrence[candidate.target_layer]))
            features.append(GISFeature(feature_id, candidate.target_layer, candidate.geometry, candidate.attributes, [candidate.source], candidate.evidence, candidate.confidence, candidate.review_required))
        return features

    def _target(self, primitive: CADPrimitive) -> tuple[str | None, list[Evidence], ConfidenceLevel]:
        layer = normalise_text(primitive.layer)
        block = normalise_text(primitive.block_name)
        source_name = " ".join(item for item in (layer, block) if item)
        if any(re.search(pattern, source_name) for pattern in self.profile.ignored_name_patterns):
            return None, [
                Evidence(
                    "ignored_layout_object",
                    {"layer": primitive.layer, "block": primitive.block_name},
                    "ignored_name_pattern",
                    (primitive.source.handle,),
                )
            ], ConfidenceLevel.HIGH
        if layer in self.profile.layers:
            return layer, [Evidence("layer_exact", primitive.layer, "layer_exact", (primitive.source.handle,))], ConfidenceLevel.HIGH
        if layer in self.profile.layer_aliases:
            return self.profile.layer_aliases[layer], [Evidence("layer_alias", primitive.layer, "layer_alias", (primitive.source.handle,))], ConfidenceLevel.HIGH
        if block in self.profile.block_aliases:
            return self.profile.block_aliases[block], [Evidence("block_alias", primitive.block_name, "block_alias", (primitive.source.handle,))], ConfidenceLevel.HIGH
        corpus = normalise_text(" ".join([primitive.layer, primitive.block_name or "", *primitive.text_refs]))
        for pattern, target in _TARGET_RULES:
            if re.search(pattern, corpus, flags=re.IGNORECASE):
                return target, [Evidence("text_or_name_pattern", pattern, "pattern_map", (primitive.source.handle,))], ConfidenceLevel.MEDIUM
        return None, [Evidence("unmapped_signature", {"layer": primitive.layer, "block": primitive.block_name, "texts": primitive.text_refs}, "unmapped", (primitive.source.handle,))], ConfidenceLevel.UNRESOLVED

    def _coerce_geometry(self, primitive: CADPrimitive, target: str) -> dict[str, object] | None:
        wanted = self.profile.layers[target].geometry
        geometry = shape(primitive.geometry)
        if wanted == "Point":
            point = geometry if isinstance(geometry, Point) else geometry.representative_point()
            return {"type": "Point", "coordinates": [point.x, point.y]}
        if wanted == "LineString" and geometry.geom_type == "LineString":
            return primitive.geometry
        if wanted == "Polygon" and geometry.geom_type == "LineString" and primitive.raw_properties.get("closed"):
            polygon = Polygon(geometry.coords)
            if polygon.is_valid and not polygon.is_empty:
                return {"type": "Polygon", "coordinates": [[list(point) for point in polygon.exterior.coords]]}
        return primitive.geometry if geometry.geom_type == wanted else None

    def _attributes(self, primitive: CADPrimitive, target: str) -> dict[str, object]:
        corpus = " ".join([primitive.block_name or "", *primitive.text_refs])
        attributes: dict[str, object] = {"_source_layer": primitive.layer, "_source_handle": primitive.source.handle}
        block_attributes = primitive.raw_properties.get("attributes", {})
        attributes.update({str(key).upper(): value for key, value in block_attributes.items()})
        code = _extract_code(corpus)
        if code:
            attributes["CODE"] = code
        capacity = _CAPACITY.search(corpus)
        if capacity and target in {"BOITE", "CABLE"}:
            attributes["CAPACITE"] = int(capacity.group(1))
        pm = _PM.search(corpus)
        if pm and target in {"BOITE", "CABLE"}:
            attributes["REF_PM"] = pm.group(0).replace(" ", "-").upper()
        subtype = _type_from_text(target, corpus)
        if target == "CABLE":
            attributes.setdefault("TYPE_CABLE", subtype)
            attributes.setdefault("CABLE_LEVEL", subtype)
        else:
            attributes.setdefault("TYPE", subtype)
        installation_type = _installation_type(corpus)
        if installation_type and target in {"CABLE", "INFRASTRUCTURE"}:
            attributes.setdefault("INSTALLATION_TYPE", installation_type)
        if target == "PTECH":
            dimensions = _DIMENSIONS.search(corpus)
            height = _HEIGHT.search(corpus)
            if dimensions:
                attributes.setdefault("DIMENSIONS", re.sub(r"\s+", "", dimensions.group(1)).upper())
            if height:
                attributes.setdefault("HEIGHT_M", float(height.group(1)))
            if re.search(r"\bNEW\b", corpus, re.IGNORECASE):
                attributes.setdefault("STATUS", "NEW")
            elif re.search(r"\bEXISTING\b", corpus, re.IGNORECASE):
                attributes.setdefault("STATUS", "EXISTING")
        return attributes


def _type_from_text(target: str, corpus: str) -> str:
    subtype_patterns: dict[str, tuple[tuple[str, str], ...]] = {
        "SITE": (
            (r"CENTRAL OFFICE", "CENTRAL_OFFICE"),
            (r"OPTICAL LINE TERMINAL|\bOLT\b", "OLT"),
            (r"\bHUB\b", "HUB"),
            (r"\bNRO\b", "NRO"),
            (r"\bPM\b", "PM"),
        ),
        "BOITE": (
            (r"ONT[-_ ]?MDU", "ONT_MDU"),
            (r"ONT[-_ ]?RES", "ONT_RES"),
            (r"\bONT\b", "ONT"),
            (r"SPLICE CLOSURE", "SPLICE_CLOSURE"),
            (r"CLOSURE", "CLOSURE"),
            (r"SPLITTER", "SPLITTER"),
            (r"\bFDT\b|FIBER DISTRIBUTION TERMINAL", "FDT"),
            (r"\bFAT\b|FIBER ACCESS TERMINAL", "FAT"),
            (r"\bOTB\b|OPTICAL TERMINAL BOX", "OTB"),
            (r"\b(?:PBO|BPE|BPI|PTO)\b", "ACCESS_BOX"),
        ),
        "PTECH": (
            (r"HANDHOLE|MANHOLE|CHAMBRE|REGARD", "HANDHOLE"),
            (r"PEDESTAL", "PEDESTAL"),
            (r"POTEAU|\bPOLE\b", "POLE"),
        ),
        "CABLE": (
            (r"\bFEEDER\b", "FEEDER"),
            (r"DISTRIBUTION", "DISTRIBUTION"),
            (r"\bDROP\b", "DROP"),
        ),
        "INFRASTRUCTURE": (
            (r"AERIAL|OVERHEAD", "AERIAL_ROUTE"),
            (r"UNDERGROUND|BURIED", "UNDERGROUND_ROUTE"),
            (r"DUCT|GAINE|FOURREAU", "DUCT_ROUTE"),
        ),
        "IMB": (
            (r"\bMDU\b", "MDU"),
            (r"RESIDENTIAL|RESIDENCE|HOUSE", "RESIDENTIAL"),
        ),
    }
    for pattern, subtype in subtype_patterns.get(target, ()):
        if re.search(pattern, corpus, re.IGNORECASE):
            return subtype
    return target


def _installation_type(corpus: str) -> str | None:
    for pattern, installation_type in _INSTALLATION_TYPES:
        if re.search(pattern, corpus, re.IGNORECASE):
            return installation_type
    return None


def _extract_code(corpus: str) -> str | None:
    """Prefer identifiers with a digit over an adjacent generic block name."""
    candidates = [match.group(0) for match in _CODE.finditer(corpus)]
    return candidates[0].replace(" ", "-").upper() if candidates else None
