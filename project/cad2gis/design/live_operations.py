"""Trace and single-fault planning over detached metric working snapshots.

Only surveyed cable/device relations and explicit logical service relations carry
connectivity. Carrier references describe shared resources, not optical splices.
Restoration here is a graph result; capacity, splice and common-risk engineering
remain explicit unresolved evidence. No QGIS, PROJ, file I/O or source mutation.
"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import json
import math
from uuid import NAMESPACE_URL, uuid5

from shapely.geometry import mapping, shape

from .live_network import (
    _carrier_route, _inputs, _refs, _text, _walk,
    apply_plan, build_network, fingerprint,
)

RULE_VERSION = 'FW-LIVE-OPERATIONS-1'
_CARRIERS = frozenset(('INFRASTRUCTURE', 'ROAD'))
_DEVICES = frozenset(('SITE', 'BOITE', 'IMB'))
_SRLG_FIELDS = ('SRLG', 'SRLG_ID', 'SRLG_IDS', 'fw_srlg', 'fw_srlg_ids')


def _bounded(options, key, default, low, high):
    try:
        value = float(options.get(key, default))
    except (TypeError, ValueError):
        raise ValueError('INVALID_' + key.upper()) from None
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError('INVALID_' + key.upper())
    return value


def _options(options):
    result = deepcopy(options or {})
    result['tolerance_m'] = _bounded(result, 'tolerance_m', .5, 0, 10)
    return result


def _result(snapshot, kind, options):
    return dict(kind=kind, fingerprint=fingerprint(snapshot), rule_version=RULE_VERSION,
                options=options, summary={}, rows=[], map_features=[], candidates=[], unresolved=[])


def _row(row, kind=None, detail='', key=None, geometry=None, evidence=None):
    return dict(id=key or row['id'], object_id=row['id'], code=row['code'],
                kind=kind or row['role'], detail=detail,
                geometry=deepcopy(row.get('geometry') if geometry is None else geometry),
                evidence=evidence or ['WORKING_OBJECT:' + row['id']],
                source_refs={'object_id': row['id'], 'source_wkb': row.get('source_wkb')})


def _topology_issues(network):
    # Keep the full baseline evidence, including defects beyond the currently
    # traceable component: missing edges can otherwise produce a clean-looking
    # zero-impact outage or hide the very downstream objects a trace needs.
    issues = deepcopy(network['issues'])
    for issue in issues:
        issue['reason'] = issue['kind'] + ': ' + issue['detail']
    return issues


def _households(value):
    """Households are counts; booleans and fractional numbers are not counts."""
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        if number.is_finite() and number >= 0 and number == number.to_integral_value():
            return int(number)
    except (InvalidOperation, TypeError, ValueError):
        pass
    return None


def _household_issue(row):
    issue = _row(row, 'UNKNOWN_HOUSEHOLDS',
                 'NB_LOC_TOT must be a finite nonnegative integer; booleans are invalid',
                 'UNKNOWN_HOUSEHOLDS:' + row['id'])
    issue['reason'] = 'UNKNOWN_HOUSEHOLDS: ' + issue['detail']
    return issue


def _impact(ids, rows):
    premises = sorted(i for i in ids if i in rows and rows[i]['role'] == 'IMB')
    known, unknown = 0, []
    for i in premises:
        count = _households(rows[i]['properties'].get('NB_LOC_TOT'))
        if count is None:
            unknown.append(i)
        else:
            known += count
    return dict(premises=len(premises), known_households=known,
                unknown_household_premises=len(unknown), unknown_household_ids=unknown)


def _relations(rows, codes):
    """Resolve explicit IDs/codes; retain unresolved tokens rather than guessing."""
    associations, missing = {}, {}
    for i, row in rows.items():
        if row['role'] != 'CABLE':
            continue
        props = row['properties']
        tokens = _refs(props.get('fw_route_ids')) | _refs(props.get('CODE_INFRA'))
        found, unknown = set(), set()
        for token in tokens:
            hits = [j for j in codes.get(token, []) if rows[j]['role'] in _CARRIERS]
            if token in rows and rows[token]['role'] in _CARRIERS:
                hits.append(token)
            hits = set(hits)
            if len(hits) == 1:
                found.update(hits)
            else:
                unknown.add(token)
        associations[i] = found
        if unknown or not tokens:
            missing[i] = sorted(unknown) if unknown else ['NO_REFERENCE']
    return associations, missing


def trace_network(snapshot, options=None):
    """Rooted parent/descendant trace, with cycles bounded by visited sets.

    Chords outside the selected shortest rooted tree are not silently treated as
    downstream feeds. Selecting a cable explicitly includes all its segments.
    Selecting a carrier seeds only cables with explicit carrier associations.
    """
    opts = _options(options)
    start = opts.get('start_id')
    rows, codes, _ = _inputs(snapshot)
    if not start or start not in rows:
        raise ValueError('INVALID_TRACE_START_ID')
    direction = _text(opts.get('direction', 'BOTH')).upper()
    if direction not in ('UPSTREAM', 'DOWNSTREAM', 'BOTH'):
        raise ValueError('INVALID_TRACE_DIRECTION')
    opts['direction'] = direction
    network = build_network(snapshot, opts)
    result = _result(snapshot, 'TRACE', opts)
    result['unresolved'].extend(_topology_issues(network))
    edges = {e['id']: e for e in network['edges']}
    children = defaultdict(list)
    for child, (parent, edge) in network['parent'].items():
        children[parent].append((child, edge))
    nodes, used_edges = set(), set()

    def upstream(seed):
        current, seen = seed, set()
        nodes.add(current)
        while current in network['parent'] and current not in seen:
            seen.add(current)
            parent, edge = network['parent'][current]
            used_edges.add(edge)
            nodes.add(parent)
            current = parent

    def downstream(seed):
        stack, seen = [seed], set()
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            nodes.add(current)
            # IMB is always a sink, including physical cable contacts.
            if rows[current]['role'] == 'IMB':
                continue
            for child, edge in children[current]:
                used_edges.add(edge)
                stack.append(child)

    role = rows[start]['role']
    if role in _DEVICES:
        if direction in ('UPSTREAM', 'BOTH'):
            upstream(start)
        if direction in ('DOWNSTREAM', 'BOTH'):
            downstream(start)
    elif role == 'CABLE' or role in _CARRIERS:
        associations, _ = _relations(rows, codes)
        cable_ids = {start} if role == 'CABLE' else {i for i, refs in associations.items() if start in refs}
        selected = [e for e in edges.values() if e['object_id'] in cable_ids]
        for edge in selected:
            used_edges.add(edge['id'])
            nodes.update((edge['source'], edge['target']))
        if direction in ('UPSTREAM', 'BOTH'):
            for edge in selected:
                upstream(edge['source'])
        if direction in ('DOWNSTREAM', 'BOTH'):
            for edge in selected:
                downstream(edge['target'])
        if not selected:
            result['unresolved'].append(dict(object_id=start, reason='NO_EVIDENCED_CABLE_SEGMENTS'))
    else:
        raise ValueError('UNSUPPORTED_TRACE_START_ROLE')
    for i in sorted(nodes):
        result['rows'].append(_row(rows[i], detail='Rooted ' + direction.lower() + ' trace'))
    if role in _CARRIERS:
        result['rows'].append(_row(rows[start], detail='Explicit carrier associations seed this trace'))
    for edge_id in sorted(used_edges):
        edge = edges[edge_id]
        source = rows.get(edge['object_id'])
        row = dict(id=edge_id, object_id=edge['object_id'],
                   code=source['code'] if source else rows[edge['target']]['code'],
                   kind=edge['kind'], detail=edge['evidence'], geometry=deepcopy(edge['geometry']),
                   source=edge['source'], target=edge['target'], length_m=edge['length_m'],
                   evidence=[edge['evidence']], source_refs={'object_id': edge['object_id'],
                   'source_wkb': source.get('source_wkb') if source else None})
        result['rows'].append(row)
    physical = [edges[i] for i in used_edges if edges[i]['kind'] == 'CABLE']
    result['summary'] = dict(_impact(nodes, rows), start_id=start, direction=direction,
        cable_count=len({e['object_id'] for e in physical}),
        cable_length_m=round(sum(e['length_m'] for e in physical), 6),
        logical_service_count=sum(edges[i]['kind'] == 'SERVICE' for i in used_edges),
        devices=len(nodes), edges=len(used_edges), cycle_policy='ROOTED_PARENT_TREE_WITH_VISITED_LIMIT',
        disconnected_nodes=sorted(nodes - set(network['reachable'])))
    if result['summary']['disconnected_nodes']:
        result['unresolved'].append(dict(object_id=start, reason='UNROOTED_TRACE_NODES: no evidenced upstream path'))
    for i in result['summary']['unknown_household_ids']:
        result['unresolved'].append(_household_issue(rows[i]))
    result['map_features'] = deepcopy(result['rows'])
    return result


def _groups(row):
    return set().union(*(_refs(row['properties'].get(field)) for field in _SRLG_FIELDS))


def _failure(rows, associations, missing, failure_id, mode):
    if failure_id not in rows or rows[failure_id]['role'] not in _DEVICES | _CARRIERS | {'CABLE'}:
        raise ValueError('INVALID_FAILURE_ID')
    failed = {failure_id}
    selected = rows[failure_id]
    issues, groups = [], set()
    verified = True
    if mode == 'SRLG':
        groups = _groups(selected)
        # Explicit carrier SRLG membership is also evidence for its cables.
        if selected['role'] == 'CABLE':
            for i in associations.get(failure_id, ()):
                groups.update(_groups(rows[i]))
        if not groups:
            verified = False
            issues.append(dict(object_id=failure_id, reason='SRLG_MAPPING_UNVERIFIED: no explicit risk group'))
        failed.update(i for i, row in rows.items() if _groups(row) & groups)
    elif mode == 'CARRIER':
        if selected['role'] in _CARRIERS:
            failed.add(failure_id)
        elif selected['role'] == 'CABLE':
            failed.update(associations.get(failure_id, ()))
            if failure_id in missing:
                verified = False
                issues.append(dict(object_id=failure_id, reason='CARRIER_MAPPING_UNVERIFIED: no complete explicit carrier mapping'))
        else:
            verified = False
            issues.append(dict(object_id=failure_id, reason='CARRIER_MAPPING_UNVERIFIED: selected device has no cable carrier scope'))
    carriers = {i for i in failed if rows[i]['role'] in _CARRIERS}
    if carriers:
        failed.update(i for i, refs in associations.items() if refs & carriers)
        # Missing mappings cannot be used to certify a complete carrier outage.
        if missing:
            verified = False
            issues.append(dict(object_id=failure_id,
                reason='CARRIER_MAPPING_INCOMPLETE: unmapped cables may share the failed resource',
                cable_ids=sorted(missing)))
    return dict(object_ids=failed, carrier_ids=carriers, group_ids=groups,
                mapping_verified=verified, unresolved=issues)


def _survivors(network, rows, failure):
    failed = failure['object_ids']
    adjacency = defaultdict(list)
    for edge in network['edges']:
        a, b = edge['source'], edge['target']
        if edge['object_id'] in failed or a in failed or b in failed:
            continue
        if edge['kind'] == 'SERVICE':
            # SERVICE stays directed even when a disconnected edge has no root.
            if rows[a]['role'] == 'IMB':
                a, b = b, a
            adjacency[a].append((b, edge['length_m'], edge['id']))
        else:
            adjacency[a].append((b, edge['length_m'], edge['id']))
            adjacency[b].append((a, edge['length_m'], edge['id']))
    distance, _, _ = _walk(adjacency, [i for i in network['roots'] if i not in failed],
                           {i for i, row in rows.items() if row['role'] == 'IMB'})
    return set(distance)


def _lost(baseline, reachable, rows):
    return {i for i in baseline - reachable if rows[i]['role'] == 'IMB'}


def plan_reliability(snapshot, options=None):
    """Rank single cable outages and simulate one exact selected resource fault."""
    opts = _options(options)
    opts['critical_min_premises'] = _bounded(opts, 'critical_min_premises', 1, 0, 1e12)
    if not opts['critical_min_premises'].is_integer():
        raise ValueError('INVALID_CRITICAL_MIN_PREMISES')
    opts['access_m'] = _bounded(opts, 'access_m', 25, 0, 1e6)
    opts['max_route_m'] = _bounded(opts, 'max_route_m', 2000, 0, 1e9)
    if not isinstance(opts.get('propose', False), bool):
        raise ValueError('INVALID_PROPOSE: boolean required')
    opts['propose'] = opts.get('propose', False)
    if opts.get('failure_mode') and _text(opts['failure_mode']).upper() not in ('OBJECT', 'CARRIER', 'SRLG'):
        raise ValueError('INVALID_FAILURE_MODE')
    network = build_network(snapshot, opts)
    rows, codes, geom = _inputs(snapshot)
    associations, missing = _relations(rows, codes)
    baseline = set(network['reachable'])
    result = _result(snapshot, 'RELIABILITY', opts)
    result['unresolved'].extend(_topology_issues(network))
    # Ranking evaluates faults across the entire network, so count defects
    # outside the one selected outage must remain visible too.
    result['unresolved'].extend(_household_issue(rows[i])
                                for i in _impact(rows, rows)['unknown_household_ids'])
    ranked = []
    for i, row in sorted(rows.items()):
        if row['role'] != 'CABLE':
            continue
        remaining = _survivors(network, rows, {'object_ids': {i}})
        lost = _lost(baseline, remaining, rows)
        impact = _impact(lost, rows)
        ranked.append(dict(object_id=i, code=row['code'], lost_premises=impact['premises'],
                           lost_known_households=impact['known_households'],
                           lost_unknown_household_premises=impact['unknown_household_premises'],
                           lost_premise_ids=sorted(lost), critical=impact['premises'] >= opts['critical_min_premises']))
    ranked.sort(key=lambda r: (-r['lost_premises'], -r['lost_known_households'], r['object_id']))
    result['ranked_outages'] = ranked
    selected = opts.get('failure_id') or (ranked[0]['object_id'] if ranked else None)
    if selected is None:
        result['summary'] = dict(baseline_connected_premises=_impact(baseline, rows)['premises'],
                                 lost_premises=0, lost_known_households=0,
                                 lost_unknown_household_premises=0, failure_id=None,
                                 failed_object_ids=[], mapping_verified=False, critical_cables=0)
        result['lost_premise_ids'] = []
        result['unresolved'].append(dict(object_id='', reason='NO_CABLE_FAILURE_TO_RANK: select a device or carrier'))
        return result
    if selected not in rows:
        raise ValueError('INVALID_FAILURE_ID')
    opts['failure_id'] = selected
    mode = _text(opts.get('failure_mode') or ('CARRIER' if rows[selected]['role'] in _CARRIERS else 'OBJECT')).upper()
    if mode not in ('OBJECT', 'CARRIER', 'SRLG'):
        raise ValueError('INVALID_FAILURE_MODE')
    # A carrier object failure always propagates through explicit cable mappings.
    if mode == 'OBJECT' and rows[selected]['role'] in _CARRIERS:
        mode = 'CARRIER'
    opts['failure_mode'] = mode
    failure = _failure(rows, associations, missing, selected, mode)
    remaining = _survivors(network, rows, failure)
    lost = _lost(baseline, remaining, rows)
    impact = _impact(lost, rows)
    result['lost_premise_ids'] = sorted(lost)
    result['summary'] = dict(failure_id=selected, failure_mode=mode,
        failed_object_ids=sorted(failure['object_ids']), failed_carrier_ids=sorted(failure['carrier_ids']),
        srlg_ids=sorted(failure['group_ids']), mapping_verified=failure['mapping_verified'],
        baseline_connected_premises=_impact(baseline, rows)['premises'],
        already_disconnected_premises=sum(row['role'] == 'IMB' and i not in baseline for i, row in rows.items()),
        lost_premises=impact['premises'], lost_known_households=impact['known_households'],
        lost_unknown_household_premises=impact['unknown_household_premises'],
        critical_cables=sum(r['critical'] for r in ranked), graph_restoration_only=True,
        certification='NOT_ASSESSED')
    result['unresolved'].extend(failure['unresolved'])
    for ranked_row in ranked:
        i = ranked_row['object_id']
        record = _row(rows[i], 'CABLE_OUTAGE',
                      f"Single object outage: {ranked_row['lost_premises']} premises newly lost", 'OUTAGE:' + i)
        record.update(ranked_row)
        result['rows'].append(record)
    for i in sorted(failure['object_ids']):
        result['rows'].append(_row(rows[i], 'FAILED_' + rows[i]['role'],
                                  'Selected ' + mode + ' failure', 'FAILED:' + i))
    for i in sorted(lost):
        result['rows'].append(_row(rows[i], 'LOST_PREMISE',
                                  'Baseline reachable; disconnected by selected fault', 'LOST:' + i,
                                  evidence=['BASELINE_ROOT_REACHABLE', mode + ':' + selected]))
    if opts['propose'] and lost:
        _propose(snapshot, result, rows, geom, network, associations, missing, failure, remaining, lost)
    result['map_features'] = deepcopy(result['rows'])
    return result


def _propose(snapshot, result, rows, geom, network, associations, missing, failure, remaining, lost):
    opts = result['options']
    forbidden = set(failure['carrier_ids'])
    for i in failure['object_ids']:
        forbidden.update(associations.get(i, ()))
    # An explicit shared risk on an associated carrier also bars that route.
    risk = set(failure['group_ids'])
    for i in forbidden:
        risk.update(_groups(rows[i]))
    forbidden.update(i for i, row in rows.items() if row['role'] in _CARRIERS and _groups(row) & risk)
    failed_points = [geom[i] for i in failure['object_ids'] if i in geom and rows[i]['role'] in _DEVICES]
    lines = {i: g for i, g in geom.items() if rows[i]['role'] in _CARRIERS
             and i not in forbidden and i not in failure['object_ids'] and g.geom_type == 'LineString'
             and not any(g.distance(point) <= opts['tolerance_m'] for point in failed_points)}
    targets = {i: geom[i] for i in remaining if i in geom and rows[i]['role'] in ('SITE', 'BOITE')
               and geom[i].geom_type == 'Point'}
    # Every lost premise is attached to one disconnected device component. All
    # disconnected BOITE are considered, and only simulated effective routes pass.
    starts = [i for i in geom if rows[i]['role'] == 'BOITE' and i in network['reachable']
              and i not in remaining and i not in failure['object_ids'] and geom[i].geom_type == 'Point']
    for start in sorted(starts):
        route = _carrier_route(geom[start], targets, lines, opts['access_m'], opts['max_route_m'])
        if route is None:
            continue
        target, path, route_ids, access = route
        # Endpoint ACCESS stubs are also part of the proposed cable: a stub
        # cannot run through the failed device even when its carrier avoids it.
        if any(path.distance(point) <= opts['tolerance_m'] for point in failed_points):
            continue
        # _carrier_route returns geometry from the reachable target to start.
        seed = json.dumps([opts['failure_id'], opts['failure_mode'], start, target,
                           route_ids, mapping(path)], sort_keys=True)
        candidate_id = str(uuid5(NAMESPACE_URL, 'FW-PROTECTION:' + seed))
        cable_id = str(uuid5(NAMESPACE_URL, candidate_id + ':CABLE'))
        code = 'FW-PROT-' + cable_id[:12].upper()
        props = dict(CODE=code, ORIGINE=rows[target]['code'], EXTREMITE=rows[start]['code'],
                     TYPE_CABLE='DISTRIBUTION', STATUT='EN PROJET',
                     CODE_INFRA=rows[route_ids[0]]['code'] if len(route_ids) == 1 and rows[route_ids[0]]['role'] == 'INFRASTRUCTURE' else None,
                     fw_route_ids=json.dumps(route_ids), LONGUEUR=round(path.length, 3),
                     fw_uuid=cable_id, fw_origin='PLANNED', fw_status='DRAFT',
                     COMMENT='PLANNED: graph bypass; capacity, splices and common-risk require engineering evidence')
        candidate = dict(id=candidate_id, kind='PROTECTION_BYPASS', object_id=start, code=rows[start]['code'],
            detail='Routed bypass; graph restoration under selected fault only', geometry=mapping(path),
            target_id=target, target_code=rows[target]['code'], route_ids=route_ids,
            length_m=round(path.length, 6), access_m=round(access, 6), updates={},
            additions=[dict(id=cable_id, role='CABLE', code=code, geometry=mapping(path), properties=props)])
        temporary = dict(result, candidates=[candidate])
        simulation = simulate_reliability_candidate(snapshot, temporary, candidate_id)
        if not simulation['restored_premises']:
            continue
        candidate.update(simulation)
        candidate['independence_verified'] = False
        candidate['excluded_carrier_ids'] = sorted(forbidden)
        result['candidates'].append(candidate)
        result['rows'].append(dict(id=candidate_id, object_id=start, code=rows[start]['code'],
            kind='PROTECTION_BYPASS', detail=f"{simulation['restored_premises']} premises graph-restored; engineering unverified",
            geometry=mapping(path), evidence=['ROUTE:' + i for i in route_ids],
            source_refs={'failure_id': opts['failure_id'], 'route_ids': route_ids},
            length_m=candidate['length_m'], restored_premises=simulation['restored_premises']))
    if not result['candidates']:
        result['unresolved'].append(dict(object_id=opts['failure_id'], reason='NO_SUPPORTED_BYPASS: no effective route to surviving SITE/BOITE within limits'))
    else:
        for reason in ('CAPACITY_UNVERIFIED: cable fibres, device ports and loading require evidence',
                       'SPLICE_UNVERIFIED: termination, optical budget and switching require engineering review',
                       'COMMON_RISK_UNVERIFIED: explicit excluded routes do not certify physical independence'):
            result['unresolved'].append(dict(object_id=opts['failure_id'], reason=reason))
    if any(i in missing for i in failure['object_ids'] if rows[i]['role'] == 'CABLE'):
        result['unresolved'].append(dict(object_id=opts['failure_id'], reason='CARRIER_MAPPING_UNVERIFIED: failed cable route exclusion is incomplete'))


def simulate_reliability_candidate(snapshot, plan, candidate_id):
    """Apply one proposed addition in memory and repeat exactly the same fault."""
    if fingerprint(snapshot) != plan.get('fingerprint'):
        raise ValueError('STALE_PLAN: working layers changed; analyse again')
    if plan.get('kind') != 'RELIABILITY' or plan.get('rule_version') != RULE_VERSION:
        raise ValueError('INVALID_RELIABILITY_PLAN')
    available = {c['id']: c for c in plan.get('candidates', [])}
    if candidate_id not in available or available[candidate_id].get('kind') != 'PROTECTION_BYPASS':
        raise ValueError('INVALID_CANDIDATE_SELECTION')
    candidate = available[candidate_id]
    opts = plan.get('options')
    if (not isinstance(opts, dict) or not opts.get('failure_id')
            or opts.get('failure_mode') not in ('OBJECT', 'CARRIER', 'SRLG')
            or candidate.get('updates') != {} or not candidate.get('additions')):
        raise ValueError('INVALID_RELIABILITY_PLAN')
    try:
        for addition in candidate['additions']:
            g = shape(addition['geometry'])
            if (addition['role'] != 'CABLE' or not g.is_valid or g.is_empty
                    or g.geom_type != 'LineString' or g.length <= 0
                    or addition['properties'].get('fw_origin') != 'PLANNED'
                    or addition['properties'].get('fw_status') != 'DRAFT'):
                raise ValueError('INVALID_PROTECTION_ADDITION')
    except (KeyError, TypeError, AttributeError):
        raise ValueError('INVALID_PROTECTION_ADDITION') from None
    opts = dict(opts, propose=False)
    before_network = build_network(snapshot, opts)
    rows, codes, _ = _inputs(snapshot)
    associations, missing = _relations(rows, codes)
    before_failure = _failure(rows, associations, missing, opts['failure_id'], opts['failure_mode'])
    before_lost = _lost(set(before_network['reachable']), _survivors(before_network, rows, before_failure), rows)
    changed = apply_plan(snapshot, plan, [candidate_id])
    after_network = build_network(changed, opts)
    after_rows, after_codes, _ = _inputs(changed)
    associations, missing = _relations(after_rows, after_codes)
    after_failure = _failure(after_rows, associations, missing, opts['failure_id'], opts['failure_mode'])
    after_reachable = _survivors(after_network, after_rows, after_failure)
    restored = before_lost & after_reachable
    impact = _impact(restored, rows)
    return dict(restored_premises=impact['premises'], restored_premise_ids=sorted(restored),
                restored_known_households=impact['known_households'],
                restored_unknown_household_premises=impact['unknown_household_premises'],
                remaining_lost_premises=len(before_lost - restored),
                simulation='SAME_FAULT_GRAPH_ONLY', failure_id=opts['failure_id'],
                failure_mode=opts['failure_mode'], simulated_fingerprint=after_network['fingerprint'])
