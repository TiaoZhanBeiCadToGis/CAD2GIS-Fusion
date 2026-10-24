"""Country-neutral field completion after all topology finalizers have run.

Late delivery finalizers may replace CABLE or INFRASTRUCTURE objects after the
ordinary profile field pass.  This module performs one audited, idempotent
convergence over the final object set without weakening strict identifiers or
topology fields.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Iterable, Mapping, Sequence

from pyproj import CRS, Geod

from .field_dependencies import reconcile_cable_material_fields
from .field_enrichment_support import new_report, reconcile, text
from .field_evidence import (
    FieldEvidence,
    backfill_audited_strict_field_evidence,
    evidence_for,
    field_evidence_index,
)
from .models import GISFeature
from .project_profile import feature_layer


PREFIX = "FINAL_CONVERGENCE_"
REVIEWABLE_COMMENT = "INFERRED_DEFAULTS=REVIEWABLE"
LEGACY_REVIEWABLE_COMMENT = (
    "SOFT_FIELD_INFERENCE=audited profile rule; reviewable and overridable"
)
COMMENT_LIMIT = 254


def _evidence(
    field: str,
    value: Any,
    suffix: str,
    refs: Iterable[str],
    *,
    source_type: str,
    confidence: float = 1.0,
    scope: str = "OBJECT",
) -> FieldEvidence:
    return FieldEvidence(
        field=field,
        value=value,
        evidence_level="RULE_INFERRED",
        source_type=source_type,
        rule_id=PREFIX + suffix,
        source_refs=tuple(dict.fromkeys(text(ref) for ref in refs if text(ref))),
        confidence=confidence,
        scope=scope,
    )


def _source_handles(feature: GISFeature) -> set[str]:
    props = feature.fixed_props
    values = props.get("SOURCE_CABLE_HANDLES") or []
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except (TypeError, ValueError):
            values = values.replace("&", "|").replace(";", "|").split("|")
    if not isinstance(values, (list, tuple, set)):
        values = []
    return {
        text(value)
        for value in (
            *values,
            props.get("SOURCE_CABLE_HANDLE"),
            props.get("SOURCE_HANDLE"),
            feature.handle,
        )
        if text(value)
    }


def _metric_length(
    feature: GISFeature, geometry_epsg: int | str | None,
) -> tuple[float, str] | None:
    geometry = feature.geometry
    if geometry is None or geometry.is_empty:
        return None
    crs_value = geometry_epsg or feature.source_crs or feature.fixed_props.get("SOURCE_CRS")
    if not crs_value:
        return None
    try:
        crs = CRS.from_user_input(crs_value)
    except (TypeError, ValueError):
        return None
    if crs.is_geographic:
        geod = crs.get_geod() if hasattr(crs, "get_geod") else Geod(ellps="WGS84")
        return round(abs(float(geod.geometry_length(geometry))), 3), (
            "GEODESIC_WGS84" if crs.to_epsg() == 4326 else "GEODESIC_SOURCE_CRS"
        )
    if not crs.is_projected or not crs.axis_info:
        return None
    metres = float(geometry.length) * float(crs.axis_info[0].unit_conversion_factor)
    return round(metres, 3), f"PROJECTED_EPSG_{crs.to_epsg() or text(crs_value)}"


def _related_cables(
    infrastructure: GISFeature,
    cable_by_code: Mapping[str, Sequence[GISFeature]],
    cable_by_handle: Mapping[str, Sequence[GISFeature]],
) -> list[GISFeature]:
    props = infrastructure.fixed_props
    candidates: dict[int, GISFeature] = {}
    direct = text(props.get("SOURCE_CABLE"))
    if direct:
        for cable in cable_by_code.get(direct, ()):
            candidates[id(cable)] = cable
        for cable in cable_by_handle.get(direct, ()):
            candidates[id(cable)] = cable
    for handle in _source_handles(infrastructure):
        for cable in cable_by_handle.get(handle, ()):
            candidates[id(cable)] = cable
    return sorted(
        candidates.values(),
        key=lambda item: (
            text(item.fixed_props.get("CODE")), text(item.handle),
        ),
    )


def _merge_dependency_report(report: dict[str, Any], dependency_report) -> None:
    for mutation in dependency_report.mutations:
        if mutation.old_value == mutation.new_value:
            continue
        report["filled"] += 1
        report["by_field"][mutation.field] = (
            report["by_field"].get(mutation.field, 0) + 1
        )
    report["invalidated"] += len(dependency_report.invalidated)
    report["conflicts"].extend({
        "handle": conflict.stable_key,
        "field": conflict.field,
        "reason": conflict.reason,
        "current": conflict.current_value,
        "proposed": conflict.proposed_value,
    } for conflict in dependency_report.conflicts)


def _mark_reviewable_cable_comment(cable: GISFeature) -> str:
    has_reviewable_default = any(
        evidence.evidence_level in {"RULE_INFERRED", "PROFILE_DEFAULT"}
        and evidence.confidence < 1.0
        for evidence in field_evidence_index(cable).values()
    )
    if not has_reviewable_default:
        return "unchanged"
    current = text(cable.fixed_props.get("COMMENT"))
    if REVIEWABLE_COMMENT in current:
        return "unchanged"
    if LEGACY_REVIEWABLE_COMMENT in current:
        candidate = current.replace(LEGACY_REVIEWABLE_COMMENT, REVIEWABLE_COMMENT)
    else:
        candidate = "; ".join(
            part for part in (current, REVIEWABLE_COMMENT) if part
        )
    if len(candidate) > COMMENT_LIMIT:
        return "omitted_due_length"
    cable.fixed_props["COMMENT"] = candidate
    return "updated"


def converge_final_fields(
    features: list[GISFeature],
    geometry_epsg: int | str | None,
) -> dict[str, Any]:
    """Complete auditable soft fields on the immutable final object set."""
    report = new_report()
    report["strict_evidence_migration"] = backfill_audited_strict_field_evidence(
        features,
    )
    _merge_dependency_report(
        report, reconcile_cable_material_fields(features),
    )

    cables = [item for item in features if feature_layer(item) == "CABLE"]
    marker_statuses = [_mark_reviewable_cable_comment(item) for item in cables]
    report["reviewable_comment_markers"] = {
        "updated": marker_statuses.count("updated"),
        "omitted_due_length": marker_statuses.count("omitted_due_length"),
    }
    cable_by_code: dict[str, list[GISFeature]] = defaultdict(list)
    cable_by_handle: dict[str, list[GISFeature]] = defaultdict(list)
    for cable in cables:
        code = text(cable.fixed_props.get("CODE"))
        if code:
            cable_by_code[code].append(cable)
        for handle in _source_handles(cable):
            cable_by_handle[handle].append(cable)

    for infrastructure in (
        item for item in features if feature_layer(item) == "INFRASTRUCTURE"
    ):
        props = infrastructure.fixed_props
        proposals: dict[str, FieldEvidence] = {}
        code = text(props.get("CODE"))
        if code:
            proposals["NOM"] = _evidence(
                "NOM", code, "NAME_FROM_FORMAL_CODE",
                (f"INFRASTRUCTURE_CODE:{code}",),
                source_type="TOPOLOGY",
            )

        length_result = _metric_length(infrastructure, geometry_epsg)
        if length_result is not None:
            length, source = length_result
            proposals["LONGUEUR"] = _evidence(
                "LONGUEUR", length, "METRIC_LENGTH",
                (f"CRS:{geometry_epsg or infrastructure.source_crs}",),
                source_type="GEOMETRY",
            )

        related = _related_cables(
            infrastructure, cable_by_code, cable_by_handle,
        )
        roles = {
            text(cable.fixed_props.get("TYPE_CABLE")).upper()
            for cable in related
            if text(cable.fixed_props.get("TYPE_CABLE"))
        }
        if len(roles) == 1:
            role = next(iter(roles))
            refs = tuple(
                f"CABLE_CODE:{text(cable.fixed_props.get('CODE'))}"
                for cable in related
                if text(cable.fixed_props.get("CODE"))
            )
            proposals["TYPE_LOG"] = _evidence(
                "TYPE_LOG", role, "UNIQUE_CARRIED_CABLE_ROLE", refs,
                source_type="TOPOLOGY", scope="CARRIER_RELATION",
            )
        elif len(roles) > 1 and not text(props.get("TYPE_LOG")):
            report["unresolved"].append({
                "handle": infrastructure.handle,
                "field": "TYPE_LOG",
                "reason": "CONFLICTING_CARRIED_CABLE_ROLES",
                "candidate_roles": sorted(roles),
            })

        reconcile(
            infrastructure,
            proposals,
            ("NOM", "LONGUEUR", "TYPE_LOG"),
            PREFIX,
            report,
        )
        role_evidence = evidence_for(infrastructure, "TYPE_LOG")
        if (role_evidence is not None
                and role_evidence.rule_id == PREFIX + "UNIQUE_CARRIED_CABLE_ROLE"
                and props.get("TYPE_LOG") == role_evidence.value
                and props.get("TYPE_LOG_NULL_REASON") == "NO_UNIQUE_INFRA_NETWORK_ROLE_EVIDENCE"):
            props.pop("TYPE_LOG_NULL_REASON")
        length_evidence = evidence_for(infrastructure, "LONGUEUR")
        if (
            length_result is not None
            and length_evidence is not None
            and length_evidence.rule_id == PREFIX + "METRIC_LENGTH"
            and props.get("LONGUEUR") == length_result[0]
        ):
            props["LENGTH_SOURCE"] = length_result[1]

    report["by_field"] = dict(sorted(report["by_field"].items()))
    return report
