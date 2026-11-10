"""Opt-in retrospective civil redesign with original Moroccan optical contracts.

Original answers are intentionally frozen constraints in this comparison, not
hidden survey-generation inputs. Never overwrites source or earlier reports.
"""
import argparse,csv,hashlib,json,math,sys,time
from pathlib import Path
from itertools import pairwise
import networkx as nx
import pandas as pd
import geopandas as gpd
from shapely.geometry import LineString,Point,shape
from shapely.ops import unary_union,nearest_points,linemerge
from shapely.strtree import STRtree
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from cad2gis.design.shared_civil_pairs import measure_pair_paths,optimize_pair_paths
from cad2gis.design.shared_civil_neighborhoods import refine_pair_neighborhoods

PROJECTS={'EJA02':'EJA02-MRJ02','HCA02':'HCA02','HCA03':'HCA03','PLAN':'Plan_de_récolement'}
CRS='EPSG:26191'
RATES={1:1.7,12:5.9,24:6.9,48:9.99,72:14.,144:19.,288:30.}
CHAMBER=5952.38
CIVIL=130.77+.32*233.31+(.32-.04-math.pi*.11**2/4)*228.23

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def dump(path,data):Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def clean(v):
    if isinstance(v,dict):return {str(k):clean(x) for k,x in v.items()}
    if isinstance(v,(list,tuple)):return [clean(x) for x in v]
    if v is None or (isinstance(v,(int,float)) and not math.isfinite(float(v))):return None
    if hasattr(v,'item'):return clean(v.item())
    return v

def optical_snapshot(layers):
    """Geometry may change only for CABLE; all source optical facts stay literal."""
    return {name:[clean({k:v for k,v in row.items() if k!='geometry'}) for row in f.to_dict('records')]
        for name,f in layers.items() if name in {'SITE','BOITE','IMB','CABLE'}}

def export_layer(frame,path,layer):
    """GeoPackage owns fid; retain the source value under an explicit alias."""
    frame.rename(columns={'fid':'source_fid'}).to_file(path,layer=layer,driver='GPKG',index=False)

def _key(xy):return f'{round(xy[0],7):.7f}|{round(xy[1],7):.7f}'
def _parts(geom):
    if geom.is_empty:return []
    if geom.geom_type=='LineString':return [geom]
    if hasattr(geom,'geoms'):return [line for part in geom.geoms for line in _parts(part)]
    return []

def clear_new_line(line,buildings,endpoint_xy):
    """Allow proposed entry into an endpoint's own footprint, never a third house."""
    for polygon in buildings:
        hit=line.intersection(polygon)
        if hit.length<=1e-6:continue
        if hit.geom_type!='LineString' or not any(polygon.covers(Point(xy)) and hit.distance(Point(xy))<1e-6 for xy in endpoint_xy):return False
    return True

def route_graph(source_lines,candidate_lines,exempt_points,fixed_lines=None):
    """Node physical crossings but do not create optical objects or move endpoints."""
    if any(line.is_empty or not line.is_simple or line.length<1e-6 or line.geom_type!='LineString' for line in source_lines.values()):raise ValueError('BASELINE_NON_SIMPLE_OR_EMPTY_LINE')
    fixed_lines=fixed_lines or {}
    network=unary_union([*source_lines.values(),*fixed_lines.values(),*candidate_lines]);g=nx.Graph(crs=CRS)
    for line in _parts(network):
        for a,b in pairwise(line.coords):
            na,nb=_key(a),_key(b)
            if na==nb:continue
            geom=LineString([a,b])
            for n,xy in [(na,a),(nb,b)]:g.add_node(n,xy=tuple(xy),chamber_exempt=False)
            if not g.has_edge(na,nb):g.add_edge(na,nb,length_m=geom.length,geometry=geom)
    nodes=list(g);points=[Point(g.nodes[n]['xy']) for n in nodes];tree=STRtree(points)
    for point in exempt_points:
        for index in tree.query(point.buffer(.05)):
            if point.distance(points[index])<=.05:g.nodes[nodes[index]]['chamber_exempt']=True
    if fixed_lines:
        fixed=unary_union(list(fixed_lines.values())).buffer(1e-7)
        g.graph['mandatory_edges']=[(a,b) for a,b,d in g.edges(data=True) if fixed.covers(d['geometry'])]
    paths={};edge_list=list(g.edges);edge_shapes=[g[a][b]['geometry'] for a,b in edge_list];edge_tree=STRtree(edge_shapes)
    for key,line in source_lines.items():
        # Traverse only edges covering this source line to numerical micron
        # tolerance. Sorting nearby vertices can accidentally include another
        # parallel route or omit a floating-point intersection.
        band=line.buffer(1e-6)
        own=[edge_list[i] for i in edge_tree.query(band) if band.covers(edge_shapes[i])]
        h=g.edge_subgraph(own)
        try:p=nx.shortest_path(h,_key(line.coords[0]),_key(line.coords[-1]),weight='length_m')
        except (nx.NetworkXNoPath,nx.NodeNotFound) as exc:raise ValueError('BASELINE_PATH_NODING:'+key) from exc
        length=sum(g[a][b]['length_m'] for a,b in pairwise(p))
        if not math.isclose(length,line.length,rel_tol=1e-8,abs_tol=1e-4):raise ValueError('BASELINE_LENGTH_CHANGED:'+key)
        paths[key]=p
    return g,paths

def compress_graph(graph,paths):
    """Remove irrelevant road tips and degree-two geometry, retaining polylines."""
    g=graph.copy();pins={p[0] for p in paths.values()}|{p[-1] for p in paths.values()}
    mandatory={tuple(sorted(e)) for e in g.graph.get('mandatory_edges',[])}
    changed=True
    while changed:
        changed=False
        for n in list(g):
            if n in pins or g.nodes[n].get('chamber_exempt',False):continue
            adjacent=list(g[n])
            if len(adjacent)<=1:
                if any(tuple(sorted((n,a))) in mandatory for a in adjacent):continue
                g.remove_node(n);changed=True;continue
            if len(adjacent)!=2:continue
            a,b=adjacent
            if g.has_edge(a,b):continue
            left,right=tuple(sorted((a,n))),tuple(sorted((n,b)))
            if (left in mandatory)!=(right in mandatory):continue
            coords=[]
            for x,y in [(a,n),(n,b)]:
                xy=list(g[x][y]['geometry'].coords)
                if _key(xy[0])!=x:xy.reverse()
                coords.extend(xy if not coords else xy[1:])
            length=g[a][n]['length_m']+g[n][b]['length_m']
            if left in mandatory:mandatory.remove(left);mandatory.remove(right);mandatory.add(tuple(sorted((a,b))))
            g.remove_node(n);g.add_edge(a,b,length_m=length,geometry=LineString(coords));changed=True
    g.graph['mandatory_edges']=sorted(mandatory)
    return g,{k:[n for n in p if n in g] for k,p in paths.items()}

def _context(path,extent):
    package=json.loads(path.read_text(encoding='utf-8'));roads=[];buildings=[]
    for obj in package['context']:
        if obj['role'] not in {'roads','buildings'} or not obj.get('geometry'):continue
        geom=gpd.GeoSeries([shape(obj['geometry'])],crs=4326).to_crs(CRS).iloc[0]
        if not geom.intersects(extent):continue
        if obj['role']=='roads':roads.extend(_parts(geom.intersection(extent)))
        elif geom.geom_type in {'Polygon','MultiPolygon'}:buildings.append(geom)
    return roads,buildings

def _candidate_lines(lines,roads,buildings):
    safe=[line for line in roads if clear_new_line(line,buildings,set())]
    if not safe:return [],{'safe_road_lines':0,'connectors':0,'rejected_connectors':0}
    road=unary_union(safe);connectors=[];rejected=0;used=set()
    for line in lines.values():
        samples=[Point(line.coords[0]),Point(line.coords[-1])]
        samples.extend(line.interpolate(d) for d in range(40,int(line.length),40))
        for point in samples:
            if _key(point.coords[0]) in used:continue
            used.add(_key(point.coords[0]));other=nearest_points(point,road)[1]
            distance=point.distance(other)
            if not .05<distance<=25:continue
            spur=LineString([point,other])
            endpoints={tuple(point.coords[0])} if point.equals(Point(line.coords[0])) or point.equals(Point(line.coords[-1])) else set()
            if clear_new_line(spur,buildings,endpoints):connectors.append(spur)
            else:rejected+=1
    return safe+connectors,dict(safe_road_lines=len(safe),connectors=len(connectors),rejected_connectors=rejected)

def _geometries(g,paths):
    result={}
    for key,p in paths.items():
        coords=[]
        for a,b in pairwise(p):
            points=list(g[a][b]['geometry'].coords)
            if _key(points[0])!=a:points.reverse()
            coords.extend(points if not coords else points[1:])
        result[key]=LineString(coords)
    return result

def run_project(name,templates,context_root,output,time_limit):
    started=time.monotonic();source=templates/PROJECTS[name]/'Shape';dest=output/name;dest.mkdir()
    pins={str(p):sha(p) for p in source.iterdir() if p.is_file()}
    context=context_root/name/'input-package.json';pins[str(context)]=sha(context)
    layers={k:gpd.read_file(source/(k+'.shp')).to_crs(CRS) for k in ['SITE','BOITE','IMB','CABLE','PTECH','INFRASTRUCTURE']}
    snapshot=optical_snapshot(layers);snapshot_digest=hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    dump(dest/'frozen_optical_contracts.json',snapshot)
    lines={};fixed_lines={};fixed_cable_rows=[];contracts={};rows_by_key={};pending=[];fixed_material=0.;fixed_cable_m=0.
    for index,row in layers['CABLE'].iterrows():
        raw=clean({k:v for k,v in row.items() if k!='geometry'});cap=int(row.CAPACITE);quoted=min(c for c in RATES if c>=cap)
        if row.MODE_POSE=='SOUTERRAIN' and row.geometry.is_simple and not row.geometry.is_closed and row.geometry.length>1e-6:
            key=f'CABLE:{index}:{row.CODE}';lines[key]=row.geometry;rows_by_key[key]=raw
            contracts[key]=dict(cable_per_m=RATES[quoted],kind='CABLE',metadata=raw,priced_capacity=quoted)
        else:
            if row.MODE_POSE=='SOUTERRAIN':
                pending.append(dict(kind='BASELINE_CABLE_HELD_FIXED_NON_SIMPLE_OR_CLOSED',code=row.CODE))
                fixed_lines[f'FIXED_CABLE:{index}']=row.geometry;fixed_cable_m+=row.geometry.length
                fixed_cable_rows.append(dict(**raw,contract_id=f'FIXED_CABLE:{index}',geometry=row.geometry))
            if row.MODE_POSE in {'SOUTERRAIN','FACADE','ANCRAGE FACADE'}:fixed_material+=row.geometry.length*RATES[quoted]
    for index,row in layers['INFRASTRUCTURE'].iterrows():
        if row.TYPE!='SOUTERRAIN':continue
        if row.geometry.is_simple and not row.geometry.is_closed and row.geometry.length>1e-6:
            key=f'INFRA:{index}:{row.CODE}';lines[key]=row.geometry
            contracts[key]=dict(cable_per_m=0.,kind='RESERVE_CARRIER_CONNECTIVITY',metadata=clean({k:v for k,v in row.items() if k!='geometry'}))
        else:
            pending.append(dict(kind='BASELINE_INFRA_HELD_FIXED_NON_SIMPLE_OR_CLOSED',code=row.CODE))
            if row.geometry.length>1e-6:fixed_lines[f'FIXED_INFRA:{index}']=row.geometry
    if not lines:raise ValueError('NO_BASELINE_LINES')
    extent=unary_union([*lines.values(),*fixed_lines.values()]).envelope.buffer(45)
    roads,buildings=_context(context,extent);alternatives,road_audit=_candidate_lines(lines,roads,buildings)
    exempt=list(layers['PTECH'].loc[layers['PTECH'].TYPE=='CHAMBRE','geometry'])+list(layers['SITE'].geometry)
    g,baseline_paths=route_graph(lines,alternatives,exempt,fixed_lines)
    g,baseline_paths=compress_graph(g,baseline_paths)
    for key,p in baseline_paths.items():contracts[key].update(source=p[0],target=p[-1])
    # Degree-2 geometry may be dense, but source contract endpoints stay pinned.
    baseline=measure_pair_paths(g,contracts,baseline_paths,civil_per_m=CIVIL,chamber_each=CHAMBER)
    print(name,'GRAPH',len(g),g.number_of_edges(),len(contracts),'baseline',round(baseline['total_cost']),flush=True)
    joint=optimize_pair_paths(g,contracts,baseline_paths,civil_per_m=CIVIL,chamber_each=CHAMBER,time_limit=time_limit)
    initial_status=joint['status']
    refined=refine_pair_neighborhoods(g,contracts,joint['paths'],civil_per_m=CIVIL,chamber_each=CHAMBER,time_limit=time_limit,group_size=8,max_groups=4)
    refined.update(initial_search_status=initial_status,baseline_cost=baseline['total_cost'],baseline_retained=refined['paths']==baseline_paths)
    joint=refined
    checked=measure_pair_paths(g,contracts,joint['paths'],civil_per_m=CIVIL,chamber_each=CHAMBER)
    assert math.isclose(checked['total_cost'],joint['total_cost'],abs_tol=1e-5)
    assert joint['total_cost']<=baseline['total_cost']+1e-5
    geometries={label:_geometries(g,r['paths']) for label,r in [('original',baseline),('joint',joint)]}
    identities=set(layers['SITE'].CODE)|set(layers['BOITE'].CODE)|set(layers['IMB'].CODE)
    for _,r in layers['CABLE'].iterrows():
        for field in ['ORIGINE','EXTREMITE']:
            if r[field] not in identities:pending.append(dict(kind='UNMATCHED_OPTICAL_ENDPOINT_REFERENCE',code=r.CODE,field=field,value=clean(r[field])))
    for _,r in layers['IMB'].iterrows():
        if r.BPE_CODE not in set(layers['BOITE'].CODE):pending.append(dict(kind='BUILDING_ASSIGNMENT_UNCONFIRMED_BOTH_LAYOUTS',code=r.CODE,value=clean(r.BPE_CODE)))
    for _,r in layers['CABLE'].iterrows():
        cap=r.CAPACITE;u=r.NB_FIBRE_U;d=r.NB_FIBRE_D
        if pd.isna(u) or pd.isna(d) or float(u)+float(d)!=float(cap):pending.append(dict(kind='FIBRE_USAGE_RESERVE_SEMANTICS_UNCONFIRMED_FROZEN',code=r.CODE,capacity=clean(cap),used=clean(u),available=clean(d)))
    boxes_cost=0.
    for _,r in layers['BOITE'].iterrows():
        cap=int(r.CAPACITE)
        if r.TYPE=='PBO':q=min(c for c in [8,12,24] if c>=cap);rate=260. if q==8 and r.MODE_POSE=='IMMEUBLE' else {8:310.,12:290.,24:380.}[q]
        elif r.TYPE=='BPE':q=min(c for c in [36,72,144] if c>=cap);rate={36:380.,72:550.,144:650.}[q]
        else:raise ValueError('UNPRICED_BOX')
        boxes_cost+=rate
    existing_chambers=int((layers['PTECH'].TYPE=='CHAMBRE').sum())
    fixed=boxes_cost+fixed_material+existing_chambers*CHAMBER
    comparison=dict(project=name,scope='RETROSPECTIVE_SHARED_CIVIL_WITH_FROZEN_ORIGINAL_OPTICAL_CONTRACTS',
        optical_digest_original=snapshot_digest,optical_digest_joint=snapshot_digest,all_buildings=len(layers['IMB']),
        all_demand_units=int(pd.to_numeric(layers['IMB'].NB_LOC_TOT).sum()),valid_original_box_references=int(layers['IMB'].BPE_CODE.isin(layers['BOITE'].CODE).sum()),
        source_sites=clean(layers['SITE'][['CODE','TYPE']].to_dict('records')),pbo_count=int((layers['BOITE'].TYPE=='PBO').sum()),bpe_count=int((layers['BOITE'].TYPE=='BPE').sum()),
        cable_identity_capacity_and_reserve_preserved=True,carrier_endpoint_connectivity_contracts=sum(c['kind']!='CABLE' for c in contracts.values()),
        existing_chamber_count=existing_chambers,fixed_common_material_and_existing_chamber_cost=fixed,
        original_priced_subtotal=baseline['total_cost']+fixed,joint_priced_subtotal=joint['total_cost']+fixed,
        difference=joint['total_cost']-baseline['total_cost'],original_civil_m=baseline['civil_m'],joint_civil_m=joint['civil_m'],
        original_cable_m=baseline['cable_m']+fixed_cable_m,joint_cable_m=joint['cable_m']+fixed_cable_m,original_inferred_extra_chambers=len(baseline['chambers']),joint_inferred_extra_chambers=len(joint['chambers']),
        baseline_model_check='PASS',baseline_engineering_approval=False,baseline_retained=joint['baseline_retained'],solver_status=joint['status'],
        finite_model_gap=joint['solver_gap'],pending_counts=dict(pd.Series([p['kind'] for p in pending],dtype=str).value_counts()),
        graph_nodes=len(g),graph_edges=g.number_of_edges(),road_candidates=road_audit,construction_grade=False,full_quote=None,
        price_basis='MAD_HT_CONDITIONAL_METRE_UNIT_AND_STANDARD_DUCT_SECTION',elapsed_s=time.monotonic()-started)
    comparison=clean(comparison)
    gpkg=dest/'actual_routes.gpkg'
    for label,r in [('original',baseline),('joint',joint)]:
        cable_rows=[dict(**rows_by_key[key],contract_id=key,geometry=geom) for key,geom in geometries[label].items() if key in rows_by_key]+fixed_cable_rows
        f=gpd.GeoDataFrame(cable_rows,crs=CRS);export_layer(f,gpkg,label+'_outdoor_cables')
        # Verify all named optical fields after export; routing changes no contracts.
        assert [{k:clean(v) for k,v in row.items() if k not in {'geometry','contract_id'}} for row in f.to_dict('records')]==[rows_by_key[key] for key in geometries[label] if key in rows_by_key]+[{k:clean(v) for k,v in row.items() if k not in {'geometry','contract_id'}} for row in fixed_cable_rows]
        close_sum=float(f.length.sum());assert math.isclose(close_sum,r['cable_m']+fixed_cable_m,abs_tol=.001)
        civil=[dict(length_m=e['length_m'],contracts=e['contracts'],geometry=g[e['a']][e['b']]['geometry']) for e in r['edges']]
        gpd.GeoDataFrame(civil,crs=CRS).to_file(gpkg,layer=label+'_shared_civil',driver='GPKG')
        wells=[dict(node=n,role='PHYSICAL_BRANCH_PROPOSAL_NOT_SPLICE',geometry=Point(g.nodes[n]['xy'])) for n in r['chambers']]
        if wells:gpd.GeoDataFrame(wells,crs=CRS).to_file(gpkg,layer=label+'_extra_chambers',driver='GPKG')
        dump(dest/(label+'_routes.json'),r)
    for k in ['SITE','BOITE','IMB','PTECH']:
        export_layer(layers[k],gpkg,'source_'+k)
    changed=[dict(contract_id=k,CODE=rows_by_key[k]['CODE'],geometry=geom) for k,geom in geometries['joint'].items() if k in rows_by_key and not geom.equals(geometries['original'][k])]
    if changed:gpd.GeoDataFrame(changed,crs=CRS).to_file(gpkg,layer='changed_complete_cables',driver='GPKG')
    if roads:gpd.GeoDataFrame({'geometry':roads},crs=CRS).to_file(gpkg,layer='context_roads',driver='GPKG')
    if buildings:gpd.GeoDataFrame({'geometry':buildings},crs=CRS).to_file(gpkg,layer='context_buildings',driver='GPKG')
    assert all(sha(p)==h for p,h in pins.items())
    dump(dest/'source_hashes.json',pins);dump(dest/'pending.json',pending);dump(dest/'comparison.json',comparison)
    dump(dest/'routing_contracts.json',contracts)
    print(json.dumps(comparison,ensure_ascii=False),flush=True)
    return comparison

def main():
    p=argparse.ArgumentParser();p.add_argument('--templates',type=Path,required=True);p.add_argument('--context-root',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--projects',nargs='+',default=list(PROJECTS));p.add_argument('--time-limit',type=float,default=90.)
    a=p.parse_args()
    if a.output.exists():raise FileExistsError(a.output)
    a.output.mkdir(parents=True)
    results=[]
    for name in a.projects:results.append(run_project(name,a.templates,a.context_root,a.output,a.time_limit))
    dump(a.output/'comparison.json',results)
    with (a.output/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        fields=[k for k,v in results[0].items() if not isinstance(v,(dict,list))];w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(results)

if __name__=='__main__':main()
