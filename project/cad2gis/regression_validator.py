# -*- coding: utf-8 -*-
"""Compare current eight-layer outputs with GIS-verified locked records."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List


STATUSES = (
    "PASS", "REGRESSION", "IMPROVEMENT", "UNREVIEWED",
    "NOT_APPLICABLE", "DATA_ERROR",
)


def validate_locked_records(
    records: Iterable[Dict[str, Any]],
    features_by_layer: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, Any]:
    records = list(records)
    summary = {status: 0 for status in STATUSES}
    details: List[Dict[str, Any]] = []
    keys = [str(record.get("stable_key") or "") for record in records]
    duplicate_keys = sorted({key for key in keys if key and keys.count(key) > 1})
    if duplicate_keys:
        summary["DATA_ERROR"] = len(duplicate_keys)
        details.extend({
            "status": "DATA_ERROR", "stable_key": key,
            "message": "duplicate locked-truth stable key",
        } for key in duplicate_keys)
        return {"ready": False, "summary": summary, "details": details}

    by_handle: Dict[str, List[tuple[str, Dict[str, Any]]]] = {}
    for layer, features in features_by_layer.items():
        for feature in features:
            handle = _text(feature.get("HANDLE") or feature.get("SOURCE_HANDLE"))
            if handle:
                by_handle.setdefault(handle, []).append((layer.upper(), feature))

    reviewed_object_handles = {
        _text(record.get("source_handle"))
        for record in records if record.get("record_type") == "object"
    }
    expected_layers_by_handle: Dict[str, set[str]] = {}
    for record in records:
        if record.get("record_type") == "object":
            expected_layers_by_handle.setdefault(_text(record.get("source_handle")), set()).add(
                _text(record.get("expected_layer")).upper()
            )
    for record in records:
        stable_key = _text(record.get("stable_key"))
        handle = _text(record.get("source_handle"))
        matches = by_handle.get(handle, [])
        if record.get("record_type") == "object":
            expected_layer = _text(record.get("expected_layer")).upper()
            layer_matches = [match for match in matches if match[0] == expected_layer]
            output_layers = {match[0] for match in matches}
            if len(layer_matches) == 1 and output_layers <= expected_layers_by_handle.get(handle, set()):
                matches = layer_matches
        if len(matches) > 1:
            _add(summary, details, "DATA_ERROR", stable_key, f"output HANDLE {handle} appears in multiple business layers")
            continue
        if not matches:
            _add(summary, details, "REGRESSION", stable_key, f"locked object HANDLE {handle} is missing")
            continue
        actual_layer, feature = matches[0]
        if record.get("record_type") == "object":
            expected_layer = _text(record.get("expected_layer")).upper()
            if expected_layer and actual_layer != expected_layer:
                _add(summary, details, "REGRESSION", stable_key, f"expected layer {expected_layer}, got {actual_layer}")
                continue
            expected_standard = _text(record.get("expected_standard_code"))
            actual_standard = _text(feature.get("STANDARD_CODE"))
            if expected_standard and actual_standard != expected_standard:
                _add(summary, details, "REGRESSION", stable_key, f"expected STANDARD_CODE {expected_standard}, got {actual_standard or '<blank>'}")
                continue
            expected_code = _text(record.get("expected_code"))
            actual_code = _text(feature.get("CODE"))
            if expected_code and actual_code != expected_code:
                _add(summary, details, "REGRESSION", stable_key, f"expected CODE {expected_code}, got {actual_code or '<blank>'}")
                continue
            _add(summary, details, "PASS", stable_key, "locked object matches")
            continue

        connections = _connections(feature)
        expected_connection = _text(record.get("expected_connection"))
        forbidden_connection = _text(record.get("forbidden_connection"))
        if record.get("review_status") == "KNOWN_INCORRECT":
            if forbidden_connection and forbidden_connection in connections:
                _add(summary, details, "REGRESSION", stable_key, f"known-wrong connection {forbidden_connection} is still present")
            else:
                _add(summary, details, "PASS", stable_key, "known-wrong connection is absent")
            continue
        expected_status = _text(record.get("connection_status"))
        expected_evidence = _text(record.get("topology_evidence"))
        if expected_connection and expected_connection not in connections:
            _add(summary, details, "REGRESSION", stable_key, f"expected connection {expected_connection} is missing")
        elif expected_status and _text(feature.get("TOPOLOGY_STATUS")) != expected_status:
            _add(summary, details, "REGRESSION", stable_key, f"expected topology status {expected_status}")
        elif expected_evidence and _text(feature.get("TOPOLOGY_EVIDENCE")) != expected_evidence:
            _add(summary, details, "REGRESSION", stable_key, f"expected topology evidence {expected_evidence}")
        else:
            _add(summary, details, "PASS", stable_key, "locked topology matches")

    for handle, matches in by_handle.items():
        if handle in reviewed_object_handles:
            continue
        for layer, _feature in matches:
            _add(
                summary, details, "UNREVIEWED", f"output|object|{layer}|{handle}",
                "current output object is outside the locked sample",
            )
    return {
        "ready": summary["REGRESSION"] == 0 and summary["DATA_ERROR"] == 0,
        "summary": summary,
        "details": details,
    }


def _connections(feature: Dict[str, Any]) -> set[str]:
    fields = (
        "CONNECTED_CABLE", "CODE_INFRA", "CABLE_AMONT", "CODE_PTC",
        "CONNECTED_INFRASTRUCTURE", "ORIGINE", "EXTREMITE", "BPE_CODE",
    )
    return {_text(feature.get(field)) for field in fields if _text(feature.get(field))}


def _add(summary, details, status: str, stable_key: str, message: str) -> None:
    summary[status] += 1
    details.append({"status": status, "stable_key": stable_key, "message": message})


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()
