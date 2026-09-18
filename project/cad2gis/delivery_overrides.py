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
from .field_evidence import evidence_for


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


def profile_source_conflict(
    feature: GISFeature, field: str, current: Any, proposed: Any, rule_id: str,
) -> Dict[str, Any] | None:
    """Record a refused config mutation without superseding source evidence.

    Legacy markers must explicitly identify object-owned/structured evidence;
    layer and legend inference remains eligible for reviewed correction.
    """
    props = feature.fixed_props or {}
    source_conflict = field == "CAPACITE" and props.get("CAPACITY_STATUS") == "SOURCE_ATTRIBUTE_CONFLICT"
    if (current in (None, "") and not source_conflict) or current == proposed:
        return None
    evidence = evidence_for(feature, field)
    protected = evidence is not None and evidence.evidence_level in {
        "SOURCE_STRICT", "HUMAN_CONFIRMED",
    }
    source_marker = _text(props.get(f"{field}_SOURCE")).upper()
    if not source_marker and field == "CAPACITE":
        source_marker = _text(props.get("CAPACITY_SOURCE")).upper()
    if not source_marker and field == "STANDARD_CODE":
        source_marker = _text(props.get("CLASSIFICATION_SOURCE")).upper()
    protected = protected or source_conflict or source_marker in {
        "SOURCE_STRICT", "HUMAN_CONFIRMED", "BLOCK_ATTRIBUTE",
        "BLOCK_ATTRIBUTE_TAG", "BLOCK_ATTRIBUTE_VALUE", "OBJECT_LINKED_TEXT",
        "STRUCTURED_ATTRIBUTE", "STRUCTURED_TABLE", "OBJECT_OWNED_TEXT",
        "OBJECT_OWNED_SOURCE_TEXT",
    }
    # This stage precedes final evidence-ledger migration. Exact canonical
    # source attributes already retained by the parser are still source facts.
    try:
        raw_attrs = json.loads(feature.block_attrs_json)
    except (TypeError, ValueError):
        raw_attrs = {}
    attrs = {_text(key).upper(): value for key, value in raw_attrs.items()} if isinstance(raw_attrs, dict) else {}
    if field in attrs and _text(attrs[field]) == _text(current):
        protected = True
        source_marker = f"BLOCK_ATTRIBUTE:{field}"
    if not protected:
        return None
    conflict = {
        "handle": _text(props.get("SOURCE_HANDLE") or feature.handle),
        "field": field, "retained_value": current, "proposed_value": proposed,
        "rule_id": rule_id, "decision_status": "CONFLICT",
        "reason": "STRONG_SOURCE_EVIDENCE_PRECEDENCE",
        "source_rule": evidence.rule_id if evidence else source_marker,
    }
    raw = props.get("PROFILE_CONFLICTS_JSON")
    try:
        history = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        history = []
    history = history if isinstance(history, list) else []
    if conflict not in history:
        history.append(conflict)
    props["PROFILE_CONFLICTS_JSON"] = json.dumps(history, ensure_ascii=False, default=str)
    return conflict


def apply_delivery_class_overrides(
    features: List[GISFeature],
    overrides: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    """Apply explicitly configured semantic-class overrides in place."""
    by_key: Counter[str] = Counter()
    by_layer: Counter[str] = Counter()
    conflicts: List[Dict[str, Any]] = []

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

        # Check the whole transaction before deleting fields or moving class.
        changes = {
            "STANDARD_CODE": (feature.standard_code, target_code),
            "BUSINESS_LAYER": (current_layer, target_layer),
            "TYPE": (props.get("TYPE"), target_type),
            "TOPOLOGY_ROLE": (props.get("TOPOLOGY_ROLE"), topology_role),
            **{field: (props.get(field), None) for field in _CABLE_ONLY_FIELDS},
        }
        # A source SLING_WIRE subtype supports this migration and is preserved
        # in SOURCE_SUBTYPE; an explicit optical capacity/role would contradict it.
        if _text(props.get("TYPE_CABLE")).upper().replace(" ", "_") == semantic_key:
            changes.pop("TYPE_CABLE", None)
        blocked = [
            conflict for field, (current, proposed) in sorted(changes.items())
            if (conflict := profile_source_conflict(
                feature, field, current, proposed, f"CLASS_OVERRIDE:{semantic_key}",
            )) is not None
        ]
        if blocked:
            conflicts.extend(blocked)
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

    report = {
        "configured_rules": len(normalized_rules),
        "matched": sum(by_key.values()),
        "by_semantic_key": dict(sorted(by_key.items())),
        "by_target_layer": dict(sorted(by_layer.items())),
    }
    if conflicts:
        report["conflicts"] = conflicts
    return report
