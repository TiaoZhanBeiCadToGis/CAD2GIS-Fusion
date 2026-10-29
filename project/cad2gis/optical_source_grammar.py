"""Bind explicit optical-layer vocabulary independently of premise services.

This grants source selectors, never a country, asset code, CRS or service area.
Preprocessing still excludes legends/schematics before these selectors run.
"""
from __future__ import annotations

import re


OPTICAL_LAYER = re.compile(
    r"^FO\s*(?P<capacity>[1-9]\d{0,3})\s*CORE"
    r"(?:\s+LINE\s+[A-Z0-9]+)?(?:\s*[-_]\s*FDT\s*\d+)?$", re.I)
SUPPORT_LAYER = re.compile(r"^(?:NEW|EXISTING|EXT)\s+POLE(?:\s+.*)?$", re.I)
DEVICE_LAYER = re.compile(r"^(?:FDT|FAT)(?:\s+(?:DWG|F\d+))?$", re.I)
ANNOTATION_LAYER = re.compile(
    r"^(?:FAT|FDT)[ _-]*(?:INFO|CODE)(?:[ _-].*)?$", re.I)


def bind_optical_source_grammar(raw, primitives):
    """A source vocabulary is useful even when the Homepass contract is absent."""
    routes = [p for p in primitives if OPTICAL_LAYER.fullmatch(p.layer or "")
              and p.geometry_type_name in ("LineString", "MultiLineString")]
    devices = [p for p in primitives if p.entity_type == "INSERT"
               and p.geometry_type_name == "Point" and DEVICE_LAYER.fullmatch(p.layer or "")]
    supports = [p for p in primitives if p.entity_type == "INSERT"
                and p.geometry_type_name == "Point" and SUPPORT_LAYER.fullmatch(p.layer or "")]
    trace = {"rule": "explicit_optical_vocabulary_v1", "status": "INSUFFICIENT_EVIDENCE",
             "requires_homepass": False,
             "evidence": {name: sorted(p.handle for p in items)
                          for name, items in (("routes", routes), ("devices", devices), ("supports", supports))}}
    if not routes or not devices or not supports:
        return trace
    trace["status"] = "BOUND_SOURCE_SELECTORS"
    if raw.get('reviewed_drawing_match'):
        trace['status'] = 'REVIEWED_SOURCE_RULES_PRESERVED'
        return trace
    dialect = raw.get("active_drawing_dialect", "generic")
    profile = raw.setdefault("drawing_profiles", {}).setdefault(dialect, {})
    rules = profile.setdefault("confirmed_layer_rules", [])
    existing = {r["layer"].upper() for r in rules}
    for layer in sorted({p.layer for p in primitives if p.entity_type == 'INSERT'
                         and re.fullmatch(r'FIBER\s+OPTIC\s+CLOSURE', p.layer or '', re.I)}):
        rules.append(dict(layer=layer,geometry_type='Point',target_code='4103011',target_name='BOITE'))
    for layer in sorted({p.layer for p in routes}):
        if layer.upper() not in existing:
            rules.append({"layer": layer, "geometry_type": "LineString",
                          "target_code": "4203011", "target_name": "CABLE"})
    patterns = profile.setdefault("confirmed_layer_pattern_rules", [])
    if not any(r.get("pattern") == SUPPORT_LAYER.pattern for r in patterns):
        patterns.append({"pattern": SUPPORT_LAYER.pattern, "geometry_type": "Point",
                         "target_code": "4104011", "target_name": "PTECH"})
    # Information boxes reuse the device's name, but are never another device.
    detail = profile.setdefault("detail_layout_layers", [])
    detail.extend(sorted({p.layer for p in primitives if ANNOTATION_LAYER.fullmatch(p.layer or "")
                          or re.fullmatch(r"FAT\s+AREA(?:\s+FDT\s+\d+)?", p.layer or "", re.I)} - set(detail)))
    profile["allow_long_line_legend_samples"] = True
    caps = raw.setdefault("capabilities", {})
    optical = caps.setdefault("rooted_optical_network", {})
    optical["authorized"] = True
    optical["source_layers"] = sorted(set(optical.get("source_layers", [])) | {p.layer for p in routes})
    identifiers = optical.setdefault("identifier_normalization", {})
    identifiers.setdefault("source_asset_pattern", r"\b[A-Z][A-Z0-9]{1,15}(?:[-.]\d+)+(?:[.][A-Z]\d+)\b")
    identifiers.setdefault("terminal_asset_pattern", r"\b[A-Z][A-Z0-9]{1,15}(?:[-.]\d+)+[.][A-Z]\d+\b")
    identifiers.setdefault("source_pole_semantics", True)
    identifiers.setdefault("reject_support_identifiers_as_cable_codes", True)
    identifiers.setdefault("generate_standard_codes", False)
    if not raw.get('reviewed_drawing_match'):
        identifiers['typed_layer_source_labels'] = True
        identifiers['source_asset_pattern'] = r"\b[A-Z][A-Z0-9]{1,15}(?:[-.]\d+)+(?:[.][A-Z]\d+)?\b"
    delivery = raw.setdefault("telecom_delivery", {})
    delivery["collapse_retraced_network_routes"] = False
    delivery.setdefault("cable_delivery", {})["strategy"] = "source_walk_device_contacts"
    if not raw.get('reviewed_drawing_match'):
        delivery['homepass_require_service_plan_extent'] = True
        delivery['require_fat_ptech_colocation'] = False
    support = caps.setdefault("support_colocation", {})
    support["authorized"] = True
    support["source_layers"] = sorted(set(support.get("source_layers", [])) | {p.layer for p in supports})
    support.setdefault("delivery_relation_types", ["boite_ptech", "site_cable_endpoint"])
    support.setdefault("semantic_rules", []).append({
        "rule_id": "explicit_pole_layer_v1", "source_layers": sorted({p.layer for p in supports}),
        "standard_code": "4104011", "attributes": {"TYPE": "APPUI", "TOPOLOGY_ROLE": "PHYSICAL_SUPPORT"}})
    if not raw.get('reviewed_drawing_match'):
        carriers = [p for p in primitives if p.geometry_type_name == 'LineString'
                    and re.fullmatch(r'(?:SLING\s+WIRE(?:\s+F\d+)?|DROP\s+DUCT)', p.layer or '', re.I)]
        if carriers:
            carrier = caps.setdefault('carrier_network', {})
            carrier['authorized'] = True
            carrier['source_layers'] = sorted(set(carrier.get('source_layers', [])) | {p.layer for p in carriers})
            semantics = carrier.setdefault('semantic_rules', [])
            for layer in sorted({p.layer for p in carriers}):
                # Explicit support/duct nouns identify carriers, not FO assets.
                # Aerial type is evidenced only by SLING WIRE; a duct layer
                # alone does not prove underground deployment or capacity.
                rules[:] = [r for r in rules if r.get('layer','').upper() != layer.upper()]
                rules.append(dict(layer=layer, geometry_type='LineString', target_code='4204011', target_name='INFRASTRUCTURE'))
                attrs = dict(SOURCE_SUBTYPE='SLING_WIRE' if layer.upper().startswith('SLING') else 'DROP_DUCT',
                             TOPOLOGY_ROLE='PHYSICAL_SUPPORT', CAPACITY_STATUS='NOT_APPLICABLE')
                if layer.upper().startswith('SLING'):attrs['TYPE']='AERIEN'
                semantics.insert(0,dict(rule_id='explicit_carrier_noun_v1',source_layers=[layer],standard_code='4204011',attributes=attrs))
    trace["source_layers"] = sorted({p.layer for p in routes})
    return trace
