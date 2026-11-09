"""Build bounded AI evidence from a frozen design workspace."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from hashlib import sha256
import math
from typing import Any

from shapely.geometry.base import BaseGeometry

from cad2gis.knowledge.models import StandardChunk

from .models import EvidencePacket


_ATTRIBUTE_KEYS = frozenset({
    "TYPE", "TYPE_IMB", "TYPE_BOITE", "TYPE_PTECH", "TYPE_CABLE",
    "STATUT", "STATUS", "NATURE", "ROLE", "CABLE_ROLE", "MODE_POSE",
    "CAPACITY", "CAPACITE", "NB_FIBRE", "NB_FIBRES", "FIBER_COUNT",
    "ORIGINE", "EXTREMITE", "ORIGIN", "DESTINATION", "BOITE", "PTECH",
})
_MAX_RELATED_PATHS_PER_SELECTED_OBJECT = 4


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if value != value:
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _fact_ref(layer: str, row: Mapping[str, Any]) -> str | None:
    identity = _text(row.get("CODE")) or _text(row.get("HANDLE"))
    return f"{layer}:{identity}" if identity else None


def _geometry_summary(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, BaseGeometry) or value.is_empty:
        return None
    bounds = [float(item) for item in value.bounds]
    if not all(math.isfinite(item) for item in bounds):
        return None
    summary: dict[str, Any] = {
        "geometry_type": value.geom_type,
        "bounds": bounds,
        "source_wkb_sha256": sha256(value.wkb).hexdigest().upper(),
    }
    try:
        coordinates = value.coords if value.geom_type in {"Point", "LineString", "LinearRing"} else None
    except (AttributeError, NotImplementedError):
        coordinates = None
    if coordinates is not None:
        points = list(coordinates)
        if points:
            summary["endpoints"] = [list(points[0][:2]), list(points[-1][:2])]
    return summary


def _fact_record(layer: str, row: Mapping[str, Any]) -> dict[str, Any] | None:
    object_ref = _fact_ref(layer, row)
    if object_ref is None:
        return None
    attributes: dict[str, Any] = {}
    for key in sorted(_ATTRIBUTE_KEYS):
        if key not in row:
            continue
        value = row[key]
        if hasattr(value, "item"):
            try:
                value = value.item()
            except (TypeError, ValueError):
                pass
        if isinstance(value, (str, int, float, bool)) and _text(value):
            attributes[key] = value
    record: dict[str, Any] = {
        "object_ref": object_ref,
        "layer": layer,
        "attributes": attributes,
    }
    geometry = _geometry_summary(row.get("geometry"))
    if geometry is not None:
        record["geometry_summary"] = geometry
    return record


def _all_rows(package) -> dict[str, tuple[Mapping[str, Any], dict[str, Any]]]:
    rows: dict[str, tuple[Mapping[str, Any], dict[str, Any]]] = {}
    for layer, frame in package.layers.items():
        for _, feature in frame.iterrows():
            row = feature.to_dict()
            record = _fact_record(str(layer), row)
            if record is not None:
                rows[record["object_ref"]] = (row, record)
    return rows


def _relation_record(relation: Any) -> tuple[str, str, dict[str, Any]] | None:
    source_layer = _text(getattr(relation, "source_layer", None))
    source_code = _text(getattr(relation, "source_code", None))
    target_layer = _text(getattr(relation, "target_layer", None))
    target_code = _text(getattr(relation, "target_object_code", None))
    if not all((source_layer, source_code, target_layer, target_code)):
        return None
    source_ref = f"{source_layer}:{source_code}"
    target_ref = f"{target_layer}:{target_code}"
    identity = "|".join((source_ref, target_ref, _text(getattr(relation, "rule_id", ""))))
    record = {
        "path_id": "NP-" + sha256(identity.encode("utf-8")).hexdigest()[:20].upper(),
        "source_ref": source_ref,
        "target_ref": target_ref,
        "relation_type": _text(getattr(relation, "relation_type", "")),
        "confirmation_status": _text(getattr(relation, "confirmation_status", "")),
        "rule_id": _text(getattr(relation, "rule_id", "")),
    }
    return source_ref, target_ref, record


def _current_review(workspace, refs: set[str], rule_ids: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        from cad2gis.review.workspace import ReviewWorkspace, ReviewWorkspaceError

        summary = ReviewWorkspace.open(workspace.root).summary()
    except (FileNotFoundError, ReviewWorkspaceError):
        return [], ["CURRENT_REVIEW_NOT_AVAILABLE"]
    findings = []
    for item in summary.get("findings", []):
        item_refs = set(item.get("feature_refs", []))
        if item_refs & refs:
            findings.append({
                key: item.get(key) for key in (
                    "finding_id", "rule_id", "status", "severity", "summary",
                    "feature_refs", "evidence", "expected", "actual", "remediation",
                )
            })
    return findings, []


def build_evidence_packet(
    workspace,
    selected_gap_ids: Sequence[str],
    standard_chunks: Sequence[StandardChunk],
) -> EvidencePacket:
    package, _conversion, profile = workspace._load_or_freeze_input()
    inventory = workspace._validated_inventory(package, profile)
    selected = inventory.select(selected_gap_ids)
    selected_refs = {ref for gap in selected for ref in gap.object_ids}
    rows = _all_rows(package)

    parsed_relations: list[tuple[str, str, dict[str, Any]]] = []
    for relation in package.relations:
        parsed = _relation_record(relation)
        if parsed is None:
            continue
        parsed_relations.append(parsed)

    # Keep exact selected-to-selected relations first.  For a selected object
    # without such a relation (for example a CABLE gap), admit only a bounded
    # one-hop neighbourhood.  A high-degree BOITE must not pull every other
    # served premise into an unrelated customer's model prompt.
    chosen: dict[str, tuple[str, str, dict[str, Any]]] = {}
    covered: set[str] = set()
    for source_ref, target_ref, record in parsed_relations:
        if source_ref in selected_refs and target_ref in selected_refs:
            chosen[record["path_id"]] = (source_ref, target_ref, record)
            covered.update((source_ref, target_ref))
    for selected_ref in sorted(selected_refs - covered):
        adjacent = sorted(
            (
                item for item in parsed_relations
                if selected_ref in item[:2]
            ),
            key=lambda item: item[2]["path_id"],
        )
        for source_ref, target_ref, record in adjacent[
            :_MAX_RELATED_PATHS_PER_SELECTED_OBJECT
        ]:
            chosen[record["path_id"]] = (source_ref, target_ref, record)

    reachable = set(selected_refs)
    network_paths: list[dict[str, Any]] = []
    for source_ref, target_ref, record in chosen.values():
        reachable.update((source_ref, target_ref))
        network_paths.append(record)

    fact_objects = [rows[ref][1] for ref in sorted(reachable) if ref in rows]
    for fact in fact_objects:
        related = [gap for gap in selected if fact["object_ref"] in gap.object_ids]
        fact["selected_gap_kinds"] = sorted({gap.kind.value for gap in related})
        fact["selected_gap_ids"] = [gap.gap_id for gap in related]
    unavailable = [
        item for gap in selected for item in gap.blocking_inputs
    ]
    if not standard_chunks:
        unavailable.append("NO_APPLICABLE_STANDARD_REFERENCE: data-grounded planning only; safety compliance unverified")
    missing_refs = sorted(reachable - set(rows))
    unavailable.extend(f"FACT_OBJECT_NOT_AVAILABLE:{ref}" for ref in missing_refs)
    unavailable.extend(
        f"INPUT_ISSUE:{_text(getattr(issue, 'code', 'UNKNOWN'))}" for issue in package.issues
    )

    latest = workspace._latest_gap_decisions(inventory)
    decisions = [latest[gap.gap_id].to_record() for gap in selected if gap.gap_id in latest]
    findings, review_unavailable = _current_review(
        workspace, reachable, {gap.rule_id for gap in selected}
    )
    unavailable.extend(review_unavailable)

    gpkg_files = [item for item in package.manifest.files if item.role == "GPKG"]
    if len(gpkg_files) != 1:
        raise ValueError("AI_EVIDENCE_GPKG_AMBIGUOUS")
    chunks = [chunk.to_record() for chunk in standard_chunks]
    return EvidencePacket.create(
        input_version=package.manifest.conversion_run_id,
        input_sha256=gpkg_files[0].sha256,
        profile=package.manifest.project_profile,
        crs_status=package.manifest.crs_status,
        selected_gap_ids=tuple(gap.gap_id for gap in selected),
        fact_objects=fact_objects,
        network_paths=sorted(network_paths, key=lambda item: item["path_id"]),
        review_findings=findings,
        user_decisions=decisions,
        standard_chunks=chunks,
        unavailable_evidence=unavailable,
    )


__all__ = ["build_evidence_packet"]
