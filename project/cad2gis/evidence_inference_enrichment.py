"""Profile-scoped soft-field enrichment with a complete evidence ledger.

This pass turns reviewed drawing dialects into deterministic rules.  It never
creates identifiers and never fills product diameter, pole effort or other
strict facts without direct source evidence.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, Mapping, Sequence

from .field_evidence import FieldEvidence, field_evidence_index, evidence_for
from .field_enrichment_support import append_comment, new_report, reconcile, text
from .models import GISFeature
from .multi_root_cable_delivery import is_optical_cable
from .project_profile import feature_layer


PREFIX = "FINAL_EVIDENCE_INFER_"
ADDRESS_FIELDS = {
    "SITE": ("COMMUNE",),
    "BOITE": ("VILLE",),
    "PTECH": ("VILLE",),
    "IMB": ("COMMUNE", "VILLE", "PROVINCE", "REGION"),
}


def _ev(
    field: str,
    value: Any,
    suffix: str,
    refs: Sequence[str],
    *,
    level: str = "RULE_INFERRED",
    source_type: str = "PROJECT",
    confidence: float = 0.65,
    scope: str = "DRAWING_PROFILE",
) -> FieldEvidence:
    return FieldEvidence(
        field, value, level, source_type, PREFIX + suffix,
        tuple(dict.fromkeys(text(ref) for ref in refs if text(ref))),
        confidence, scope,
    )


def _json_object(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _address_values(extracted: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, str]:
    raw = text(extracted.get("address"))
    order = [text(item).upper() for item in (config.get("order") or []) if text(item)]
    if not raw or not order:
        return {}
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if len(parts) != len(order):
        return {}
    postcode = text(extracted.get("postcode"))
    if postcode and parts:
        parts[-1] = re.sub(r"\s+" + re.escape(postcode) + r"\s*$", "", parts[-1]).strip()
    return {field: value for field, value in zip(order, parts) if value}


def _numeric_attr(feature: GISFeature, key: str) -> int | None:
    attrs = _json_object(feature.block_attrs_json)
    value = next((v for k, v in attrs.items() if text(k).lower() == key.lower()), None)
    try:
        result = int(float(value))
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def _format_template(template: Any, **values: Any) -> str:
    try:
        return text(template).format(**values)
    except (KeyError, ValueError):
        return ""


def _plate_code(zone_code: str, config: Mapping[str, Any]) -> tuple[str, str]:
    """Return a reviewed CODE-derived plate and the matching rule reference."""
    for raw_pattern in config.get("plate_code_patterns") or []:
        pattern = text(raw_pattern)
        if not pattern:
            continue
        try:
            match = re.fullmatch(pattern, zone_code, re.I)
        except re.error:
            continue
        if not match:
            continue
        try:
            value = text(match.group("plate"))
        except (IndexError, KeyError):
            value = ""
        if value:
            return value, f"CODE_PATTERN:{pattern}"
    value = text(config.get("plate_code"))
    return (value, "PROFILE_PLATE_CODE") if value else ("", "")


def enrich_evidence_inferred_fields(
    features: Sequence[GISFeature],
    config: Mapping[str, Any] | None = None,
    *,
    extracted_address: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Fill approved soft fields only when their configured evidence chain holds."""
    settings = dict(config or {})
    report = new_report()
    decision = text(settings.get("decision_source"))
    if not decision:
        # Reusable parsers/templates are not manual decisions. Fixed defaults
        # and drawing-wide fallbacks still require a reviewed project record.
        source_keys = {
            "address_hierarchy": ("order",), "ptech": ("planned_height_pattern",),
            "site": ("fdt_product_template",), "boite": ("product_template",),
            "homepass": ("numeric_pattern", "public_patterns", "infer_aerial_from_upstream"),
        }
        identity = (settings.get("zones") or {}).get("identity") or {}
        settings = {section: {key: value for key, value in (settings.get(section) or {}).items()
                             if key in keys} for section, keys in source_keys.items()}
        settings["zones"] = {"identity": {key: value for key, value in identity.items()
                             if key in ("plate_code_patterns", "nro_code_template", "match_pm_site_by_code")}}
    decision_ref = f"PROFILE_REVIEW:{decision}" if decision else "SOURCE_RULE:REUSABLE_FIELD_TEMPLATE"
    by_layer: dict[str, list[GISFeature]] = {}
    for feature in features:
        by_layer.setdefault(feature_layer(feature), []).append(feature)

    address = _address_values(
        extracted_address or {}, settings.get("address_hierarchy") or {},
    )
    address_refs = tuple((extracted_address or {}).get("source_refs") or ())
    if address and address_refs:
        for layer, fields in ADDRESS_FIELDS.items():
            for feature in by_layer.get(layer, []):
                proposals = {
                    field: _ev(field, address[field], f"ADDRESS_{field}",
                               (*address_refs, decision_ref))
                    for field in fields if address.get(field)
                }
                reconcile(feature, proposals, fields, PREFIX, report)

    cable_cfg = settings.get("cable") or {}
    planned_type_prop = text(cable_cfg.get("planned_type_prop"))
    for cable in by_layer.get("CABLE", []):
        proposals = {}
        if (is_optical_cable(cable) and planned_type_prop
                and text(cable.fixed_props.get("STATUT")).upper() == "EN PROJET"):
            proposals["TYPE_PROP"] = _ev(
                "TYPE_PROP", planned_type_prop, "PLANNED_TYPE_PROP",
                ("STATUT:EN PROJET", decision_ref), level="PROFILE_DEFAULT",
                confidence=0.55,
            )
        reconcile(cable, proposals, ("TYPE_PROP",), PREFIX, report)

    ptech_cfg = settings.get("ptech") or {}
    height_pattern = text(ptech_cfg.get("planned_height_pattern"))
    compiled_height = re.compile(height_pattern, re.I) if height_pattern else None
    for pole in by_layer.get("PTECH", []):
        props = pole.fixed_props
        if text(props.get("TYPE")).upper() != "APPUI":
            continue
        source_layer = text(props.get("SOURCE_LAYER") or pole.layer)
        refs = (f"CAD_LAYER:{source_layer}", f"DWG_ENTITY:{pole.handle}", decision_ref)
        proposals = {}
        nature = text(ptech_cfg.get("pole_nature_default"))
        support_type = text(ptech_cfg.get("pole_type_appui_default"))
        if nature:
            proposals["NATURE"] = _ev(
                "NATURE", nature, "POLE_NATURE_DEFAULT", refs,
                level="PROFILE_DEFAULT", confidence=0.5,
            )
        if support_type:
            proposals["TYPE_APPUI"] = _ev(
                "TYPE_APPUI", support_type, "POLE_TYPE_DEFAULT", refs,
                level="PROFILE_DEFAULT", confidence=0.5,
            )
        match = compiled_height.search(source_layer) if compiled_height else None
        if match:
            height = float(match.group(1))
            value: int | float = int(height) if height.is_integer() else height
            proposals["HAUTEUR_APPUI"] = _ev(
                "HAUTEUR_APPUI", value, "SOURCE_LAYER_POLE_HEIGHT", refs,
                level="SOURCE_STRICT", source_type="SOURCE", confidence=1.0,
                scope="OBJECT",
            )
        reconcile(
            pole, proposals, ("NATURE", "TYPE_APPUI", "HAUTEUR_APPUI"),
            PREFIX, report,
        )

    site_cfg = settings.get("site") or {}
    poles = [
        item for item in by_layer.get("PTECH", [])
        if text(item.fixed_props.get("TYPE")).upper() == "APPUI"
        and item.geometry is not None and not item.geometry.is_empty
    ]
    tolerance = float(site_cfg.get("colocation_tolerance") or 0.0)
    for site in by_layer.get("SITE", []):
        proposals = {}
        maker = text(site_cfg.get("manufacturer_default"))
        if maker:
            proposals["FABRIQUANT"] = _ev(
                "FABRIQUANT", maker, "SITE_MANUFACTURER_DEFAULT",
                (decision_ref,), level="PROFILE_DEFAULT", confidence=0.55,
            )
        capacity = _numeric_attr(site, "att_FDT")
        template = site_cfg.get("fdt_product_template")
        product = _format_template(template, capacity=capacity) if capacity else ""
        if product:
            proposals["REF_PRODUIT"] = _ev(
                "REF_PRODUIT", product, "FDT_BLOCK_PRODUCT",
                (f"DWG_BLOCK_ATTR:{site.handle}:att_FDT={capacity}", decision_ref),
                source_type="SOURCE", confidence=0.75, scope="OBJECT",
            )
        mode = text(site_cfg.get("colocated_support_mode"))
        if mode and site.geometry is not None and not site.geometry.is_empty:
            matches = [pole for pole in poles if site.geometry.distance(pole.geometry) <= tolerance]
            if len(matches) == 1:
                proposals["MODE_POSE"] = _ev(
                    "MODE_POSE", mode, "EXACT_SUPPORT_COLOCATION",
                    (f"SITE:{site.handle}", f"PTECH:{matches[0].handle}", decision_ref),
                    source_type="TOPOLOGY", confidence=0.95, scope="OBJECT",
                )
        reconcile(site, proposals, ("FABRIQUANT", "REF_PRODUIT", "MODE_POSE"), PREFIX, report)

    box_cfg = settings.get("boite") or {}
    product_template = box_cfg.get("product_template")
    boxes_by_code: dict[str, list[GISFeature]] = {}
    for box in by_layer.get("BOITE", []):
        code = text(box.fixed_props.get("CODE"))
        if code:
            boxes_by_code.setdefault(code, []).append(box)
        box_type = text(box.fixed_props.get("TYPE"))
        capacity = box.fixed_props.get("CAPACITE")
        product = _format_template(product_template, type=box_type, capacity=capacity)
        proposals = {}
        if product and box_type and capacity not in (None, ""):
            proposals["REF_BPE"] = _ev(
                "REF_BPE", product, "GENERIC_BOITE_PRODUCT",
                (f"BOITE_TYPE:{box_type}", f"BOITE_CAPACITE:{capacity}", decision_ref),
                confidence=0.55,
            )
        reconcile(box, proposals, ("REF_BPE",), PREFIX, report)

    home_cfg = settings.get("homepass") or {}
    numeric = re.compile(text(home_cfg.get("numeric_pattern")) or r"^\d+$")
    public = [re.compile(str(item), re.I) for item in home_cfg.get("public_patterns") or []]
    classified: list[GISFeature] = []
    for home in by_layer.get("IMB", []):
        props = home.fixed_props
        label = text(props.get("SOURCE_PREMISE_LABEL"))
        values = None
        rule = ""
        if numeric.fullmatch(label):
            values = home_cfg.get("residential") or {}
            rule = "NUMERIC_HOMEPASS"
        elif any(pattern.search(label) for pattern in public):
            values = home_cfg.get("public") or {}
            rule = "NAMED_PUBLIC_SERVICE"
        proposals = {}
        refs = (f"DWG_ENTITY:{home.handle}", f"SOURCE_PREMISE_LABEL:{label}", decision_ref)
        if values:
            for field in ("TYPE_CLIENT", "TYPE_BATIMENT", "NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"):
                if field in values:
                    proposals[field] = _ev(
                        field, values[field], f"{rule}_{field}", refs,
                        source_type="SOURCE", confidence=0.7, scope="OBJECT",
                    )
            classified.append(home)
        if home_cfg.get("infer_aerial_from_upstream"):
            code = text(props.get("BPE_CODE"))
            candidates = boxes_by_code.get(code, [])
            if (text(props.get("SERVICE_RELATION_STATUS")) == "UNIQUE_CANDIDATE"
                    and len(candidates) == 1
                    and text(candidates[0].fixed_props.get("MODE_POSE")).upper() == "APPUI"):
                proposals["RACCORDEMENT"] = _ev(
                    "RACCORDEMENT", "AERIEN", "UNIQUE_UPSTREAM_SUPPORT_MODE",
                    (f"IMB:{home.handle}", f"BOITE:{code}", "MODE_POSE:APPUI", decision_ref),
                    source_type="TOPOLOGY", confidence=0.75, scope="SERVICE_RELATION",
                )
        reconcile(
            home, proposals,
            ("TYPE_CLIENT", "TYPE_BATIMENT", "NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT", "RACCORDEMENT"),
            PREFIX, report,
        )

    zone_cfg = settings.get("zones") or {}
    identity_cfg = zone_cfg.get("identity") or {}
    if identity_cfg:
        site_types = {
            text(item).upper()
            for item in identity_cfg.get("pm_site_types") or ("PM", "FDT", "SRO")
            if text(item)
        }
        sites_by_code: dict[str, list[GISFeature]] = {}
        for site in by_layer.get("SITE", []):
            site_code = text(site.fixed_props.get("CODE"))
            site_type = text(site.fixed_props.get("TYPE")).upper()
            if site_code and (not site_types or site_type in site_types):
                sites_by_code.setdefault(site_code, []).append(site)

        for layer in ("ZPM", "ZNRO"):
            for zone in by_layer.get(layer, []):
                from .service_zone_identity import is_service_range
                if is_service_range(zone):
                    continue
                zone_code = text(zone.fixed_props.get("CODE"))
                if not zone_code:
                    continue
                if not decision:
                    source = evidence_for(zone, "CODE")
                    if (source is None or source.evidence_level != "SOURCE_STRICT"
                            or source.decision_status != "ACCEPTED" or text(source.value) != zone_code):
                        continue
                plate_code, plate_rule = _plate_code(zone_code, identity_cfg)
                proposals = {}
                if plate_code:
                    proposals["REF_PLAQUE"] = _ev(
                        "REF_PLAQUE", plate_code, "ZONE_CODE_REF_PLAQUE",
                        (f"ZONE_CODE:{zone_code}", plate_rule, decision_ref),
                        confidence=0.75, scope="PROJECT_CODE_FAMILY",
                    )

                nro_template = text(identity_cfg.get("nro_code_template"))
                if plate_code and nro_template:
                    try:
                        nro_code = text(nro_template.format(
                            plate_code=plate_code,
                            zone_code=zone_code,
                        ))
                    except (KeyError, ValueError, IndexError):
                        nro_code = ""
                        report["unresolved"].append({
                            "layer": layer,
                            "handle": zone.handle,
                            "field": "REF_NRO",
                            "reason": "INVALID_NRO_CODE_TEMPLATE",
                            "template": nro_template,
                        })
                    if nro_code:
                        proposals["REF_NRO"] = _ev(
                            "REF_NRO", nro_code, "ZONE_CODE_REF_NRO",
                            (f"ZONE_CODE:{zone_code}", f"REF_PLAQUE:{plate_code}",
                             f"NRO_TEMPLATE:{nro_template}", decision_ref),
                            confidence=0.7, scope="PROJECT_CODE_FAMILY",
                        )

                if layer == "ZPM" and identity_cfg.get("match_pm_site_by_code"):
                    matches = sites_by_code.get(zone_code, [])
                    if len(matches) == 1:
                        refs = (
                            f"ZONE_CODE:{zone_code}",
                            f"SITE_CODE:{zone_code}",
                            f"SITE:{matches[0].handle}",
                            decision_ref,
                        )
                        for field in ("REF_SRO", "REF_PM"):
                            proposals[field] = _ev(
                                field, zone_code, "UNIQUE_PM_SITE_CODE_MATCH", refs,
                                source_type="TOPOLOGY", confidence=0.95,
                                scope="ZONE_SITE_RELATION",
                            )
                    else:
                        report["unresolved"].append({
                            "layer": layer,
                            "handle": zone.handle,
                            "field": "REF_SRO",
                            "reason": "NO_UNIQUE_PM_SITE_CODE_MATCH",
                            "zone_code": zone_code,
                            "matching_site_handles": [item.handle for item in matches],
                        })

                reconcile(
                    zone, proposals,
                    ("REF_PLAQUE", "REF_NRO", "REF_SRO", "REF_PM"),
                    PREFIX, report,
                )

    if zone_cfg.get("count_service_points"):
        validated_service_set = [
            home for home in classified
            if text(home.fixed_props.get("SERVICE_RELATION_STATUS")) == "UNIQUE_CANDIDATE"
            and len(boxes_by_code.get(text(home.fixed_props.get("BPE_CODE")), [])) == 1
        ]
        for layer in ("ZPM", "ZNRO"):
            for zone in by_layer.get(layer, []):
                from .service_zone_identity import is_service_range
                if is_service_range(zone):
                    continue
                if text(zone_cfg.get("count_scope")).upper() == "DRAWING_SERVICE_SET":
                    covered = validated_service_set
                    scope_ref = "COUNT_SCOPE:DRAWING_SERVICE_SET"
                else:
                    covered = [
                        home for home in validated_service_set
                        if zone.geometry is not None and not zone.geometry.is_empty
                        and home.geometry is not None and not home.geometry.is_empty
                        and zone.geometry.covers(home.geometry)
                    ]
                    scope_ref = "COUNT_SCOPE:ZONE_GEOMETRY"
                field = "NB_LOC_RES" if layer == "ZPM" else "NB_LOC_TOT"
                if covered:
                    count = sum(int(home.fixed_props.get(field) or 0) for home in covered)
                    proposals = {"NB_PRISES": _ev(
                        "NB_PRISES", count, f"{layer}_SERVICE_COUNT",
                        tuple(f"IMB:{home.handle}" for home in covered) + (scope_ref, decision_ref),
                        source_type="TOPOLOGY", confidence=0.7, scope="SERVICE_AREA",
                    )}
                    reconcile(zone, proposals, ("NB_PRISES",), PREFIX, report)

    for feature in features:
        if any(
            evidence.rule_id.startswith(PREFIX)
            for evidence in field_evidence_index(feature).values()
        ):
            append_comment(feature, "SOFT_FIELD_INFERENCE=audited profile rule; reviewable and overridable")
    report["classified_homepass"] = len(classified)
    return report
