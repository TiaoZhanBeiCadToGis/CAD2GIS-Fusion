"""Small shared write barrier for provenance-bearing final-pass enrichment."""
from __future__ import annotations

from typing import Any, Mapping

from .field_evidence import FieldEvidence, attach_field_evidence, evidence_for, invalidate_field_evidence


def text(value: Any) -> str:
    return '' if value is None else str(value).strip()


def reconcile(feature, proposals: Mapping[str, FieldEvidence], fields, prefix: str, report: dict) -> None:
    """Refresh only this pass's unchanged generated values; preserve manual edits."""
    props = feature.fixed_props
    for field in fields:
        value = props.get(field)
        old = evidence_for(feature, field)
        owned = bool(old and old.rule_id.startswith(prefix)
                     and old.evidence_level not in {'SOURCE_STRICT', 'HUMAN_CONFIRMED'})
        if owned and value != old.value:
            invalidate_field_evidence(feature, field)
            owned = False
        proposed = proposals.get(field)
        if value not in (None, '') and not owned:
            if proposed and value != proposed.value:
                report['conflicts'].append({'handle': feature.handle, 'field': field,
                    'reason': 'EXISTING_SOURCE_OR_MANUAL_VALUE', 'current': value, 'proposed': proposed.value})
            continue
        if proposed is None:
            if owned:
                invalidate_field_evidence(feature, field)
                props.pop(field, None)
                report['invalidated'] += 1
            continue
        proposed = proposed.normalized()
        if value == proposed.value and old == proposed:
            continue
        props[field] = proposed.value
        attach_field_evidence(feature, proposed)
        report['filled'] += 1
        report['by_field'][field] = report['by_field'].get(field, 0) + 1


def new_report() -> dict:
    return {'filled': 0, 'invalidated': 0, 'by_field': {}, 'conflicts': [], 'unresolved': []}


def append_comment(feature, token: str) -> None:
    old = text(feature.fixed_props.get('COMMENT'))
    if token not in old:
        feature.fixed_props['COMMENT'] = '; '.join(part for part in (old, token) if part)
