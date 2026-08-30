"""CODE-first, audit-only fibre allocation candidates."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from typing import Any, Iterable, Optional

from .models import CADPrimitive, GISFeature
from .project_profile import feature_layer, stable_feature_key


_RANGE_TEXT = (
    r"(?:fib(?:er|re)s?|fo)?\s*(\d{1,4})\s*"
    r"(?:-|\u2010|\u2011|\u2012|\u2013|\u2014|\u2212|to|\u00e0)\s*"
    r"(\d{1,4})(?:\s*fo)?"
)
_RANGE_FULL_RE = re.compile(rf"^\s*{_RANGE_TEXT}\s*$", re.IGNORECASE)
_RANGE_SEARCH_RE = re.compile(rf"(?<!\d){_RANGE_TEXT}(?!\d)", re.IGNORECASE)
_DEVICE_LAYERS = {"SITE", "BOITE", "PTECH", "IMB"}


def _valid_range(match: re.Match[str]) -> Optional[tuple[int, int]]:
    start, end = int(match.group(1)), int(match.group(2))
    return (start, end) if start > 0 and end >= start else None


def parse_fibre_range(text: str) -> Optional[tuple[int, int]]:
    """Parse one explicit inclusive fibre range, never a capacity label."""
    match = _RANGE_FULL_RE.fullmatch(str(text or ""))
    return _valid_range(match) if match else None


def _ranges_in_record(text: str) -> list[tuple[int, int]]:
    return [
        parsed
        for match in _RANGE_SEARCH_RE.finditer(text)
        if (parsed := _valid_range(match)) is not None
    ]


def _contains_exact_code(text: str, code: str) -> bool:
    pattern = rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _positive_capacity(feature: GISFeature) -> Optional[int]:
    value = (feature.fixed_props or {}).get("CAPACITE")
    if isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric) or not numeric.is_integer():
        return None
    number = int(numeric)
    return number if number > 0 else None


def _candidate_id(
    handle: str,
    cable_code: str,
    downstream_code: str,
    fibre_range: tuple[int, int],
) -> str:
    raw = "|".join((
        handle, cable_code, downstream_code,
        str(fibre_range[0]), str(fibre_range[1]),
    ))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def audit_fibre_allocations(
    annotations: Iterable[CADPrimitive],
    features: Iterable[GISFeature],
) -> dict[str, Any]:
    """Extract candidates only when all evidence coexists in one source record."""
    source_features = list(features)
    by_code: dict[str, list[GISFeature]] = {}
    for feature in source_features:
        code = str((feature.fixed_props or {}).get("CODE") or "").strip()
        if code:
            by_code.setdefault(code, []).append(feature)

    cable_codes = sorted(
        code for code, members in by_code.items()
        if any(feature_layer(item) == "CABLE" for item in members)
    )
    device_codes = sorted(
        code for code, members in by_code.items()
        if any(feature_layer(item) in _DEVICE_LAYERS for item in members)
    )
    records = list(annotations)
    duplicate_handles = {
        handle for handle, count in Counter(
            str(item.handle or "").strip() for item in records
        ).items() if handle and count > 1
    }

    candidates: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for record in sorted(records, key=lambda item: str(item.handle or "")):
        handle = str(record.handle or "").strip()
        text = str(record.text_content or "").strip()
        ranges = _ranges_in_record(text)
        matched_cables = [
            code for code in cable_codes if _contains_exact_code(text, code)
        ]
        matched_devices = [
            code for code in device_codes if _contains_exact_code(text, code)
        ]
        if not (ranges or matched_cables or matched_devices):
            continue
        evidence = {
            "source_handle": handle,
            "source_text": text,
            "matched_cable_codes": matched_cables,
            "matched_downstream_codes": matched_devices,
            "ranges": [list(item) for item in ranges],
        }
        if handle in duplicate_handles:
            unresolved.append({**evidence, "reason": "DUPLICATE_SOURCE_HANDLE"})
            continue
        if not ranges:
            unresolved.append({**evidence, "reason": "MISSING_RANGE"})
            continue
        if len(ranges) != 1:
            unresolved.append({**evidence, "reason": "AMBIGUOUS_RANGE"})
            continue
        if len(matched_cables) != 1 or len(matched_devices) != 1:
            unresolved.append({
                **evidence,
                "reason": "MISSING_EXACT_OBJECT_CODES",
            })
            continue
        cable_code, downstream_code = matched_cables[0], matched_devices[0]
        cable_matches = [
            item for item in by_code[cable_code]
            if feature_layer(item) == "CABLE"
        ]
        downstream_matches = [
            item for item in by_code[downstream_code]
            if feature_layer(item) in _DEVICE_LAYERS
        ]
        if len(cable_matches) != 1 or len(downstream_matches) != 1:
            unresolved.append({**evidence, "reason": "AMBIGUOUS_OBJECT_CODE"})
            continue
        capacity = _positive_capacity(cable_matches[0])
        if capacity is None:
            unresolved.append({**evidence, "reason": "MISSING_CABLE_CAPACITY"})
            continue
        fibre_range = ranges[0]
        if fibre_range[1] > capacity:
            unresolved.append({
                **evidence,
                "capacity": capacity,
                "reason": "RANGE_EXCEEDS_CAPACITY",
            })
            continue
        candidates.append({
            "candidate_id": _candidate_id(
                handle, cable_code, downstream_code, fibre_range,
            ),
            "source_handle": handle,
            "cable_code": cable_code,
            "cable_stable_key": stable_feature_key(cable_matches[0]),
            "downstream_code": downstream_code,
            "downstream_stable_key": stable_feature_key(downstream_matches[0]),
            "range_start": fibre_range[0],
            "range_end": fibre_range[1],
            "capacity": capacity,
            "status": "REVIEW_CANDIDATE",
        })

    conflict_reasons: dict[str, str] = {}
    ordered = sorted(candidates, key=lambda item: (
        item["cable_code"], item["range_start"], item["range_end"],
        item["downstream_code"], item["candidate_id"],
    ))
    for index, left in enumerate(ordered):
        for right in ordered[index + 1:]:
            if left["cable_code"] != right["cable_code"]:
                break
            overlaps = not (
                left["range_end"] < right["range_start"]
                or right["range_end"] < left["range_start"]
            )
            if not overlaps:
                continue
            same = (
                left["range_start"], left["range_end"], left["downstream_code"]
            ) == (
                right["range_start"], right["range_end"], right["downstream_code"]
            )
            reason = (
                "DUPLICATE_ALLOCATION_EVIDENCE"
                if same else "OVERLAPPING_FIBRE_RANGES"
            )
            conflict_reasons[left["candidate_id"]] = reason
            conflict_reasons[right["candidate_id"]] = reason
    accepted = []
    for item in ordered:
        reason = conflict_reasons.get(item["candidate_id"])
        if reason:
            unresolved.append({**item, "reason": reason})
        else:
            accepted.append(item)
    return {
        "candidates": accepted,
        "unresolved": sorted(unresolved, key=lambda item: (
            str(item.get("source_handle", "")), str(item.get("reason", "")),
        )),
    }
