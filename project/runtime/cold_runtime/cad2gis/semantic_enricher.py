# -*- coding: utf-8 -*-
"""可审计语义标签与拓扑断连候选增强（层3e）。

本模块不伪造业务对象，也不改写原始几何。它为已有业务要素生成可显示标签、
标注推断来源，并把“端点靠近设备但未真正连接”的情况输出为独立复核线层。
"""

from __future__ import annotations

import json
import re
from typing import Dict, Iterable, List, Optional, Tuple

from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

from .models import CADPrimitive, GISFeature


_ID_PATTERNS = (
    re.compile(r"^(?P<operator>[A-Z]{2,5})-(?P<raw_type>CHA|FAC|POT)-(?P<sequence>\d+)$", re.I),
    re.compile(r"^(?P<raw_type>PBO|BPE|BPI|PTO)-(?P<region>[A-Z0-9]+(?:-[A-Z0-9]+)+)-(?P<sequence>\d+)$", re.I),
    re.compile(r"^(?P<region>[A-Z0-9]+(?:-[A-Z0-9]+)+)-(?P<raw_type>BAT)-(?P<sequence>\d+)$", re.I),
    re.compile(r"^(?P<raw_type>ODF|PB)(?P<sequence>\d+)$", re.I),
)
_ROW_ID_RE = re.compile(
    r"(?i)\b(?:PBO|BPE|FDT|FAT|ODF|PB|BJ)[-_ A-Z0-9]*\d+\b"
)
_ROW_CAPACITY_RE = re.compile(r"(?i)\b(12|24|48|64|72|96|144)\s*(?:FO|C)\b")
_MODEL_RE = re.compile(r"(?i)\b(?:MODEL|MODELE|TYPE|REF(?:ERENCE)?)\s*[:#-]?\s*([A-Z0-9._/-]+)")


def parse_business_identifier(value: Optional[str]) -> Dict[str, str]:
    """解析多套摩洛哥对象编号模板；无法识别时只保留 ORIGINAL_ID。"""
    text = str(value or "").strip()
    if not text:
        return {}
    result = {"ORIGINAL_ID": text}
    for pattern in _ID_PATTERNS:
        match = pattern.fullmatch(text)
        if not match:
            continue
        groups = {k.upper(): v.upper() for k, v in match.groupdict().items() if v}
        if "REGION" in groups:
            groups["REGION_CODE"] = groups.pop("REGION")
        result.update(groups)
        break
    return result


def _json_labels(feature: GISFeature) -> List[str]:
    try:
        values = json.loads(feature.text_labels_json or "[]")
    except (TypeError, ValueError):
        return []
    return [str(v).strip() for v in values if str(v).strip()]


def _explicit_code(feature: GISFeature) -> Tuple[str, str]:
    props = feature.fixed_props or {}
    for key, source in (("CODE", "SOURCE_ATTRIBUTE"), ("ODF_ID", "SOURCE_TEXT")):
        value = str(props.get(key) or "").strip()
        if value:
            return value, source
    if feature.instance_id:
        return str(feature.instance_id), "BLOCK_ATTRIBUTE"
    for label in _json_labels(feature):
        parsed = parse_business_identifier(label)
        if len(parsed) > 1:
            return label, "NEARBY_TEXT"
    return "", ""


def _cable_family(layer: str, labels: Iterable[str]) -> str:
    text = " ".join([layer, *labels]).upper()
    for token in ("ADSS", "FACADE", "MICRO", "LOOSE"):
        if token in text:
            return token
    return ""


def _explicit_pose(layer: str, labels: Iterable[str]) -> Tuple[str, str]:
    text = " ".join([layer, *labels]).upper()
    if "FACADE" in text:
        return "FACADE", "EXPLICIT_LAYER_OR_TEXT"
    if any(word in text for word in ("ADSS", "AERIEN", "AERIAL")):
        return "AERIEN", "EXPLICIT_LAYER_OR_TEXT"
    if any(word in text for word in ("SOUTERRAIN", "UNDERGROUND")):
        return "SOUTERRAIN", "EXPLICIT_LAYER_OR_TEXT"
    return "", ""


def _display_label(feature: GISFeature, code: str) -> Tuple[str, str, float]:
    props = feature.fixed_props or {}
    if feature.layer == "CABLE" or feature.standard_code == "4203011":
        parts: List[str] = []
        sources: List[str] = []
        capacity = props.get("CAPACITE")
        if capacity not in (None, "") and props.get("CAPACITY_SOURCE"):
            parts.append(f"{capacity} FO")
            sources.append(str(props["CAPACITY_SOURCE"]))
        role = props.get("NETWORK_ROLE") or props.get("TYPE_CABLE")
        if role and props.get("ROLE_SOURCE"):
            parts.append(str(role))
            sources.append(str(props["ROLE_SOURCE"]))
        if not parts:
            return "", "NO_SOURCE_EVIDENCE", 0.0
        confidence = 1.0 if all("EXPLICIT" in source or source.startswith(("CAD_", "BLOCK_", "OBJECT_")) for source in sources) else 0.8
        return " · ".join(parts), "+".join(sources), confidence
    if code:
        return code, props.get("LABEL_SOURCE") or "SOURCE_IDENTIFIER", 1.0
    if feature.layer == "SCHEMATIC_LINK":
        left = props.get("FROM_ID") or "FDT"
        right = props.get("TO_ID") or "ODF"
        return f"{left} → {right}", "DERIVED_RELATION", 0.9
    subtype = props.get("TYPE") or props.get("NATURE") or feature.feature_type
    capacity = props.get("CAPACITE")
    suffix = f" · {capacity}FO" if capacity not in (None, "") else ""
    return f"{subtype}{suffix}", "INFERRED_LAYER", 0.55


def enrich_semantic_labels(features: List[GISFeature]) -> Dict[str, int]:
    """写 DISPLAY_LABEL、来源、置信度、编号拆分与显式敷设信息。"""
    stats = {"features": 0, "source_labels": 0, "inferred_labels": 0, "parsed_ids": 0}
    for feature in features:
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        labels = _json_labels(feature)
        code, code_source = _explicit_code(feature)
        if code:
            props.setdefault("CODE", code)
            parsed = parse_business_identifier(code)
            for key, value in parsed.items():
                props.setdefault(key, value)
            if len(parsed) > 1:
                stats["parsed_ids"] += 1
        display, source, confidence = _display_label(feature, code)
        if code_source:
            source = code_source
        props["DISPLAY_LABEL"] = display
        props["LABEL_SOURCE"] = source
        props["LABEL_CONFIDENCE"] = round(float(confidence), 3)
        if display and source != "NO_SOURCE_EVIDENCE":
            props["SEMANTIC_STATUS"] = (
                "SOURCE_CONFIRMED" if confidence >= 0.99 else "EVIDENCE_DERIVED"
            )
            stats["source_labels" if confidence >= 0.99 else "inferred_labels"] += 1
        else:
            props["SEMANTIC_STATUS"] = "UNRESOLVED"
            stats["inferred_labels"] += 1
        if feature.standard_code == "4203011" or feature.layer == "CABLE":
            family = _cable_family(feature.layer, labels)
            if family:
                props.setdefault("CABLE_FAMILY", family)
            pose, pose_source = _explicit_pose(feature.layer, labels)
            if pose:
                props.setdefault("MODE_POSE", pose)
                props.setdefault("MODE_POSE_SOURCE", pose_source)
        feature.fixed_props = props
        stats["features"] += 1
    return stats


def backfill_semantic_fields(
    features: List[GISFeature],
    annotations: Iterable[CADPrimitive],
) -> Dict[str, object]:
    """Evidence-gated field backfill from blocks and material-table rows.

    Material inventory totals are not assigned to arbitrary map objects.  A
    table row may backfill a feature only when it contains an identifier that
    exactly matches that feature.  Unkeyed rows are retained as drawing-level
    evidence for audit/validation only.
    """
    table_annotations = [
        item for item in annotations
        if str((getattr(item, "block_attrs", {}) or {}).get("layout_role") or "")
        in {"TABLE", "MATERIAL_TABLE"}
        and str(item.text_content or "").strip()
        and item.geometry is not None
        and not item.geometry.is_empty
    ]
    rows: List[str] = []
    if table_annotations:
        ys = [float(item.geometry.centroid.y) for item in table_annotations]
        span = max(ys) - min(ys)
        row_tolerance = max(span * 0.008, 1e-6)
        ordered = sorted(table_annotations, key=lambda item: (-item.geometry.centroid.y, item.geometry.centroid.x))
        groups: List[List[CADPrimitive]] = []
        for item in ordered:
            if not groups:
                groups.append([item])
                continue
            mean_y = sum(value.geometry.centroid.y for value in groups[-1]) / len(groups[-1])
            if abs(float(item.geometry.centroid.y) - float(mean_y)) <= row_tolerance:
                groups[-1].append(item)
            else:
                groups.append([item])
        rows = [
            " ".join(
                str(item.text_content or "").strip()
                for item in sorted(group, key=lambda value: value.geometry.centroid.x)
                if str(item.text_content or "").strip()
            )
            for group in groups
        ]

    def normalize_id(value: object) -> str:
        return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())

    table_index: Dict[str, List[Dict[str, object]]] = {}
    inventory_capacities = set()
    for row in rows:
        capacity_match = _ROW_CAPACITY_RE.search(row)
        capacity = int(capacity_match.group(1)) if capacity_match else None
        if capacity is not None:
            inventory_capacities.add(capacity)
        model_match = _MODEL_RE.search(row)
        record = {
            "row": row,
            "capacity": capacity,
            "model": model_match.group(1) if model_match else "",
        }
        for identifier in _ROW_ID_RE.findall(row):
            table_index.setdefault(normalize_id(identifier), []).append(record)

    stats: Dict[str, object] = {
        "table_rows": len(rows),
        "keyed_rows": sum(len(values) for values in table_index.values()),
        "inventory_capacities": sorted(inventory_capacities),
        "block_fields": 0,
        "table_exact_joins": 0,
    }
    for feature in features:
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        block = {}
        try:
            decoded = json.loads(feature.block_attrs_json or "{}")
            if isinstance(decoded, dict):
                block = decoded
        except (TypeError, ValueError):
            pass
        for key, value in block.items():
            upper = str(key).upper().removeprefix("ATT_")
            if value in (None, ""):
                continue
            if upper in {"MODEL", "MODELE", "MODEL_NO", "REF", "REFERENCE", "PRODUCT"}:
                props.setdefault("MODEL", str(value).strip())
                props.setdefault("MODEL_SOURCE", "BLOCK_ATTRIBUTE")
                stats["block_fields"] = int(stats["block_fields"]) + 1

        identifiers = {
            normalize_id(value)
            for value in (
                props.get("CODE"), props.get("ORIGINAL_ID"), feature.instance_id,
                *_json_labels(feature),
            )
            if normalize_id(value)
        }
        matches = [record for identifier in identifiers for record in table_index.get(identifier, [])]
        unique_rows = {str(record["row"]): record for record in matches}
        if len(unique_rows) == 1:
            record = next(iter(unique_rows.values()))
            if props.get("CAPACITE") in (None, "") and record["capacity"] is not None:
                props["CAPACITE"] = int(record["capacity"])
                props["CAPACITY_SOURCE"] = "MATERIAL_TABLE_EXACT_ID_JOIN"
            if not props.get("MODEL") and record["model"]:
                props["MODEL"] = record["model"]
                props["MODEL_SOURCE"] = "MATERIAL_TABLE_EXACT_ID_JOIN"
            props["MATERIAL_TABLE_ROW"] = record["row"]
            props["MATERIAL_TABLE_STATUS"] = "EXACT_ID_JOIN"
            stats["table_exact_joins"] = int(stats["table_exact_joins"]) + 1
        elif inventory_capacities and props.get("CAPACITE") not in (None, ""):
            try:
                props["MATERIAL_TABLE_STATUS"] = (
                    "CAPACITY_IN_INVENTORY"
                    if int(props["CAPACITE"]) in inventory_capacities
                    else "CAPACITY_NOT_IN_INVENTORY"
                )
            except (TypeError, ValueError):
                pass
        feature.fixed_props = props
    return stats


def _point_targets(features: Iterable[GISFeature]) -> List[GISFeature]:
    targets = []
    for feature in features:
        geom = feature.geometry
        if geom is None or geom.is_empty or geom.geom_type != "Point":
            continue
        if (feature.fixed_props or {}).get("DATA_ROLE") == "RELATION":
            continue
        targets.append(feature)
    return targets


def build_topology_gap_features(
    features: List[GISFeature],
    max_distance: float = 25.0,
    exact_tolerance: float = 0.01,
    ambiguity_margin: float = 1.0,
) -> Tuple[List[GISFeature], Dict[str, int]]:
    """生成“靠近但未连接”的端点→设备复核线，不改写原业务几何。"""
    targets = _point_targets(features)
    stats = {"line_endpoints": 0, "exact_connections": 0, "gap_candidates": 0, "ambiguous": 0}
    if not targets:
        return [], stats
    geoms = [f.geometry for f in targets]
    tree = STRtree(geoms)
    gaps: List[GISFeature] = []
    for feature in features:
        geom = feature.geometry
        if geom is None or geom.is_empty or geom.geom_type != "LineString":
            continue
        if feature.standard_code not in {"4203011", "4204011"}:
            continue
        coords = list(geom.coords)
        if len(coords) < 2:
            continue
        gap_count = 0
        for endpoint_name, coord in (("START", coords[0]), ("END", coords[-1])):
            stats["line_endpoints"] += 1
            endpoint = Point(coord[0], coord[1])
            candidate_idx = [int(i) for i in tree.query(endpoint.buffer(max_distance))]
            ranked = sorted(
                ((endpoint.distance(geoms[i]), i) for i in candidate_idx),
                key=lambda pair: pair[0],
            )
            if not ranked:
                continue
            distance, best_idx = ranked[0]
            if distance <= exact_tolerance:
                stats["exact_connections"] += 1
                continue
            if distance > max_distance:
                continue
            ambiguous = [pair for pair in ranked[1:] if pair[0] <= distance + ambiguity_margin]
            if ambiguous:
                stats["ambiguous"] += 1
            target = targets[best_idx]
            target_props = target.fixed_props or {}
            target_label = (
                target_props.get("DISPLAY_LABEL")
                or target_props.get("CODE")
                or target.handle
            )
            confidence = max(
                0.25,
                1.0 - (distance / max_distance) * 0.5 - (0.2 if ambiguous else 0.0),
            )
            gaps.append(GISFeature(
                handle=f"GAP_{feature.handle}_{endpoint_name}",
                feature_type="拓扑补链候选",
                standard_code="AUX_TOPOLOGY_GAP",
                ext_code=3,
                geometry=LineString([endpoint, target.geometry]),
                layer="TOPOLOGY_GAP",
                source_file=feature.source_file,
                confidence=confidence,
                category_type="stuff",
                source_crs=feature.source_crs,
                fixed_props={
                    "DATA_ROLE": "REVIEW",
                    "OUTPUT_LAYER": "TOPOLOGY_GAP",
                    "REVIEW_STATE": "AMBIGUOUS" if ambiguous else "CANDIDATE",
                    "AUTO_APPLIED": False,
                    "RELATION_TYPE": "NEAR_DISCONNECTED",
                    "SOURCE_LINE_HANDLE": feature.handle,
                    "SOURCE_LAYER": feature.layer,
                    "ENDPOINT": endpoint_name,
                    "TARGET_HANDLE": target.handle,
                    "TARGET_CODE": target_props.get("CODE") or target.instance_id,
                    "TARGET_LABEL": str(target_label),
                    "GAP_DISTANCE": round(float(distance), 3),
                    "CANDIDATE_COUNT": 1 + len(ambiguous),
                    "DISPLAY_LABEL": f"{distance:.1f}m → {target_label}",
                    "LABEL_SOURCE": "DERIVED_TOPOLOGY",
                    "LABEL_CONFIDENCE": round(confidence, 3),
                },
            ))
            gap_count += 1
            stats["gap_candidates"] += 1
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        props["TOPOLOGY_GAP_COUNT"] = gap_count
        if gap_count:
            props["REVIEW_STATE"] = "NEAR_DISCONNECTED"
        feature.fixed_props = props
    return gaps, stats
