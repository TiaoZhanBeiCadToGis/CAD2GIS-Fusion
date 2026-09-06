"""Auditable dependency recalculation for telecom design fields."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

import yaml

from .field_evidence import (
    FieldEvidence,
    attach_field_evidence,
    evidence_for,
    invalidate_field_evidence,
)
from .models import GISFeature
from .multi_root_cable_delivery import is_optical_cable


AUTOMATIC_LEVELS = {"RULE_INFERRED", "PROFILE_DEFAULT"}
RECALCULABLE_LEVELS = AUTOMATIC_LEVELS | {"TOPOLOGY_STRICT"}
BUSINESS_LAYER_BY_CODE = {
    "4101011": "IMB", "4102011": "SITE", "4103011": "BOITE",
    "4104011": "PTECH", "4203011": "CABLE",
    "4204011": "INFRASTRUCTURE", "4304011": "ZPM", "4305011": "ZNRO",
}


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _layer(feature: GISFeature) -> str:
    return BUSINESS_LAYER_BY_CODE.get(
        str(feature.standard_code), _text(feature.feature_type or feature.layer).upper(),
    )


def _stable_key(feature: GISFeature) -> str:
    from .project_profile import stable_feature_key
    return stable_feature_key(feature)


def _positive_int(value: Any) -> Optional[int]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0 or not number.is_integer():
        return None
    return int(number)


@dataclass(frozen=True)
class FieldMutation:
    stable_key: str
    field: str
    old_value: Any
    new_value: Any
    rule_id: str


@dataclass(frozen=True)
class FieldConflict:
    stable_key: str
    field: str
    current_value: Any
    proposed_value: Any
    reason: str


@dataclass
class DependencyReport:
    mutations: list[FieldMutation] = field(default_factory=list)
    conflicts: list[FieldConflict] = field(default_factory=list)
    invalidated: list[FieldEvidence] = field(default_factory=list)


def load_field_dependency_contract(
    path: Optional[str | Path] = None,
) -> dict[str, Any]:
    source = (
        Path(path)
        if path is not None
        else Path(__file__).resolve().parents[1] / "config" / "field_dependencies.yaml"
    )
    data = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"字段依赖配置必须是映射: {source}")
    return data


def _record_mutation(
    feature: GISFeature,
    field_name: str,
    value: Any,
    evidence: FieldEvidence,
    report: DependencyReport,
) -> None:
    props = feature.fixed_props
    old = props.get(field_name)
    if old == value and evidence_for(feature, field_name) == evidence.normalized():
        return
    props[field_name] = value
    attach_field_evidence(feature, evidence)
    report.mutations.append(FieldMutation(
        _stable_key(feature), field_name, old, value, evidence.rule_id,
    ))


def _derived_evidence(
    feature: GISFeature,
    field_name: str,
    value: Any,
    *,
    level: str,
    rule_id: str,
    source_refs: Iterable[str],
    confidence: float = 1.0,
) -> FieldEvidence:
    return FieldEvidence(
        field=field_name,
        value=value,
        evidence_level=level,
        source_type="PROJECT" if level == "PROFILE_DEFAULT" else "TOPOLOGY",
        rule_id=rule_id,
        source_refs=tuple(source_refs) or (_stable_key(feature),),
        confidence=confidence,
        scope="DRAWING_PROFILE" if level == "PROFILE_DEFAULT" else "OBJECT",
    )


def _is_automatic(feature: GISFeature, field_name: str) -> bool:
    current = evidence_for(feature, field_name)
    if current is None:
        return feature.fixed_props.get(field_name) in (None, "")
    return current.evidence_level in AUTOMATIC_LEVELS


def _strictly_evidenced(feature: GISFeature, field_name: str) -> bool:
    current = evidence_for(feature, field_name)
    return current is not None and current.evidence_level in {
        "SOURCE_STRICT", "TOPOLOGY_STRICT", "HUMAN_CONFIRMED",
    }


def _conflict(
    feature: GISFeature,
    field_name: str,
    proposed: Any,
    reason: str,
    report: DependencyReport,
) -> None:
    report.conflicts.append(FieldConflict(
        _stable_key(feature), field_name,
        feature.fixed_props.get(field_name), proposed, reason,
    ))


def _reconcile_cable_materials(
    cable: GISFeature,
    contract: Mapping[str, Any],
    report: DependencyReport,
) -> None:
    fields = contract.get("material_fields") or {}
    capacity_field = _text(fields.get("capacity") or "CAPACITE")
    module_field = _text(fields.get("module") or "MODULO")
    tube_field = _text(fields.get("tube_count") or "TUBE_COUNT")
    used_field = _text(fields.get("used") or "NB_FIBRE_UTIL")
    available_field = _text(fields.get("available") or "NB_FIBRE_DISP")
    props = cable.fixed_props
    capacity = _positive_int(props.get(capacity_field))
    module = _positive_int(props.get(module_field))
    optical = is_optical_cable(cable)

    module_default = contract.get("default_module") or {}
    default_module = _positive_int(module_default.get("value"))
    if (
        optical
        and capacity
        and default_module
        and capacity % default_module == 0
        and _strictly_evidenced(cable, capacity_field)
        and _is_automatic(cable, module_field)
    ):
        _record_mutation(
            cable, module_field, default_module,
            _derived_evidence(
                cable, module_field, default_module, level="PROFILE_DEFAULT",
                rule_id=_text(
                    module_default.get("rule_id")
                    or "DEFAULT_12_FIBRES_PER_TUBE"
                ),
                source_refs=(capacity_field, "FIELD_DEPENDENCY_CONTRACT"),
                confidence=float(module_default.get("confidence", 0.55)),
            ), report,
        )
        module = default_module

    if capacity and module:
        if capacity % module == 0:
            tubes = capacity // module
            if _is_automatic(cable, tube_field):
                _record_mutation(
                    cable, tube_field, tubes,
                    _derived_evidence(
                        cable, tube_field, tubes, level="RULE_INFERRED",
                        rule_id="CAPACITY_DIV_MODULE",
                        source_refs=(capacity_field, module_field),
                    ), report,
                )
            elif props.get(tube_field) != tubes:
                _conflict(cable, tube_field, tubes, "CONFIRMED_TUBE_COUNT_CONFLICT", report)
        else:
            _conflict(cable, tube_field, None, "CAPACITY_NOT_DIVISIBLE_BY_MODULE", report)

    planned_status = _text(contract.get("planned_status") or "EN PROJET").upper()
    status = _text(props.get("STATUT")).upper()
    planned_property = contract.get("planned_property") or {}
    property_field = _text(planned_property.get("field") or "TYPE_PROP")
    if status != planned_status:
        for field_name in (used_field, available_field, property_field):
            current = evidence_for(cable, field_name)
            if current and current.evidence_level == "PROFILE_DEFAULT":
                report.invalidated.extend(invalidate_field_evidence(cable, field_name))
                props.pop(field_name, None)
        return

    property_value = _text(planned_property.get("value"))
    if optical and property_value and _is_automatic(cable, property_field):
        _record_mutation(
            cable, property_field, property_value,
            _derived_evidence(
                cable, property_field, property_value, level="PROFILE_DEFAULT",
                rule_id=_text(
                    planned_property.get("rule_id")
                    or "PLANNED_CONSTRUCTION_PROPERTY"
                ),
                source_refs=("STATUT", "FIELD_DEPENDENCY_CONTRACT"),
                confidence=float(planned_property.get("confidence", 0.55)),
            ), report,
        )
    if capacity is None:
        return

    used = _positive_int(props.get(used_field)) if props.get(used_field) != 0 else 0
    available = (
        _positive_int(props.get(available_field))
        if props.get(available_field) != 0 else 0
    )
    used_auto = _is_automatic(cable, used_field)
    available_auto = _is_automatic(cable, available_field)

    if used_auto and available_auto:
        targets = ((used_field, 0), (available_field, capacity))
    elif used_auto and available is not None and available <= capacity:
        targets = ((used_field, capacity - available),)
    elif available_auto and used is not None and used <= capacity:
        targets = ((available_field, capacity - used),)
    else:
        targets = ()
        if used is None or available is None or used + available != capacity:
            _conflict(cable, used_field, None, "CONFIRMED_FIBRE_ALLOCATION_CONFLICT", report)
            _conflict(cable, available_field, None, "CONFIRMED_FIBRE_ALLOCATION_CONFLICT", report)

    for field_name, value in targets:
        _record_mutation(
            cable, field_name, value,
            _derived_evidence(
                cable, field_name, value, level="PROFILE_DEFAULT",
                rule_id="PLANNED_UNALLOCATED_FIBRES",
                source_refs=(capacity_field, "STATUT"),
            ), report,
        )


def _rewrite_code_references(
    features: Iterable[GISFeature],
    target: GISFeature,
    old_code: str,
    new_code: str,
    contract: Mapping[str, Any],
    report: DependencyReport,
) -> None:
    if not old_code or old_code == new_code:
        return
    reference_map = contract.get("code_references") or {}
    target_key = _stable_key(target)
    for feature in features:
        for field_name in reference_map.get(_layer(feature), []):
            if _text(feature.fixed_props.get(field_name)) != old_code:
                continue
            current = evidence_for(feature, field_name)
            if current and current.evidence_level not in AUTOMATIC_LEVELS | {"TOPOLOGY_STRICT"}:
                _conflict(feature, field_name, new_code, "CONFIRMED_REFERENCE_CONFLICT", report)
                continue
            _record_mutation(
                feature, field_name, new_code,
                _derived_evidence(
                    feature, field_name, new_code, level="TOPOLOGY_STRICT",
                    rule_id="STABLE_TARGET_CODE_REWRITE", source_refs=(target_key,),
                ), report,
            )


def _invalidate_dependents(
    feature: GISFeature,
    changed_field: str,
    contract: Mapping[str, Any],
    report: DependencyReport,
) -> None:
    dependents = (
        ((contract.get("dependents") or {}).get(_layer(feature)) or {})
        .get(changed_field, [])
    )
    for field_name in dependents:
        current_value = feature.fixed_props.get(field_name)
        current = evidence_for(feature, field_name)
        if current is not None and current.evidence_level in RECALCULABLE_LEVELS:
            report.invalidated.extend(invalidate_field_evidence(feature, field_name))
            feature.fixed_props.pop(field_name, None)
            if field_name == "CODE":
                feature.instance_id = None
            report.mutations.append(FieldMutation(
                _stable_key(feature), field_name, current_value, None,
                f"INVALIDATED_BY_{changed_field}",
            ))
        elif current_value not in (None, ""):
            _conflict(
                feature, field_name, None,
                f"CONFIRMED_DEPENDENT_BLOCKS_{changed_field}_RECALC", report,
            )


def _propagate_cable_role(
    features: Iterable[GISFeature],
    cable: GISFeature,
    role: str,
    report: DependencyReport,
) -> None:
    cable_key = _stable_key(cable)
    for feature in features:
        if _layer(feature) != "INFRASTRUCTURE":
            continue
        current = evidence_for(feature, "TYPE_LOG")
        if current is None or cable_key not in current.source_refs:
            continue
        if current.evidence_level not in RECALCULABLE_LEVELS:
            _conflict(
                feature, "TYPE_LOG", role,
                "CONFIRMED_INFRASTRUCTURE_ROLE_CONFLICT", report,
            )
            continue
        _record_mutation(
            feature, "TYPE_LOG", role,
            _derived_evidence(
                feature, "TYPE_LOG", role, level="RULE_INFERRED",
                rule_id="UNIQUE_CARRIED_CABLE_ROLE", source_refs=(cable_key,),
            ), report,
        )


def apply_field_change(
    features: list[GISFeature],
    stable_key: str,
    field_name: str,
    value: Any,
    evidence: FieldEvidence,
    contract: Optional[Mapping[str, Any]] = None,
) -> DependencyReport:
    """Apply one audited change and recompute only safe dependent values."""
    settings = dict(contract or load_field_dependency_contract())
    target = next((item for item in features if _stable_key(item) == stable_key), None)
    if target is None:
        raise KeyError(f"稳定对象不存在: {stable_key}")
    normalized_field = _text(field_name).upper()
    if evidence.normalized().field != normalized_field or evidence.value != value:
        raise ValueError("变更字段/值与证据记录不一致")

    report = DependencyReport()
    old_value = target.fixed_props.get(normalized_field)
    _record_mutation(target, normalized_field, value, evidence, report)
    if normalized_field == "CODE":
        _rewrite_code_references(
            features, target, _text(old_value), _text(value), settings, report,
        )
    if _layer(target) == "CABLE" and normalized_field in {
        "CAPACITE", "MODULO", "NB_FIBRE_UTIL", "NB_FIBRE_DISP", "STATUT",
    }:
        _reconcile_cable_materials(target, settings, report)
    _invalidate_dependents(target, normalized_field, settings, report)
    if _layer(target) == "CABLE" and normalized_field == "TYPE_CABLE":
        _propagate_cable_role(features, target, _text(value).upper(), report)
    return report


def reconcile_cable_material_fields(
    features: Iterable[GISFeature],
    contract: Optional[Mapping[str, Any]] = None,
) -> DependencyReport:
    """Reconcile authorized cable material defaults without a fake user edit."""
    settings = dict(contract or load_field_dependency_contract())
    report = DependencyReport()
    for feature in features:
        if _layer(feature) == "CABLE":
            _reconcile_cable_materials(feature, settings, report)
    return report
