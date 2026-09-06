"""Shared, evidence-scoped carrier joins and auxiliary telecom material fields.

All comparisons are on final geometry. Exact overlaps are accepted; there is no
nearest-line fallback. Source IDs and nonempty user values remain immutable.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from typing import Any, Mapping, Sequence

from pyproj import CRS, Geod

from .field_evidence import FieldEvidence, evidence_for
from .field_enrichment_support import append_comment, new_report, reconcile, text
from .project_profile import feature_layer
from .multi_root_cable_delivery import is_optical_cable


PREFIX = 'FINAL_AUX_'
MODES = {'AERIAL': 'AERIEN', 'AERIEN': 'AERIEN', 'ADSS': 'AERIEN',
         'UNDERGROUND': 'SOUTERRAIN', 'SOUTERRAIN': 'SOUTERRAIN', 'FACADE': 'FACADE',
         'IMMEUBLE': 'IMMEUBLE', 'COLONNE MONTANTE': 'COLONNE MONTANTE'}
CABLE_FIELDS = ('CODE_INFRA', 'MODE_POSE', 'FABRIQUANT', 'TYPE_FIBRE', 'REF_PRODUIT', 'DIAMETRE')
_TABLE = re.compile(r'\b(?:FO\s+)?CABLE\s+(AERIAL|AERIEN|UNDERGROUND|SOUTERRAIN|FACADE)\s+(\d+)\s*(?:C|FO)?\s*/\s*\d+T\b', re.I)


def _evidence(field, value, suffix, refs, level='RULE_INFERRED', confidence=.85):
    return FieldEvidence(field, value, level, 'PROJECT' if level == 'PROFILE_DEFAULT' else 'TOPOLOGY',
                         PREFIX + suffix, tuple(sorted(set(refs))), confidence,
                         'DRAWING_PROFILE' if level == 'PROFILE_DEFAULT' else 'OBJECT')


def installation_hints(rows: Sequence[Mapping]) -> dict[int, dict[str, set[str]]]:
    hints = defaultdict(lambda: defaultdict(set))
    for row in rows:
        # Only non-physical source text carrying a stable source reference.
        if not row.get('source_ref') or not text(row.get('context')).startswith(('PAPERSPACE', 'TITLE', 'TABLE')):
            continue
        for match in _TABLE.finditer(text(row.get('text'))):
            hints[int(match[2])][MODES[match[1].upper()]].add(text(row['source_ref']))
    return dict(hints)


def _handles(feature) -> set[str]:
    props = feature.fixed_props
    values = props.get('SOURCE_CABLE_HANDLES') or []
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except ValueError:
            values = values.split('|')
    if not isinstance(values, (tuple, list)):
        values = []
    return {text(v) for v in [*values, props.get('SOURCE_CABLE_HANDLE')] if text(v)}


def _length(geometry, feature) -> tuple[float, str]:
    crs = getattr(feature, 'source_crs', None) or feature.fixed_props.get('SOURCE_CRS')
    if crs:
        try:
            parsed = CRS.from_user_input(crs)
            if parsed.is_geographic:
                return abs(float(Geod(ellps='WGS84').geometry_length(geometry))), 'm'
            if parsed.is_projected:
                return float(geometry.length) * parsed.axis_info[0].unit_conversion_factor, 'm'
        except (ValueError, TypeError):
            pass
    return float(geometry.length), 'CRS_UNITS_UNKNOWN'


def _catalog_values(props, catalog):
    matches = []
    for row in catalog:
        conditions = row.get('match', {})
        # No capacity-only guesses: require manufacturer, installation and a
        # structural selector, all known on the object.
        if not {'CAPACITE', 'FABRIQUANT', 'MODE_POSE'} <= conditions.keys():
            continue
        if not ({'MODULO', 'CABLE_SPEC', 'TUBE_COUNT', 'STRUCTURE'} & conditions.keys()):
            continue
        if not row.get('source_ref') or not all(props.get(k) == v for k, v in conditions.items()):
            continue
        values = {k: v for k, v in row.get('values', {}).items() if k in ('REF_PRODUIT', 'DIAMETRE')}
        diameter = values.get('DIAMETRE')
        if diameter is not None and (isinstance(diameter, bool) or not isinstance(diameter, (float, int))
                                     or not math.isfinite(diameter) or diameter <= 0):
            values.pop('DIAMETRE')
        matches.append((values, text(row['source_ref'])))
    if not matches or len({json.dumps(v, sort_keys=True) for v, _ in matches}) != 1:
        return {}, []
    return matches[0][0], [ref for _, ref in matches]


def enrich_auxiliary_fields(features, config=None, text_rows=()) -> dict[str, Any]:
    config = dict(config or {})
    report = new_report()
    cables = [f for f in features if is_optical_cable(f)]
    infrastructures = [f for f in features if feature_layer(f) == 'INFRASTRUCTURE']
    codes = Counter(text(f.fixed_props.get('CODE')) for f in infrastructures)
    hints = installation_hints(text_rows)
    direct = {}
    joins = {}
    for c in cables:
        p = c.fixed_props
        modes = defaultdict(set)
        source_layer = text(p.get('SOURCE_LAYER')) or text(c.layer)
        for token, mode in MODES.items():
            if re.search(r'\b' + re.escape(token) + r'\b', source_layer, re.I):
                modes[mode].add('CAD_LAYER:' + source_layer)
        try:
            capacity = int(p.get('CAPACITE') or 0)
        except (TypeError, ValueError):
            capacity = 0
        for mode, refs in hints.get(capacity, {}).items():
            modes[mode].update(refs)
        direct[id(c)] = modes
        relations = []
        if c.geometry is not None and not c.geometry.is_empty:
            for i in infrastructures:
                code = text(i.fixed_props.get('CODE'))
                if not code or codes[code] != 1 or i.geometry is None or i.geometry.is_empty:
                    continue
                common = c.geometry.intersection(i.geometry)
                if common.is_empty or common.length <= 0:
                    continue
                length, unit = _length(common, c)
                if length > 0:
                    relations.append((i, length, unit))
        relations.sort(key=lambda r: (-r[1], text(r[0].fixed_props['CODE'])))
        joins[id(c)] = relations
        p['CARRIER_RELATIONS_JSON'] = json.dumps([
            {'code': i.fixed_props['CODE'], 'overlap_length': length, 'unit': unit,
             'evidence': 'EXACT_SHARED_LINEWORK'} for i, length, unit in relations], ensure_ascii=False)

    # Type of a generated carrier can follow the uniquely evidenced source
    # cable installation, never a guessed underground fallback.
    for i in infrastructures:
        props = i.fixed_props
        proposals = {}
        if text(props.get('SEMANTIC_STATUS')).startswith('DERIVED'):
            candidates = defaultdict(set)
            for c in cables:
                if _handles(i) & (_handles(c) | {text(c.handle)}):
                    for mode, refs in direct[id(c)].items():
                        candidates[mode].update(refs)
            if len(candidates) == 1:
                mode, refs = next(iter(candidates.items()))
                proposals['TYPE'] = _evidence('TYPE', mode, 'CARRIER_SOURCE_MODE', refs)
        if text(props.get('SOURCE_SUBTYPE')).upper().replace(' ', '_') == 'SLING_WIRE':
            proposals['COMPOSITION'] = _evidence('COMPOSITION', 'SLING WIRE', 'SLING_DESCRIPTION',
                                                [f'DWG_ENTITY:{i.handle}', 'SOURCE_SUBTYPE:SLING_WIRE'])
        reconcile(i, proposals, ('TYPE', 'COMPOSITION'), PREFIX, report)

    defaults = config.get('defaults', {}) if config.get('decision_source') else {}
    for f in features:
        layer = feature_layer(f)
        p = f.fixed_props
        if layer == 'CABLE' and not is_optical_cable(f):
            reconcile(f, {}, CABLE_FIELDS, PREFIX, report)
            continue
        proposals = {}
        fields = CABLE_FIELDS if layer == 'CABLE' else ('FABRIQUANT',) if layer == 'BOITE' else ()
        if not fields:
            continue
        for field, value in defaults.get(layer, {}).items():
            if field in {'FABRIQUANT', 'TYPE_FIBRE', 'REF_PRODUIT'} and field in fields and text(value):
                proposals[field] = _evidence(field, value, 'APPROVED_' + field,
                    [text(config['decision_source'])], level='PROFILE_DEFAULT', confidence=.55)
        if layer == 'CABLE':
            relations = joins[id(f)]
            if relations:
                proposals['CODE_INFRA'] = _evidence('CODE_INFRA', relations[0][0].fixed_props['CODE'],
                    'PRIMARY_CARRIER', [f'INF:{i.fixed_props["CODE"]}' for i, _, _ in relations],
                    level='TOPOLOGY_STRICT', confidence=1.0)
            modes = defaultdict(set)
            for mode, refs in direct[id(f)].items():
                modes[mode].update(refs)
            for i, _, _ in relations:
                mode = MODES.get(text(i.fixed_props.get('TYPE')).upper())
                if mode:
                    modes[mode].add('INF:' + text(i.fixed_props['CODE']))
            if len(modes) == 1:
                mode, refs = next(iter(modes.items()))
                proposals['MODE_POSE'] = _evidence('MODE_POSE', mode, 'INSTALLATION_MODE', refs)
            elif len(modes) > 1:
                report['conflicts'].append({'handle': f.handle, 'field': 'MODE_POSE',
                    'reason': 'CONFLICTING_INSTALLATION_EVIDENCE', 'modes': sorted(modes)})
            effective = dict(p)
            # Evaluate selectors against this pass's resulting values, not an
            # old default about to be withdrawn. Manual/source values stay put.
            for name in fields:
                old = evidence_for(f, name)
                if (old and old.rule_id.startswith(PREFIX)
                        and old.evidence_level not in {'SOURCE_STRICT', 'HUMAN_CONFIRMED'}
                        and p.get(name) == old.value):
                    effective.pop(name, None)
            for name, ev in proposals.items():
                if effective.get(name) in (None, ''):
                    effective[name] = ev.value
            values, refs = _catalog_values(effective, config.get('catalog', []))
            for name, value in values.items():
                proposals[name] = _evidence(name, value, 'MATCHED_PRODUCT_SPEC', refs, confidence=.75)
        reconcile(f, proposals, fields, PREFIX, report)
        if 'FABRIQUANT' in proposals and p.get('FABRIQUANT') == proposals['FABRIQUANT'].value:
            append_comment(f, 'FABRIQUANT=project default; verify selected product')
        if p.get('REF_PRODUIT') == 'SM SIMPLE MODE':
            append_comment(f, 'REF_PRODUIT=generic single-mode description, not manufacturer SKU')
        for name in fields:
            if p.get(name) in (None, ''):
                reason = 'NO_MATCHING_PRODUCT_SPEC' if name in ('DIAMETRE', 'REF_PRODUIT') else 'NO_UNAMBIGUOUS_SOURCE_OR_APPROVED_DEFAULT'
                report['unresolved'].append({'handle': f.handle, 'field': name, 'reason': reason})
    return report
