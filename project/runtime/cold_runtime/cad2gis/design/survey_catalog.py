"""Fresh finite road/access/PBO/BPE catalogue built only from admitted facts.

Roads are new-construction hypotheses, never presumed installed ducts. Physical
road forks do not require optical BPEs. Each real PBO has its own optical leaf.
"""
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from itertools import pairwise
import math
import time

import networkx as nx
from pyproj import CRS, Transformer
from shapely.geometry import Point, LineString, mapping, shape, box
from shapely.ops import transform

from cad2gis.scene.models import EngineeringObject, fingerprint
from .mode_inputs import validate_design_input
from .echo.indoor import plan_indoor
from .echo.indoor_models import IndoorRules
from .echo.indoor_verify import verify_indoor
from .obstacle_access import propose_access
from .access_catalog import integrate_routes, refresh_arcs


@dataclass
class SurveyCatalog:
    input_digest: str
    problem: dict
    points: dict
    geometries: dict
    demand_index: dict
    unresolved: dict
    access_evidence: dict
    indoor_plans: dict
    initial_assignments: dict
    metric_crs: str
    pending: list
    timings: dict
    catalog_digest: str = ''

    def to_record(self):
        return dict(input_digest=self.input_digest, problem=self.problem,
                    points={k: mapping(v) for k, v in sorted(self.points.items())},
                    geometries={k: mapping(v) for k, v in sorted(self.geometries.items())},
                    demand_index=self.demand_index, unresolved=self.unresolved,
                    access_evidence=self.access_evidence, indoor_plans=self.indoor_plans,
                    initial_assignments=self.initial_assignments, metric_crs=self.metric_crs,
                    pending=self.pending, catalog_digest=self.catalog_digest)


def _deadline(at):
    if at is not None and time.monotonic() >= at:
        raise TimeoutError('INDEPENDENT_OVERALL_DEADLINE')


def build_survey_catalog(design_input, rules, prices, *, deadline_at=None,backbone_variant=0):
    from .rooted_optical import backbone_search_options
    search_options=backbone_search_options(rules)
    if type(backbone_variant) is not int or not 0<=backbone_variant<search_options['variants']:
        raise ValueError('CATALOG_BACKBONE_VARIANT')
    start = time.monotonic(); value = validate_design_input(design_input)
    if value.mode != 'FROM_SURVEY':
        raise ValueError('COMPLETION_MODE_REQUIRES_SEPARATE_ADAPTER')
    if value.confirmed_resources:
        raise ValueError('SURVEY_CONFIRMED_RESOURCE_ROUTING_ADAPTER_NOT_IMPLEMENTED')
    if len(value.known_sites) != 1 or value.known_sites[0]['geometry'] is None:
        raise ValueError('SURVEY_ONE_EXPLICIT_KNOWN_ROOT_REQUIRED')
    metric = CRS.from_user_input(rules['metric_crs'])
    if not metric.is_projected or any(x.unit_name.lower() not in {'metre', 'meter'} for x in metric.axis_info[:2]):
        raise ValueError('SURVEY_METRIC_CRS_REQUIRED')
    for key in ['civil_per_m', 'chamber_each', 'bpe_cost', 'pbo12_cost']:
        if type(prices[key]) not in (int, float) or not math.isfinite(prices[key]) or prices[key] < 0:
            raise ValueError('SURVEY_PRICE:' + key)
    if not 1 <= rules['max_branches'] <= 256:
        raise ValueError('SURVEY_BRANCH_CATALOG_LIMIT')
    tf = Transformer.from_crs(value.crs, metric, always_xy=True)
    project = lambda g: transform(tf.transform, shape(g))
    root = 'root'; points = {root: project(value.known_sites[0]['geometry'])}
    if points[root].geom_type != 'Point':
        raise ValueError('SURVEY_ROOT_POINT_REQUIRED')
    index = {r['id']: deepcopy(r) for r in value.premises}; unresolved = {}
    terminals = {}
    for key, row in index.items():
        row['node'] = 'imb:' + key
        if row['status'] == 'ZERO_DEMAND':
            continue
        if row['status'] != 'READY':
            unresolved[key] = row['status']; continue
        point = project(row['geometry'])
        if point.geom_type != 'Point':
            unresolved[key] = 'IMB_POINT_REQUIRED'; continue
        points[row['node']] = point; terminals[row['node']] = point
    pts = list(points.values()); margin = float(rules['road_margin_m'])
    extent = box(min(p.x for p in pts)-margin, min(p.y for p in pts)-margin,
                 max(p.x for p in pts)+margin, max(p.y for p in pts)+margin)
    if value.version == '2':
        from .surface_corridors import from_surface_input
        surface = from_surface_input(value,rules,prices,project,terminals,points[root],deadline_at=deadline_at)
        points=surface['points'];geometries=surface['geometries'];obstacles=surface['roofs']
        access_evidence=surface['access_evidence'];road_end=time.monotonic()
        p=dict(nodes=sorted(points),root=root,branches=[],demands={},facilities={},assignments=[],arcs=[],
            carriers=surface['carriers'],branch_specs=[dict(spec_id='BPE_RESEARCH',capacity=rules['branch_capacity'],cost=prices['bpe_cost'])],
            cable_specs=deepcopy(prices['cable_specs']),root_outlets=rules['root_outlets'],
            branch_outlets=rules['branch_outlets'],drop_per_unit_m=0.,chamber_each=prices['chamber_each'],
            pending=['SURFACE_WIDTHS_GROUND_HEIGHT_ENTRIES_AND_PERMISSIONS_UNCONFIRMED',
                'CROSSING_BUILDING_PASSAGE_AND_ROOT_APPROACH_WORKS_NOT_PRICED',
                'CROSSING_EQUIVALENT_CIVIL_PENALTY_IS_RESEARCH_OBJECTIVE_NOT_QUOTATION',
                'RESEARCH_PRODUCT_OUTLETS_AND_POINT_TO_POINT_CORE_PROXY_NOT_CONFIRMED_PON',
                'PIT_AT_BRANCH_PROXY_REQUIRES_ENGINEERING_REVIEW',
                'INDOOR_GEOMETRY_INSTALLATION_FLOORS_SHAFT_AND_DROP_LENGTHS_UNCONFIRMED'])
        p['pending'].extend(d['code'] for d in surface['diagnostics'])
    else:
        obstacles = [project(r['geometry']) for r in value.context if r['role'] == 'buildings' and r['geometry']]
        obstacles = [g for g in obstacles if g.intersects(extent)]
        inner = [g.buffer(-.01) for g in obstacles]
        carriers, geometries = [], {}; duplicate = set()
        for row in value.context:
            _deadline(deadline_at)
            if row['role'] != 'roads' or row['geometry'] is None:
                continue
            tags = row['properties']
            if (str(tags.get('access', '')).lower() in {'private', 'no'} or
                str(tags.get('bridge', 'no')).lower() not in {'no', 'false', '0'} or
                str(tags.get('tunnel', 'no')).lower() not in {'no', 'false', '0'} or
                str(tags.get('layer', '0')) not in {'0', '0.0', ''}):
                continue
            line = project(row['geometry'])
            if line.geom_type != 'LineString' or not line.intersects(extent):
                continue
            coords = list(line.coords)
            ids = tags.get('osm_node_ids', [row['id'] + ':' + str(i) for i in range(len(coords))])
            if len(ids) != len(coords):
                raise ValueError('SURVEY_OSM_NODE_COUNT')
            for i, (a, b) in enumerate(pairwise(coords)):
                g = LineString([a, b])
                if g.length < 1e-6 or any(g.intersection(poly).length > 1e-6 for poly in inner if not poly.is_empty):
                    continue
                n, m = 'road:' + str(ids[i]), 'road:' + str(ids[i+1])
                sig = tuple(sorted((n, m)))
                if sig in duplicate:
                    continue
                duplicate.add(sig)
                for key, xy in [(n, a), (m, b)]:
                    point = Point(xy)
                    if key in points and points[key].distance(point) > 1e-6:
                        raise ValueError('SURVEY_OSM_NODE_COORDINATE_CONFLICT')
                    points[key] = point
                k = 'road-edge:' + fingerprint([n, m])[:24]
                carriers.append(dict(carrier_id=k, from_node=n, to_node=m, length_m=g.length,
                                     fixed_cost=g.length*prices['civil_per_m'], capacity=100000,
                                     evidence='PUBLIC_ROAD_NEW_BUILD_PERMISSION_UNCONFIRMED'))
                geometries[k] = g
        # A known SITE snapped exactly to an existing public road vertex is the
        # same physical endpoint. Reconcile identity without fabricating a short
        # connection; excluded bridge/tunnel/private roads have never entered here.
        root_aliases = {n for n in points if n.startswith('road:') and points[n].distance(points[root]) < 1e-7}
        for c in carriers:
            for endpoint in ['from_node', 'to_node']:
                if c[endpoint] in root_aliases:
                    c[endpoint] = root
        p = dict(nodes=sorted(points), root=root, branches=[], demands={}, facilities={}, assignments=[], arcs=[],
                 carriers=carriers, branch_specs=[dict(spec_id='BPE_RESEARCH', capacity=rules['branch_capacity'], cost=prices['bpe_cost'])],
                 cable_specs=deepcopy(prices['cable_specs']), root_outlets=rules['root_outlets'],
                 branch_outlets=rules['branch_outlets'], drop_per_unit_m=0., chamber_each=prices['chamber_each'],
                 pending=['RESEARCH_PRODUCT_OUTLETS_AND_POINT_TO_POINT_CORE_PROXY_NOT_CONFIRMED_PON',
                          'PUBLIC_ROADS_NOT_CONFIRMED_DUCTS_OR_CONSTRUCTION_PERMISSIONS',
                          'PIT_AT_BRANCH_PROXY_REQUIRES_ENGINEERING_REVIEW',
                          'INDOOR_GEOMETRY_INSTALLATION_FLOORS_SHAFT_AND_DROP_LENGTHS_UNCONFIRMED'])
        road_end = time.monotonic(); access_evidence = {}
        if geometries and terminals:
            # Root is also connected independently; coincident road points are cut
            # without inventing centimetre offsets or fictional short cables.
            access = propose_access({root: points[root], **terminals}, geometries, obstacles,
                max_route_m=rules['max_access_m'], clearance_m=rules['clearance_m'],
                count=rules['access_alternatives'])
            lines = [r['geometry'] for rows in access['routes'].values() for r in rows]
            p, points, geometries, _ = integrate_routes(p, points, geometries, {root: points[root], **terminals}, lines,
                                                       civil_per_m=prices['civil_per_m'])
            for key, rows in access['routes'].items():
                access_evidence[key] = dict(installation_confirmed=False, alternatives=[
                    {k: v for k, v in r.items() if k != 'geometry'} for r in rows])
            # The last building-entry segment is private. Public intersections never
            # grant a right to route through a neighbouring building.
            for c in p['carriers']:
                owners = sorted({c['from_node'], c['to_node']} & set(terminals))
                if owners:
                    c['private_building_nodes'] = owners
    from .engineering_profiles import apply_engineering_rules
    if 'construction' in prices:
        from .construction_costs import apply_construction_costs
        if prices['construction'].get('facade_profile'):
            from shapely.ops import unary_union
            wall_shapes=surface['access_evidence']['__surface__'].get('hard_roofs') if value.version=='2' else None
            wall=unary_union([shape(g) for g in wall_shapes] if wall_shapes is not None else obstacles).boundary.buffer(rules['clearance_m']+1.)
            for carrier in p['carriers']:
                if carrier.get('surface_kind')=='FREE_GROUND' and wall.covers(geometries[carrier['carrier_id']]):
                    carrier['wall_candidate']=True
        apply_construction_costs(p,prices['construction'],geometries=geometries)
    engineering=apply_engineering_rules(p,rules)
    from .full_graph_routing import routing_search_options
    routing=routing_search_options(rules)
    if routing:
        if not engineering or not p['engineering']['rooted_backbone']:
            raise ValueError('ROUTING_SEARCH_ROOTED_SEED_REQUIRED')
        p['routing_search']=deepcopy(routing)
    g = nx.Graph(); g.add_nodes_from(points)
    for c in p['carriers']:
        g.add_edge(c['from_node'], c['to_node'], weight=c['length_m'])
    component = nx.node_connected_component(g, root)
    for key, row in index.items():
        if row['status'] == 'READY' and row['node'] not in component:
            unresolved[key] = 'NO_ROOT_CONNECTED_PUBLIC_ACCESS_WITHIN_RESEARCH_LIMIT'
    # BPE sites are sampled from current public geometry only. No mandatory BPE
    # at road forks, and no BPE is placed at a private building entry.
    candidates = [n for n in component if n != root and n not in terminals and
                  not any(poly.contains(points[n]) for poly in obstacles)]
    near = sorted(candidates, key=lambda n: (min((points[n].distance(t) for t in terminals.values()), default=0), n))
    chosen = []
    # First cover each demand neighbourhood, then fill by farthest spatial gaps.
    for t in terminals.values():
        if candidates:
            n = min(candidates, key=lambda n: (points[n].distance(t), n))
            if n not in chosen:
                chosen.append(n)
    chosen = chosen[:rules['max_branches']]
    if value.version == '2':
        # Keep the same farthest-gap rule, updating each distance once per new
        # site instead of repeating all previous GEOS distances at every step.
        xy={n:(points[n].x,points[n].y) for n in near}
        gaps={n:min((math.dist(xy[n],xy[c]) for c in chosen),default=0.) for n in near}
        while len(chosen)<min(len(candidates),rules['max_branches']):
            n=max((n for n in near if n not in chosen),key=lambda n:(gaps[n],n))
            chosen.append(n)
            for other in near:gaps[other]=min(gaps[other],math.dist(xy[other],xy[n]))
    while len(chosen) < min(len(candidates), rules['max_branches']):
        n = max((n for n in near if n not in chosen),
                key=lambda n: (min(points[n].distance(points[c]) for c in chosen) if chosen else 0, n))
        chosen.append(n)
    p['branches'] = sorted(chosen)
    indoor_rules = IndoorRules.model_validate(rules['indoor'])
    if any(float(s.cost) != prices['pbo12_cost'] or s.capacity != 12 or s.reserve != 2 for s in indoor_rules.specifications):
        raise ValueError('SURVEY_CURRENT_PBO12_RESEARCH_PRODUCT_REQUIRED')
    plans, initial, buildings = {}, {}, {}
    for key, row in index.items():
        _deadline(deadline_at)
        if row['status'] != 'READY':
            continue
        fact = EngineeringObject(fw_uuid=key, object_type='IMB', state='FACT', code=row['code'],
                                 geometry=row['geometry'], properties=row['properties'])
        try:
            plan = plan_indoor(fact, indoor_rules)
            errors = verify_indoor(plan, indoor_rules)
            if errors:
                raise ValueError('SURVEY_INDOOR:' + str(errors))
        except ValueError as exc:
            unresolved[key] = str(exc); continue
        plans[key] = plan.to_record()
        groups = {v.group_id: dict(index=i+1, shaft_id=key+':provisional-shaft', units=v.units) for i, v in enumerate(plan.groups)}
        buildings[key] = dict(code=row['code'], source_uuid=key, groups=groups,
                              missing_items=plan.missing_items+['SHAFT_COUNT_POSITION_UNCONFIRMED'])
        if engineering:
            buildings[key]['vertical_access_basis']={'OUI':'SOURCE_RISER_PRESENT','NON':'SOURCE_EXPLICIT_NO_RISER'}.get(str(row['properties'].get('COL_MONTAN','')).upper(),'PROVISIONAL_UNCONFIRMED')
        layout = min(plan.layouts.values(), key=lambda x: (float(x.cost), x.specification))
        atoms = []
        for b in layout.boxes:
            for level, units in b.allocations.items():
                atom = 'atom:' + fingerprint([key, b.box_id, level])[:24]
                p['demands'][atom] = dict(node=row['node'], units=units, reserve=0,
                                         building=key, level=level, source_box=b.box_id)
                atoms.append(atom)
        # Every floor window has enough independent real-box slots. This can
        # split/merge demand atoms without faking a multi-box bank outlet.
        for low in sorted({v['index'] for v in groups.values() if v['units']}):
            high = low + indoor_rules.max_group_span - 1
            eligible = [a for a in atoms if low <= groups[p['demands'][a]['level']]['index'] <= high]
            for slot in range(len(eligible)):
                f = 'pbo:' + fingerprint([key, low, slot])[:24]
                p['facilities'][f] = dict(node=row['node'], kind='SINGLE_BOX', building=key,
                    source_groups=[key], shaft_id=key+':provisional-shaft', floor_low=low, floor_high=high,
                    slot=slot, placement='LOGICAL_FLOOR_WINDOW_UNMEASURED', requires_chamber=False,
                    specs=[dict(spec_id='PBO12', capacity=12, reserve=2, cost=prices['pbo12_cost'], boxes=1)])
                p['assignments'].extend(dict(group=a, facility=f, carriers=[], length_m=0.) for a in eligible)
        used = defaultdict(int)
        for b in layout.boxes:
            low = min(groups[k]['index'] for k in b.allocations)
            f = 'pbo:' + fingerprint([key, low, used[low]])[:24]; used[low] += 1
            for a in atoms:
                if p['demands'][a]['source_box'] == b.box_id:
                    initial[a] = f
    p['indoor'] = dict(version='1', authority='RESEARCH_ASSUMPTION', allowed_capacities=[12],
                       max_group_span=indoor_rules.max_group_span, riser_capacity=indoor_rules.riser_capacity,
                       buildings=buildings)
    _deadline(deadline_at)
    if engineering and p['engineering']['rooted_backbone']:
        from .indoor_transit import add_indoor_transit
        add_indoor_transit(p,p['engineering']['indoor_through'])
        from .rooted_optical import install_rooted_backbone
        if 'backbone_search' in rules:
            access_evidence['__backbone_candidates__']=dict(allowed_sites=sorted(candidates))
        if not unresolved:
            try:
                install_rooted_backbone(p,points,max_branches=rules['max_branches'],allowed_sites=candidates,deadline_at=deadline_at,variant=backbone_variant)
                if routing:
                    # Keep seed feasibility and also retain independently sampled
                    # public sites outside the seed tree for relocation search.
                    p['branches']=sorted(set(p['branches'])|set(chosen))
            except ValueError as exc:
                if not str(exc).startswith('ROOTED_PREMISE_UNREACHABLE'):raise
                # Full unresolved draft, never erase demand or emit a partial design.
                for key,row in index.items():
                    if row['status']=='READY':unresolved.setdefault(key,str(exc))
    else:
        p = refresh_arcs(p)
        if engineering:
            from .indoor_transit import add_indoor_transit
            add_indoor_transit(p,p['engineering']['indoor_through'])
    pending = sorted(set(value.pending + p['pending']))
    result = SurveyCatalog(value.input_digest, p, points, geometries, index, unresolved,
                           access_evidence, plans, initial, metric.to_string(), pending,
                           dict(roads_s=road_end-start, access_indoor_arcs_s=time.monotonic()-road_end))
    if routing:
        # Within-run derived cache, not an extra input or serialized decision.
        # Alternative seed trees must retain the same sampled public sites.
        result.routing_seed_sites=sorted(chosen)
    record = result.to_record(); record.pop('catalog_digest')
    result.catalog_digest = fingerprint(record)
    return result
