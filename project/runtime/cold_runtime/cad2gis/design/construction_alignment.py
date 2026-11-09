"""Obstacle-safe alignment of a verified selected network; optical decisions fixed.

Visibility is checked against the supplied original free-ground geometry.
Segment penalties generate proposals only, never an engineering quotation.
"""
from copy import deepcopy
from itertools import pairwise
import math
import networkx as nx
from shapely.geometry import LineString,Point,shape
from shapely.ops import unary_union
from cad2gis.scene.models import fingerprint


def bend_count(line, *, angle_deg=15.,min_leg_m=.2):
    if line is None:return 0
    xy=[]
    for p in line.coords:
        if not xy or math.dist(xy[-1],p)>=min_leg_m:xy.append(p)
    if xy and xy[-1]!=line.coords[-1]:xy.append(line.coords[-1])
    count=0
    for a,b,c in zip(xy,xy[1:],xy[2:]):
        u=(b[0]-a[0],b[1]-a[1]);v=(c[0]-b[0],c[1]-b[1]);l=math.hypot(*u)*math.hypot(*v)
        if min(math.hypot(*u),math.hypot(*v))<min_leg_m or l==0:continue
        angle=math.degrees(math.acos(max(-1.,min(1.,sum(x*y for x,y in zip(u,v))/l))))
        count+=angle>=angle_deg-1e-8
    return count


def regularize_line(line,free, *, penalties=(0.,2.,5.),max_vertices=256):
    """Ordered visibility DAG; every accepted chord has exact obstacle clearance.

    Return original plus bounded path proposals, all no longer than original.
    No claim of a continuous-space geodesic or globally minimum turns.
    """
    if line.geom_type!='LineString' or line.is_empty:raise ValueError('ALIGNMENT_LINE')
    xy=list(line.coords)
    if len(xy)>max_vertices:
        xy=[xy[round(i*(len(xy)-1)/(max_vertices-1))] for i in range(max_vertices)]
    free=free.buffer(1e-6);n=len(xy);visible={}
    for i in range(n):
        for j in range(i+1,n):
            if math.dist(xy[i],xy[j])<1e-7:continue
            chord=LineString([xy[i],xy[j]])
            if chord.length<=line.length+1e-6 and free.covers(chord):visible[i,j]=chord.length
    results={line.wkb_hex:line}
    for penalty in penalties:
        states={0:(0.,0.,(0,))}
        for j in range(1,n):
            options=[]
            for i in range(j):
                if i not in states or (i,j) not in visible:continue
                score,length,indices=states[i];d=visible[i,j]
                if length+d<=line.length+1e-6:options.append((score+d+penalty,length+d,indices+(j,)))
            if options:states[j]=min(options)
        if n-1 in states:
            g=LineString([xy[i] for i in states[n-1][2]])
            if free.covers(g) and g.is_simple and g.length<=line.length+1e-6:results[g.wkb_hex]=g
    return sorted(results.values(),key=lambda g:(bend_count(g),g.length,g.wkb_hex))


def free_ground(catalog, *,clearance=.3):
    e=catalog.access_evidence['__surface__']
    blocked=unary_union([shape(g).buffer(clearance,join_style=2) for g in e['roofs']]+[shape(e['excluded'])])
    return shape(e['area']).difference(unary_union([shape(e['pavement']),blocked]))


def chain_geometry(catalog,start,keys):
    cs={r['carrier_id']:r for r in catalog.problem['carriers']};xy=[];cur=start
    for k in keys:
        c=cs[k];coords=list(catalog.geometries[k].coords)
        if cur==c['from_node']:cur=c['to_node']
        elif cur==c['to_node']:cur=c['from_node'];coords.reverse()
        else:raise ValueError('ALIGNMENT_CHAIN_DISCONNECTED')
        if xy and math.dist(xy[-1],coords[0])>1e-6:raise ValueError('ALIGNMENT_GEOMETRY_GAP')
        xy.extend(coords if not xy else coords[1:])
    return LineString(xy)


def selected_chains(catalog,selected,protected,free):
    cs={r['carrier_id']:r for r in catalog.problem['carriers']};whole=nx.MultiGraph();g=nx.Graph();protect=set(protected)
    for k in sorted(selected):
        c=cs[k];a,b=c['from_node'],c['to_node'];whole.add_edge(a,b,key=k)
        # A pending crossing is a proposal constraint, not an immutable fork.
        # Keeping its two endpoints protected prevented free-ground chords
        # from removing an avoidable pair of crossings near a fixed SITE.
        # Every replacement still must be fully covered by free ground.
        regular=(c.get('surface_kind') in {'FREE_GROUND','ROOT_BOUNDARY_APPROACH','ROAD_CROSSING'}
                 and not c.get('private_building_nodes'))
        if not regular:protect.update([a,b]);continue
        if g.has_edge(a,b):protect.update([a,b]);continue
        g.add_edge(a,b,key=k)
    protect|={n for n in g if g.degree(n)!=2 or whole.degree(n)!=2};protect&=set(g)
    visited=set();result=[]
    for a in sorted(protect):
        for b in sorted(g[a]):
            if frozenset((a,b)) in visited:continue
            nodes=[a,b];keys=[g[a][b]['key']];visited.add(frozenset((a,b)))
            while nodes[-1] not in protect:
                targets=[n for n in g[nodes[-1]] if n!=nodes[-2]]
                if len(targets)!=1:raise ValueError('ALIGNMENT_UNPROTECTED_FORK')
                n=targets[0];keys.append(g[nodes[-1]][n]['key']);visited.add(frozenset((nodes[-1],n)));nodes.append(n)
            result.append(dict(from_node=a,to_node=nodes[-1],keys=keys,geometry=chain_geometry(catalog,a,keys)))
    # Isolate bounded local bypasses before an unavoidable later crossing.
    # Keeping a long mixed-surface chain whole would require *all* of it to
    # become free ground, hiding a valid shortcut at its beginning.
    split=[]
    for row in result:
        keys=row['keys']
        if free.buffer(1e-6).covers(row['geometry']):split.append(row);continue
        nodes=[row['from_node']]
        for k in keys:
            c=cs[k];nodes.append(c['to_node'] if nodes[-1]==c['from_node'] else c['from_node'])
        cuts={0,len(keys)};candidates=[]
        for i in range(len(keys)):
            for j in range(i+2,min(len(keys),i+12)+1):
                if sum(cs[k].get('surface_kind')=='ROAD_CROSSING' for k in keys[i:j])<2:continue
                geom=chain_geometry(catalog,nodes[i],keys[i:j]);chord=LineString([geom.coords[0],geom.coords[-1]])
                gain=geom.length-chord.length
                if gain>1e-5 and free.buffer(1e-6).covers(chord):candidates.append((-gain,i,j))
        chosen=[]
        for _,i,j in sorted(candidates):
            if any(i<b and j>a for a,b in chosen):continue
            chosen.append((i,j));cuts.update([i,j])
        ordered=sorted(cuts)
        for i,j in zip(ordered,ordered[1:]):split.append(dict(from_node=nodes[i],to_node=nodes[j],keys=keys[i:j],geometry=chain_geometry(catalog,nodes[i],keys[i:j])))
    return split


def replace_keys(keys,replacements):
    lookup={k:r for r in replacements for k in r['keys']};out=[];i=0
    while i<len(keys):
        r=lookup.get(keys[i])
        if r is None:out.append(keys[i]);i+=1;continue
        n=len(r['keys']);part=keys[i:i+n]
        if part!=r['keys'] and part!=r['keys'][::-1]:raise ValueError('ALIGNMENT_PARTIAL_CHAIN')
        out.append(r['new_key']);i+=n
    return out


def replacement_carrier(catalog,chain,geometry):
    from .construction_costs import _record
    cs={r['carrier_id']:r for r in catalog.problem['carriers']};parent=cs[chain['keys'][0]];row=deepcopy(parent)
    key='alignment:'+fingerprint([chain['from_node'],chain['to_node'],chain['keys'],list(geometry.coords)])
    kind='ROOT_BOUNDARY_APPROACH' if any(cs[k].get('surface_kind')=='ROOT_BOUNDARY_APPROACH' for k in chain['keys']) else 'FREE_GROUND'
    mode='ROOT_APPROACH' if kind=='ROOT_BOUNDARY_APPROACH' else 'NEW_TRENCH_DUCT'
    row.update(carrier_id=key,construction_base_id=key,from_node=chain['from_node'],to_node=chain['to_node'],length_m=geometry.length,
               surface_kind=kind,construction_mode=mode,alignment_parent_carriers=list(chain['keys']),permission_confirmed=False)
    if 'construction_prices' in catalog.problem:
        row['construction']=_record(row,catalog.problem['construction_prices'],mode)
        row['fixed_cost']=row['construction']['known_subtotal']+row['construction']['proxy_subtotal']+row.get('research_penalty',0.)
        row['route_weight_m']=row['fixed_cost']/catalog.problem['construction_prices']['reference_per_m']
    else:row['fixed_cost']=geometry.length;row['route_weight_m']=geometry.length
    return row


def safe_against_other_chains(catalog,chain,new_geometry,selected,replacements):
    """Do not create new civil crossings, un-noded overlaps or branch contacts."""
    replaced={k for r in replacements for k in r['keys']};skip=set(chain['keys'])|replaced
    others=[catalog.geometries[k] for k in selected if k not in skip]+[r['geometry'] for r in replacements]
    if not others:return True
    hit=new_geometry.intersection(unary_union(others))
    allowed=Point(new_geometry.coords[0]).buffer(1e-5).union(Point(new_geometry.coords[-1]).buffer(1e-5))
    return hit.difference(allowed).is_empty


def catalog_from_record(record):
    from .survey_catalog import SurveyCatalog
    r=deepcopy(record);r['timings']={}
    for key in ['points','geometries']:r[key]={k:shape(g) for k,g in r[key].items()}
    return SurveyCatalog(**r)


def refine_bundle(bundle,on_progress=lambda r:None):
    """Fixed optical topology, shared physical alignment, deterministic replay."""
    from .eight_layer_output import _line_geometry
    from .echo.facility_optical import check_facility
    from .pm_hierarchy import rehash
    from shapely.geometry import mapping
    base=catalog_from_record(bundle['static_catalog']);free=free_ground(base)
    cases=deepcopy(bundle['cases']);transport=deepcopy(bundle['transport']);cs={c['carrier_id']:c for c in base.problem['carriers']}
    protected={'root',*[a['node'] for a in bundle['anchors']]};selected=set();paths={}
    for bound,case in cases.items():
        paths[bound]=[]
        for j,model in enumerate(case):
            p=model['catalog']['problem'];r=model['result'];aa={a['arc_id']:a for a in p['arcs']}
            protected.update(r['solution']['devices']);protected.update(d['node'] for d in p['demands'].values())
            selected.update(r['check']['budget']['selected_carriers'])
            for k,sp in r['solution']['cables'].items():
                a=aa[k]
                if a.get('kind')=='INDOOR_PASS_THROUGH':continue
                start=p['facilities'][a['from_node']]['node'] if a['from_node'] in p['facilities'] else a['from_node']
                paths[bound].append(dict(start=start,keys=a['carriers'],kind='distribution',pm=j,arc_id=k,spec_id=sp))
        for i,s in enumerate(transport['segments']):
            paths[bound].append(dict(start=s['from_node'],keys=s['carriers'],kind='transport',segment=i,spec_id=s['spec_id']))
            selected.update(s['carriers'])
    chains=selected_chains(base,selected,protected,free)
    chains.sort(key=lambda r:(-bend_count(r['geometry']),-r['geometry'].length,r['keys']))
    def geometry(start,keys,records,geoms):
        cur=start;xy=[]
        for k in keys:
            row=records[k];coords=list(geoms[k].coords)
            if cur==row['from_node']:cur=row['to_node']
            elif cur==row['to_node']:cur=row['from_node'];coords.reverse()
            else:raise ValueError('ALIGNMENT_PATH_CONTINUITY')
            xy.extend(coords if not xy else coords[1:])
        return LineString(xy)
    def measure(replacements):
        records=dict(cs);geoms=dict(base.geometries)
        for r in replacements:records[r['new_key']]=r['carrier'];geoms[r['new_key']]=r['geometry']
        summary={}
        for bound,rows in paths.items():
            used=set();length=0.;turns=0
            for r in rows:
                keys=replace_keys(r['keys'],replacements);g=geometry(r['start'],keys,records,geoms)
                length+=g.length;turns+=bend_count(g);used.update(keys)
            summary[bound]=dict(cable_m=length,civil_m=sum(records[k]['length_m'] for k in used),bends=turns,selected_carriers=sorted(used))
        return summary
    before=measure([]);best=before;accepted=[];trace=[]
    on_progress(dict(phase='ALIGNMENT_START',chains=len(chains),before=before))
    for index,chain in enumerate(chains):
        if bend_count(chain['geometry'])==0:continue
        proposals=regularize_line(chain['geometry'],free);options=[]
        for g in proposals:
            if g.equals_exact(chain['geometry'],1e-8):continue
            if not safe_against_other_chains(base,chain,g,selected,accepted):continue
            carrier=replacement_carrier(base,chain,g)
            row=dict(chain,geometry=g,carrier=carrier,new_key=carrier['carrier_id'])
            score=measure([*accepted,row])
            if any(score[b]['cable_m']>best[b]['cable_m']+1e-6 or score[b]['civil_m']>best[b]['civil_m']+1e-6 or score[b]['bends']>best[b]['bends'] for b in best):continue
            ordering=lambda q:(sum(v['bends'] for v in q.values()),sum(v['cable_m']+v['civil_m'] for v in q.values()))
            if ordering(score)<ordering(best):options.append((ordering(score),g.wkb_hex,row,score))
        if options:
            _,_,row,best=min(options,key=lambda r:r[:2]);accepted.append(row)
            trace.append(dict(index=index,parents=chain['keys'],new_key=row['new_key'],old_geometry=mapping(chain['geometry']),new_geometry=mapping(row['geometry']),
                old_m=chain['geometry'].length,new_m=row['geometry'].length,after=best))
            on_progress(dict(phase='ALIGNMENT_ACCEPTED',index=index,accepted=len(accepted),summary={b:{k:v for k,v in r.items() if k!='selected_carriers'} for b,r in best.items()}))
    for r in accepted:
        base.problem['carriers'].append(r['carrier']);base.geometries[r['new_key']]=r['geometry']
    for s in transport['segments']:
        s['carriers']=replace_keys(s['carriers'],accepted);s['length_m']=sum(next(r['length_m'] for r in base.problem['carriers'] if r['carrier_id']==k) for k in s['carriers'])
    transport['parent_physical_tree_edges']=transport['physical_tree_edges']
    allcs={r['carrier_id']:r for r in base.problem['carriers']}
    transport['physical_tree_edges']=[dict(from_node=allcs[k]['from_node'],to_node=allcs[k]['to_node'],weight=allcs[k]['length_m'],key=k) for k in sorted({k for s in transport['segments'] for k in s['carriers']})]
    for bound,case in cases.items():
        for model in case:
            cat=catalog_from_record(model['catalog']);p=cat.problem;result=model['result'];old_arcs={r['arc_id']:r for r in p['arcs']};new_cables={}
            for r in accepted:p['carriers'].append(deepcopy(r['carrier']));cat.geometries[r['new_key']]=r['geometry']
            for k,sp in result['solution']['cables'].items():
                a=old_arcs[k];keys=replace_keys(a['carriers'],accepted)
                if keys==a['carriers']:new_cables[k]=sp;continue
                row=deepcopy(a);row.update(arc_id='aligned-arc:'+fingerprint([k,keys]),carriers=keys,length_m=sum(allcs[q]['length_m'] for q in keys),alignment_parent_arc=k)
                p['arcs'].append(row);new_cables[row['arc_id']]=sp
            result['solution']['cables']=new_cables;result['check']=check_facility(p,result['solution'])
            if result['check']['status']!='PASS':raise ValueError('ALIGNMENT_CANONICAL_ORACLE:'+str(result['check']))
            rehash(cat);result['catalog_digest']=cat.catalog_digest
            result['settings']['construction_alignment']=dict(fixed_optical_topology=True,parent_freeze=bundle['parent_freeze']['digest'],no_length_increase=True)
            model['catalog']=cat.to_record()
        used=best[bound]['selected_carriers'];union=unary_union([base.geometries[k] for k in used]).length
        if abs(union-best[bound]['civil_m'])>.01:raise ValueError('ALIGNMENT_GLOBAL_CIVIL_OVERLAP')
        best[bound]['civil_m']=union
    rehash(base)
    return dict(static_catalog=base.to_record(),cases=cases,transport=transport,before=before,after=best,
                accepted=trace,protected_nodes=sorted(protected),source_chain_count=len(chains),policy=dict(angle_deg=15,min_leg_m=.2,roof_clearance_m=.3,proposal_segment_penalties_m=[0,2,5],max_vertices=256,
                acceptance='Both cases: no cable/civil/bend increase; strict improvement; preserve optical endpoints and all selected union forks; no new physical contacts',cold_generation=False))
