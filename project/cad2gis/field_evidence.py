"""Field-level evidence ledger and delivery acceptance gates.

The ledger distinguishes source facts, deterministic topology, reviewed
decisions, scoped inference and scoped defaults.  A plausible value without a
complete trace is not accepted merely because it satisfies a value domain.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

import yaml

from .models import GISFeature


EVIDENCE_LEVELS = {
    "SOURCE_STRICT",
    "TOPOLOGY_STRICT",
    "HUMAN_CONFIRMED",
    "RULE_INFERRED",
    "PROFILE_DEFAULT",
    "UNRESOLVED",
}
ACCEPTED_DECISION_STATUS = "ACCEPTED"
BUSINESS_LAYER_BY_CODE = {
    "4101011": "IMB",
    "4102011": "SITE",
    "4103011": "BOITE",
    "4104011": "PTECH",
    "4203011": "CABLE",
    "4204011": "INFRASTRUCTURE",
    "4304011": "ZPM",
    "4305011": "ZNRO",
}


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _layer(feature: GISFeature) -> str:
    return BUSINESS_LAYER_BY_CODE.get(
        str(feature.standard_code),
        _text(feature.feature_type or feature.layer).upper(),
    )


def _props(feature: GISFeature) -> dict[str, Any]:
    if not isinstance(feature.fixed_props, dict):
        feature.fixed_props = {}
    return feature.fixed_props


@dataclass(frozen=True)
class FieldEvidence:
    field: str
    value: Any
    evidence_level: str
    source_type: str
    rule_id: str
    source_refs: tuple[str, ...]
    confidence: float
    scope: str
    decision_status: str = ACCEPTED_DECISION_STATUS

    def normalized(self) -> "FieldEvidence":
        refs = tuple(_text(item) for item in self.source_refs if _text(item))
        try:
            confidence = float(self.confidence)
        except (TypeError, ValueError):
            confidence = -1.0
        return replace(
            self,
            field=_text(self.field).upper(),
            evidence_level=_text(self.evidence_level).upper(),
            source_type=_text(self.source_type).upper(),
            rule_id=_text(self.rule_id),
            source_refs=refs,
            confidence=confidence,
            scope=_text(self.scope).upper(),
            decision_status=_text(self.decision_status).upper(),
        )

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self.normalized())
        row["source_refs"] = list(row["source_refs"])
        return row

    @classmethod
    def from_dict(cls, row: Mapping[str, Any]) -> "FieldEvidence":
        refs = row.get("source_refs")
        if isinstance(refs, str):
            refs = (refs,)
        elif isinstance(refs, (list, tuple)):
            refs = tuple(refs)
        else:
            refs = ()
        return cls(
            field=row.get("field", ""),
            value=row.get("value"),
            evidence_level=row.get("evidence_level", ""),
            source_type=row.get("source_type", ""),
            rule_id=row.get("rule_id", ""),
            source_refs=refs,
            confidence=row.get("confidence", -1.0),
            scope=row.get("scope", ""),
            decision_status=row.get("decision_status", ""),
        ).normalized()


def _history_rows(feature: GISFeature) -> list[Mapping[str, Any]]:
    """Read fresh rows; externally supplied list histories can change in place."""
    raw = _props(feature).get("FIELD_EVIDENCE_JSON")
    if not raw:
        return []
    try:
        rows = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, Mapping)]


def field_evidence_history(feature: GISFeature) -> list[FieldEvidence]:
    return [FieldEvidence.from_dict(row) for row in _history_rows(feature)]


def _write_history(feature: GISFeature, rows: Iterable[FieldEvidence]) -> None:
    _props(feature)["FIELD_EVIDENCE_JSON"] = json.dumps(
        [item.to_dict() for item in rows],
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def attach_field_evidence(feature: GISFeature, evidence: FieldEvidence) -> None:
    """Append evidence while superseding the prior accepted field decision."""
    current = evidence.normalized()
    history = []
    for item in field_evidence_history(feature):
        if (
            item.field == current.field
            and item.decision_status == ACCEPTED_DECISION_STATUS
        ):
            history.append(replace(item, decision_status="SUPERSEDED"))
        else:
            history.append(item)
    history.append(current)
    _write_history(feature, history)


def field_evidence_index(feature: GISFeature) -> dict[str, FieldEvidence]:
    # Keep the first accepted field's insertion position and last accepted
    # decision, exactly as the exhaustive history reader does. Superseded and
    # unrelated decisions need not be materialized for this projection.
    rows_by_field: dict[str, Mapping[str, Any]] = {}
    for row in _history_rows(feature):
        if _text(row.get("decision_status")).upper() == ACCEPTED_DECISION_STATUS:
            rows_by_field[_text(row.get("field")).upper()] = row
    return {field: FieldEvidence.from_dict(row) for field, row in rows_by_field.items()}


def evidence_for(feature: GISFeature, field: str) -> Optional[FieldEvidence]:
    target = _text(field).upper()
    for row in reversed(_history_rows(feature)):
        if (
            _text(row.get("field")).upper() == target
            and _text(row.get("decision_status")).upper() == ACCEPTED_DECISION_STATUS
        ):
            return FieldEvidence.from_dict(row)
    return None


def _audit_source_refs(feature: GISFeature) -> tuple[str, ...]:
    props = _props(feature)
    refs: list[str] = []
    source_handle = _text(props.get("SOURCE_HANDLE") or feature.handle)
    if source_handle:
        refs.append(f"DWG_ENTITY:{source_handle}")
    for field in ("SOURCE_CABLE_HANDLE", "CONNECTED_CABLE_HANDLE"):
        value = _text(props.get(field))
        if value:
            refs.append(f"{field}:{value}")
    raw_handles = props.get("SOURCE_CABLE_HANDLES")
    if raw_handles:
        try:
            handles = json.loads(raw_handles) if isinstance(raw_handles, str) else raw_handles
        except (TypeError, ValueError):
            handles = []
        if isinstance(handles, (list, tuple)):
            refs.extend(f"SOURCE_CABLE_HANDLE:{_text(item)}" for item in handles if _text(item))
    return tuple(dict.fromkeys(refs))


def backfill_audited_strict_field_evidence(
    features: Iterable[GISFeature],
) -> dict[str, Any]:
    """Migrate existing explicit CAD/topology audit facts into the ledger.

    This never derives a value.  It only attaches evidence to an already
    populated strict field when the feature also carries the older auditable
    source/status markers that produced that exact value.
    """
    attached = 0
    by_field: dict[str, int] = {}

    def record(feature: GISFeature, evidence: FieldEvidence) -> None:
        nonlocal attached
        if evidence_for(feature, evidence.field) is not None:
            return
        attach_field_evidence(feature, evidence)
        attached += 1
        key = f"{_layer(feature)}.{evidence.field.upper()}"
        by_field[key] = by_field.get(key, 0) + 1

    for feature in features:
        props = _props(feature)
        layer = _layer(feature)
        refs = _audit_source_refs(feature)
        code = props.get("CODE")
        code_source = _text(props.get("CODE_SOURCE"))
        from .service_zone_identity import is_service_range
        if (
            code
            and refs
            and not is_service_range(feature)
            and code_source in {
                "HANDLE_BOUND_STABLE_SEQUENCE",
                "STABLE_INFRASTRUCTURE_IDENTITY",
                "TOPOLOGY_PROJECT_DERIVED",
            }
        ):
            record(feature, FieldEvidence(
                field="CODE", value=code,
                evidence_level="SOURCE_STRICT", source_type="SOURCE",
                rule_id=code_source, source_refs=refs,
                confidence=1.0, scope="OBJECT_IDENTITY",
            ))

        # Structured source capacities also belong to boxes/sites. Keeping the
        # raw value without its evidence would make final strict-field checks
        # discard a valid attribute on those layers.
        capacity = props.get("CAPACITE")
        capacity_source = _text(props.get("CAPACITY_SOURCE"))
        if capacity is not None and capacity_source in {
            "BLOCK_ATTRIBUTE_TAG", "BLOCK_ATTRIBUTE_VALUE", "OBJECT_LINKED_TEXT",
        }:
            record(feature, FieldEvidence(
                field="CAPACITE", value=capacity,
                evidence_level="SOURCE_STRICT", source_type="SOURCE",
                rule_id=capacity_source, source_refs=refs,
                confidence=1.0, scope="OBJECT",
            ))

        if layer != "CABLE":
            continue

        capacity = props.get("CAPACITE")
        capacity_source = _text(props.get("CAPACITY_SOURCE"))
        if (
            capacity is not None
            and _text(props.get("CAPACITY_STATUS")).upper() == "SOURCE"
            and capacity_source
            and _text(props.get("SOURCE_LAYER"))
        ):
            record(feature, FieldEvidence(
                field="CAPACITE", value=capacity,
                evidence_level="SOURCE_STRICT", source_type="SOURCE",
                rule_id=capacity_source,
                source_refs=(*refs, f"SOURCE_LAYER:{_text(props.get('SOURCE_LAYER'))}"),
                confidence=1.0, scope="OBJECT",
            ))

        origin = props.get("ORIGINE")
        extremity = props.get("EXTREMITE")
        topology_status = _text(props.get("TOPOLOGY_STATUS"))
        direction_rule = _text(props.get("DIRECTION_EVIDENCE"))
        if origin and extremity and topology_status and direction_rule:
            endpoint_refs = (*refs, f"ENDPOINT:{origin}", f"ENDPOINT:{extremity}")
            for field, value in (("ORIGINE", origin), ("EXTREMITE", extremity)):
                record(feature, FieldEvidence(
                    field=field, value=value,
                    evidence_level="TOPOLOGY_STRICT", source_type="TOPOLOGY",
                    rule_id=direction_rule, source_refs=endpoint_refs,
                    confidence=1.0, scope="NETWORK_COMPONENT",
                ))

        raw_classification = props.get("CLASSIFICATION_EVIDENCE")
        try:
            classification = (
                json.loads(raw_classification)
                if isinstance(raw_classification, str)
                else raw_classification
            )
        except (TypeError, ValueError):
            classification = []
        cable_type = props.get("TYPE_CABLE")
        matching = [
            row for row in (classification or [])
            if isinstance(row, Mapping)
            and _text(row.get("field")).upper() == "TYPE_CABLE"
            and row.get("value") == cable_type
            and _text(row.get("evidence_type"))
            and _text(row.get("evidence_ref"))
        ]
        if cable_type and matching:
            record(feature, FieldEvidence(
                field="TYPE_CABLE", value=cable_type,
                evidence_level="TOPOLOGY_STRICT", source_type="TOPOLOGY",
                rule_id=_text(matching[0].get("evidence_type")),
                source_refs=(*refs, _text(matching[0].get("evidence_ref"))),
                confidence=1.0, scope="NETWORK_COMPONENT",
            ))

    return {"attached": attached, "by_field": dict(sorted(by_field.items()))}


def invalidate_field_evidence(
    feature: GISFeature, field: str, *, decision_status: str = "STALE",
) -> list[FieldEvidence]:
    """Invalidate accepted evidence for a field and keep its audit record."""
    target = _text(field).upper()
    kept: list[FieldEvidence] = []
    invalidated: list[FieldEvidence] = []
    for item in field_evidence_history(feature):
        if item.field == target and item.decision_status == ACCEPTED_DECISION_STATUS:
            invalidated.append(replace(
                item, decision_status=_text(decision_status).upper() or "STALE",
            ))
        else:
            kept.append(item)
    if invalidated:
        _write_history(feature, [*kept, *invalidated])
    return invalidated


def load_field_evidence_policy(path: Optional[str | Path] = None) -> dict[str, Any]:
    source = (
        Path(path)
        if path is not None
        else Path(__file__).resolve().parents[1] / "config" / "field_evidence_policy.yaml"
    )
    data = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"字段证据政策必须是映射: {source}")
    return data


def _formal_registry() -> dict[str, set[str]]:
    source = Path(__file__).resolve().parents[1] / "config" / "field_source_registry.json"
    data = json.loads(source.read_text(encoding="utf-8"))
    return {
        layer: {str(field).upper() for field in fields}
        for layer, fields in data.items()
        if not str(layer).startswith("_") and isinstance(fields, Mapping)
    }


def _rule_for(
    policy: Mapping[str, Any], layer: str, field: str,
) -> Mapping[str, Any]:
    field_rules = policy.get("field_rules") or {}
    layer_rules = field_rules.get(layer) or {}
    wildcard_rules = field_rules.get("*") or {}
    return layer_rules.get(field) or wildcard_rules.get(field) or {}


def _trace_complete(evidence: FieldEvidence) -> bool:
    return bool(
        evidence.field
        and evidence.evidence_level in EVIDENCE_LEVELS
        and evidence.source_type
        and evidence.rule_id
        and evidence.source_refs
        and 0.0 <= evidence.confidence <= 1.0
        and evidence.scope
    )


def validate_field_evidence(
    features: Iterable[GISFeature],
    policy: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Validate accepted evidence for formal non-empty and governed fields."""
    contract = dict(policy or load_field_evidence_policy())
    enforce_all = bool(contract.get("enforce_all_formal_nonempty", False))
    registry = _formal_registry() if enforce_all else {}
    invalid: list[dict[str, Any]] = []
    accepted_by_level: dict[str, int] = {}

    for feature in features:
        layer = _layer(feature)
        props = _props(feature)
        history = field_evidence_history(feature)
        history_fields = {item.field for item in history}
        evidence_index = {
            item.field: item for item in history
            if item.decision_status == ACCEPTED_DECISION_STATUS
        }
        governed = set((contract.get("field_rules") or {}).get(layer, {}))
        governed.update((contract.get("field_rules") or {}).get("*", {}))
        fields = governed | (registry.get(layer, set()) if enforce_all else set())
        for field in sorted(fields):
            value = props.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            evidence = evidence_index.get(field)
            base = {"layer": layer, "handle": feature.handle, "field": field}
            if evidence is None:
                invalid.append({
                    **base,
                    "reason": (
                        "NO_ACCEPTED_EVIDENCE"
                        if field in history_fields else "MISSING_EVIDENCE"
                    ),
                    "evidence_level": "",
                })
                continue
            if evidence.decision_status != ACCEPTED_DECISION_STATUS:
                invalid.append({
                    **base,
                    "reason": "NO_ACCEPTED_EVIDENCE",
                    "evidence_level": evidence.evidence_level,
                })
                continue
            if not _trace_complete(evidence):
                invalid.append({
                    **base,
                    "reason": "INCOMPLETE_TRACE",
                    "evidence_level": evidence.evidence_level,
                })
                continue
            if evidence.value != value:
                invalid.append({
                    **base,
                    "reason": "VALUE_MISMATCH",
                    "evidence_level": evidence.evidence_level,
                })
                continue
            allowed = {
                _text(item).upper()
                for item in (_rule_for(contract, layer, field).get("allowed_levels") or [])
            }
            if allowed and evidence.evidence_level not in allowed:
                invalid.append({
                    **base,
                    "reason": "LEVEL_NOT_ALLOWED",
                    "evidence_level": evidence.evidence_level,
                })
                continue
            accepted_by_level[evidence.evidence_level] = (
                accepted_by_level.get(evidence.evidence_level, 0) + 1
            )

    return {
        "invalid": invalid,
        "accepted_by_level": dict(sorted(accepted_by_level.items())),
    }
