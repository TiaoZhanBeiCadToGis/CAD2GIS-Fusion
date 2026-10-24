"""Deterministic planning over detached, metric QGIS working-layer snapshots.

No QGIS objects, file I/O or source mutations. Optical continuity requires a
device relation; carrier geometry supplies proposed routes, never optical splices.
"""
from collections import defaultdict
from copy import deepcopy
import hashlib
import heapq
import json
import math
import re
from uuid import uuid5, NAMESPACE_URL

from shapely.geometry import Point, LineString, shape, mapping
from shapely.ops import substring, linemerge

RULE_VERSION = 'FW-LIVE-NETWORK-1'
SERVICE_TERMINALS = frozenset({'PBO','PB','FAT','FDP','ODP','CTO','CUSTOMER_TERMINAL'})


def _is_terminal(row):
    return row['role']=='BOITE' and _text(row['properties'].get('TYPE')).upper() in SERVICE_TERMINALS


def fingerprint(snapshot):
    content = {k: snapshot.get(k) for k in ('crs', 'source_crs')}
    content['objects'] = sorted(snapshot['objects'], key=lambda o: (o['role'], o['id']))
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode('utf-8')).hexdigest()


def _text(value):
    return '' if value is None else str(value).strip()


def _number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) and n >= 0 else None
    except (ValueError, TypeError):
        return None


def _refs(value):
    if isinstance(value, list):
        return set(map(str, value))
    raw = _text(value)
    if raw.startswith('['):
        try:
            return set(map(str, json.loads(raw)))
        except (ValueError, TypeError):
            return set()
    return set(filter(None, re.split(r'[;,|]', raw)))


def _unnamed_source_premise(row):
    props = row['properties']
    return (row['role'] == 'IMB' and props.get('fw_origin') == 'CAD'
            and bool(_text(props.get('HANDLE'))) and not _text(props.get('CODE')))


def _inputs(snapshot):
    # The GUI boundary reprojects with QgsCoordinateTransform on its main
    # thread. Restrict this detached contract to metre-based WGS84 UTM rather
    # than initializing a second PROJ runtime inside repeated QGIS tasks.
    if not re.fullmatch(r'EPSG:32[67](?:0[1-9]|[1-5][0-9]|60)',snapshot['crs']):
        raise ValueError('METRIC_UTM_CRS_REQUIRED')
    rows, codes, geometries = {}, defaultdict(list), {}
    role_codes = set()
    for row in snapshot['objects']:
        code = _text(row['code'])
        key = (row['role'], code)
        if row['id'] in rows or (code and key in role_codes):
            raise ValueError('DUPLICATE_ID_OR_CODE: ' + row['code'])
        if not row['id'] or (not code and not _unnamed_source_premise(row)):
            raise ValueError('MISSING_ID_OR_CODE')
        # Source schools can legitimately lack confirmed business identifiers.
        # UUIDs retain their identity for analysis; blank codes never resolve
        # references and never become invented formal endpoint identifiers.
        if code:
            role_codes.add(key)
            codes[code].append(row['id'])
        rows[row['id']] = row
        try:
            if not isinstance(row.get('geometry'),dict) or not row['geometry'].get('type'):
                continue
            g = shape(row['geometry'])
            if g.is_empty or not g.is_valid or not all(math.isfinite(v) for v in g.bounds):
                continue
            if g.geom_type == 'MultiLineString':
                g = linemerge(g)
            geometries[row['id']] = g
        except (ValueError, TypeError, AttributeError):
            continue
    return rows, codes, geometries


def _walk(adjacency, roots, terminals=()):
    distance, parent, root_for = {}, {}, {}
    queue = []
    for root in sorted(roots):
        distance[root] = 0
        root_for[root] = root
        heapq.heappush(queue, (0, root))
    while queue:
        cost, node = heapq.heappop(queue)
        if cost != distance[node]:
            continue
        if node in terminals:
            continue
        for other, weight, edge_id in sorted(adjacency.get(node, [])):
            new = cost + max(weight, 1e-8)
            if new < distance.get(other, math.inf)-1e-9:
                distance[other] = new
                parent[other] = (node, edge_id)
                root_for[other] = root_for[node]
                heapq.heappush(queue, (new, other))
    return distance, parent, root_for


def build_network(snapshot, options=None):
    options = options or {}
    tolerance = float(options.get('tolerance_m', .5))
    if not 0 <= tolerance <= 10:
        raise ValueError('ENDPOINT_TOLERANCE_OUT_OF_RANGE')
    rows, codes, geom = _inputs(snapshot)
    points = {i:g for i,g in geom.items() if rows[i]['role'] in ('SITE','BOITE','IMB') and g.geom_type=='Point'}
    roots = [i for i in points if rows[i]['role']=='SITE']
    if options.get('root_id'):
        roots = [i for i in roots if i==options['root_id']]
    edges, issues, adjacency = [], [], defaultdict(list)

    def issue(kind, i, detail):
        issues.append({'id': f'{kind}:{i}:'+hashlib.sha256(detail.encode()).hexdigest()[:8], 'kind':kind, 'object_id':i,
                       'code':rows[i]['code'] if i in rows else '', 'detail':detail,
                       'geometry':mapping(geom[i].representative_point()) if i in geom else None})

    def resolve(code, roles):
        hits = [i for i in codes.get(_text(code), []) if rows[i]['role'] in roles and i in points]
        return hits[0] if len(hits)==1 else None

    def add_edge(i, a, b, geometry, kind, evidence):
        if a==b:
            return
        edge_id = f'{i}:{a}:{b}'
        length = geometry.length
        edges.append({'id':edge_id,'object_id':i,'source':a,'target':b,'kind':kind,
                      'length_m':round(length,6),'geometry':mapping(geometry),'evidence':evidence})
        adjacency[a].append((b,length,edge_id))
        if kind!='SERVICE': adjacency[b].append((a,length,edge_id))

    for i,row in sorted(rows.items()):
        if not _text(row['code']):
            issue('MISSING_BUSINESS_CODE', i, 'Source premise has no confirmed CODE; identity retained by UUID/HANDLE')
        if i not in geom:
            issue('INVALID_GEOMETRY',i,'Empty, invalid or unsupported geometry'); continue
        if row['role']!='CABLE':
            continue
        line = geom[i]
        if line.geom_type!='LineString' or line.length<=0:
            issue('INVALID_CABLE',i,'A single continuous cable path is required'); continue
        p = row['properties']
        if _text(p.get('TYPE_CABLE')).upper() in ('SLING_WIRE','DROP_DUCT','FEEDER_CABLE_ROUTE'):
            continue
        contacts = {}
        for field, coordinate in (('ORIGINE',line.coords[0]),('EXTREMITE',line.coords[-1])):
            endpoint = Point(coordinate)
            stated = _text(p.get(field))
            node = resolve(stated, ('SITE','BOITE','IMB')) if stated else None
            if not stated:
                hits = [n for n,g in points.items() if endpoint.distance(g)<=tolerance]
                node = hits[0] if len(hits)==1 else None
            if node and endpoint.distance(points[node])<=tolerance:
                contacts[node] = (line.project(endpoint),'EXPLICIT_ENDPOINT' if stated else 'UNIQUE_ENDPOINT_CONTACT')
            else:
                issue('DANGLING_CABLE_ENDPOINT',i,f'{field}: {stated or "no unique device"}; geometry/reference must agree')
        # Interior optical devices need their own cable association. A crossing
        # or a support point by itself never splices a cable.
        for n,point in points.items():
            if rows[n]['role']!='BOITE' or n in contacts:
                continue
            props = rows[n]['properties']
            references = set().union(*(_refs(props.get(f)) for f in ('CONNECTED_CABLE','CONNECTED_CABLES','CABLE_AMONT')))
            if row['code'] in references and point.distance(line)<=tolerance:
                contacts[n] = (line.project(point),'DEVICE_CABLE_REFERENCE')
        ordered = sorted(contacts, key=lambda n:(contacts[n][0],n))
        for a,b in zip(ordered,ordered[1:]):
            if abs(contacts[a][0]-contacts[b][0])<=1e-6:
                issue('AMBIGUOUS_DEVICE_CONTACT',i,'Co-located devices cannot be silently joined'); continue
            segment = substring(line,contacts[a][0],contacts[b][0])
            add_edge(i,a,b,segment,'CABLE',contacts[a][1]+' + '+contacts[b][1])
        routed=_refs(p.get('fw_route_ids'))
        if not p.get('CODE_INFRA') and not routed:
            issue('MISSING_CARRIER_REFERENCE',i,'Carrier resource reference is missing')
        elif routed and any(r not in rows or rows[r]['role'] not in ('INFRASTRUCTURE','ROAD') for r in routed):
            issue('MISSING_ROUTE_CONTEXT',i,'A referenced carrier/road is absent from current inputs')

    for i,row in sorted(rows.items()):
        if row['role']!='IMB' or i not in points:
            continue
        code = row['properties'].get('BPE_CODE')
        device = resolve(code,('BOITE',))
        if code and not device:
            issue('UNRESOLVED_SERVICE_RELATION',i,'BPE_CODE does not resolve to one BOITE')
        if device and adjacency[i] and not any(e[0]==device for e in adjacency[i]):
            issue('SERVICE_CONFLICT',i,'BPE_CODE conflicts with the physical cable neighbour; no service bridge is created')
            continue
        if device and not any(e[0]==device for e in adjacency[i]):
            # This is a logical service link, not a surveyed drop cable.
            add_edge('SERVICE:'+i,device,i,LineString([points[device],points[i]]),'SERVICE','BPE_CODE')

    distance,parent,root_for = _walk(adjacency,roots,{i for i in points if rows[i]['role']=='IMB'})
    weak=defaultdict(set)
    for edge in edges:
        weak[edge['source']].add(edge['target']); weak[edge['target']].add(edge['source'])
    components,seen = 0,set()
    for seed in points:
        if seed in seen:
            continue
        components += 1; stack = [seed]
        while stack:
            n = stack.pop()
            if n in seen: continue
            seen.add(n); stack.extend(weak[n])
    for i in points:
        if i not in distance:
            issue('UNCONNECTED_PREMISE' if rows[i]['role']=='IMB' else 'ISOLATED_DEVICE', i, 'No evidenced path to the selected SITE root')
    zones = [g for i,g in geom.items() if rows[i]['role']=='ZPM']
    for i in points:
        if rows[i]['role']=='IMB' and not any(z.covers(points[i]) for z in zones):
            issue('ZPM_UNCOVERED',i,'No current ZPM covers this premise; zone design remains explicit')
    if not roots:
        issue('NO_SITE_ROOT','','Add or select a SITE before topology can be rooted')
    for edge in edges:
        a,b=edge['source'],edge['target']
        edge['root_id']=root_for.get(a,'')
        if distance.get(a,math.inf)>distance.get(b,math.inf):
            edge['source'],edge['target']=b,a
        edge['reachable']=a in distance and b in distance
    return {'fingerprint':fingerprint(snapshot),'rule_version':RULE_VERSION,
            'edges':edges,'issues':issues,'reachable':sorted(distance),'parent':parent,'roots':roots,
            'summary':{'objects':len(rows),'roots':len(roots),'edges':len(edges),'components':components,
                       'premises':sum(r['role']=='IMB' for r in rows.values()),
                       'connected_premises':sum(rows[i]['role']=='IMB' for i in distance),
                       'unconnected_premises':sum(r['role']=='IMB' and i not in distance for i,r in rows.items()),
                       'issues':len(issues)}}


def _carrier_route(start, targets, lines, access_m, max_route_m):
    """Shortest path along provided carriers with bounded endpoint connectors.

Split at existing vertices and endpoint-on-segment contacts only. Unnoded
crossings are not assumed to connect, including grade-separated roads.
"""
    if not lines or not targets:
        return None
    cuts = {i:{0.,g.length} for i,g in lines.items()}
    for line in lines.values():
        for coord in line.coords:
            point=Point(coord)
            for i,g in lines.items():
                if point.distance(g)<=1e-6: cuts[i].add(g.project(point))
    attachments={}
    for key,point in [('START',start)]+sorted(targets.items()):
        choices=[]
        for i,line in lines.items():
            at=line.project(point); projected=line.interpolate(at); gap=point.distance(projected)
            if gap<=access_m:
                choices.append((i,at,projected,gap))
        # Use the nearest carrier contact only. Attaching to every line within
        # the access radius would let two access stubs bypass the carrier path.
        if choices:
            nearest=min(c[3] for c in choices)
            choices=[c for c in choices if c[3]<=nearest+1e-5]
            for i,at,_,_ in choices: cuts[i].add(at)
        attachments[key]=choices
    adjacency=defaultdict(list); edge_data={}
    def node(point): return f'{point.x:.6f},{point.y:.6f}'
    def link(a,b,g,source):
        if a==b: return
        key=f'{source}:{len(edge_data)}'; edge_data[key]=(a,b,g,source)
        adjacency[a].append((b,g.length,key)); adjacency[b].append((a,g.length,key))
    for i,line in sorted(lines.items()):
        positions=sorted(cuts[i])
        for a,b in zip(positions,positions[1:]):
            if b-a<=1e-7: continue
            g=substring(line,a,b)
            link(node(Point(g.coords[0])),node(Point(g.coords[-1])),g,i)
    for key,choices in attachments.items():
        point=start if key=='START' else targets[key]
        for _,_,projected,_ in choices:
            link('@'+key,node(projected),LineString([point,projected]),'ACCESS')
    distance,parent,_=_walk(adjacency,['@START'],{'@'+key for key in targets})
    choices=sorted((distance['@'+key],key) for key in targets if '@'+key in distance)
    for cost,target in choices:
        if cost>max_route_m: break
        current='@'+target; parts=[]; sources=set(); access=0.
        while current!='@START':
            previous,edge_id=parent[current]; a,b,g,source=edge_data[edge_id]
            coordinates=list(g.coords)
            # Traverse target -> premise, the direction used for the new cable.
            if current!=a: coordinates.reverse()
            parts.extend(coordinates if not parts else coordinates[1:])
            if source!='ACCESS': sources.add(source)
            else: access+=g.length
            current=previous
        # An invalid near terminal must not hide a farther supported route.
        points=[p for j,p in enumerate(parts) if j==0 or p!=parts[j-1]]
        if len(points)>=2 and sources:
            return target,LineString(points),sorted(sources),access
    return None


def _plan(snapshot,kind,options):
    return {'kind':kind,'fingerprint':fingerprint(snapshot),'rule_version':RULE_VERSION,
            'options':deepcopy(options),'candidates':[],'unresolved':[]}


def plan_completion(snapshot, options=None):
    options=options or {}; network=build_network(snapshot,options)
    rows,codes,geom=_inputs(snapshot); plan=_plan(snapshot,'COMPLETION',options)
    connected=set(network['reachable'])
    selected=set(options.get('selected') or [])
    targets={i:g for i,g in geom.items() if i in connected and _is_terminal(rows[i]) and g.geom_type=='Point'}
    lines={i:g for i,g in geom.items() if rows[i]['role'] in ('INFRASTRUCTURE','ROAD') and g.geom_type=='LineString'}
    for i,row in sorted(rows.items()):
        if row['role']!='IMB' or i in connected or (selected and i not in selected): continue
        if not _text(row['code']):
            plan['unresolved'].append({'object_id':i,'reason':'MISSING_BUSINESS_CODE: confirm the source premise identifier before creating a cable endpoint'}); continue
        if i not in geom or geom[i].geom_type!='Point': continue
        if not targets:
            plan['unresolved'].append({'object_id':i,'reason':'NO_CONNECTED_SERVICE_TERMINAL: add/identify a connected PBO or FAT; BPE closures are not customer terminals'}); continue
        if row['properties'].get('BPE_CODE'):
            plan['unresolved'].append({'object_id':i,'reason':'EXISTING_SERVICE_DISCONNECTED: repair upstream network first'}); continue
        route=_carrier_route(geom[i],targets,lines,float(options.get('access_m',25)),float(options.get('max_route_m',1000)))
        if route is None:
            plan['unresolved'].append({'object_id':i,'reason':'NO_SUPPORTED_ROUTE: add a connected carrier or adjust access limit'}); continue
        target,path,route_ids,access=route
        candidate_id=str(uuid5(NAMESPACE_URL,'FW-COMPLETION:'+i+':'+target))
        cable_id=str(uuid5(NAMESPACE_URL,candidate_id+':CABLE'))
        properties={'CODE':'FW-CAB-'+cable_id[:12].upper(),'ORIGINE':rows[target]['code'],
                    'EXTREMITE':row['code'],'TYPE_CABLE':'BRANCHEMENT','STATUT':'EN PROJET',
                    'CODE_INFRA':rows[route_ids[0]]['code'] if len(route_ids)==1 and rows[route_ids[0]]['role']=='INFRASTRUCTURE' else None,
                    'fw_route_ids':json.dumps(route_ids),
                    'LONGUEUR':round(path.length,3),'COMMENT':'PLANNED: supported carrier route; access and capacity require engineering review',
                    'fw_uuid':cable_id,'fw_origin':'PLANNED','fw_status':'DRAFT'}
        updates={}
        if rows[target]['role']=='BOITE': updates={'BPE_CODE':rows[target]['code']}
        plan['candidates'].append({'id':candidate_id,'kind':'ROUTED_DROP','object_id':i,'code':row['code'],
            'target_id':target,'target_code':rows[target]['code'],'geometry':mapping(path),
            'length_m':round(path.length,6),'route_ids':route_ids,'access_m':round(access,3),
            'detail':'沿现有承载路径规划；接入段、容量及 ZPM 范围需审核',
            'updates':{i:updates},'additions':[{'id':cable_id,'role':'CABLE','code':properties['CODE'],
                                            'geometry':mapping(path),'properties':properties}]})
    plan['baseline']=network['summary']
    return plan


def plan_growth(snapshot, options=None):
    options=options or {}; network=build_network(snapshot,options)
    rows,codes,geom=_inputs(snapshot); plan=_plan(snapshot,'GROWTH',options)
    percent=float(options.get('percent',100)); reserve=float(options.get('reserve',1.15))
    ratio=float(options.get('users_per_fibre',1)); fallback=_number(options.get('fallback_demand',0)) or None
    if not 0<=percent<=500 or not 1<=reserve<=3 or not 1<=ratio<=128:
        raise ValueError('INVALID_GROWTH_PARAMETERS')
    selected=set(options.get('selected') or [])
    loads=defaultdict(float); unknown=defaultdict(set); demand=[]
    edge_objects={e['id']:e['object_id'] for e in network['edges']}
    for i,row in sorted(rows.items()):
        if row['role']!='IMB': continue
        source=_number(row['properties'].get('NB_LOC_TOT'))
        count=source if source is not None else fallback
        affected=not selected or i in selected
        after=math.ceil(count*(1+percent/100)) if count is not None and affected else count
        demand.append({'object_id':i,'code':row['code'],'before':count,'after':after,
                       'basis':'NB_LOC_TOT' if source is not None else 'SCENARIO_ASSUMPTION' if count is not None else 'UNKNOWN'})
        if count is None:
            plan['unresolved'].append({'object_id':i,'reason':'UNKNOWN_DEMAND: supply NB_LOC_TOT or an explicit scenario assumption'})
        elif affected:
            plan['candidates'].append({'id':'DEMAND:'+i,'kind':'DEMAND_GROWTH','object_id':i,'code':row['code'],
                'before':count,'after':after,'detail':f'{count:g} → {after:g} households; {demand[-1]["basis"]}',
                'geometry':row['geometry'],'updates':{i:{'NB_LOC_TOT':after}},'additions':[]})
        current=i; visited=set(); used_resources=set()
        while current in network['parent']:
            node,edge=network['parent'][current]
            if node in visited: break
            visited.add(node)
            resources=[node] if rows[node]['role']=='BOITE' else []
            obj=edge_objects[edge]
            if obj in rows and rows[obj]['role']=='CABLE': resources.append(obj)
            for resource in resources:
                if resource in used_resources: continue
                used_resources.add(resource)
                if after is None: unknown[resource].add(i)
                else: loads[resource]+=after
            current=node
        if i not in network['reachable']:
            plan['unresolved'].append({'object_id':i,'reason':'UNCONNECTED_DEMAND: complete topology before capacity allocation'})
    capacities=[]
    sizes=sorted(set(int(v) for v in options.get('sizes',[12,24,48,72,144,288,576]) if int(v)>0))
    for i in sorted(set(loads)|set(unknown)):
        current=_number(rows[i]['properties'].get('CAPACITE'))
        needed=math.ceil(loads[i]*reserve/(1 if _is_terminal(rows[i]) else ratio))
        status='UNKNOWN_DEMAND' if unknown[i] else 'UNKNOWN_CAPACITY' if current is None else 'OVERLOAD' if needed>current else 'OK'
        capacities.append({'object_id':i,'code':rows[i]['code'],'role':rows[i]['role'],'current':current,
                           'required':needed,'status':status,'unit':'PORTS' if _is_terminal(rows[i]) else 'FIBRES',
                           'unknown_premises':sorted(unknown[i])})
        if status in ('UNKNOWN_DEMAND','UNKNOWN_CAPACITY'):
            plan['unresolved'].append({'object_id':i,'reason':status}); continue
        if status=='OVERLOAD':
            upgrade=next((v for v in sizes if v>=needed),None)
            if upgrade is None:
                plan['unresolved'].append({'object_id':i,'reason':'CAPACITY_EXCEEDS_CATALOG'}); continue
            plan['candidates'].append({'id':'CAPACITY:'+i,'kind':'CAPACITY_UPGRADE','object_id':i,'code':rows[i]['code'],
                'before':current,'after':upgrade,'detail':f'{current:g} → {upgrade}; required {needed}; planning model',
                'geometry':rows[i]['geometry'],'updates':{i:{'CAPACITE':upgrade}},'additions':[]})
    plan.update(demand=demand,capacities=capacities,baseline=network['summary'])
    return plan


def apply_plan(snapshot, plan, candidate_ids):
    if fingerprint(snapshot)!=plan['fingerprint']:
        raise ValueError('STALE_PLAN: working layers changed; analyse again')
    ids=set(candidate_ids); available={c['id']:c for c in plan['candidates']}
    if not ids or not ids<=available.keys(): raise ValueError('INVALID_CANDIDATE_SELECTION')
    result=deepcopy(snapshot); rows={o['id']:o for o in result['objects']}
    for key in sorted(ids):
        candidate=available[key]
        for i,updates in candidate['updates'].items():
            rows[i]['properties'].update(updates)
        for i,geometry in candidate.get('geometry_updates', {}).items():
            if i not in rows or not candidate.get('evidence'):
                raise ValueError('Geometry revision requires an existing object and explicit evidence')
            geom = shape(geometry)
            if geom.is_empty or not geom.is_valid:
                raise ValueError('Invalid revised geometry')
            rows[i]['geometry'] = deepcopy(geometry)
            rows[i].pop('source_wkb', None)  # Captured work geometry must not override the new scenario.
        for row in candidate['additions']:
            if row['id'] in rows: raise ValueError('DUPLICATE_ADDITION')
            new=deepcopy(row); result['objects'].append(new); rows[new['id']]=new
    _inputs(result)
    return result
