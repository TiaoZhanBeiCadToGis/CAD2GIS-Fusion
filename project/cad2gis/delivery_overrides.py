"""Configuration-driven corrections applied before final business cleanup.

The implementation deliberately contains no country, drawing, handle, colour
or coordinate branches.  A semantic profile must explicitly authorize every
class change, and the source classification remains visible as provenance.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any, Dict, List, Mapping

from .models import GISFeature


_CABLE_ONLY_FIELDS = {
    "TYPE_CABLE",
    "CAPACITE",
    "CAPACITY_SOURCE",
    "NB_FIBRE_UTIL",
    "NB_FIBRE_DISP",
    "NB_FIBRE_U",
    "NB_FIBRE_D",
    "ORIGINE",
    "EXTREMITE",
    "CABLE_ROLE",
}
_BUSINESS_LAYER_BY_CODE = {
    "4101011": "IMB", "4102011": "SITE", "4103011": "BOITE",
    "4104011": "PTECH", "4203011": "CABLE", "4204011": "INFRASTRUCTURE",
    "4304011": "ZPM", "4305011": "ZNRO",
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _semantic_key(props: Mapping[str, Any]) -> str:
    for field in ("TYPE_CABLE", "SOURCE_SUBTYPE", "FACILITY_SUBTYPE"):
        value = _text(props.get(field)).upper().replace(" ", "_")
        if value:
            return value
    return ""


def apply_delivery_class_overrides(
    features: List[GISFeature],
    overrides: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    """Apply explicitly configured semantic-class overrides in place."""
    by_key: Counter[str] = Counter()
    by_layer: Counter[str] = Counter()

    normalized_rules = {
        _text(key).upper().replace(" ", "_"): value
        for key, value in (overrides or {}).items()
        if _text(key) and isinstance(value, Mapping)
    }
    for feature in features:
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        feature.fixed_props = props
        semantic_key = _semantic_key(props)
        rule = normalized_rules.get(semantic_key)
        if not rule:
            continue
        from_layer = _text(rule.get("from_layer")).upper()
        source_layer = _text(feature.layer)
        current_layer = _BUSINESS_LAYER_BY_CODE.get(
            str(feature.standard_code), source_layer.upper(),
        )
        if from_layer and current_layer != from_layer:
            continue

        target_layer = _text(rule.get("target_layer")).upper()
        target_code = _text(rule.get("target_standard_code"))
        target_type = _text(rule.get("target_type")).upper()
        topology_role = _text(rule.get("topology_role")).upper()
        if not target_layer or not target_code or not target_type:
            continue

        props.setdefault("ORIGINAL_STANDARD_CODE", str(feature.standard_code))
        props.setdefault("ORIGINAL_BUSINESS_LAYER", current_layer)
        if source_layer and source_layer.upper() != current_layer:
            props.setdefault("SOURCE_LAYER", source_layer)
        props.setdefault("SOURCE_SUBTYPE", semantic_key)
        rejected = {
            field: props[field]
            for field in sorted(_CABLE_ONLY_FIELDS)
            if field in props and props[field] not in (None, "")
        }
        if rejected:
            props["REJECTED_OPTICAL_FIELDS_JSON"] = json.dumps(
                rejected, ensure_ascii=False, sort_keys=True,
            )
        for field in _CABLE_ONLY_FIELDS:
            props.pop(field, None)

        feature.standard_code = target_code
        feature.layer = target_layer
        feature.feature_type = target_layer
        props["TYPE"] = target_type
        if topology_role:
            props["TOPOLOGY_ROLE"] = topology_role
        props["CLASSIFICATION_SOURCE"] = "SEMANTIC_PROFILE_CLASS_OVERRIDE"
        props["CLASSIFICATION_RULE_KEY"] = semantic_key
        by_key[semantic_key] += 1
        by_layer[target_layer] += 1

    return {
        "configured_rules": len(normalized_rules),
        "matched": sum(by_key.values()),
        "by_semantic_key": dict(sorted(by_key.items())),
        "by_target_layer": dict(sorted(by_layer.items())),
    }
