"""CODE-first, audit-only fibre allocation candidates."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from typing import Any, Iterable, Optional

from .field_evidence import FieldEvidence, attach_field_evidence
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
_TABLE_ROLES = {
    "TABLE", "MATERIAL_TABLE", "SCHEMATIC", "SCHEMATIC_ZONE",
    "INTERNAL_SCHEMATIC", "DETAIL_LAYOUT",
}
_CABLE_LABEL_RE = re.compile(
    r"\bCABLE\s*0*(\d{1,3})\s+(\d{1,4})\s*FO\b", re.IGNORECASE,
)
_PB_CODE_RE = re.compile(r"\bPBO?\s*0*(\d{2,4})\b", re.IGNORECASE)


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


def _layout_role(record: CADPrimitive) -> str:
    return str((record.block_attrs or {}).get("layout_role") or "").strip().upper()


def _header_name(text: str) -> str:
    normalized = re.sub(r"[^A-Z0-9]", "", str(text or "").upper())
    if "PORTODF" in normalized:
        return "PORT_ODF"
    if "DISTRIBUTION1" in normalized:
        return "DISTRIBUTION_1"
    if "DISTRIBUTION2" in normalized:
        return "DISTRIBUTION_2"
    if "SLIMBOX" in normalized:
        return "SLIMBOX"
    return ""


def _trailing_number(value: object) -> Optional[int]:
    match = re.search(r"(\d+)\s*$", str(value or ""))
    return int(match.group(1)) if match else None


def _single_range(value: object) -> Optional[tuple[int, int]]:
    """Read one table-cell range even when an overlapping label was joined."""
    text = str(value or "")
    exact = parse_fibre_range(text)
    if exact is not None:
        return exact
    ranges = _ranges_in_record(text)
    return ranges[0] if len(ranges) == 1 else None


def _table_records(annotations: Iterable[CADPrimitive]) -> list[dict[str, Any]]:
    records = [
        item for item in annotations
        if _layout_role(item) in _TABLE_ROLES
        and item.geometry is not None
        and not item.geometry.is_empty
        and str(item.text_content or "").strip()
    ]
    headers = [item for item in records if _header_name(item.text_content)]
    tables: list[dict[str, Any]] = []
    port_headers = [
        item for item in headers if _header_name(item.text_content) == "PORT_ODF"
    ]
    for port_header in port_headers:
        port_point = port_header.geometry.centroid
        companions: dict[str, CADPrimitive] = {"PORT_ODF": port_header}
        for name in ("DISTRIBUTION_1", "DISTRIBUTION_2", "SLIMBOX"):
            choices = [
                item for item in headers
                if _header_name(item.text_content) == name
                and abs(float(item.geometry.centroid.y) - float(port_point.y))
                <= max(1.0, abs(float(item.geometry.centroid.x) - float(port_point.x)) * 0.35)
                and float(item.geometry.centroid.x) > float(port_point.x)
            ]
            if not choices:
                companions = {}
                break
            companions[name] = min(
                choices,
                key=lambda item: abs(float(item.geometry.centroid.x) - float(port_point.x)),
            )
        if len(companions) != 4:
            continue
        xs = {name: float(item.geometry.centroid.x) for name, item in companions.items()}
        ordered_x = sorted(xs.values())
        spacing = min(
            right - left for left, right in zip(ordered_x, ordered_x[1:])
            if right > left
        )
        header_y = sum(float(item.geometry.centroid.y) for item in companions.values()) / 4
        table_width = ordered_x[-1] - ordered_x[0]
        lower_headers = [
            float(item.geometry.centroid.y)
            for item in port_headers
            if item is not port_header
            and float(item.geometry.centroid.y) < header_y
            and abs(
                float(item.geometry.centroid.x) - float(port_point.x)
            ) <= max(table_width * 1.5, spacing * 5)
        ]
        lower_bound = header_y - 20 * spacing
        if lower_headers:
            lower_bound = max(
                lower_bound, (header_y + max(lower_headers)) / 2,
            )
        cells = [
            item for item in records
            if item not in companions.values()
            and lower_bound <= float(item.geometry.centroid.y) < header_y - spacing * 0.15
            and ordered_x[0] - spacing * 0.45 <= float(item.geometry.centroid.x) <= ordered_x[-1] + spacing * 0.45
        ]
        row_tolerance = max(spacing * 0.28, 1e-6)
        rows: list[list[CADPrimitive]] = []
        for item in sorted(cells, key=lambda value: -float(value.geometry.centroid.y)):
            if not rows:
                rows.append([item])
                continue
            mean_y = sum(float(value.geometry.centroid.y) for value in rows[-1]) / len(rows[-1])
            if abs(float(item.geometry.centroid.y) - mean_y) <= row_tolerance:
                rows[-1].append(item)
            else:
                rows.append([item])
        parsed_rows = []
        for row in rows:
            parsed: dict[str, str] = {}
            handles: list[str] = []
            for item in row:
                x = float(item.geometry.centroid.x)
                column = min(xs, key=lambda key: abs(xs[key] - x))
                if abs(xs[column] - x) > spacing * 0.45:
                    continue
                parsed[column] = " ".join(filter(None, [
                    parsed.get(column, ""), str(item.text_content or "").strip(),
                ])).strip()
                handles.append(str(item.handle))
            if parsed:
                parsed["SOURCE_HANDLES"] = handles
                parsed_rows.append(parsed)
        labels = [
            item for item in records
            if ordered_x[0] - 3 * spacing <= float(item.geometry.centroid.x) <= ordered_x[-1] + spacing * 0.45
            and lower_bound <= float(item.geometry.centroid.y) <= header_y + 2 * spacing
            and _CABLE_LABEL_RE.search(str(item.text_content or ""))
        ]
        if labels and parsed_rows:
            label = min(
                labels,
                key=lambda item: abs(
                    header_y - float(item.geometry.centroid.y)
                ),
            )
            label_match = _CABLE_LABEL_RE.search(str(label.text_content or ""))
            tables.append({
                "cable_number": int(label_match.group(1)),
                "capacity": int(label_match.group(2)),
                "rows": parsed_rows,
                "source_handles": sorted({
                    str(label.handle),
                    *(handle for row in parsed_rows for handle in row["SOURCE_HANDLES"]),
                }),
            })
    return tables


def apply_schematic_fibre_fields(
    annotations: Iterable[CADPrimitive],
    features: Iterable[GISFeature],
) -> dict[str, Any]:
    """Fill fibre counts only from a uniquely joined schematic allocation table."""
    cables = [item for item in features if feature_layer(item) == "CABLE"]
    tables = _table_records(annotations)
    result: dict[str, Any] = {
        "tables": len(tables), "applied": 0, "allocations": [], "unresolved": [],
    }

    def apply(cable: GISFeature, used: int, source_handles: list[str], kind: str) -> None:
        props = cable.fixed_props if isinstance(cable.fixed_props, dict) else {}
        capacity = _positive_capacity(cable)
        if capacity is None or used <= 0 or used > capacity:
            result["unresolved"].append({
                "reason": "INVALID_ALLOCATION_OR_CAPACITY", "cable": stable_feature_key(cable),
            })
            return
        existing = (props.get("NB_FIBRE_UTIL"), props.get("NB_FIBRE_DISP"))
        expected = (used, capacity - used)
        if any(value not in (None, "") for value in existing) and existing != expected:
            result["unresolved"].append({
                "reason": "CONFLICTING_EXISTING_FIBRE_FIELDS", "cable": stable_feature_key(cable),
            })
            return
        props["NB_FIBRE_UTIL"] = expected[0]
        props["NB_FIBRE_DISP"] = expected[1]
        props["FIBRE_ALLOCATION_SOURCE"] = "SCHEMATIC_TABLE_EXACT_TOPOLOGY_JOIN"
        props["FIBRE_ALLOCATION_STATUS"] = "PROJECT_OWNER_RULE_CONFIRMED"
        props["FIBRE_ALLOCATION_SOURCE_HANDLES"] = json.dumps(source_handles, ensure_ascii=False)
        cable.fixed_props = props
        refs = tuple(f"DWG_TEXT:{handle}" for handle in source_handles if handle)
        for field, value in (
            ("NB_FIBRE_UTIL", expected[0]),
            ("NB_FIBRE_DISP", expected[1]),
        ):
            attach_field_evidence(cable, FieldEvidence(
                field=field,
                value=value,
                evidence_level="TOPOLOGY_STRICT",
                source_type="SCHEMATIC_TABLE",
                rule_id="SCHEMATIC_TABLE_EXACT_TOPOLOGY_JOIN",
                source_refs=refs,
                confidence=1.0,
                scope="OBJECT",
            ))
        result["applied"] += 1
        result["allocations"].append({
            "cable_code": str(props.get("CODE") or ""),
            "used": expected[0], "available": expected[1], "kind": kind,
        })

    for table in tables:
        active_rows = [
            row for row in table["rows"]
            if _single_range(row.get("PORT_ODF", ""))
            and _PB_CODE_RE.search(row.get("SLIMBOX", ""))
        ]
        used_ranges = [_single_range(row["PORT_ODF"]) for row in active_rows]
        main_used = max((item[1] for item in used_ranges if item), default=0)
        groups: list[list[dict[str, Any]]] = []
        for row in active_rows:
            branch_range = _single_range(row.get("DISTRIBUTION_2", ""))
            if branch_range is None:
                continue
            if branch_range[0] == 1 or not groups:
                groups.append([])
            groups[-1].append(row)
        resolved_distribution: list[GISFeature] = []
        for group in groups:
            parsed = [_single_range(row.get("DISTRIBUTION_2", "")) for row in group]
            used = max((item[1] for item in parsed if item), default=0)
            suffixes = {
                int(match.group(1))
                for row in group
                if (match := _PB_CODE_RE.search(row.get("SLIMBOX", "")))
            }
            if not suffixes:
                continue
            matches = [
                cable for cable in cables
                if _trailing_number(
                    (cable.fixed_props or {}).get("EXTREMITE")
                ) in suffixes
            ]
            if len(matches) == 1:
                apply(matches[0], used, table["source_handles"], "DISTRIBUTION")
                resolved_distribution.append(matches[0])
            else:
                result["unresolved"].append({
                    "reason": "AMBIGUOUS_DISTRIBUTION_CABLE_MATCH" if len(matches) > 1 else "MISSING_DISTRIBUTION_CABLE_MATCH",
                    "downstream_suffixes": sorted(suffixes),
                })

        origins = {
            str((cable.fixed_props or {}).get("ORIGINE") or "").strip().upper()
            for cable in resolved_distribution
            if str((cable.fixed_props or {}).get("ORIGINE") or "").strip()
        }
        if len(origins) == 1:
            origin = next(iter(origins))
            main_matches = [
                cable for cable in cables
                if _positive_capacity(cable) == table["capacity"]
                and str(
                    (cable.fixed_props or {}).get("EXTREMITE") or ""
                ).strip().upper() == origin
            ]
            main_join = "DISTRIBUTION_ORIGIN"
        elif not origins:
            main_matches = [
                cable for cable in cables
                if _positive_capacity(cable) == table["capacity"]
                and _trailing_number(
                    (cable.fixed_props or {}).get("EXTREMITE")
                ) == table["cable_number"]
            ]
            main_join = "SCHEMATIC_CABLE_NUMBER"
        else:
            main_matches = []
            main_join = "AMBIGUOUS_DISTRIBUTION_ORIGINS"
        if len(main_matches) == 1:
            apply(main_matches[0], main_used, table["source_handles"], "MAIN")
        else:
            result["unresolved"].append({
                "reason": "AMBIGUOUS_MAIN_CABLE_MATCH" if len(main_matches) > 1 else "MISSING_MAIN_CABLE_MATCH",
                "cable_number": table["cable_number"],
                "capacity": table["capacity"],
                "join": main_join,
                "distribution_origins": sorted(origins),
            })
    return result
