"""Propose local building terminals from public facts and pinned source paths."""

import json
import math
from collections import defaultdict
from itertools import pairwise

from shapely.geometry import shape

from cad2gis.scene.models import fingerprint

from .local_geometry import lead_blocked, obstacle_parts
from .local_paths import connecting_scope
from .network import NetworkReview, PhysicalAccessRules, prepare_network
from .projection import EchoResearchPolicy, project_echo


def build_local_network(package, policy, source_review, rules, *, alternative_paths=1, obstacles=()):
    """Return an UNAPPROVED research review; no files, permits or facts change.

    Obstacles use project coordinates. A polygon containing the target building
    is a target envelope, not a non-target obstacle. Final entrance/vertical
    routing still requires independent field information and approval.
    """
    policy = EchoResearchPolicy.model_validate(policy.to_record())
    rules = PhysicalAccessRules.model_validate(rules.to_record())
    record = rules.to_record()
    record['extra_obstacles'].extend(json.loads(json.dumps(o.__geo_interface__)) for o in obstacles)
    rules = PhysicalAccessRules.model_validate(record)
    barriers = obstacle_parts(package, [shape(x.to_record()) for x in rules.extra_obstacles])
    if type(alternative_paths) is not int or not 0 <= alternative_paths <= 2:
        raise ValueError('ECHO_LOCAL_ALTERNATIVE_LIMIT')
    if rules.service_unit != policy.service_unit:
        raise ValueError('ECHO_LOCAL_SERVICE_UNIT_MISMATCH')
    # Reuse public demand/hidden-field/root/CRS guards; no geometric decisions
    # from this legacy projection are used as the local network.
    public = project_echo(package, policy)
    review, prepared, transform = prepare_network(package, source_review, metric_crs=policy.metric_crs)
    if review.policy_ref != policy.policy_ref:
        raise ValueError('ECHO_NETWORK_POLICY_MISMATCH')
    source_lines, coordinates, names, segments = {}, {}, {}, []
    excluded = 0
    for line, geometry in prepared:
        if not line.allowed or (line.mode == 'REUSE' and line.capacity_units == 0):
            continue
        if line.mode == 'CONNECTOR' or line.source_interval is not None:
            raise ValueError('ECHO_LOCAL_WHOLE_SOURCE_REQUIRED')
        keys = line.node_keys
        if len(set(keys)) != len(keys):
            # Automatic scope preparation does not silently repair self-returning
            # source identity. A separately reviewed mapping can supply it later.
            excluded += 1
            continue
        source_lines[line.line_id] = line
        coordinates[line.line_id] = geometry
        names[line.line_id] = {float(i): k for i, k in enumerate(keys)}
        for i, (a, b) in enumerate(zip(geometry.coordinates, geometry.coordinates[1:])):
            ma, mb = transform.transform(*a), transform.transform(*b)
            if math.dist(ma, mb) <= 0:
                raise ValueError('ECHO_LOCAL_ZERO_SOURCE_SEGMENT')
            segments.append((line.line_id, i, a, b, ma, mb))
    if not segments:
        raise ValueError('ECHO_LOCAL_NO_ELIGIBLE_SOURCE')
    positions = {}
    for line, geometry in prepared:
        if line.line_id not in source_lines:
            continue
        for key, xy in zip(line.node_keys, geometry.coordinates):
            if key in positions and positions[key] != xy:
                raise ValueError('ECHO_NETWORK_NODE_POSITION_CONFLICT')
            positions[key] = xy
    cuts = defaultdict(dict)

    def attach(xy):
        metric_point = transform.transform(*xy)
        candidates = []
        for line_id, i, a, b, ma, mb in segments:
            dx, dy = mb[0] - ma[0], mb[1] - ma[1]
            fraction = max(0.0, min(1.0, ((metric_point[0] - ma[0]) * dx
                + (metric_point[1] - ma[1]) * dy) / (dx * dx + dy * dy)))
            if fraction < 1e-12:fraction = 0.0
            if fraction > 1 - 1e-12:fraction = 1.0
            point = list(a) if fraction == 0 else list(b) if fraction == 1 else [
                a[j] + fraction * (b[j] - a[j]) for j in range(2)]
            distance = math.dist(metric_point, transform.transform(*point))
            if distance > rules.max_lead_m:
                continue
            if lead_blocked([point, xy], [xy], barriers):
                continue
            candidates.append((distance, line_id, i, fraction, point))
        if not candidates:
            raise ValueError('ECHO_LOCAL_NO_ATTACHMENT_WITHIN_REVIEWED_LIMIT')
        _, line_id, i, fraction, point = min(candidates, key=lambda c: c[:4])
        position = i + fraction
        key = names[line_id].get(position)
        if key is None:
            key = 'candidate-anchor:' + fingerprint([line_id, position])
            names[line_id][position] = key
        cuts[line_id, i][fraction] = key
        positions[key] = point
        return key

    root_xy = public.points[public.problem.root].coordinates
    root_anchor = attach(root_xy)
    facts = {str(x.fw_uuid): x for x in package.objects if x.state == 'FACT'}
    terminals, extra_lines = [], []
    for demand in public.problem.demands:
        xy = facts[demand.demand_id].geometry.coordinates
        anchor = attach(xy)
        site = anchor if xy == positions[anchor] else 'candidate-pbo:' + demand.demand_id
        if site == root_anchor and xy == root_xy:
            raise ValueError('ECHO_LOCAL_ROOT_AT_TERMINAL_REQUIRES_ADAPTER')
        if site != anchor:
            positions[site] = xy
            extra_lines.append({'line_id': 'candidate-lead:' + demand.demand_id,
                'node_keys': [anchor, site], 'mode': 'CONNECTOR', 'allowed': True, 'usage': 'BUILDING_LEAD',
                'topology_ref': rules.provenance_ref + ':RESEARCH_LOCAL_LEAD',
                'geometry': {'type': 'LineString', 'coordinates': [positions[anchor], xy]}})
        terminals.append((demand.demand_id, site, anchor, xy))
    edges = {}
    for line_id, i, a, b, _, _ in segments:
        fractions = {0.0: names[line_id][float(i)], 1.0: names[line_id][float(i + 1)], **cuts[line_id, i]}
        ordered = sorted(fractions)
        for lo, hi in pairwise(ordered):
            ka, kb = fractions[lo], fractions[hi]
            edges[fingerprint([line_id, i, lo, hi])] = (
                ka, kb, math.dist(transform.transform(*positions[ka]), transform.transform(*positions[kb])),
                line_id, i + lo, i + hi,
            )
    chosen = connecting_scope(root_anchor, [x[2] for x in terminals], edges, alternative_paths)
    intervals = defaultdict(list)
    for key in chosen:
        _, _, _, line_id, lo, hi = edges[key]
        intervals[line_id].append((lo, hi))
    lines = []
    for line_id, spans in sorted(intervals.items()):
        merged = []
        for lo, hi in sorted(spans):
            if merged and merged[-1][1] == lo and lo == int(lo):
                merged[-1] = merged[-1][0], hi
            else:merged.append((lo, hi))
        for lo, hi in merged:
            indices = [lo, *range(math.floor(lo) + 1, math.ceil(hi)), hi]
            record = source_lines[line_id].to_record()
            record.update(line_id=line_id + ':section:' + fingerprint([lo, hi]),
                source_interval=[lo, hi], node_keys=[names[line_id][float(i)] for i in indices], usage='TRUNK')
            lines.append(record)
    root_node = root_anchor
    if root_xy != positions[root_anchor]:
        root_node = 'candidate-root:' + public.problem.root
        extra_lines.append({'line_id': 'candidate-root-entry','node_keys': [root_node, root_anchor],
            'mode': 'CONNECTOR','allowed': True,'usage':'ROOT_ACCESS',
            'topology_ref': rules.provenance_ref + ':RESEARCH_ROOT_ACCESS',
            'geometry': {'type': 'LineString','coordinates': [root_xy,positions[root_anchor]]}})
    value = review.to_record()
    value.update(approved=False, review_ref=review.review_ref + ':LOCAL_CANDIDATE',
        permission_status='RESEARCH_ASSUMPTION', permission_evidence_ref=None,
        root_node=root_node, site_nodes=sorted({x[1] for x in terminals}), lines=[*lines, *extra_lines],
        physical_access=rules.to_record(),
        access=[{'demand_uuid': demand,'site_node': site,'dedicated': True,
            'geometry': {'type': 'LineString','coordinates': [xy,xy]},
            'evidence_ref': rules.provenance_ref + ':COLOCATED_BUILDING_CANDIDATE'}
            for demand,site,_,xy in terminals],
        scope_reason=f'Local public-demand candidate over pinned source sections; alternatives={alternative_paths}; '
            f'excluded self-returning source lines={excluded}. Entrances, construction permission and vertical PBO split unconfirmed.')
    return NetworkReview.model_validate(value)
