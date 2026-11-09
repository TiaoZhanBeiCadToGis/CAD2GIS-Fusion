"""Read-only fusion audits attached to the current delivery pipeline."""

from __future__ import annotations

import json
from typing import Iterable

from .context import PipelineContext
from .exceptions import CAD2GISError
from .field_dependency_audit import (
    audit_code_dependencies,
    audit_field_decisions,
)
from .fibre_allocation_audit import audit_fibre_allocations
from .models import GISFeature
from .relation_audit import audit_network_relations


def snapshot_business_state(features: Iterable[GISFeature]) -> tuple[tuple[str, ...], ...]:
    """Return a deterministic snapshot of every exported field and geometry."""
    rows: list[tuple[str, ...]] = []
    for feature in features:
        geometry = feature.geometry
        rows.append((
            str(feature.standard_code or ""),
            str(feature.handle or ""),
            geometry.wkb_hex if geometry is not None else "",
            json.dumps(
                feature.to_geojson_properties(),
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            ),
        ))
    return tuple(sorted(rows))


def run_relation_audit(
    ctx: PipelineContext,
    tolerance: float,
) -> dict[str, object]:
    """Audit current network relations and fail if any formal feature changed."""
    before = snapshot_business_state(ctx.gis_features)
    result = audit_network_relations(
        ctx.gis_features,
        ctx.network_edges,
        tolerance=tolerance,
    )
    after = snapshot_business_state(ctx.gis_features)
    if after != before:
        raise CAD2GISError("融合关系审计违反只读约束：正式要素发生变化")

    stats = result.to_stats()
    ctx.stats.setdefault("fusion_audit", {})["relations"] = stats
    return stats


def run_field_decision_audit(
    ctx: PipelineContext,
    before: dict[str, dict[str, object]],
    events: Iterable[dict[str, object]],
) -> list[dict[str, object]]:
    """Record field-event reconciliation while enforcing audit read-onlyness."""
    business_before = snapshot_business_state(ctx.gis_features)
    decisions = audit_field_decisions(before, ctx.gis_features, events)
    if snapshot_business_state(ctx.gis_features) != business_before:
        raise CAD2GISError("融合字段决策审计违反只读约束：正式要素发生变化")
    ctx.stats.setdefault("fusion_audit", {})["field_decisions"] = decisions
    return decisions


def run_code_dependency_audit(ctx: PipelineContext) -> dict[str, object]:
    """Record CODE dependency issues while enforcing audit read-onlyness."""
    business_before = snapshot_business_state(ctx.gis_features)
    result = audit_code_dependencies(ctx.gis_features)
    if snapshot_business_state(ctx.gis_features) != business_before:
        raise CAD2GISError("融合 CODE 依赖审计违反只读约束：正式要素发生变化")
    ctx.stats.setdefault("fusion_audit", {})["code_dependencies"] = result
    return result


def run_fibre_allocation_audit(ctx: PipelineContext) -> dict[str, object]:
    """Record CODE-first fibre candidates while enforcing read-onlyness."""
    business_before = snapshot_business_state(ctx.gis_features)
    result = audit_fibre_allocations(ctx.annotations, ctx.gis_features)
    if snapshot_business_state(ctx.gis_features) != business_before:
        raise CAD2GISError("融合纤芯审计违反只读约束：正式要素发生变化")
    ctx.stats.setdefault("fusion_audit", {})["fibre_allocations"] = result
    return result
