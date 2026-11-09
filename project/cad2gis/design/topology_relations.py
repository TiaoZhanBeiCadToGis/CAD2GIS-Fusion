"""Read-only facility relationships; never a source of optical connectivity.

References and source aliases must be unique within the permitted roles. Small
metric contacts are suggestions only and never override a populated reference.
"""
from collections import Counter
from math import hypot, isfinite
import json
import re


DEVICE_ROLES = frozenset({'SITE', 'BOITE', 'PTECH', 'IMB'})
CONTACT_METRES = .25
CARRIER_LABELS = {'SOUTERRAIN': '地下管道', 'AERIEN': '架空', 'AÉRIEN': '架空',
                  'FACADE': '沿墙', 'FAÇADE': '沿墙', 'COLONNE MONTANTE': '楼内立管',
                  'INTERIEUR': '室内', 'INTÉRIEUR': '室内'}


def carrier_details(row):
    props = row.get('properties', {})
    field = next((f for f in ('TYPE', 'TYPE_INFRA') if str(props.get(f) or '').strip()), None)
    kind = str(props.get(field) or '').strip().upper() if field else ''
    return {'carrier_type': kind, 'carrier_label': CARRIER_LABELS.get(kind, kind or '类型未知'),
            'carrier_fields': {field: props[field]} if field else {}}


def _tokens(value):
    if isinstance(value, (list, tuple)):
        return list(dict.fromkeys(str(v).strip() for v in value if str(v or '').strip()))
    raw = str(value or '').strip()
    if raw.startswith('['):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return _tokens(parsed)
        except (ValueError, TypeError):
            return [raw]  # Malformed source remains an unresolved literal.
    return list(dict.fromkeys(v.strip() for v in re.split(r'[;,|]', raw) if v.strip()))


class References:
    def __init__(self, snapshot):
        self.rows = snapshot.get('objects', [])
        counts = Counter(str(r.get('id') or '') for r in self.rows)
        self.valid = {str(r['id']) for r in self.rows
                      if r.get('id') and counts[str(r['id'])] == 1}

    def resolve(self, value, roles):
        value = str(value or '').strip()
        eligible = [r for r in self.rows if r.get('role') in roles]
        exact = [r for r in eligible if value and str(r.get('code') or '').strip() == value]
        aliases = [r for r in eligible if value and value in {
            str(r.get('properties', {}).get(k) or '').strip()
            for k in ('ORIGINAL_ID', 'NOM', 'HANDLE')}]
        hits, basis = (exact, 'EXACT_CODE') if exact else (aliases, 'UNIQUE_SOURCE_ALIAS')
        if len(hits) == 1 and str(hits[0].get('id') or '') in self.valid:
            return hits[0], basis
        return None, 'AMBIGUOUS_REFERENCE' if hits else 'MISSING_REFERENCE'


def facility_relations(snapshot):
    refs = References(snapshot)
    result = {key: [] for key in ('edges', 'associations', 'unresolved',
                                  'reference_nodes', 'pending_edges', 'suggestions')}

    def reference(owner, field, roles, value=None, *, by_id=False):
        value = owner.get('properties', {}).get(field) if value is None else value
        if by_id:
            hits = [r for r in refs.rows if str(r.get('id') or '') == str(value)]
            hit = hits[0] if len(hits) == 1 and hits[0].get('role') in roles and str(value) in refs.valid else None
            basis = 'EXACT_OBJECT_ID' if hit else 'AMBIGUOUS_REFERENCE' if len(hits) > 1 else 'MISSING_REFERENCE'
        else:
            hit, basis = refs.resolve(value, roles)
        if hit is not None:
            return hit, basis
        identity = 'reference:' + str(owner['id']) + ':' + field + ':' + str(value or '')
        issue = {'kind': basis, 'object_id': owner['id'], 'field': field,
                 'requested': str(value or '').strip(), 'detail': field + ': ' + str(value or '未填写'),
                 'basis': 'CURRENT_LAYER_FIELDS', 'reference_id': identity}
        result['unresolved'].append(issue)
        result['reference_nodes'].append({'id': identity, 'role': 'REFERENCE',
            'label': field + ' · ' + str(value or '缺失'), 'code': str(value or ''),
            'virtual': True, 'selectable': False, 'candidate_ids': []})
        return None, basis

    def edge(owner, source, target, kind, fields, resolutions):
        if not source or not target:
            return
        if source['id'] == target['id']:
            result['unresolved'].append({'kind': 'SELF_REFERENCE', 'object_id': owner['id'],
                'detail': '/'.join(fields), 'basis': 'CURRENT_LAYER_FIELDS'})
            return
        evidence = {'basis': 'CURRENT_LAYER_FIELDS',
                    'fields': {f: owner.get('properties', {}).get(f) for f in fields},
                    'resolution': 'UNIQUE_SOURCE_ALIAS' if 'UNIQUE_SOURCE_ALIAS' in resolutions else 'EXACT_CODE'}
        result['edges'].append({'id': 'facility:' + kind + ':' + str(owner['id']),
            'object_id': owner['id'], 'source': source['id'], 'target': target['id'],
            'kind': kind, 'state': 'DECLARED', 'evidence': evidence})

    def pending(owner, known, field, *, reverse=False):
        issue = next((i for i in reversed(result['unresolved'])
                      if i['object_id'] == owner['id'] and i.get('field') == field), None)
        if known and issue:
            a, b = known['id'], issue['reference_id']
            if reverse:
                a, b = b, a
            result['pending_edges'].append({'id': issue['reference_id'] + ':edge',
                'object_id': owner['id'], 'source': a, 'target': b, 'kind': 'UNRESOLVED',
                'state': 'UNRESOLVED', 'label': '待核 · ' + str(owner.get('code') or '') + ' · ' + field, 'evidence': issue})

    roles = {r.get('role') for r in refs.rows}
    for row in refs.rows:
        if str(row.get('id') or '') not in refs.valid:
            continue
        props = row.get('properties', {})
        if row['role'] == 'BOITE' and ('CODE_PTC' in props or 'PTECH' in roles):
            support, basis = reference(row, 'CODE_PTC', {'PTECH'})
            edge(row, support, row, 'MOUNT', ('CODE_PTC',), (basis,))
            if support is None:
                pending(row, row, 'CODE_PTC', reverse=True)
                if not str(props.get('CODE_PTC') or '').strip():
                    _suggest_mount(snapshot, refs, row, result)
        elif row['role'] == 'INFRASTRUCTURE':
            a, ab = reference(row, 'ORIGINE', DEVICE_ROLES)
            b, bb = reference(row, 'EXTREMITE', DEVICE_ROLES)
            edge(row, a, b, 'INFRASTRUCTURE', ('ORIGINE', 'EXTREMITE'), (ab, bb))
            if a is None and b is None:
                missing_target = next(i['reference_id'] for i in reversed(result['unresolved'])
                                      if i['object_id'] == row['id'] and i.get('field') == 'EXTREMITE')
                pending(row, {'id': missing_target}, 'ORIGINE', reverse=True)
            if a is None:
                pending(row, b, 'ORIGINE', reverse=True)
            if b is None:
                pending(row, a, 'EXTREMITE')
        elif row['role'] == 'CABLE' and ('CODE_INFRA' in props or 'fw_route_ids' in props or 'INFRASTRUCTURE' in roles):
            # Codes containing spaces/hyphens are literal; only explicit list separators split.
            values = [('CODE_INFRA', v) for v in _tokens(props.get('CODE_INFRA'))]
            values += [('fw_route_ids', v) for v in _tokens(props.get('fw_route_ids'))]
            values = values or [('CODE_INFRA', '')]
            memberships = {}
            for field, value in values:
                if field == 'fw_route_ids':
                    route = [r for r in refs.rows if str(r.get('id') or '') == value]
                    if len(route) == 1 and route[0].get('role') == 'ROAD':
                        continue  # Roads are route resources, not carrier assets.
                carrier, basis = reference(row, field, {'INFRASTRUCTURE'}, value, by_id=field == 'fw_route_ids')
                if carrier:
                    if carrier['id'] in memberships:
                        memberships[carrier['id']]['evidence']['fields'][field] = value
                        continue
                    details = carrier_details(carrier)
                    association = {'id': 'carrier-use:' + row['id'] + ':' + carrier['id'],
                        'object_id': row['id'], 'source': row['id'], 'target': carrier['id'],
                        'kind': 'CARRIER_USE', 'state': 'DECLARED',
                        'carrier_type': details['carrier_type'], 'carrier_label': details['carrier_label'],
                        'cable_mode_pose': props.get('MODE_POSE'),
                        'label': '敷设 · ' + details['carrier_label'],
                        'evidence': {'basis': 'CURRENT_LAYER_FIELDS', 'fields': {field: value},
                                     'resolution': basis, 'carrier_fields': details['carrier_fields']}}
                    memberships[carrier['id']] = association
                    result['associations'].append(association)
                else:
                    # An edge-to-edge reference has no device anchor. Use a
                    # diagram-only cable reference, never a fake GIS device.
                    identity = 'relation-owner:' + row['id']
                    if not any(n['id'] == identity for n in result['reference_nodes']):
                        result['reference_nodes'].append({'id': identity, 'role': 'REFERENCE',
                            'label': '光缆引用 · ' + str(row.get('code') or row['id']),
                            'virtual': True, 'selectable': False, 'candidate_ids': []})
                    pending(row, {'id': identity}, field)
    return result


def _suggest_mount(snapshot, refs, owner, result):
    # Only explicitly metre-based coordinates, never degrees or unknown units.
    crs = str(snapshot.get('metric_crs') or snapshot.get('crs') or '')
    if not re.fullmatch(r'EPSG:32[67](?:0[1-9]|[1-5][0-9]|60)', crs):
        return

    def point(row):
        g = row.get('metric_geometry') if snapshot.get('metric_crs') else row.get('geometry')
        if not g or g.get('type') != 'Point':
            return None
        xy = g.get('coordinates') or []
        if len(xy) < 2 or not all(isinstance(v, (int, float)) and isfinite(v) for v in xy[:2]):
            return None
        return xy[:2]

    origin = point(owner)
    if origin is None:
        return
    hits = []
    for support in refs.rows:
        xy = point(support)
        if support.get('role') == 'PTECH' and xy is not None:
            distance = hypot(xy[0] - origin[0], xy[1] - origin[1])
            if distance <= CONTACT_METRES:
                hits.append((support, distance))
    if len(hits) == 1 and str(hits[0][0].get('id') or '') in refs.valid:
        support, distance = hits[0]
        result['suggestions'].append({'id': 'suggested-mount:' + owner['id'],
            'object_id': owner['id'], 'source': support['id'], 'target': owner['id'],
            'kind': 'MOUNT', 'state': 'SUGGESTED', 'label': '待确认安装',
            'evidence': {'basis': 'UNIQUE_METRIC_POINT_CONTACT', 'field': 'CODE_PTC',
                         'distance_m': distance, 'threshold_m': CONTACT_METRES, 'crs': crs}})
