"""Conservative proposed wall installation with explicit geometry and cost changes.

Roof outlines are caller-owned imagery evidence. This module proposes exterior
wall paths; permission and installation remain unconfirmed.
"""
from collections import Counter,defaultdict
from collections.abc import Mapping
from copy import deepcopy
import math

from shapely.geometry import LineString,Point,mapping,shape
from shapely.ops import substring,unary_union

TOL=1e-4


def _g(value):
    if isinstance(value,Mapping):return shape(value.get('geometry',value))
    return value


def _shortest_exterior(roof,a,b):
    ring=LineString(roof.exterior.coords);s,t=ring.project(a),ring.project(b)
    first=substring(ring,min(s,t),max(s,t))
    wrap_a=substring(ring,max(s,t),ring.length);wrap_b=substring(ring,0,min(s,t))
    paths=[first] if first.geom_type=='LineString' else []
    wrap_xy=list(wrap_a.coords)+list(wrap_b.coords)[1:]
    if len(wrap_xy)>=2:paths.append(LineString(wrap_xy))
    if not paths:return None
    chosen=min(paths,key=lambda g:(g.length,g.wkt))
    if Point(chosen.coords[0]).distance(a)>Point(chosen.coords[-1]).distance(a):chosen=LineString(list(chosen.coords)[::-1])
    return chosen


def propose_facade_network(physical,roofs,*,building_points=(),max_wall_offset_m=.6,max_detour_ratio=1.15,
                           facade_each=100.,facade_per_m=340.,protected_chamber_ids=(),immutable_point_ids=(),max_entry_m=30.):
    """Return ``(GeoJSON physical-like proposal, audit)`` or reject no valid subset.

    Stable roof IDs must identify owned Polygon exteriors. Only CHAMBRE nodes
    can convert. Source point/link IDs and source-carrier lineage are retained.
    ``building_points`` optionally filters supplied roofs by actual containment.
    Protected optical junctions and immutable SITE/IMB coordinates never move.
    """
    for name,value in [('OFFSET',max_wall_offset_m),('FACADE_PRICE',facade_each),('FACADE_RATE',facade_per_m),('MAX_ENTRY',max_entry_m)]:
        if not math.isfinite(value) or value<=0:raise ValueError('FACADE_'+name)
    if max_detour_ratio<1 or not math.isfinite(max_detour_ratio):raise ValueError('FACADE_DETOUR')
    raw=roofs.items() if isinstance(roofs,Mapping) else [(str(i),g) for i,g in enumerate(roofs)]
    buildings=[_g(g) for g in building_points];roof_index={}
    for key,value in raw:
        roof=_g(value)
        if roof.geom_type!='Polygon' or not roof.is_valid or roof.is_empty:raise ValueError('FACADE_OWNED_ROOF_POLYGON')
        if not buildings or any(roof.covers(p) for p in buildings):roof_index[str(key)]=roof
    if not roof_index:raise ValueError('FACADE_NO_VALID_OWNED_ROOFS')
    points=physical['points'];links={r['link_id']:r for r in physical['links']}
    if len(links)!=len(physical['links']):raise ValueError('FACADE_DUPLICATE_LINK_ID')
    protected=set(protected_chamber_ids)|set(immutable_point_ids)
    geometry={key:_g(row['geometry']) for key,row in points.items()}
    incident=defaultdict(set)
    for key,row in links.items():
        for endpoint in (row['from_id'],row['to_id']):
            if endpoint not in points:raise ValueError('FACADE_LINK_POINT_REFERENCE')
            incident[endpoint].add(key)
    candidates={};rejections=Counter()
    for key,row in sorted(links.items()):
        ends=(row['from_id'],row['to_id']);old=_g(row['geometry'])
        if any(e in protected or points[e]['type']!='CHAMBRE' for e in ends):continue
        if row.get('mode','SOUTERRAIN')!='SOUTERRAIN':continue
        eligible=[]
        for roof_id,roof in sorted(roof_index.items()):
            exterior=LineString(roof.exterior.coords)
            if not exterior.buffer(max_wall_offset_m+TOL).covers(old):continue
            path=_shortest_exterior(roof,geometry[ends[0]],geometry[ends[1]])
            if path is None or path.length<=TOL:continue
            if path.length>old.length*max_detour_ratio+TOL or path.hausdorff_distance(old)>max_wall_offset_m+TOL:continue
            eligible.append((roof_id,path))
        if len(eligible)==1:candidates[key]=eligible[0]
        elif eligible:rejections['AMBIGUOUS_OWNED_WALL']+=1
    initial=len(candidates)
    # Prune as a graph: every converted anchor needs a real wall link and at
    # most one remaining ground link. Endpoint adaptation must keep the same
    # corridor, old interior vertices, and avoid roof interiors.
    while candidates:
        assignments=defaultdict(set)
        for key,(roof_id,path) in candidates.items():
            for endpoint in (links[key]['from_id'],links[key]['to_id']):assignments[endpoint].add(roof_id)
        invalid={p for p,owned in assignments.items() if len(owned)!=1}
        moved={}
        for point,owned in assignments.items():
            if point in invalid:continue
            roof_id=next(iter(owned));ring=LineString(roof_index[roof_id].exterior.coords)
            moved[point]=ring.interpolate(ring.project(geometry[point]))
        entries={}
        for key,row in links.items():
            if key in candidates:continue
            ends=(row['from_id'],row['to_id'])
            anchor=next((p for p in ends if p in moved),None)
            if anchor is None:continue
            other=ends[1] if ends[0]==anchor else ends[0]
            if points[other]['type']!='IMMEUBLE':continue
            if buildings and not any(geometry[other].distance(p)<=TOL for p in buildings):continue
            roof_id=next(iter(assignments[anchor]));roof=roof_index[roof_id]
            xy=list(_g(row['geometry']).coords);xy[0 if ends[0]==anchor else -1]=moved[anchor].coords[0]
            line=LineString(xy)
            if (roof.covers(geometry[other]) and line.length<=max_entry_m+TOL and roof.buffer(TOL).covers(line)
                and line.length<=_g(row['geometry']).length*max_detour_ratio+TOL):entries[key]=(roof_id,line)
        invalid.update(p for p in moved if len(incident[p]-set(candidates)-set(entries))>1)
        rejections['ANCHOR_REMAINING_BRANCH_OR_ROOF_CONFLICT']+=len(invalid)
        for key,row in links.items():
            if key in candidates or key in entries or not {row['from_id'],row['to_id']}&set(moved):continue
            old=_g(row['geometry']);xy=list(old.coords)
            if row['from_id'] in moved:xy[0]=moved[row['from_id']].coords[0]
            if row['to_id'] in moved:xy[-1]=moved[row['to_id']].coords[0]
            line=LineString(xy)
            if line.length>old.length*max_detour_ratio+TOL:rejections['GROUND_DETOUR']+=1
            if any(line.intersection(roof.buffer(-TOL)).length>TOL for roof in roof_index.values()):rejections['GROUND_ROOF_INTERIOR']+=1
            if (not line.is_valid or line.length<=TOL or line.length>old.length*max_detour_ratio+TOL
                or line.hausdorff_distance(old)>max_wall_offset_m+TOL
                or any(line.intersection(roof.buffer(-TOL)).length>TOL for roof in roof_index.values())):
                invalid.update({row['from_id'],row['to_id']}&set(moved))
        if not invalid:break
        rejected=[key for key in candidates if {links[key]['from_id'],links[key]['to_id']}&invalid]
        if not rejected:break
        for key in rejected:candidates.pop(key)
        rejections['INCIDENT_GROUND_OR_ROOF_CONFLICT']+=len(rejected)
    if not candidates:raise ValueError('FACADE_NO_VALID_WALL_INSTALLATION:'+str(dict(rejections)))
    out=deepcopy(physical);moves={};changes={};selected=set(candidates);anchor_ids=set()
    for key,(roof_id,path) in candidates.items():
        for endpoint,point in [(links[key]['from_id'],Point(path.coords[0])),(links[key]['to_id'],Point(path.coords[-1]))]:
            row=out['points'][endpoint];anchor_ids.add(endpoint)
            row.update(type='ANCRAGE FACADE',geometry=mapping(point),unit_cost=facade_each,facade_roof_id=roof_id,
                       permission_confirmed=False,installation_confirmed=False)
            row['reasons']=sorted(set(row.get('reasons',[]))|{'PROPOSED_EXTERIOR_WALL_INSTALLATION'})
            moves[endpoint]=dict(before_geometry=mapping(geometry[endpoint]),after_geometry=mapping(point),roof_id=roof_id)
    for row in out['links']:
        key=row['link_id'];old=_g(links[key]['geometry']);mode=links[key].get('mode','SOUTERRAIN')
        if key in candidates:
            roof_id,line=candidates[key];row.update(mode='FACADE',facade_roof_id=roof_id,permission_confirmed=False,installation_confirmed=False)
        elif key in entries:
            roof_id,line=entries[key];row.update(mode='COLONNE MONTANTE',facade_roof_id=roof_id,permission_confirmed=False,installation_confirmed=False)
        else:
            xy=list(old.coords)
            for field,index in [('from_id',0),('to_id',-1)]:
                if row[field] in anchor_ids:xy[index]=_g(out['points'][row[field]]['geometry']).coords[0]
            line=LineString(xy);row['mode']=mode
        row.update(geometry=mapping(line),length_m=line.length)
        if not line.equals_exact(old,1e-8) or row['mode']!=mode:
            changes[key]=dict(before_geometry=mapping(old),after_geometry=mapping(line),before_mode=mode,after_mode=row['mode'],roof_id=row.get('facade_roof_id'))
    all_lines=[_g(row['geometry']) for row in out['links']];network=unary_union(all_lines)
    if abs(sum(g.length for g in all_lines)-network.length)>TOL:raise ValueError('FACADE_OVERLAPPING_NEW_CIVIL_LINKS')
    by_mode=defaultdict(list)
    for row in out['links']:by_mode[row['mode']].append(_g(row['geometry']))
    lengths={mode:unary_union(lines).length for mode,lines in by_mode.items()}
    out.update(status='PROPOSED_FACADE_VARIANT',permission_confirmed=False,construction_grade=False,optical_splices_created=False,
               counts=dict(Counter(row['type'] for row in out['points'].values())),civil_m=network.length)
    out['policy'].update(facade_each=facade_each,facade_per_m=facade_per_m)
    civil_rate=out['policy']['civil_per_m']
    out['cost']=dict(civil_base=sum(length*(facade_per_m if mode=='FACADE' else civil_rate) for mode,length in lengths.items()),
                     technical_points=sum(row['unit_cost'] for row in out['points'].values()),chamber_amortization=0.,currency='MAD_HT_RESEARCH_ESTIMATE')
    audit=dict(status='PROPOSED_FACADE_VARIANT',basis='GENERATED_DESIGN_DRAFT',converted_anchor_count=len(anchor_ids),
               facade_link_count=len(candidates),building_entry_link_count=len(entries),max_building_entry_m=max_entry_m,initial_eligible_links=initial,rejections=dict(rejections),
               max_wall_offset_m=max_wall_offset_m,max_detour_ratio=max_detour_ratio,point_moves=moves,link_changes=changes,
               length_m_by_mode=lengths,roof_ids=sorted({value['roof_id'] for value in moves.values()}),
               source_point_and_link_ids_retained=True,permission_confirmed=False,construction_grade=False,
               protected_chamber_ids=sorted(protected_chamber_ids),immutable_point_ids=sorted(immutable_point_ids),
               cost_before=deepcopy(physical['cost']),cost_after=deepcopy(out['cost']),
               scope='EXPLICIT_EXTERIOR_WALL_ROUTE_AND_ENDPOINT_PROPOSAL_NOT_SOURCE_INSTALLATION')
    out['facade_design']=audit
    return out,deepcopy(audit)
