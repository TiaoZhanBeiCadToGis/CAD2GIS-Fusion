# -*- coding: utf-8 -*-
"""Extract project participants from DWG evidence and fill scoped fields.

Company identity is drawing evidence; the role decision is a lower-confidence
project inference unless an object names its own operator.  Title/legend
geometry never becomes a business feature.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

from .field_evidence import FieldEvidence, attach_field_evidence
from .models import CADPrimitive, GISFeature


_ROLE_ANCHORS = (
    (re.compile(r"\b(?:MASTER\s+OF\s+WORK|MA[IÎ]TRE\s+D['’]?OUVRAGE|PROJECT\s+OWNER|CLIENT|EMPLOYER)\b", re.I), "PROJECT_OWNER_OPERATOR"),
    (re.compile(r"\b(?:ENTREPRISE|CONTRACTOR|EPC|DESIGNER|ENGINEERING\s+COMPANY|CONSULTANT)\b", re.I), "ENGINEERING_SUPPLIER"),
)
_FORMAL_PARTICIPANT_FIELDS = {
    "SITE", "BOITE", "PTECH", "CABLE", "INFRASTRUCTURE",
}


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _organization_registry(path: str | Path | None = None) -> list[dict[str, Any]]:
    source = (
        Path(path)
        if path is not None
        else Path(__file__).resolve().parents[1] / "config" / "organization_roles.yaml"
    )
    data = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    rows = data.get("organizations") or []
    return sorted(
        [dict(row) for row in rows if isinstance(row, Mapping)],
        key=lambda row: (-int(row.get("priority", 0)), -max((len(str(a)) for a in row.get("aliases", [])), default=0)),
    )


def _entity_text(entity: Any) -> str:
    kind = entity.dxftype()
    if kind in {"TEXT", "ATTRIB", "ATTDEF"}:
        return _text(getattr(entity.dxf, "text", ""))
    if kind == "MTEXT":
        try:
            return _text(entity.plain_text())
        except Exception:
            return _text(getattr(entity.dxf, "text", ""))
    return ""


def _entity_point(entity: Any) -> list[float] | None:
    for name in ("insert", "location"):
        try:
            point = getattr(entity.dxf, name)
            return [float(point.x), float(point.y)]
        except Exception:
            continue
    return None


def _block_text_rows(
    doc: Any,
    block_name: str,
    *,
    context: str,
    layout: str = "",
    root_block: str = "",
    visited: set[str] | None = None,
) -> list[dict[str, Any]]:
    visited = set(visited or ())
    if block_name in visited:
        return []
    visited.add(block_name)
    root_block = root_block or block_name
    try:
        block = doc.blocks.get(block_name)
    except Exception:
        return []
    rows: list[dict[str, Any]] = []
    for entity in block:
        kind = entity.dxftype()
        if kind in {"TEXT", "MTEXT", "ATTRIB", "ATTDEF"}:
            value = _entity_text(entity)
            if not value:
                continue
            handle = _text(getattr(entity.dxf, "handle", "")) or "NO_HANDLE"
            rows.append({
                "text": value,
                "context": context,
                "layout": layout,
                "block": block_name,
                "layer": _text(getattr(entity.dxf, "layer", "")),
                "root_block": root_block,
                "point": _entity_point(entity),
                "source_ref": f"LAYOUT:{layout or '-'}:BLOCK:{block_name}:{kind}:{handle}",
            })
        elif kind == "INSERT":
            nested = _text(getattr(entity.dxf, "name", ""))
            for attribute in getattr(entity, "attribs", ()):
                value = _entity_text(attribute)
                if not value:
                    continue
                handle = _text(getattr(attribute.dxf, "handle", "")) or "NO_HANDLE"
                rows.append({
                    "text": value,
                    "context": context,
                    "layout": layout,
                    "block": nested or block_name,
                    "layer": _text(getattr(attribute.dxf, "layer", "")),
                    "root_block": root_block,
                    "point": _entity_point(attribute),
                    "source_ref": (
                        f"LAYOUT:{layout or '-'}:BLOCK:{nested or block_name}:ATTRIB:{handle}"
                    ),
                })
            rows.extend(_block_text_rows(
                doc, nested, context=context, layout=layout,
                root_block=root_block, visited=visited,
            ))
    return rows


def extract_embedded_text_evidence(doc: Any) -> list[dict[str, Any]]:
    """Read nested paperspace title blocks and ODA OLE fallback blocks."""
    rows: list[dict[str, Any]] = []
    referenced: set[str] = set()
    for layout in doc.layouts:
        layout_name = _text(getattr(layout, "name", ""))
        if layout_name.casefold() == "model":
            continue
        for entity in layout:
            value = _entity_text(entity)
            if value:
                rows.append({
                    "text": value, "context": "PAPERSPACE_TEXT", "layout": layout_name,
                    "block": "", "root_block": "", "point": _entity_point(entity),
                    "layer": _text(getattr(entity.dxf, "layer", "")),
                    "source_ref": f"LAYOUT:{layout_name}:{entity.dxftype()}:{entity.dxf.handle}",
                })
        for insert in layout.query("INSERT"):
            block_name = _text(getattr(insert.dxf, "name", ""))
            if not block_name:
                continue
            referenced.add(block_name)
            for attribute in getattr(insert, "attribs", ()):
                value = _entity_text(attribute)
                if not value:
                    continue
                handle = _text(getattr(attribute.dxf, "handle", "")) or "NO_HANDLE"
                rows.append({
                    "text": value,
                    "context": "PAPERSPACE_BLOCK",
                    "layout": layout_name,
                    "block": block_name,
                    "root_block": block_name,
                    "point": _entity_point(attribute),
                    "source_ref": f"LAYOUT:{layout_name}:BLOCK:{block_name}:ATTRIB:{handle}",
                })
            rows.extend(_block_text_rows(
                doc, block_name, context="PAPERSPACE_BLOCK", layout=layout_name,
                root_block=block_name,
            ))

    # ODA commonly preserves an embedded logo as OLE2FRAME while also leaving
    # an unreferenced A$C... vector/text block.  Recover its searchable text as
    # evidence only; the block never becomes delivery geometry.
    try:
        has_ole = any(bool(list(layout.query("OLE2FRAME"))) for layout in doc.layouts)
    except Exception:
        has_ole = False
    if has_ole:
        for block in doc.blocks:
            name = _text(getattr(block, "name", ""))
            if name in referenced or not name.upper().startswith("A$C"):
                continue
            rows.extend(_block_text_rows(
                doc, name, context="OLE_FALLBACK_BLOCK", root_block=name,
            ))

    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for row in rows:
        key = (
            _text(row.get("context")), _text(row.get("layout")),
            _text(row.get("block")), _text(row.get("text")),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return deduped


def _matching_orgs(value: str, registry: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    normalized = re.sub(r"[^A-Z0-9]+", " ", value.upper()).strip()
    matches = []
    for row in registry:
        for alias in row.get("aliases", []):
            token = re.sub(r"[^A-Z0-9]+", " ", str(alias).upper()).strip()
            if token and re.search(rf"(?<![A-Z0-9]){re.escape(token)}(?![A-Z0-9])", normalized):
                matches.append(row)
                break
    # The registry is ordered by explicit priority and alias specificity.  A
    # legal company name such as ``PT. FIBERHOME ...`` must not also create a
    # second generic ``FiberHome`` participant.
    return matches[:1]


_ORG_HINT = re.compile(
    r"\b(?:PT|LTD|LIMITED|LLC|INC|CORP(?:ORATION)?|COMPANY|GROUP|"
    r"SA|SARL|PLC)\b",
    re.I,
)
_NON_ORG_HINT = re.compile(
    r"\b(?:STREET|ROAD|AVENUE|FLOOR|TEL|FAX|EMAIL|DATE|REVISION|DRAWING|SCALE|"
    r"PROJECT\s+NAME|ADDRESS|KETERANGAN)\b",
    re.I,
)


def _looks_like_organization(value: str) -> bool:
    """Conservatively recognize an unknown company beside a role anchor."""
    clean = re.sub(r"\s+", " ", _text(value)).strip(" :-")
    if not clean or len(clean) > 120 or _NON_ORG_HINT.search(clean):
        return False
    if any(pattern.search(clean) for pattern, _ in _ROLE_ANCHORS):
        return False
    return bool(_ORG_HINT.search(clean))


def _context_key(row: Mapping[str, Any]) -> str:
    return "|".join((
        _text(row.get("context")) or "DWG_ANNOTATION",
        _text(row.get("layout")),
        _text(row.get("root_block") or row.get("block")),
    ))


def extract_project_participants(
    annotations: Sequence[CADPrimitive],
    embedded_text_evidence: Sequence[Mapping[str, Any]] | None = None,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve title participants without requiring a user-supplied company."""
    registry = _organization_registry(registry_path)
    candidates: dict[str, dict[str, Any]] = {}
    anchors: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    review: list[dict[str, Any]] = []

    def add_candidate(
        row: Mapping[str, Any],
        evidence: Mapping[str, Any],
        *,
        explicit_role: str = "",
    ) -> None:
        canonical = _text(row.get("canonical_name") or evidence.get("text")).strip(" :-")
        if not canonical:
            return
        category = _text(row.get("category"))
        if not category:
            category = (
                "ENGINEERING_SUPPLIER"
                if explicit_role == "ENGINEERING_SUPPLIER"
                else "NETWORK_OPERATOR"
            )
        current = candidates.setdefault(canonical, {
            "canonical_name": canonical,
            "category": category,
            "project_role": (
                explicit_role or (
                "ENGINEERING_SUPPLIER"
                if category == "ENGINEERING_SUPPLIER"
                else "NETWORK_OPERATOR_OWNER_CANDIDATE"
                )
            ),
            "confidence": (
                0.96 if explicit_role == "ENGINEERING_SUPPLIER"
                else 0.92 if explicit_role == "PROJECT_OWNER_OPERATOR"
                else 0.98 if category == "ENGINEERING_SUPPLIER"
                else 0.84
            ),
            "source_refs": [],
            "points": [],
            "contexts": [],
        })
        if explicit_role:
            current["project_role"] = explicit_role
            current["confidence"] = 0.96 if explicit_role == "ENGINEERING_SUPPLIER" else 0.92
        ref = _text(evidence.get("source_ref"))
        if ref and ref not in current["source_refs"]:
            current["source_refs"].append(ref)
        point = evidence.get("point")
        if isinstance(point, (list, tuple)) and len(point) >= 2:
            current["points"].append([float(point[0]), float(point[1])])
        context = _context_key(evidence)
        if context and context not in current["contexts"]:
            current["contexts"].append(context)

    # First collect role labels independently from the existing spatial
    # partition.  Some real title blocks share a CAD layer with the plan and
    # were historically labelled PHYSICAL, but their role words remain direct
    # DWG evidence.
    for row_index, annotation in enumerate(annotations):
        value = _text(annotation.text_content)
        if not value:
            continue
        point = [float(annotation.geometry.x), float(annotation.geometry.y)]
        source_ref = f"DWG_TEXT:{annotation.handle}"
        attrs = annotation.block_attrs or {}
        evidence_rows.append({
            "text": value,
            "point": point,
            "source_ref": source_ref,
            "context": "DWG_ANNOTATION",
            "spatial_role": _text(attrs.get("spatial_role") or attrs.get("layout_role")).upper(),
            "row_index": row_index,
        })

    for row_index, raw in enumerate(embedded_text_evidence or [], start=len(evidence_rows)):
        row = dict(raw)
        row["row_index"] = row_index
        evidence_rows.append(row)

    for row in evidence_rows:
        for pattern, anchor_role in _ROLE_ANCHORS:
            if pattern.search(_text(row.get("text"))):
                anchors.append({
                    "role": anchor_role,
                    "point": row.get("point"),
                    "source_ref": _text(row.get("source_ref")),
                    "context_key": _context_key(row),
                    "row_index": int(row.get("row_index", 0)),
                })

    def anchor_neighbour_limit(anchor: Mapping[str, Any]) -> float:
        distances: list[float] = []
        for row in evidence_rows:
            if _context_key(row) != anchor["context_key"]:
                continue
            if _text(row.get("source_ref")) == anchor["source_ref"]:
                continue
            if anchor.get("point") and row.get("point"):
                ax, ay = anchor["point"]
                rx, ry = row["point"]
                distance = ((rx - ax) ** 2 + (ry - ay) ** 2) ** 0.5
            else:
                distance = float(abs(int(row.get("row_index", 0)) - anchor["row_index"]))
            if distance > 0:
                distances.append(distance)
        if not distances:
            return 3.0
        return max(min(distances) * 3.0, 3.0 if not anchor.get("point") else 0.0)

    anchor_radius = 0.0
    if len(anchors) >= 2:
        distances = []
        for index, left in enumerate(anchors):
            if not left.get("point"):
                continue
            lx, ly = left["point"]
            for right in anchors[index + 1:]:
                if not right.get("point") or right["context_key"] != left["context_key"]:
                    continue
                rx, ry = right["point"]
                distances.append(((rx - lx) ** 2 + (ry - ly) ** 2) ** 0.5)
        # A company name normally sits in the adjacent title cell.  Three
        # anchor spacings accepts that cell but rejects distant legend rows.
        anchor_radius = max(distances, default=0.0) * 3.0

    for evidence in evidence_rows:
        role = _text(evidence.get("spatial_role")).upper()
        value = _text(evidence.get("text"))
        if not value:
            continue
        point = evidence.get("point")
        in_anchor_neighbourhood = bool(point) and any(
            anchor.get("point")
            and anchor["context_key"] == _context_key(evidence)
            and ((point[0] - anchor["point"][0]) ** 2 + (point[1] - anchor["point"][1]) ** 2) ** 0.5
            <= anchor_radius
            for anchor in anchors
        )
        embedded_title = _text(evidence.get("context")) in {"PAPERSPACE_BLOCK", "OLE_FALLBACK_BLOCK"}
        if role != "TITLE_BLOCK" and not in_anchor_neighbourhood and not embedded_title:
            continue
        for org in _matching_orgs(value, registry):
            if bool(org.get("title_candidate", True)):
                add_candidate(org, evidence)

    # A single role cell is sufficient to recover a registered company from
    # the same title context, even when region partitioning labelled that
    # company text as PHYSICAL.  Category compatibility prevents a nearby
    # supplier from being mistaken for the owner (and vice versa).
    for anchor in anchors:
        ranked_registered: list[tuple[float, Mapping[str, Any], Mapping[str, Any]]] = []
        for row in evidence_rows:
            if _context_key(row) != anchor["context_key"]:
                continue
            if _text(row.get("source_ref")) == anchor["source_ref"]:
                continue
            for org in _matching_orgs(_text(row.get("text")), registry):
                if not bool(org.get("title_candidate", True)):
                    continue
                category = _text(org.get("category"))
                if anchor["role"] == "PROJECT_OWNER_OPERATOR" and category != "NETWORK_OPERATOR":
                    continue
                if anchor["role"] == "ENGINEERING_SUPPLIER" and category != "ENGINEERING_SUPPLIER":
                    continue
                if anchor.get("point") and row.get("point"):
                    ax, ay = anchor["point"]
                    rx, ry = row["point"]
                    rank = ((rx - ax) ** 2 + (ry - ay) ** 2) ** 0.5
                else:
                    rank = abs(int(row.get("row_index", 0)) - anchor["row_index"])
                if rank > anchor_neighbour_limit(anchor):
                    continue
                ranked_registered.append((rank, row, org))
        if not ranked_registered:
            continue
        ranked_registered.sort(key=lambda item: (item[0], _text(item[2].get("canonical_name"))))
        best_rank = ranked_registered[0][0]
        best = [
            item for item in ranked_registered
            if abs(item[0] - best_rank) <= 1e-9
        ]
        if len({_text(item[2].get("canonical_name")) for item in best}) != 1:
            review.append({
                "reason": f"AMBIGUOUS_{anchor['role']}_NEIGHBOUR",
                "source_ref": anchor["source_ref"],
                "candidates": sorted({_text(item[2].get("canonical_name")) for item in best}),
            })
            continue
        _, row, org = best[0]
        add_candidate(org, row, explicit_role=anchor["role"])
        canonical = _text(org.get("canonical_name"))
        candidates[canonical]["source_refs"].append(anchor["source_ref"])

    # Role anchors are direct semantic evidence.  They may introduce a company
    # absent from the normalization registry, provided the neighbouring text
    # looks like a legal/technical organization name.
    used_unknown_refs: set[str] = set()
    for anchor in sorted(anchors, key=lambda item: 0 if item["role"] == "ENGINEERING_SUPPLIER" else 1):
        ranked: list[tuple[float, Mapping[str, Any]]] = []
        for row in evidence_rows:
            if _context_key(row) != anchor["context_key"]:
                continue
            ref = _text(row.get("source_ref"))
            if ref == anchor["source_ref"] or ref in used_unknown_refs:
                continue
            value = _text(row.get("text"))
            if _matching_orgs(value, registry) or not _looks_like_organization(value):
                continue
            if anchor.get("point") and row.get("point"):
                ax, ay = anchor["point"]
                rx, ry = row["point"]
                rank = ((rx - ax) ** 2 + (ry - ay) ** 2) ** 0.5
            else:
                rank = abs(int(row.get("row_index", 0)) - anchor["row_index"])
            if rank > anchor_neighbour_limit(anchor):
                continue
            ranked.append((rank, row))
        if not ranked:
            continue
        _, row = min(ranked, key=lambda item: item[0])
        add_candidate({}, row, explicit_role=anchor["role"])
        candidate = candidates[_text(row.get("text")).strip(" :-")]
        candidate["source_refs"].append(anchor["source_ref"])
        used_unknown_refs.add(_text(row.get("source_ref")))

    # A role label and company text in the same title block are stronger than
    # brand knowledge.  Assign the closest positioned candidate first.
    assigned: set[str] = set()
    for anchor in sorted(
        anchors,
        key=lambda item: 0 if item["role"] == "ENGINEERING_SUPPLIER" else 1,
    ):
        ranked = []
        if not anchor.get("point"):
            continue
        ax, ay = anchor["point"]
        for canonical, candidate in candidates.items():
            if canonical in assigned or not candidate["points"]:
                continue
            if anchor["context_key"] not in candidate["contexts"]:
                continue
            if (
                anchor["role"] == "ENGINEERING_SUPPLIER"
                and candidate["category"] != "ENGINEERING_SUPPLIER"
            ):
                continue
            if (
                anchor["role"] == "PROJECT_OWNER_OPERATOR"
                and candidate["category"] != "NETWORK_OPERATOR"
            ):
                continue
            distance = min(((px - ax) ** 2 + (py - ay) ** 2) ** 0.5 for px, py in candidate["points"])
            ranked.append((distance, canonical, candidate))
        if not ranked:
            continue
        _, canonical, candidate = min(ranked)
        candidate["project_role"] = anchor["role"]
        candidate["confidence"] = 0.96 if anchor["role"] == "ENGINEERING_SUPPLIER" else 0.92
        candidate["source_refs"].append(anchor["source_ref"])
        assigned.add(canonical)

    # OLE logo text has no usable drawing coordinate after some DWG→DXF
    # conversions.  A unique unmatched operator plus a unique unmatched owner
    # anchor is still a deterministic title-cell assignment.
    owner_anchor = any(item["role"] == "PROJECT_OWNER_OPERATOR" for item in anchors)
    if owner_anchor and not any(
        item["project_role"] == "PROJECT_OWNER_OPERATOR" for item in candidates.values()
    ):
        operators = [item for item in candidates.values() if item["category"] == "NETWORK_OPERATOR"]
        if len(operators) == 1:
            operators[0]["project_role"] = "PROJECT_OWNER_OPERATOR"
            operators[0]["confidence"] = 0.92
            operators[0]["source_refs"].extend(
                item["source_ref"]
                for item in anchors
                if item["role"] == "PROJECT_OWNER_OPERATOR"
            )

    participants = []
    for item in candidates.values():
        item = dict(item)
        item.pop("points", None)
        item.pop("contexts", None)
        item["source_refs"] = sorted(set(item["source_refs"]))
        participants.append(item)
    participants.sort(key=lambda item: (item["project_role"], item["canonical_name"]))
    explicit_operators = [
        item for item in participants if item["project_role"] == "PROJECT_OWNER_OPERATOR"
    ]
    operator_candidates = [
        item for item in participants if item["category"] == "NETWORK_OPERATOR"
    ]
    if len(explicit_operators) == 1:
        operator = explicit_operators[0]
    elif len(explicit_operators) > 1:
        operator = None
        review.append({"reason": "AMBIGUOUS_PROJECT_OWNER_OPERATOR", "candidates": [item["canonical_name"] for item in explicit_operators]})
    elif len(operator_candidates) == 1:
        operator = operator_candidates[0]
    else:
        operator = None
        if len(operator_candidates) > 1:
            review.append({"reason": "AMBIGUOUS_NETWORK_OPERATOR", "candidates": [item["canonical_name"] for item in operator_candidates]})

    explicit_suppliers = [
        item for item in participants if item["project_role"] == "ENGINEERING_SUPPLIER"
    ]
    if len(explicit_suppliers) == 1:
        supplier = explicit_suppliers[0]
    else:
        supplier = None
        if len(explicit_suppliers) > 1:
            review.append({"reason": "AMBIGUOUS_ENGINEERING_SUPPLIER", "candidates": [item["canonical_name"] for item in explicit_suppliers]})
    return {
        "source": "DWG_TITLE_BLOCK" if participants else "UNRESOLVED",
        "participants": participants,
        "operator": operator,
        "engineering_supplier": supplier,
        "review": review,
    }


def _feature_layer(feature: GISFeature) -> str:
    by_code = {
        "4102011": "SITE", "4103011": "BOITE", "4104011": "PTECH",
        "4203011": "CABLE", "4204011": "INFRASTRUCTURE",
    }
    return by_code.get(_text(feature.standard_code), _text(feature.feature_type or feature.layer).upper())


def _object_operator(feature: GISFeature, registry: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    props = feature.fixed_props or {}
    haystack = " | ".join(_text(props.get(name)) for name in (
        "SOURCE_LAYER", "LAYER", "DISPLAY_LABEL", "TEXT_LABELS", "ORIGINAL_ID",
    ))
    matches = [
        row for row in _matching_orgs(haystack, registry)
        if bool(row.get("object_owner_candidate", False))
    ]
    return matches[0] if matches else None


def _prepend_comment(props: dict[str, Any], token: str) -> str:
    current = _text(props.get("COMMENT"))
    if token in current:
        return current
    value = f"{token}; {current}" if current else token
    props["COMMENT"] = value
    return value


def _attach(
    feature: GISFeature,
    field: str,
    value: Any,
    *,
    level: str,
    source_type: str,
    rule_id: str,
    refs: Iterable[str],
    confidence: float,
    scope: str,
) -> None:
    feature.fixed_props[field] = value
    attach_field_evidence(feature, FieldEvidence(
        field=field, value=value, evidence_level=level,
        source_type=source_type, rule_id=rule_id,
        source_refs=tuple(refs), confidence=confidence, scope=scope,
    ))


def apply_project_participant_fields(
    features: Sequence[GISFeature],
    report: Mapping[str, Any] | None,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Fill lower-tier owner/manager defaults and retain supplier in COMMENT."""
    report = dict(report or {})
    operator = report.get("operator") or {}
    supplier = report.get("engineering_supplier") or {}
    registry = _organization_registry(registry_path)
    counts = {"project_defaults": 0, "object_overrides": 0, "supplier_comments": 0}
    operator_name = _text(operator.get("canonical_name"))
    operator_role = _text(operator.get("project_role"))
    operator_refs = tuple(operator.get("source_refs") or ())
    supplier_name = _text(supplier.get("canonical_name"))
    supplier_refs = tuple(supplier.get("source_refs") or ())

    for feature in features:
        if not isinstance(feature.fixed_props, dict):
            feature.fixed_props = {}
        props = feature.fixed_props
        layer = _feature_layer(feature)
        object_org = _object_operator(feature, registry)
        object_name = _text((object_org or {}).get("canonical_name"))

        if layer in _FORMAL_PARTICIPANT_FIELDS and object_name:
            source_ref = f"SOURCE_LAYER:{_text(props.get('SOURCE_LAYER') or props.get('LAYER'))}"
            for field in ("PROPRIETAIRE", "GESTIONNAIRE"):
                # Preserve an existing source/manual value.  Object evidence
                # overrides only the drawing-level default, which has not yet
                # been applied on this branch.
                if _text(props.get(field)):
                    continue
                _attach(
                    feature, field, object_name,
                    level="SOURCE_STRICT", source_type="SOURCE",
                    rule_id="OBJECT_OPERATOR_LABEL", refs=(source_ref,),
                    confidence=1.0, scope="OBJECT",
                )
            counts["object_overrides"] += 1
        elif layer in _FORMAL_PARTICIPANT_FIELDS and operator_name:
            explicit_owner = operator_role == "PROJECT_OWNER_OPERATOR"
            values = (
                ("PROPRIETAIRE", 0.92 if explicit_owner else 0.72),
                ("GESTIONNAIRE", 0.88 if explicit_owner else 0.84),
            )
            for field, confidence in values:
                if _text(props.get(field)):
                    continue
                _attach(
                    feature, field, operator_name,
                    level="RULE_INFERRED", source_type="PROJECT",
                    rule_id=(
                        "DWG_TITLE_PROJECT_OWNER_OPERATOR"
                        if explicit_owner else "DWG_TITLE_NETWORK_OPERATOR_DEFAULT"
                    ),
                    refs=operator_refs, confidence=confidence,
                    scope="DRAWING_PROJECT",
                )
            counts["project_defaults"] += 1

        if supplier_name:
            token = f"PROJECT_ENGINEERING_SUPPLIER={supplier_name}"
            _prepend_comment(props, token)
            _attach(
                feature, "PROJECT_ENGINEERING_SUPPLIER", supplier_name,
                level="RULE_INFERRED", source_type="PROJECT",
                rule_id="DWG_TITLE_ENGINEERING_SUPPLIER",
                refs=supplier_refs, confidence=float(supplier.get("confidence", 0.8)),
                scope="DRAWING_PROJECT",
            )
            counts["supplier_comments"] += 1
    return counts
