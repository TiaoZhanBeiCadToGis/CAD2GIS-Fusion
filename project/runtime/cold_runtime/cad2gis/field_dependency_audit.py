"""Read-only audits for formal field changes and CODE references."""

from __future__ import annotations

import re
from typing import Any, Iterable

from .models import GISFeature
from .field_evidence import validate_field_evidence
from .project_profile import _field_registry, feature_layer, stable_feature_key


REFERENCE_TARGETS = {
    ("CABLE", "ORIGINE"): {"SITE", "BOITE", "IMB"},
    ("CABLE", "EXTREMITE"): {"SITE", "BOITE", "IMB"},
    ("CABLE", "CODE_INFRA"): {"INFRASTRUCTURE"},
    ("BOITE", "CABLE_AMONT"): {"CABLE"},
    ("BOITE", "CODE_PTC"): {"PTECH"},
    ("IMB", "BPE_CODE"): {"BOITE"},
    ("ZPM", "REF_PM"): {"SITE"},
}


def audit_field_evidence(
    features: Iterable[GISFeature], policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the field-evidence acceptance gate from the fusion audit stage."""
    return validate_field_evidence(features, policy)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _identity(feature: GISFeature) -> dict[str, str]:
    props = feature.fixed_props or {}
    return {
        "stable_key": stable_feature_key(feature),
        "layer": feature_layer(feature),
        "handle": _text(props.get("SOURCE_HANDLE") or feature.handle),
    }


def snapshot_formal_fields(
    features: Iterable[GISFeature],
) -> dict[str, dict[str, Any]]:
    """Snapshot only fields declared by the official field registry."""
    registry = _field_registry()
    result: dict[str, dict[str, Any]] = {}
    for feature in features:
        key = stable_feature_key(feature)
        layer_fields = registry.get(feature_layer(feature), {})
        props = feature.fixed_props or {}
        result[key] = {
            field_name: props.get(field_name)
            for field_name in sorted(layer_fields)
        }
    return result


def audit_field_decisions(
    before: dict[str, dict[str, Any]],
    features: Iterable[GISFeature],
    events: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Reconcile project-profile events with observed formal field changes."""
    after = snapshot_formal_fields(features)
    source_events = [dict(event) for event in events]
    last_event_index: dict[tuple[str, str], int] = {}
    for index, event in enumerate(source_events):
        key = _text(event.get("stable_key"))
        field = _text(event.get("field"))
        if key and field:
            last_event_index[(key, field)] = index
    event_rows: list[dict[str, Any]] = []
    recorded: set[tuple[str, str]] = set()
    running_values: dict[tuple[str, str], Any] = {}
    for index, event in enumerate(source_events):
        key = _text(event.get("stable_key"))
        field = _text(event.get("field"))
        if not key or not field:
            continue
        pair = (key, field)
        recorded.add(pair)
        actual_old = running_values.get(pair, before.get(key, {}).get(field))
        expected_old = event.get("old_value")
        expected_new = event.get("new_value")
        is_last = last_event_index[pair] == index
        actual_new = after.get(key, {}).get(field) if is_last else expected_new
        if actual_old == expected_old and (
            not is_last or actual_new == expected_new
        ):
            status = (
                "RECORDED_CHANGE"
                if expected_old != expected_new
                else "RECORDED_NO_CHANGE"
            )
        else:
            status = "EVENT_MISMATCH"
        event_rows.append({
            "stable_key": key,
            "field": field,
            "source": _text(event.get("source")),
            "rule_id": _text(event.get("rule_id")),
            "old_value": expected_old,
            "new_value": expected_new,
            "actual_old_value": actual_old,
            "actual_new_value": actual_new,
            "status": status,
        })
        running_values[pair] = expected_new

    all_keys = sorted(set(before) | set(after))
    for key in all_keys:
        old_fields = before.get(key, {})
        new_fields = after.get(key, {})
        for field in sorted(set(old_fields) | set(new_fields)):
            old_value = old_fields.get(field)
            new_value = new_fields.get(field)
            if old_value == new_value or (key, field) in recorded:
                continue
            event_rows.append({
                "stable_key": key,
                "field": field,
                "source": "",
                "rule_id": "",
                "old_value": old_value,
                "new_value": new_value,
                "actual_old_value": old_value,
                "actual_new_value": new_value,
                "status": "UNRECORDED_CHANGE",
            })
    return event_rows


def _reference_values(value: Any) -> list[str]:
    text = _text(value)
    if not text:
        return []
    return [item.strip() for item in re.split(r"[|;,]", text) if item.strip()]


def audit_code_dependencies(features: Iterable[GISFeature]) -> dict[str, list[dict[str, Any]]]:
    """Report duplicate CODE values and unresolved formal references."""
    source = list(features)
    code_index: dict[str, list[dict[str, str]]] = {}
    for feature in source:
        code = _text((feature.fixed_props or {}).get("CODE"))
        if code:
            code_index.setdefault(code, []).append(_identity(feature))

    duplicate_codes = [
        {"code": code, "objects": sorted(objects, key=lambda item: (
            item["layer"], item["stable_key"], item["handle"],
        ))}
        for code, objects in sorted(code_index.items())
        if len(objects) > 1
    ]
    dangling: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []
    for feature in sorted(source, key=lambda item: (
        feature_layer(item), stable_feature_key(item),
    )):
        owner = _identity(feature)
        props = feature.fixed_props or {}
        layer = owner["layer"]
        for (contract_layer, field), allowed_layers in sorted(REFERENCE_TARGETS.items()):
            if layer != contract_layer:
                continue
            for reference in _reference_values(props.get(field)):
                matches = [
                    item for item in code_index.get(reference, [])
                    if item["layer"] in allowed_layers
                ]
                row = {
                    **owner,
                    "field": field,
                    "reference": reference,
                    "allowed_layers": sorted(allowed_layers),
                }
                if not matches:
                    dangling.append(row)
                elif len(matches) > 1:
                    ambiguous.append({
                        **row,
                        "matches": sorted(matches, key=lambda item: (
                            item["layer"], item["stable_key"], item["handle"],
                        )),
                    })

    return {
        "duplicate_codes": duplicate_codes,
        "dangling_references": dangling,
        "ambiguous_references": ambiguous,
    }
