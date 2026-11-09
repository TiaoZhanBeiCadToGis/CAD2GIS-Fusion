"""Final BOITE fields from formal cable endpoints and scoped household evidence.

Never uses stale CAD cable handles as formal identities. Only values owned by
this pass may be recalculated; source/manual values and cable geometry are inert.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
import re
from typing import Any, Mapping, Sequence

from .models import GISFeature
from .field_evidence import (
    FieldEvidence, attach_field_evidence, evidence_for, invalidate_field_evidence,
)
from .project_profile import feature_layer


RULE = "FINAL_BOITE_"
FIELDS = ('CABLE_AMONT', 'REF_PM', 'TYPE_STRUCTURE', 'NB_LOGEMENT',
          'NB_FIBRE_UTIL', 'NB_SPLICES')


def _text(value: Any) -> str:
    return '' if value is None else str(value).strip()


def _household_signature(item: GISFeature) -> tuple[str, ...]:
    p = item.fixed_props
    return tuple(_text(p.get(k)) for k in (
        'BPE_CODE', 'SERVICE_BOITE_SOURCE_HANDLE', 'SOURCE_PREMISE_LABEL',
        'PREMISE_GEOMETRY_EVIDENCE', 'HOMEPASS_AREA_EVIDENCE',
        'SERVICE_RELATION_STATUS', 'BPE_CODE_STATUS',
    ))


def enrich_boite_fields(
    features: Sequence[GISFeature], config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Reconcile final relations; optional defaults require a review reference.

    Config is the drawing-scoped ``telecom_delivery.boite_enrichment`` mapping.
    Counting is opt-in and never equates an arbitrary building with a household.
    """
    settings = dict(config or {})
    report: dict[str, Any] = {'filled': 0, 'invalidated': 0, 'conflicts': [],
                              'unresolved': [], 'by_field': {}}
    boxes = [f for f in features if feature_layer(f) == 'BOITE']
    cables = [f for f in features if feature_layer(f) == 'CABLE']
    box_codes = Counter(_text(f.fixed_props.get('CODE')) for f in boxes)
    cable_codes = Counter(_text(f.fixed_props.get('CODE')) for f in cables)
    incoming: dict[str, list[GISFeature]] = defaultdict(list)
    for c in cables:
        incoming[_text(c.fixed_props.get('EXTREMITE'))].append(c)
    households: dict[tuple[str, str], list[GISFeature]] = defaultdict(list)
    for f in features:
        if feature_layer(f) == 'IMB':
            handle = _text(f.fixed_props.get('SOURCE_HANDLE'))
            households[(f.source_file, handle)].append(f)
    decision = _text(settings.get('decision_source'))
    named_service_patterns = [
        re.compile(str(pattern), re.I)
        for pattern in (settings.get('named_service_patterns') or [])
        if _text(pattern)
    ]
    count_named_services = bool(settings.get('count_named_services_for_fibre'))
    for b in boxes:
        p = b.fixed_props
        code = _text(p.get('CODE'))
        proposals: dict[str, FieldEvidence] = {}

        def propose(field: str, value: Any, suffix: str, refs: tuple[str, ...],
                    level: str = 'TOPOLOGY_STRICT') -> None:
            proposals[field] = FieldEvidence(
                field, value, level,
                'PROJECT' if level == 'PROFILE_DEFAULT' else 'TOPOLOGY',
                RULE + suffix, refs, 0.95,
                'DRAWING_PROFILE' if level == 'PROFILE_DEFAULT' else 'OBJECT',
            )

        unique_box = bool(code and box_codes[code] == 1)
        candidates = incoming.get(code, []) if unique_box else []
        relation_rule = 'UNIQUE_INCOMING'
        relation_ref = f'EXTREMITE:{code}'
        # Some source cables traverse several boxes. A previously verified
        # symbol-contact/schematic relation may validate a midspan reference;
        # a bare handle or nearest line alone never establishes upstreamness.
        if (unique_box and not candidates and _text(p.get('CABLE_AMONT'))
                and p.get('TOPOLOGY_STATUS') == 'ON_CABLE'
                and p.get('TOPOLOGY_EVIDENCE') in {
                    'SOURCE_SYMBOL_BOUNDARY_CONTACT', 'SCHEMATIC_FAMILY_BRANCH'}):
            handle = _text(p.get('CONNECTED_CABLE_HANDLE'))
            candidates = [c for c in cables if handle and c.handle == handle
                          and _text(c.fixed_props.get('CODE')) == _text(p['CABLE_AMONT'])]
            relation_rule = 'VERIFIED_SOURCE_MIDSPAN'
            relation_ref = 'SOURCE_CONTACT:' + _text(p['TOPOLOGY_EVIDENCE'])
        if (len(candidates) == 1 and
                _text(candidates[0].fixed_props.get('CODE')) and
                cable_codes[_text(candidates[0].fixed_props.get('CODE'))] == 1):
            c = candidates[0]
            cp = c.fixed_props
            cc = _text(cp.get('CODE'))
            refs = (f'CABLE:{cc}', f'DWG_ENTITY:{c.handle}', relation_ref)
            propose('CABLE_AMONT', cc, relation_rule, refs)
            pm = _text(cp.get('REF_PM'))
            if pm:
                propose('REF_PM', pm, 'INCOMING_PM', (*refs, f'REF_PM:{pm}'))
            role = _text(cp.get('TYPE_CABLE')).upper()
            if role in {'TRANSPORT', 'DISTRIBUTION'}:
                propose('TYPE_STRUCTURE', role, 'INCOMING_ROLE',
                        (*refs, f'TYPE_CABLE:{role}'), 'RULE_INFERRED')
        else:
            report['unresolved'].append({'handle': b.handle, 'field': 'CABLE_AMONT',
                'reason': 'NON_UNIQUE_BOITE_CODE' if not unique_box
                else 'MISSING_OR_AMBIGUOUS_FORMAL_INCOMING_CABLE'})

        home_refs = []
        service_refs = []
        incomplete = False
        aliases = {_text(b.handle), _text(p.get('SOURCE_HANDLE'))} - {''}
        if unique_box and settings.get('household_counting') and decision:
            for (source, handle), rows in households.items():
                signatures = {_household_signature(f) for f in rows}
                relevant = any(s[0] == code or s[1] in aliases for s in signatures)
                if not relevant:
                    continue
                if len(signatures) != 1:
                    incomplete = True
                    continue
                target, box_handle, label, anchor, area, status, code_status = next(iter(signatures))
                valid_relation = (
                    handle and target == code and box_handle in aliases
                        and anchor == 'SOURCE_HOME_NUMBER_TEXT_ANCHOR'
                        and area == 'SOURCE_POINT_UNIQUE_AREA'
                        and status == 'UNIQUE_CANDIDATE'
                        and code_status == 'CONFIRMED_SERVICE_RELATION'
                        and (not source or not b.source_file or source == b.source_file)
                )
                ref = f'DWG_ENTITY:{source}:{handle}'
                if valid_relation and label.isdecimal():
                    home_refs.append(ref)
                    service_refs.append(ref)
                elif (valid_relation and count_named_services
                      and any(pattern.search(label) for pattern in named_service_patterns)):
                    service_refs.append(ref)
                else:
                    incomplete = True
        if home_refs and not incomplete:
            refs = tuple(sorted(service_refs)) + (f'BOITE:{code}', f'PROFILE_REVIEW:{decision}')
            household_count = len(home_refs)
            service_count = len(service_refs)
            propose('NB_LOGEMENT', household_count, 'VALIDATED_HOUSEHOLDS', refs, 'RULE_INFERRED')
            reserve = settings.get('reserve_fibres')
            if isinstance(reserve, int) and not isinstance(reserve, bool) and reserve >= 0:
                propose('NB_FIBRE_UTIL', service_count + reserve, 'SERVICE_RESERVE_DEFAULT',
                        (*refs, f'PROFILE_DEFAULT_RESERVE:{reserve}'), 'PROFILE_DEFAULT')
        else:
            report['unresolved'].append({'handle': b.handle, 'field': 'NB_LOGEMENT',
                'reason': 'INCOMPLETE_HOUSEHOLD_SERVICE_SET' if incomplete
                else 'NO_VALIDATED_HOUSEHOLDS_OR_PROFILE_AUTHORIZATION',
                'known_numeric_households': len(home_refs)})
        if decision and settings.get('default_splices') == 0:
            propose('NB_SPLICES', 0, 'UNMAINTAINED_SPLICES_DEFAULT',
                    (f'PROFILE_REVIEW:{decision}', 'DEFAULT_UNMAINTAINED_NOT_OBSERVED'),
                    'PROFILE_DEFAULT')

        for field in FIELDS:
            current = p.get(field)
            old = evidence_for(b, field)
            owned = bool(old and old.rule_id.startswith(RULE)
                         and old.evidence_level not in {'SOURCE_STRICT', 'HUMAN_CONFIRMED'})
            proposed = proposals.get(field)
            if old and old.rule_id.startswith('VALIDATED_EXISTING_' + RULE):
                if not proposed or old.value != current or proposed.value != current:
                    # Validation is ours; the independently entered value is not.
                    invalidate_field_evidence(b, field)
                    report['invalidated'] += 1
                    old = None
                elif old != replace(proposed, rule_id='VALIDATED_EXISTING_' + proposed.rule_id):
                    attach_field_evidence(b, replace(proposed,
                        rule_id='VALIDATED_EXISTING_' + proposed.rule_id))
            # An out-of-band manual edit invalidates our old ledger but not its value.
            if owned and current != old.value:
                invalidate_field_evidence(b, field)
                report['invalidated'] += 1
                owned = False
                old = None
            if current not in (None, '') and not owned:
                if old is None and proposed and current == proposed.value:
                    # Independently validate an existing reference, without
                    # taking ownership of the source/manual value for refresh.
                    attach_field_evidence(b, replace(proposed,
                        rule_id='VALIDATED_EXISTING_' + proposed.rule_id))
                if proposed and current != proposed.value:
                    report['conflicts'].append({'handle': b.handle, 'field': field,
                        'current': current, 'proposed': proposed.value,
                        'reason': 'EXISTING_SOURCE_OR_MANUAL_VALUE'})
                continue
            if not proposed:
                if owned:
                    invalidate_field_evidence(b, field)
                    p.pop(field, None)
                    report['invalidated'] += 1
                continue
            if owned and old == proposed and current == proposed.value:
                continue
            p[field] = proposed.value
            attach_field_evidence(b, proposed)
            report['filled'] += 1
            report['by_field'][field] = report['by_field'].get(field, 0) + 1
    return report
