"""Detached, evidence-preserving records for a native topology diagram.

This module renders solver output; it never infers connections from positions.
Its coordinates are diagram coordinates, not GIS geometry.
"""
from collections import defaultdict, deque
from copy import deepcopy
import hashlib
import json
from .topology_relations import References, carrier_details, facility_relations


NODE_ROLES = frozenset({'SITE', 'BOITE', 'IMB', 'PTECH'})


def build_declared_network(snapshot):
    """Read explicit map references, without asserting delivery or fibre validity.

    This does not infer a connection from nearby/intersecting geometry, measure
    distances, or create design input. Ambiguous references remain issues.
    """
    references = References(snapshot)
    rows, codes = {}, defaultdict(list)
    for row in snapshot.get('objects', []):
        rows[row['id']] = row
        code = str(row.get('code') or '').strip()
        if code and row['role'] in NODE_ROLES:
            codes[code].append(row)
    edges, issues = [], []

    def issue(row, kind, field, value):
        issues.append({'kind': kind, 'object_id': row['id'],
                       'detail': f'{field}: {value or "未填写"}', 'basis': 'CURRENT_LAYER_FIELDS'})

    def resolve(row, field, roles):
        code = str(row.get('properties', {}).get(field) or '').strip()
        hit, basis = references.resolve(code, roles)
        if hit is None:
            issue(row, basis, field, code)
            return None
        return hit['id']

    def connect(row, source, target, kind, fields):
        if source is None or target is None:
            return
        if source == target:
            issue(row, 'SELF_REFERENCE', '/'.join(fields), row.get('code'))
            return
        edges.append({'id': 'declared:' + kind + ':' + row['id'],
                      'object_id': row['id'], 'source': source, 'target': target,
                      'kind': kind, 'state': 'DECLARED',
                      'evidence': {'basis': 'CURRENT_LAYER_FIELDS',
                          'resolution': 'UNIQUE_SOURCE_ALIAS' if any(
                              references.resolve(row.get('properties', {}).get(key), {'BOITE'} if key == 'BPE_CODE' else NODE_ROLES)[1] == 'UNIQUE_SOURCE_ALIAS'
                              for key in fields) else 'EXACT_CODE', 'fields': {
                          key: row.get('properties', {}).get(key) for key in fields}}})

    for row in snapshot.get('objects', []):
        if str(row.get('id') or '') not in references.valid:
            continue
        if row['role'] == 'CABLE':
            source = resolve(row, 'ORIGINE', NODE_ROLES)
            target = resolve(row, 'EXTREMITE', NODE_ROLES)
            connect(row, source, target, 'CABLE', ('ORIGINE', 'EXTREMITE'))
        elif row['role'] == 'IMB':
            source = resolve(row, 'BPE_CODE', {'BOITE'})
            connect(row, source, row['id'], 'SERVICE', ('BPE_CODE',))
    return {'edges': edges, 'issues': issues, 'verified': False,
            'roots': [r['id'] for r in rows.values() if r['role'] == 'SITE']}


def build_topology_view(snapshot, network=None, *, diagnostics=(), candidates=()):
    facilities = facility_relations(snapshot)
    objects, nodes, issues = {}, [], deepcopy((network or {}).get('issues', []))
    for item in diagnostics:
        issues.append(deepcopy(item) if isinstance(item, dict) else
                      {'kind': 'INPUT_REJECTED', 'detail': str(item)})
    for index, original in enumerate(snapshot.get('objects', [])):
        row = deepcopy(original)
        identity = str(row.get('id') or '')
        if not identity or identity in objects:
            issues.append({'kind': 'AMBIGUOUS_OBJECT_ID', 'object_id': identity,
                           'detail': 'Object identity is missing or duplicated; map binding disabled.'})
            identity = f'unverified:{index}:{identity}'
            row['id'] = identity
            row['selectable'] = False
        objects[identity] = row
        if row.get('role') in NODE_ROLES:
            properties = row.get('properties', {})
            label = str(row.get('code') or properties.get('HANDLE') or identity)
            nodes.append({'id': identity, 'role': row['role'], 'code': row.get('code', ''),
                          'label': label, 'reachable': identity in (network or {}).get('reachable', []),
                          'candidate_ids': []})
    node_ids = {n['id'] for n in nodes}
    edges = []
    for original in list((network or {}).get('edges', [])) + facilities['edges']:
        if original.get('source') not in node_ids or original.get('target') not in node_ids:
            issues.append({'kind': 'UNRESOLVED_GRAPH_ENDPOINT',
                           'object_id': original.get('object_id'),
                           'detail': 'An endpoint is absent from the current object snapshot.'})
            continue
        edge = deepcopy(original)
        obj = objects.get(edge.get('object_id'), {})
        prefix = {'MOUNT': '安装 · ', 'INFRASTRUCTURE': '承载 · '}.get(edge.get('kind'), '')
        if edge.get('kind') == 'INFRASTRUCTURE':
            details = carrier_details(obj)
            edge.update(carrier_type=details['carrier_type'], carrier_label=details['carrier_label'])
            edge['evidence']['carrier_fields'] = details['carrier_fields']
            prefix = details['carrier_label'] + ' · '
        edge['label'] = prefix + str(obj.get('code') or edge.get('kind') or edge['id'])
        edge['state'] = edge.get('state') or ('LOGICAL' if edge.get('kind') == 'SERVICE' else 'EXISTING')
        edge['candidate_ids'] = []
        edges.append(edge)
    represented = {e.get('object_id') for e in edges}
    unconnected = [deepcopy(o) for i, o in objects.items()
                   if o.get('role') == 'CABLE' and i not in represented]
    candidate_records, candidate_edges = {}, []
    nodes_by_id = {n['id']: n for n in nodes}
    for candidate in candidates:
        row = deepcopy(candidate)
        identity = 'candidate:' + str(row['id'])
        candidate_records[identity] = row
        object_id = row.get('object_id')
        if object_id in nodes_by_id:
            nodes_by_id[object_id]['candidate_ids'].append(identity)
        for edge in edges:
            if edge.get('object_id') == object_id:
                edge['candidate_ids'].append(identity)
        if row.get('target_id') in node_ids and object_id in node_ids:
            candidate_edges.append({'id': identity, 'object_id': object_id,
                                    'source': row['target_id'], 'target': object_id,
                                    'kind': row.get('kind', 'CANDIDATE'),
                                    'state': 'CANDIDATE', 'label': '候选 · ' + str(row.get('code') or row['id']),
                                    'evidence': 'UNADOPTED_DESIGN_CANDIDATE'})
    fingerprint = (network or {}).get('fingerprint') or hashlib.sha256(
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf8')).hexdigest()
    pending = facilities['pending_edges']
    issues.extend(facilities['unresolved'])
    # Missing optical endpoints are diagram references, never delivery assets.
    refs = References(snapshot)
    for row in snapshot.get('objects', []):
        if str(row.get('id') or '') not in refs.valid:
            continue
        fields = ('ORIGINE', 'EXTREMITE') if row.get('role') == 'CABLE' else ('BPE_CODE',) if row.get('role') == 'IMB' else ()
        represented_optical = any(e.get('kind') == 'CABLE' and e.get('object_id') == row['id'] or
                                  e.get('kind') == 'SERVICE' and e.get('target') == row['id'] for e in edges)
        if represented_optical or not any(f in row.get('properties', {}) for f in fields):
            continue
        ends = []
        for field in fields:
            value = row.get('properties', {}).get(field)
            hit, reason = refs.resolve(value, {'BOITE'} if field == 'BPE_CODE' else NODE_ROLES)
            if hit:
                ends.append(hit['id'])
            else:
                identity = f'reference:{row["id"]}:{field}'
                facilities['reference_nodes'].append({'id': identity, 'role': 'REFERENCE',
                    'label': field + ' · ' + str(value or '缺失'), 'code': str(value or ''),
                    'virtual': True, 'selectable': False, 'candidate_ids': []})
                ends.append(identity)
                # Core/declared network may already have reported this issue.
                if not any(i.get('object_id') == row['id'] and field in str(i.get('detail', '')) for i in issues):
                    issues.append({'kind': reason, 'object_id': row['id'], 'field': field,
                                   'requested': value, 'detail': field + ': ' + str(value or '未填写')})
        if fields:
            if len(ends) == 1:
                ends.append(row['id'])
            if any(e.startswith('reference:') for e in ends):
                pending.append({'id': 'pending-optical:' + row['id'], 'object_id': row['id'],
                    'source': ends[0], 'target': ends[1], 'kind': 'UNRESOLVED', 'state': 'UNRESOLVED',
                    'label': '待核 · ' + str(row.get('code') or row['id']),
                    'evidence': {'basis': 'CURRENT_LAYER_FIELDS', 'fields': {f: row.get('properties', {}).get(f) for f in fields}}})
    used = {i for e in pending for i in (e['source'], e['target'])}
    nodes.extend(n for n in facilities['reference_nodes'] if n['id'] in used)
    type_counts = defaultdict(int)
    type_labels = {}
    for row in objects.values():
        if row['role'] == 'INFRASTRUCTURE':
            details = carrier_details(row)
            type_counts[details['carrier_type']] += 1
            type_labels[details['carrier_type']] = details['carrier_label']
    anchored = {e.get('object_id') for e in edges}
    overlays = [deepcopy(a) for a in facilities['associations'] if a['source'] in anchored and a['target'] in anchored]
    return {'fingerprint': fingerprint, 'verified': network is not None and (network or {}).get('verified', True) and not diagnostics,
            'objects': objects, 'nodes': nodes, 'edges': edges, 'issues': issues,
            'roots': list((network or {}).get('roots', [])),
            'unconnected_objects': unconnected, 'candidates': candidate_records,
            'candidate_edges': candidate_edges, 'pending_edges': pending,
            'suggestion_edges': facilities['suggestions'], 'associations': facilities['associations'],
            'association_overlays': overlays,
            'carrier_types': [{'type': t, 'label': type_labels[t], 'count': type_counts[t]} for t in sorted(type_counts)]}


def filter_topology(view, mode='ALL', *, carrier_type=None):
    """Filter relation semantics without feeding facilities into the optical solver."""
    result = deepcopy(view)
    if mode == 'ALL':
        return result
    result['association_overlays'] = []
    if mode == 'CARRIER':
        result['layout_kind'] = 'CARRIER'
        carriers = {i for i, r in result['objects'].items() if r['role'] == 'INFRASTRUCTURE'
                    and (carrier_type is None or carrier_details(r)['carrier_type'] == carrier_type)}
        associations = [a for a in result.get('associations', []) if a['target'] in carriers]
        cables = ({a['source'] for a in associations} if carrier_type is not None else
                  {i for i, r in result['objects'].items() if r['role'] == 'CABLE'})
        result['nodes'] = []
        for identity in sorted(carriers | cables):
            row = result['objects'][identity]
            label = str(row.get('code') or identity)
            if row['role'] == 'INFRASTRUCTURE':
                details = carrier_details(row)
                header = '承载 · ' + details['carrier_label']
            else:
                header = '光缆'
            result['nodes'].append({'id': identity, 'role': row['role'], 'label': label,
                                    'header': header, 'candidate_ids': [],
                                    'carrier_type': details['carrier_type'] if row['role'] == 'INFRASTRUCTURE' else None})
        result['edges'] = associations
        result['candidate_edges'], result['suggestion_edges'] = [], []
        pending = [e for e in result.get('pending_edges', [])
                   if e.get('evidence', {}).get('field') in ('CODE_INFRA', 'fw_route_ids') and carrier_type is None]
        for edge in pending:
            edge['source'] = edge['object_id']
        missing = {e['target'] for e in pending}
        result['nodes'].extend(n for n in view['nodes'] if n['id'] in missing)
        result['pending_edges'] = pending
        return result
    kinds = {'CABLE', 'SERVICE'} if mode == 'OPTICAL' else {'MOUNT', 'INFRASTRUCTURE'}
    if mode == 'PENDING':
        result['edges'] = []
    else:
        result['edges'] = [e for e in result['edges'] if e['kind'] in kinds]
        if mode != 'OPTICAL':
            result['candidate_edges'] = []
        result['pending_edges'], result['suggestion_edges'] = [], []
    used = {i for key in ('edges', 'candidate_edges', 'pending_edges', 'suggestion_edges')
            for e in result.get(key, []) for i in (e['source'], e['target'])}
    result['nodes'] = [n for n in result['nodes'] if n['id'] in used]
    return result


def layout_topology(view):
    """Deterministic directed levels in weak components, including cycles."""
    identities = {n['id'] for n in view['nodes']}
    horizontal = 400 if view.get('layout_kind') == 'CARRIER' else 240
    weak, outgoing = defaultdict(set), defaultdict(set)
    for edge in view['edges'] + view.get('pending_edges', []) + view.get('suggestion_edges', []):
        a, b = edge['source'], edge['target']
        if a in identities and b in identities:
            weak[a].add(b)
            weak[b].add(a)
            outgoing[a].add(b)
    positions, seen, vertical, isolated = {}, set(), 0, []
    roots = set(view.get('roots', []))
    for seed in sorted(identities, key=lambda i: (i not in roots, i)):
        if seed in seen:
            continue
        component, pending = set(), [seed]
        while pending:
            node = pending.pop()
            if node in component:
                continue
            component.add(node)
            pending.extend(weak[node] - component)
        seen.update(component)
        if len(component) == 1 and not weak[seed]:
            isolated.append(seed)
            continue
        starts = sorted(component & roots) or [min(component)]
        depth = {i: 0 for i in starts}
        queue = deque(starts)
        while queue:
            node = queue.popleft()
            for other in sorted(outgoing[node]):
                if other not in depth:
                    depth[other] = depth[node] + 1
                    queue.append(other)
        for other in sorted(component - depth.keys()):
            depth[other] = min((depth[n] + 1 for n in weak[other] if n in depth),
                               default=max(depth.values(), default=-1) + 1)
        levels = defaultdict(list)
        for node, level in depth.items():
            levels[level].append(node)
        for level, members in sorted(levels.items()):
            for row, node in enumerate(sorted(members)):
                positions[node] = (float(level * horizontal), float(vertical + row * 90))
        vertical += (max(map(len, levels.values()), default=0) + 1) * 90
    # An unresolved map must not become a several-kilometre single column.
    # Preserve every isolated device in a compact, deterministic shelf.
    columns = min(8, max(2, int(len(isolated) ** .5 + .999)))
    for index, identity in enumerate(isolated):
        positions[identity] = (float((index % columns) * horizontal),
                               float(vertical + (index // columns) * 90))
    return positions


def focus_topology(view, selected, *, hops=1):
    """Keep a selected object's neighborhood without collapsing parallel edges."""
    selected = set(selected)
    if not selected:
        return deepcopy(view)
    nodes = {n['id'] for n in view['nodes'] if n['id'] in selected}
    all_edges = sum((view.get(key, []) for key in ('edges', 'candidate_edges', 'pending_edges', 'suggestion_edges')), [])
    associated = set(selected)
    for relation in view.get('associations', []):
        if relation['source'] in selected or relation['target'] in selected:
            associated.update((relation['source'], relation['target']))
    for edge in all_edges:
        if edge['id'] in associated or edge.get('object_id') in associated:
            nodes.update((edge['source'], edge['target']))
    limit = len(view['nodes']) if hops is None else max(0, min(int(hops), 20))
    for _ in range(limit):
        expanded = set(nodes)
        for edge in all_edges:
            if edge['source'] in nodes or edge['target'] in nodes:
                expanded.update((edge['source'], edge['target']))
        if expanded == nodes:
            break
        nodes = expanded
    result = deepcopy(view)
    result['nodes'] = [n for n in result['nodes'] if n['id'] in nodes]
    for key in ('edges', 'candidate_edges', 'pending_edges', 'suggestion_edges'):
        result[key] = [e for e in result.get(key, []) if e['source'] in nodes and e['target'] in nodes]
    anchored = {e.get('object_id') for e in result['edges']}
    result['association_overlays'] = [a for a in result.get('association_overlays', [])
                                      if a['source'] in anchored and a['target'] in anchored]
    return result
