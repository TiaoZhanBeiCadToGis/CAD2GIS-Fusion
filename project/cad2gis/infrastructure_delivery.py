"""Profile-scoped finalization of deliverable infrastructure identities."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from shapely.geometry import Point

from .field_evidence import FieldEvidence, attach_field_evidence
from .models import GISFeature
from .project_profile import ManifestRecord, feature_layer, stable_feature_key


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _source_handle(feature: GISFeature) -> str:
    return _text((feature.fixed_props or {}).get("SOURCE_HANDLE") or feature.handle)


def _refs(value: Any) -> set[str]:
    if isinstance(value, (list, tuple, set)):
        return {_text(item) for item in value if _text(item)}
    raw = _text(value)
    if not raw:
        return set()
    try:
        decoded = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        decoded = None
    if isinstance(decoded, list):
        return {_text(item) for item in decoded if _text(item)}
    return {_text(item) for item in raw.split(",") if _text(item)}


@dataclass
class InfrastructureReport:
    manifest: list[ManifestRecord] = field(default_factory=list)
    assigned_codes: int = 0
    assigned_names: int = 0
    assigned_endpoints: int = 0
    assigned_roles: int = 0
    reviews: list[dict[str, Any]] = field(default_factory=list)


def _evidence(
    feature: GISFeature,
    field_name: str,
    value: Any,
    *,
    level: str,
    source_type: str,
    rule_id: str,
    refs: Sequence[str],
    scope: str = "DRAWING_PROFILE",
) -> None:
    attach_field_evidence(feature, FieldEvidence(
        field=field_name,
        value=value,
        evidence_level=level,
        source_type=source_type,
        rule_id=rule_id,
        source_refs=tuple(_text(item) for item in refs if _text(item)),
        confidence=1.0,
        scope=scope,
    ))


def _format_code(config: Mapping[str, Any], sequence: int) -> str:
    width = int(config.get("sequence_width") or 6)
    values = {
        "PREFIX": _text(config.get("code_prefix") or "INF"),
        "PROJECT_CODE": _text(config.get("project_code")),
        "SEQ": str(sequence).zfill(width),
    }
    result = _text(config.get("code_template") or "{PREFIX}-{PROJECT_CODE}-{SEQ}")
    for name, value in values.items():
        result = result.replace("{" + name + "}", value)
    return re.sub(r"[-_/]{2,}", "-", result).strip("-_/ ")


def _sequence_from_record(record: ManifestRecord) -> int | None:
    if record.sequence is not None:
        return int(record.sequence)
    match = re.search(r"(\d+)$", _text(record.code))
    return int(match.group(1)) if match else None


def _endpoint_candidates(
    point: Point,
    ptech: Sequence[GISFeature],
    tolerance: float,
) -> list[GISFeature]:
    return [
        item for item in ptech
        if item.geometry is not None and not item.geometry.is_empty
        and item.geometry.distance(point) <= tolerance
    ]


def _assign_endpoints(
    infra: GISFeature,
    ptech: Sequence[GISFeature],
    tolerance: float,
    report: InfrastructureReport,
) -> None:
    geometry = infra.geometry
    if geometry is None or geometry.is_empty or not hasattr(geometry, "coords"):
        return
    coordinates = list(geometry.coords)
    if len(coordinates) < 2:
        return
    for field_name, coordinate in (
        ("ORIGINE", coordinates[0]), ("EXTREMITE", coordinates[-1]),
    ):
        candidates = _endpoint_candidates(Point(coordinate), ptech, tolerance)
        if len(candidates) != 1:
            if len(candidates) > 1:
                report.reviews.append({
                    "reason": "AMBIGUOUS_PTECH_ENDPOINT",
                    "stable_key": stable_feature_key(infra),
                    "field": field_name,
                    "candidate_handles": sorted(_source_handle(item) for item in candidates),
                })
            continue
        target = candidates[0]
        code = _text((target.fixed_props or {}).get("CODE"))
        if not code:
            report.reviews.append({
                "reason": "PTECH_ENDPOINT_WITHOUT_CODE",
                "stable_key": stable_feature_key(infra),
                "field": field_name,
                "candidate_handles": [_source_handle(target)],
            })
            continue
        if _text(infra.fixed_props.get(field_name)) != code:
            infra.fixed_props[field_name] = code
            report.assigned_endpoints += 1
        _evidence(
            infra, field_name, code,
            level="TOPOLOGY_STRICT", source_type="TOPOLOGY",
            rule_id="UNIQUE_INFRA_PTECH_ENDPOINT",
            refs=(_source_handle(infra), _source_handle(target)), scope="OBJECT",
        )


def _assign_role(
    infra: GISFeature,
    cables: Sequence[GISFeature],
    report: InfrastructureReport,
) -> None:
    props = infra.fixed_props
    referenced = _refs(props.get("SOURCE_CABLE_HANDLES"))
    candidates = [item for item in cables if _source_handle(item) in referenced]
    roles = {
        _text((item.fixed_props or {}).get("TYPE_CABLE")).upper()
        for item in candidates
        if _text((item.fixed_props or {}).get("TYPE_CABLE")).upper()
        in {"TRANSPORT", "DISTRIBUTION", "RACCORDEMENT"}
    }
    if not roles and infra.geometry is not None:
        spatial = [
            item for item in cables
            if item.geometry is not None
            and (
                infra.geometry.hausdorff_distance(item.geometry) <= 1e-9
                or (
                    infra.geometry.length > 0
                    and infra.geometry.intersection(item.geometry).length
                    / infra.geometry.length >= 0.999999
                )
            )
        ]
        candidates = list({id(item): item for item in [*candidates, *spatial]}.values())
    roles = {
        _text((item.fixed_props or {}).get("TYPE_CABLE")).upper()
        for item in candidates
        if _text((item.fixed_props or {}).get("TYPE_CABLE")).upper()
        in {"TRANSPORT", "DISTRIBUTION", "RACCORDEMENT"}
    }
    if len(roles) != 1:
        return
    role = next(iter(roles))
    if _text(props.get("TYPE_LOG")).upper() != role:
        props["TYPE_LOG"] = role
        report.assigned_roles += 1
    refs = tuple(sorted(stable_feature_key(item) for item in candidates))
    _evidence(
        infra, "TYPE_LOG", role,
        level="RULE_INFERRED", source_type="TOPOLOGY",
        rule_id="UNIQUE_CARRIED_CABLE_ROLE", refs=refs, scope="OBJECT",
    )


def prepare_infrastructure_delivery(
    features: list[GISFeature],
    config: Mapping[str, Any],
    previous_manifest: Mapping[str, ManifestRecord] | None,
    review_features: list[GISFeature] | None,
) -> InfrastructureReport:
    """Assign stable project identities and evidence-backed INF relations."""
    del review_features  # Review details are emitted in the structured report.
    report = InfrastructureReport()
    if not bool(config.get("enabled", False)):
        return report

    previous_manifest = previous_manifest or {}
    infrastructure = [item for item in features if feature_layer(item) == "INFRASTRUCTURE"]
    ptech = [item for item in features if feature_layer(item) == "PTECH"]
    cables = [item for item in features if feature_layer(item) == "CABLE"]
    tolerance = float(config.get("endpoint_tolerance") or 0.01)

    for item in infrastructure:
        if not isinstance(item.fixed_props, dict):
            item.fixed_props = {}
        _assign_endpoints(item, ptech, tolerance, report)
        _assign_role(item, cables, report)
        if _text(item.fixed_props.get("TYPE")):
            _evidence(
                item, "TYPE", item.fixed_props["TYPE"],
                level="SOURCE_STRICT", source_type="SOURCE",
                rule_id="SOURCE_INFRASTRUCTURE_TYPE",
                refs=(_source_handle(item),), scope="DRAWING_PROFILE",
            )

    if bool(config.get("allow_single_drawing_role_fallback", False)):
        role_cables = [
            item for item in cables
            if _text((item.fixed_props or {}).get("TYPE_CABLE")).upper()
            in {"TRANSPORT", "DISTRIBUTION", "RACCORDEMENT"}
        ]
        drawing_roles = {
            _text(item.fixed_props.get("TYPE_CABLE")).upper()
            for item in role_cables
        }
        if len(drawing_roles) == 1:
            role = next(iter(drawing_roles))
            refs = tuple(sorted(stable_feature_key(item) for item in role_cables))
            for item in infrastructure:
                if _text(item.fixed_props.get("TYPE_LOG")):
                    continue
                item.fixed_props["TYPE_LOG"] = role
                report.assigned_roles += 1
                _evidence(
                    item, "TYPE_LOG", role,
                    level="RULE_INFERRED", source_type="TOPOLOGY",
                    rule_id="SINGLE_EVIDENCED_DRAWING_CABLE_ROLE",
                    refs=refs, scope="DRAWING_PROFILE",
                )

    frozen_sequences = [
        sequence for key, record in previous_manifest.items()
        if any(stable_feature_key(item) == key for item in infrastructure)
        for sequence in [_sequence_from_record(record)] if sequence is not None
    ]
    next_sequence = max(frozen_sequences, default=0) + 1
    ordered = sorted(infrastructure, key=lambda item: (
        _text(item.fixed_props.get("ROOT_TREE")),
        _text(item.fixed_props.get("TYPE_LOG")),
        _text(item.fixed_props.get("ORIGINE")),
        _text(item.fixed_props.get("EXTREMITE")),
        stable_feature_key(item),
    ))
    for item in ordered:
        props = item.fixed_props
        key = stable_feature_key(item)
        frozen = previous_manifest.get(key)
        sequence = _sequence_from_record(frozen) if frozen else None
        code = _text(frozen.code) if frozen else _text(props.get("CODE"))
        if not code:
            sequence = next_sequence
            next_sequence += 1
            code = _format_code(config, sequence)
            report.assigned_codes += 1
        props["CODE"] = code
        props["CODE_SOURCE"] = "TOPOLOGY_PROJECT_DERIVED"
        props["CODE_RULE_ID"] = "STABLE_INFRASTRUCTURE_IDENTITY"
        props["CODE_STATUS"] = "CONFIRMED"
        props["INF_CODE_SEQUENCE"] = sequence
        item.instance_id = code
        _evidence(
            item, "CODE", code,
            level="TOPOLOGY_STRICT", source_type="TOPOLOGY",
            rule_id="STABLE_INFRASTRUCTURE_IDENTITY",
            refs=(key, _source_handle(item)), scope="DRAWING_PROFILE",
        )
        if not _text(props.get("NOM")):
            props["NOM"] = code
            props["NOM_STATUS"] = "CODE_FALLBACK"
            report.assigned_names += 1
        _evidence(
            item, "NOM", props["NOM"],
            level="RULE_INFERRED", source_type="PROJECT",
            rule_id="NOM_FROM_CONFIRMED_CODE", refs=(code,),
        )
        report.manifest.append(ManifestRecord(
            stable_key=key,
            source_file=Path(item.source_file).name,
            layer="INFRASTRUCTURE",
            source_handle=_source_handle(item),
            code=code,
            rule_id="STABLE_INFRASTRUCTURE_IDENTITY",
            sequence=sequence,
        ))
    return report
