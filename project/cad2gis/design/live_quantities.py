"""Auditable physical quantities over detached metre-based working snapshots.

ALL describes stock; PLANNED describes explicitly planned assets; DELTA compares
UUIDs with a prior snapshot. Geometry is measured per physical object, never per
graph edge or dissolved corridor. Prices are caller supplied. No I/O or QGIS.

Catalogue keys are (item_code, specification, unit). Specifications are canonical
``FIELD=value;FIELD=value`` strings; only an explicit ``*`` is a fallback.
"""
from collections import defaultdict
from copy import deepcopy
import math
import json
import re
import unicodedata
from uuid import NAMESPACE_URL, uuid5

from .live_network import _inputs, _refs, build_network, fingerprint


RULE_VERSION = 'FW-LIVE-QUANTITIES-1'
PHYSICAL_ROLES = frozenset(('CABLE', 'INFRASTRUCTURE', 'PTECH', 'BOITE', 'SITE'))


def _text(value):
    return '' if value is None else str(value).strip()


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _finite(value):
    if not math.isfinite(value):
        raise ValueError('NONFINITE_CALCULATED_QUANTITY')
    return round(value, 6)


def _normal(value):
    return unicodedata.normalize('NFKD', _text(value)).encode('ascii', 'ignore').decode().upper()


def _status(obj):
    p = obj.get('properties', {})
    origin, status = _normal(p.get('fw_origin')), _normal(p.get('STATUT'))
    if origin == 'PLANNED' or status in ('EN PROJET', 'PLANNED', 'PROPOSED', 'PROJECT', 'A CONSTRUIRE'):
        return 'PLANNED'
    if status in ('DEPLOYE', 'EXISTANT', 'EXISTING', 'INSTALLED', 'EN SERVICE', 'BUILT'):
        return 'EXISTING'
    return 'UNKNOWN'


def _specification(obj):
    p = obj.get('properties', {})
    explicit = next((_text(p.get(k)) for k in ('SPECIFICATION', 'SPEC', 'MODELE', 'MODEL') if _text(p.get(k))), '')
    type_fields = ('TYPE_CABLE', 'TYPE') if obj['role'] == 'CABLE' else ('TYPE', 'TYPE_INFRA', 'TYPE_PTECH', 'TYPE_SITE')
    type_field = next((k for k in type_fields if _text(p.get(k))), None)
    parts = ['SPECIFICATION=' + explicit] if explicit else []
    if type_field:
        parts.append(type_field + '=' + _text(p[type_field]))
    if obj['role'] in ('CABLE', 'BOITE'):
        capacity = _number(p.get('CAPACITE'))
        if capacity is not None:
            parts.append('CAPACITE=' + format(capacity, 'g'))
    return ';'.join(parts) or None, bool(explicit or type_field)


def _options(options):
    result = deepcopy(options or {})
    result['scope'] = _text(result.get('scope', 'ALL')).upper()
    if result['scope'] not in ('ALL', 'PLANNED', 'DELTA'):
        raise ValueError('INVALID_QUANTITY_SCOPE')
    for key, default in (('slack_percent', 0), ('end_reserve_m', 0), ('source_length_tolerance_m', .1)):
        result[key] = _number(result.get(key, default))
        if result[key] is None:
            raise ValueError('INVALID_' + key.upper())
    selected = result.get('selected_ids', result.get('selected', [])) or []
    if not isinstance(selected, (list, tuple, set)) or any(not isinstance(v, str) for v in selected):
        raise ValueError('INVALID_SELECTED_IDS')
    result['selected_ids'] = sorted(set(selected))
    result.pop('selected', None)
    return result


def _catalogue(options):
    entries = options.get('catalogue') or []
    if not isinstance(entries, list):
        raise ValueError('INVALID_CATALOGUE')
    prices = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('INVALID_CATALOGUE_ENTRY')
        key = tuple(_text(entry.get(k)) for k in ('item_code', 'specification', 'unit'))
        if not all(key):
            raise ValueError('INVALID_CATALOGUE_KEY')
        if key in prices:
            raise ValueError('AMBIGUOUS_CATALOGUE_KEY')
        raw = entry.get('unit_price')
        price = _number(raw)
        if raw is not None and price is None:
            raise ValueError('INVALID_CATALOGUE_PRICE')
        currency = _text(entry.get('currency')).upper()
        if currency and not re.fullmatch('[A-Z]{3}', currency):
            raise ValueError('INVALID_CATALOGUE_CURRENCY')
        prices[key] = (price, currency or None)
    return prices


def _replacement(before, after):
    """Physical specification/path changes require a full replacement estimate."""
    if before['role'] != after['role'] or _canonical(before.get('geometry')) != _canonical(after.get('geometry')):
        return True
    fields = ('CAPACITE', 'TYPE', 'TYPE_CABLE', 'TYPE_INFRA', 'TYPE_PTECH', 'TYPE_SITE',
              'SPECIFICATION', 'SPEC', 'MODELE', 'MODEL')
    return any(before['properties'].get(k) != after['properties'].get(k) for k in fields)


def _canonical(value):
    # Persisted GeoJSON uses lists, whereas Shapely mapping uses tuples.
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def calculate_quantities(snapshot, options=None, baseline=None):
    """Return JSON-safe per-object quantities, evidence, issues and scoped metrics.

    ``selected_ids`` limits physical objects, without implicitly buying referenced
    carriers. DELTA needs a parent snapshot in the same CRS. Replacement cable
    material is its full new length plus allowances; old assets have separate
    positive recovery lines. Metadata-only edits have an unresolved work scope.
    Installation and procurement are separate labour/material catalogue items.
    """
    opts = _options(options)
    prices = _catalogue(opts)
    objects, codes, geometries = _inputs(snapshot)
    current_fp = fingerprint(snapshot)
    scope = opts['scope']
    baseline_fp = None
    old_objects, old_geometries = {}, {}
    if scope == 'DELTA':
        if baseline is None:
            raise ValueError('DELTA_BASELINE_REQUIRED')
        if baseline.get('crs') != snapshot.get('crs'):
            raise ValueError('DELTA_CRS_MISMATCH')
        old_objects, _, old_geometries = _inputs(baseline)
        baseline_fp = fingerprint(baseline)
    result = {'kind': 'QUANTITIES', 'fingerprint': current_fp, 'rule_version': RULE_VERSION,
              'options': opts, 'summary': {}, 'rows': [], 'map_features': [], 'candidates': [],
              'unresolved': [], 'carrier_utilisation': []}
    if baseline_fp:
        result['baseline_fingerprint'] = baseline_fp
    issue_keys = set()

    def issue(reason, object_id='', detail=''):
        key = (reason, object_id, detail)
        if key not in issue_keys:
            issue_keys.add(key)
            result['unresolved'].append({'reason': reason, 'object_id': object_id, 'detail': detail})

    selected = set(opts['selected_ids'])
    for missing in sorted(selected - (objects.keys() | old_objects.keys())):
        issue('SELECTED_OBJECT_NOT_FOUND', missing)

    def included(obj):
        return (not selected or obj['id'] in selected) and (scope != 'PLANNED' or _status(obj) == 'PLANNED')

    chosen = {i: obj for i, obj in objects.items() if included(obj)}
    totals = defaultdict(float)
    missing_lengths = defaultdict(int)
    equipment = defaultdict(int)
    categories = {'added': 0, 'modified': 0, 'replaced': 0, 'deleted': 0, 'unchanged': 0}
    object_features = {}

    def length(obj, geom):
        g = geom.get(obj['id'])
        if g is None or g.geom_type not in ('LineString', 'MultiLineString') or g.length <= 0:
            issue('INVALID_GEOMETRY', obj['id'], 'Measured line geometry is required; declared length is not a substitute')
            return None
        if obj['role'] == 'CABLE' and g.geom_type == 'MultiLineString':
            issue('DISCONTINUOUS_CABLE_GEOMETRY', obj['id'],
                  'Sum of surveyed parts only; no connector geometry invented; physical cable continuity requires review')
        measured = _finite(g.length)
        raw = obj['properties'].get('LONGUEUR')
        declared = _number(raw)
        if raw not in (None, '') and declared is None:
            issue('INVALID_SOURCE_LENGTH', obj['id'])
        elif declared is not None and abs(declared - measured) > opts['source_length_tolerance_m']:
            issue('SOURCE_LENGTH_MISMATCH', obj['id'], f'LONGUEUR={declared:g} m; full geometry={measured:g} m')
        return measured

    def add(obj, quantity_type, category, item_code, quantity, unit, basis, source_fp=None):
        spec, typed = _specification(obj)
        if not typed:
            issue('MISSING_SPECIFICATION', obj['id'])
        if obj['role'] in ('CABLE', 'BOITE') and _number(obj['properties'].get('CAPACITE')) is None:
            issue('UNKNOWN_CAPACITY', obj['id'])
        status = _status(obj)
        if status == 'UNKNOWN':
            issue('UNKNOWN_ASSET_STATUS', obj['id'])
        entry = prices.get((item_code, spec, unit), prices.get((item_code, '*', unit)))
        price, currency = entry if entry is not None else (None, None)
        if price is None:
            issue('MISSING_PRICE', obj['id'], item_code)
        elif currency is None:
            issue('MISSING_CURRENCY', obj['id'], item_code)
        if quantity is None:
            issue('UNKNOWN_QUANTITY', obj['id'], item_code)
        amount = _finite(quantity * price) if quantity is not None and price is not None and currency else None
        row_id = str(uuid5(NAMESPACE_URL, '|'.join(('FW-QUANTITY', obj['id'], category, quantity_type, item_code, spec or ''))))
        row = {'id': row_id, 'object_id': obj['id'], 'code': obj['code'], 'kind': quantity_type,
               'detail': basis, 'geometry': deepcopy(obj.get('geometry')), 'item_code': item_code,
               'specification': spec, 'quantity': quantity, 'unit': unit, 'status': status, 'basis': basis,
               'unit_price': price, 'amount': amount, 'currency': currency, 'category': category,
               'quantity_type': quantity_type, 'role': obj['role'], 'rule_version': RULE_VERSION,
               'snapshot_fingerprint': current_fp, 'source_fingerprint': source_fp or current_fp}
        result['rows'].append(row)
        object_features[(obj['id'], category, source_fp or current_fp)] = {k: deepcopy(row[k]) for k in
            ('id', 'object_id', 'code', 'kind', 'detail', 'geometry', 'category', 'snapshot_fingerprint')}

    def physical(obj, category, geom, recovery=False):
        role = obj['role']
        if role not in PHYSICAL_ROLES:
            return
        source_fp = baseline_fp if recovery else current_fp
        if role in ('CABLE', 'INFRASTRUCTURE'):
            measured = length(obj, geom)
            if recovery:
                add(obj, 'RECOVERY', category, role + '_RECOVERY', measured, 'm',
                    'Separate recovery/removal quantity from parent full geometry; no negative procurement', source_fp)
                return
            key = 'cable_installation_length_m' if role == 'CABLE' else 'infrastructure_length_m'
            if measured is not None:
                totals[key] += measured
            else:
                missing_lengths[key] += 1
            if scope == 'ALL':
                add(obj, 'INVENTORY', category, role + '_INVENTORY', measured, 'm',
                    'Stock inventory: full geometry once per physical UUID; no construction assumption')
            elif role == 'CABLE':
                add(obj, 'INSTALLATION', category, 'CABLE_INSTALLATION', measured, 'm',
                    'Full cable geometry once per UUID; independent of split network edges')
                procurement = None if measured is None else _finite(measured * (1 + opts['slack_percent'] / 100) + 2 * opts['end_reserve_m'])
                if procurement is not None:
                    totals['cable_procurement_length_m'] += procurement
                else:
                    missing_lengths['cable_procurement_length_m'] += 1
                add(obj, 'PROCUREMENT', category, 'CABLE_PROCUREMENT', procurement, 'm',
                    f"Full new cable length × (1 + {opts['slack_percent']:g}% slack) + 2 × {opts['end_reserve_m']:g} m end reserve, once per cable")
            else:
                add(obj, 'CONSTRUCTION', category, 'INFRASTRUCTURE_CONSTRUCTION', measured, 'm',
                    'Unique physical infrastructure UUID measured once; references do not multiply length')
        else:
            # One explicit device feature is evidence for one equipment object.
            # Aggregate source counts are never invented from capacity/households.
            if obj['id'] not in geom:
                issue('INVALID_GEOMETRY', obj['id'], 'Equipment record counted; location geometry is unavailable')
            if not recovery:
                equipment[role] += 1
            add(obj, 'RECOVERY' if recovery else 'INVENTORY' if scope == 'ALL' else 'COUNT', category,
                role + ('_RECOVERY' if recovery else '_INVENTORY' if scope == 'ALL' else '_EQUIPMENT'),
                1, 'ea', 'One explicit physical equipment record per UUID; ' +
                ('separate removal/recovery item' if recovery else 'stock inventory' if scope == 'ALL' else 'equipment quantity'), source_fp)

    if scope == 'DELTA':
        for i in sorted(objects.keys() | old_objects.keys()):
            if selected and i not in selected:
                continue
            old, new = old_objects.get(i), objects.get(i)
            if old is None:
                categories['added'] += 1
                physical(new, 'ADDED', geometries)
            elif new is None:
                categories['deleted'] += 1
                physical(old, 'DELETED', old_geometries, recovery=True)
            elif _canonical(old) == _canonical(new):
                categories['unchanged'] += 1
            elif _replacement(old, new):
                categories['replaced'] += 1
                physical(new, 'REPLACED', geometries)
                physical(old, 'REPLACED', old_geometries, recovery=True)
            else:
                categories['modified'] += 1
                if new['role'] in PHYSICAL_ROLES:
                    add(new, 'MODIFICATION', 'MODIFIED', new['role'] + '_MODIFICATION', None, 'ea',
                        'Metadata-only edit: physical work and procurement require explicit engineering scope')
                    issue('MODIFICATION_SCOPE_UNKNOWN', i)
    else:
        for i, obj in sorted(chosen.items()):
            physical(obj, 'INVENTORY' if scope == 'ALL' else 'PLANNED', geometries)

    # Carrier membership is explicit (UUID route list or unambiguous CODE_INFRA),
    # never inferred from coincident cable geometry.
    memberships = defaultdict(set)
    for i, obj in sorted(objects.items()):
        if obj['role'] != 'CABLE':
            continue
        p = obj['properties']
        references = _refs(p.get('fw_route_ids'))
        carrier_code = _text(p.get('CODE_INFRA'))
        if carrier_code:
            matches = [key for key in codes.get(carrier_code, []) if objects[key]['role'] == 'INFRASTRUCTURE']
            if len(matches) == 1:
                references.add(matches[0])
            elif included(obj):
                issue('UNRESOLVED_CARRIER_REFERENCE', i, carrier_code)
        if not references and included(obj):
            issue('MISSING_CARRIER_REFERENCE', i)
        for carrier in references:
            if carrier in objects and objects[carrier]['role'] == 'INFRASTRUCTURE':
                memberships[carrier].add(i)
            elif (carrier not in objects or objects[carrier]['role'] != 'ROAD') and included(obj):
                issue('UNRESOLVED_CARRIER_REFERENCE', i, carrier)
    for i, members in sorted(memberships.items()):
        if not selected or i in chosen or members & chosen.keys():
            result['carrier_utilisation'].append({'object_id': i, 'code': objects[i]['code'],
                'cable_ids': sorted(members), 'cable_count': len(members), 'basis': 'EXPLICIT_CARRIER_REFERENCES'})
    carriers = [(i, geometries[i]) for i, o in sorted(chosen.items()) if o['role'] == 'INFRASTRUCTURE' and i in geometries]
    for index, (i, g) in enumerate(carriers):
        for other_id, other_g in carriers[index + 1:]:
            if g.equals(other_g):
                issue('COINCIDENT_DISTINCT_CARRIERS', i, f'Distinct UUID {other_id}; both counted, inspect asset identity')

    network = build_network(snapshot)
    reachable = set(network['reachable'])
    premises = [o for o in chosen.values() if o['role'] == 'IMB']
    known = connected_known = 0
    unknown = connected_unknown = 0
    for obj in premises:
        count = _number(obj['properties'].get('NB_LOC_TOT'))
        if count is None or not count.is_integer():
            unknown += 1
            connected_unknown += obj['id'] in reachable
            issue('UNKNOWN_HOUSEHOLDS', obj['id'], 'NB_LOC_TOT must be an explicit nonnegative integer')
        else:
            known += int(count)
            if obj['id'] in reachable:
                connected_known += int(count)
    cable_load = defaultdict(set)
    edges = {e['id']: e['object_id'] for e in network['edges']}
    # Quantity selection/status controls reported assets, not their actual load.
    # Existing/unselected premises still consume the selected cable's network.
    for obj in objects.values():
        if obj['role'] != 'IMB':
            continue
        node, visited = obj['id'], set()
        while node in network['parent'] and node not in visited:
            visited.add(node)
            node, edge = network['parent'][node]
            cable = edges[edge]
            if cable in objects and objects[cable]['role'] == 'CABLE':
                cable_load[cable].add(obj['id'])
    result['cable_utilisation'] = []
    for i, obj in sorted(chosen.items()):
        if obj['role'] != 'CABLE':
            continue
        p = obj['properties']
        capacity = _number(p.get('CAPACITE'))
        declared = {field: _number(p[field]) for field in ('NB_FIBRE_UTIL', 'NB_FIBRES_UTILISEES') if field in p}
        field = 'NB_FIBRE_UTIL' if 'NB_FIBRE_UTIL' in p else 'NB_FIBRES_UTILISEES' if 'NB_FIBRES_UTILISEES' in p else None
        conflict = len(declared) == 2 and declared['NB_FIBRE_UTIL'] != declared['NB_FIBRES_UTILISEES']
        used = declared.get(field) if not conflict else None
        if conflict:
            issue('CONFLICTING_FIBRE_UTILISATION_DECLARATIONS', i,
                  'NB_FIBRE_UTIL conflicts with NB_FIBRES_UTILISEES; no confident used-fibre count or ratio')
        for declared_field, value in declared.items():
            if value is None and p[declared_field] not in (None, ''):
                issue('INVALID_FIBRE_UTILISATION', i, f'{declared_field} must be a finite nonnegative declared count')
        ratio = used / capacity if used is not None and capacity else None
        if ratio is not None and not math.isfinite(ratio):
            ratio = None
            issue('INVALID_FIBRE_UTILISATION', i, 'Declared used fibres and capacity cannot yield a finite ratio')
        if used is not None and capacity is not None and used > capacity:
            issue('DECLARED_FIBRE_OVER_CAPACITY', i)
        result['cable_utilisation'].append({'object_id': i, 'code': obj['code'], 'capacity_fibres': capacity,
            'used_fibres': used, 'utilisation_ratio': ratio,
            'used_fibres_field': field, 'declared_used_fibres': declared, 'declaration_conflict': conflict,
            'connected_premises': len(cable_load[i]), 'premise_ids': sorted(cable_load[i]),
            'basis': 'Evidenced rooted paths; ' +
                (f'declared used-fibre source: {field}' if field else 'no declared used-fibre field') +
                ('; conflicting declarations, utilisation unknown' if conflict else '') +
                '; declared counts do not prove available fibres or optical readiness'})

    subtotals = defaultdict(float)
    unpriced = []
    for row in result['rows']:
        if row['amount'] is None:
            unpriced.append(row['id'])
        else:
            subtotals[row['currency']] += row['amount']
    subtotals = {k: _finite(v) for k, v in sorted(subtotals.items())}
    if len(subtotals) > 1:
        issue('MIXED_CURRENCIES', detail='Separate currency subtotals; no exchange rate or combined total inferred')
    price_complete = bool(result['rows']) and not unpriced
    quantities_complete = not any(u['reason'] in ('INVALID_GEOMETRY', 'MISSING_SPECIFICATION',
        'UNKNOWN_QUANTITY', 'UNKNOWN_CAPACITY') for u in result['unresolved'])
    total_complete = price_complete and quantities_complete and len(subtotals) == 1
    groups = {}
    for row in result['rows']:
        fields = ('item_code', 'specification', 'unit', 'category', 'status')
        key = tuple(row[k] for k in fields)
        group = groups.setdefault(key, {**{k: row[k] for k in fields},
            'known_quantity_subtotal': 0., 'unknown_quantity_objects': 0, 'object_ids': []})
        if row['quantity'] is None:
            group['unknown_quantity_objects'] += 1
        else:
            group['known_quantity_subtotal'] += row['quantity']
        group['object_ids'].append(row['object_id'])
    for group in groups.values():
        group['known_quantity_subtotal'] = _finite(group['known_quantity_subtotal'])
        group['quantity'] = None if group['unknown_quantity_objects'] else group['known_quantity_subtotal']
    summary = {key: _finite(totals[key]) for key in ('cable_installation_length_m', 'cable_procurement_length_m', 'infrastructure_length_m')}
    summary.update({'scope': scope, 'interpretation': 'STOCK_INVENTORY' if scope == 'ALL' else 'PARENT_VERSION_DELTA' if scope == 'DELTA' else 'PLANNED_CONSTRUCTION',
        'equipment_counts': dict(sorted(equipment.items())), 'unknown_length_objects': dict(missing_lengths),
        'premises': len(premises), 'connected_premises': sum(o['id'] in reachable for o in premises),
        'known_households': known, 'households_unknown_premises': unknown,
        'connected_known_households': connected_known, 'connected_unknown_household_premises': connected_unknown,
        'premise_connectivity_ratio': sum(o['id'] in reachable for o in premises) / len(premises) if premises else None,
        'known_household_connectivity_ratio': connected_known / known if known else None,
        'shared_carriers': sum(r['cable_count'] > 1 for r in result['carrier_utilisation']),
        'rows': len(result['rows']), 'priced_subtotals': subtotals, 'price_complete': price_complete,
        'quantities_complete': quantities_complete, 'total_complete': total_complete,
        'item_groups': list(groups.values()),
        'unpriced_rows': unpriced, 'unpriced_row_count': len(unpriced),
        'total_amount': next(iter(subtotals.values())) if total_complete else None,
        'currency': next(iter(subtotals)) if len(subtotals) == 1 else None,
        'issues': len(result['unresolved'])})
    if scope == 'DELTA':
        summary['delta'] = categories
        summary['baseline_fingerprint'] = baseline_fp
    result['summary'] = summary
    result['map_features'] = list(object_features.values())
    return result
