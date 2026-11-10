"""Fresh EJA02 graph from IMB, source PM and public roads; no manual route seed."""
from collections import Counter
from copy import deepcopy
import hashlib,json,math,sys
from pathlib import Path
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
import geopandas as gpd
import networkx as nx
from pyproj import Transformer
from shapely.geometry import Point,LineString,MultiPoint,mapping,shape
from shapely.ops import transform,unary_union,substring
from cad2gis.design.actual_entry_routing import private_connector
from cad2gis.design.eight_layer_output import LAYERS,load_schema
from cad2gis.design.design_field_convergence import enrich_design_fields,_typed,_flag,_domains
from scripts.report_goal_delivery import canonical_manual
from cad2gis.design.full_service_plan import audit_building_groups

REPO=WORK.parents[2];BASE=REPO/'project/data/output/local_confidential/plugin_demo_analysis'
OUT=BASE/'g62_eja02_from_imb_20261102'
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def progress(**v):print(json.dumps(v,ensure_ascii=True),flush=True)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    dest=OUT/'inputs-01';dest.mkdir(exist_ok=False)
    folder=REPO/'project/data/reference/golden/EJA02-MRJ02/Shape'
    pins={str(p):sha(p) for p in folder.iterdir() if p.is_file() and p.suffix.lower() in ['.shp','.shx','.dbf','.prj','.cpg']}
    original=dict(crs='EPSG:4326',layers={})
    for l in LAYERS:
        frame=gpd.read_file(folder/(l+'.shp'))
        def clean(v):
            if v is None or isinstance(v,float) and math.isnan(v):return None
            return v.item() if hasattr(v,'item') else v
        original['layers'][l]=[dict({k:clean(v) for k,v in r.items() if k not in ['geometry','fid']},geometry=mapping(r.geometry)) for _,r in frame.iterrows()]
    manual,_=canonical_manual(original);schema=load_schema();domains=_domains('morocco')
    def typed_row(l,r):
        v={f:_typed(_flag(l,f,x,domains),schema[l][f]) for f,x in r['properties'].items()}
        return dict(properties=v,geometry=r['geometry'])
    source_rows={l:[typed_row(l,r) for r in manual['layers'][l]] for l in ['SITE','IMB']}
    assert len(source_rows['SITE'])==1 and source_rows['SITE'][0]['properties']['TYPE']=='PM'
    assert sum(r['properties']['NB_LOC_TOT'] for r in source_rows['IMB'])==804
    pm=source_rows['SITE'][0];project=Transformer.from_crs(4326,32629,always_xy=True).transform
    unproject=Transformer.from_crs(32629,4326,always_xy=True).transform
    parent=manual['layers']['ZNRO'][0]
    parent_metric=transform(project,shape(parent['geometry']))
    targets={r['properties']['CODE']:transform(project,shape(r['geometry'])) for r in source_rows['IMB']}
    root=transform(project,shape(pm['geometry']))
    area=MultiPoint([root,*targets.values()]).convex_hull.buffer(110).intersection(parent_metric)
    if area.geom_type!='Polygon':raise ValueError('EJA_PLANNING_AREA')
    if any(not area.buffer(.001).covers(p) for p in [root,*targets.values()]):raise ValueError('EJA_SOURCE_PARENT_EXCLUDES_INPUT')
    source_input=BASE/'g28_independent_survey_design_20261024/inputs-v3/EJA02/input.json'
    survey=read(source_input);pins[str(source_input)]=sha(source_input)
    roads=[];roofs=[]
    for r in survey['context']:
        g=transform(project,shape(r['geometry']))
        if r['role']=='buildings':roofs.append(g);continue
        props=r.get('properties',{})
        if r['role']=='roads' and str(props.get('layer','0'))=='0' and props.get('bridge') not in ['yes','true'] and props.get('tunnel') not in ['yes','true']:
            cut=g.intersection(area)
            roads.extend([x for x in (list(cut.geoms) if hasattr(cut,'geoms') else [cut]) if x.geom_type=='LineString' and x.length>.01])
    noded=unary_union(roads);lines=list(noded.geoms) if noded.geom_type=='MultiLineString' else [noded]
    graph=nx.Graph();points={};nodeid={}
    def node(pt):
        key=(round(pt.x,4),round(pt.y,4))
        if key not in nodeid:
            n='road:'+str(len(nodeid)+1);nodeid[key]=n;points[n]=Point(key)
        return nodeid[key]
    for line in lines:
        cuts=[line.length*i/max(1,math.ceil(line.length/6)) for i in range(max(1,math.ceil(line.length/6))+1)]
        for a,b in zip(cuts,cuts[1:]):
            part=substring(line,a,b);u=node(Point(part.coords[0]));v=node(Point(part.coords[-1]));xy=list(part.coords);xy[0]=points[u].coords[0];xy[-1]=points[v].coords[0];part=LineString(xy)
            if u!=v:graph.add_edge(u,v,length_m=part.length,geometry=mapping(part),source_id='PUBLIC_OSM_ROAD')
    nearest=min(graph,key=lambda n:points[n].distance(root));lead=LineString([root,points[nearest]])
    if lead.length>120:raise ValueError('PM_PUBLIC_ACCESS_TOO_LONG')
    points['root']=root;graph.add_edge('root',nearest,length_m=lead.length,geometry=mapping(lead),source_id='RESEARCH_PM_ROAD_ACCESS')
    graph=graph.subgraph(nx.node_connected_component(graph,'root')).copy()
    for n in graph:graph.nodes[n]['geometry']=mapping(points[n])
    options={};buildings={};demand_index={};evidence={};private=[]
    for row in source_rows['IMB']:
        p=row['properties'];code=p['CODE'];pt=targets[code];owned=[i for i,r in enumerate(roofs) if r.covers(pt)]
        others=[r for i,r in enumerate(roofs) if i not in owned]
        nearests=sorted((points[n].distance(pt),n) for n in graph if n!='root')[:20]
        choices=[]
        for distance,n in nearests:
            if distance>180:continue
            line=private_connector(points[n],pt,area,others)
            if line is not None:
                choices.append(dict(node=n,geometry=mapping(line),length_m=line.length,owned_roof_indices=owned));private.append(line)
        if not choices:raise ValueError('NO_PRIVATE_IMB_ENTRY:'+code)
        options[code]=choices;units=p['NB_LOC_TOT'];cap=12 if units<=12 else 24
        buildings[code]=dict(entry_node='entry:'+code,slots=[dict(source_pbo_codes=[],capacity=cap,units=units,geometry=mapping(pt))],riser_geometries=[],
            layout_kind='IMB_DEMAND_BUILDING_ENTRY',source_pbo_codes=[],units=units,ports=cap,whole_building_riser_assumption=True,
            owned_roof_indices=owned,footprint_location_review=not bool(owned))
        demand_index[code]=dict(code=code,node='entry:'+code,units=units)
        evidence['entry:'+code]=dict(alternatives=[dict(target_footprint_indices=owned)])
    # Simplification is bounded to road strips and the explicit simulated
    # private alternatives; missing OSM roofs never imply general free ground.
    corridor=unary_union([shape(e['geometry']).buffer(1.1) for _,_,e in graph.edges(data=True)]+[g.buffer(.05) for g in private])
    raw=dict(metric_crs='EPSG:32629',points={n:mapping(p) for n,p in points.items()},demand_index=demand_index,
        access_evidence={**evidence,'__surface__':dict(area=mapping(corridor),roofs=[mapping(g) for g in roofs],hard_roofs=[mapping(g) for g in roofs])},
        problem=dict(carriers=[dict(carrier_id='road-segment:'+str(i),from_node=a,to_node=b,surface_kind='PUBLIC_ROAD',private_building_nodes=[]) for i,(a,b) in enumerate(graph.edges())]),
        geometries={'road-segment:'+str(i):e['geometry'] for i,(_,_,e) in enumerate(graph.edges(data=True))},
        limitations=['OSM_BUILDING_MASK_INCOMPLETE','ROAD_CENTERLINE_CONSTRUCTION_UNCONFIRMED','PRIVATE_ENTRY_LOCATION_AND_ACCESS_UNCONFIRMED'])
    properties={l:{r['properties']['CODE']:deepcopy(r['properties']) for r in source_rows[l]} for l in source_rows}
    profile=dict(version='1',source_pins=pins,source_properties=properties,planned_status='EN PROJET',design_code_namespace='EJA-MRJ',
        pm_specs=[(256,35000.),(512,50000.),(1024,80000.),(2048,160000.)],
        project_values={k:pm['properties'][k] for k in ['REF_PLAQUE','REF_NRO','PROPRIETAIRE','GESTIONNAIRE','CODE_POSTAL','COMMUNE']},
        project_source_refs=['SOURCE_SITE:'+pm['properties']['CODE']],source_source_status_not_a_new_installation_claim=True,
        assumptions=['2048_PORT_PM_IS_TWO_1024_PRICE_UNITS_RESEARCH_ONLY','ENTRY_PBO_CAN_SERVE_ALL_FOUR_STOREYS_UNCONFIRMED'])
    profile['project_values']['VILLE']=pm['properties']['COMMUNE']
    seed=dict(version='1',publication_status='SCHEMA_BOOTSTRAP_NOT_A_ROUTING_CANDIDATE',crs='EPSG:4326',project_crs='EPSG:4326',schema=schema,
        source_totals=dict(premises=47,units=804),layers={l:[] for l in LAYERS},field_evidence=[],pending=[],physical_design={},
        absence_reasons={'ZPM':'DESIGN_PENDING','ZNRO':'DESIGN_PENDING'},relationships=dict(model_codes=[],premise_pbo=[],cable_infrastructure=[],boite_support=[]))
    seed['layers'].update(deepcopy(source_rows));paths={}
    def emit(l,code,geom,**v):
        props=dict.fromkeys(schema[l]);props.update(CODE=code,**v)
        if 'X' in props:props.update(X=geom['coordinates'][0],Y=geom['coordinates'][1])
        seed['layers'][l].append(dict(properties=props,geometry=geom))
    emit('PTECH','BOOT-ROOT',pm['geometry'],TYPE='CHAMBRE',NATURE='L2T',NB_BOITIERS=0)
    for j,row in enumerate(seed['layers']['IMB'],1):
        code=row['properties']['CODE'];units=row['properties']['NB_LOC_TOT'];cap=buildings[code]['ports'];bc='BOOT-PBO-'+str(j);pc='BOOT-PTC-'+str(j);cc='BOOT-CAB-'+str(j);ic='BOOT-INF-'+str(j)
        row['properties']['BPE_CODE']=bc;line=LineString([root,targets[code]]);geo=mapping(transform(unproject,line));row['geometry']=deepcopy(source_rows['IMB'][j-1]['geometry'])
        emit('PTECH',pc,row['geometry'],TYPE='IMMEUBLE',NATURE='PBOI',NB_BOITIERS=1)
        emit('BOITE',bc,row['geometry'],TYPE='PBO',CAPACITE=cap,NB_LOGEMENT=units,NB_FIBRE_UTIL=units,CODE_PTC=pc,CABLE_AMONT=cc,MODE_POSE='IMMEUBLE')
        emit('INFRASTRUCTURE',ic,geo,ORIGINE='BOOT-ROOT',EXTREMITE=pc,TYPE='SOUTERRAIN',LONGUEUR=line.length)
        emit('CABLE',cc,geo,ORIGINE=pm['properties']['CODE'],EXTREMITE=bc,MODE_POSE='SOUTERRAIN',CAPACITE=cap,CODE_INFRA=ic,LONGUEUR=line.length)
        rel=dict(premise_code=code,pbo_code=bc,allocated_units=units,allocations={'building-demand':units},service_capacity=cap,reserve=0)
        seed['relationships']['premise_pbo'].append(rel);paths[cc]=[ic]
        seed['relationships']['cable_infrastructure'].append(dict(cable_code=cc,infrastructure_code=ic,order=0))
        seed['relationships']['boite_support'].append(dict(boite_code=bc,ptech_code=pc,basis='SCHEMA_BOOTSTRAP'))
    seed['relationships']['model_codes']=[dict(layer=l,code=r['properties']['CODE'],model_id='BOOTSTRAP:'+r['properties']['CODE']) for l,rows in seed['layers'].items() for r in rows]
    seed['association_expectations']=dict(cable_paths=paths,premise_pbo=deepcopy(seed['relationships']['premise_pbo']))
    # Source BPE_CODE is excluded by field convergence: all design references
    # are regenerated. The bootstrap chords never enter route selection.
    seed=enrich_design_fields(seed,profile)
    seed['design_scope']=dict(kind='PM_BOUNDARY',external_nro_ref=pm['properties']['REF_NRO'],parent_znro=deepcopy(parent),source_refs=['SOURCE_ZNRO_PARENT','IMB_PLANNING_AOI'])
    seed['service_zone_design']=dict(boundary_geometry=mapping(area),boundary_crs='EPSG:32629',boundary_basis='IMB_PLANNING_AOI_CLIPPED_TO_SOURCE_NRO',source_refs=['SOURCE_IMB','SOURCE_ZNRO_PARENT'])
    dump(dest/'original-records.json',original);dump(dest/'manual-building-audit.json',audit_building_groups(original['layers']['IMB'],original['layers']['BOITE'],original['layers']['CABLE']))
    dump(dest/'source-profile.json',profile);dump(dest/'source-pins.json',pins);dump(dest/'schema-bootstrap.json',seed)
    dump(dest/'raw-road-catalog.json',raw);dump(dest/'buildings.json',buildings);dump(dest/'entry-options.json',options)
    dump(dest/'public-graph.json',dict(nodes={n:mapping(points[n]) for n in graph},edges=[dict(from_node=a,to_node=b,**e) for a,b,e in graph.edges(data=True)]))
    assert all(sha(Path(k))==v for k,v in pins.items())
    progress(status='EJA_IMB_INPUT_READY',buildings=47,units=804,public_nodes=len(graph),public_edges=graph.number_of_edges(),
        entry_alternatives=sum(map(len,options.values())),pbo_slots=47,pbo_ports=sum(b['ports'] for b in buildings.values()),
        min_lead_m=min(x['length_m'] for v in options.values() for x in v),max_nearest_lead_m=max(min(x['length_m'] for x in v) for v in options.values()),nro_site_invented=False)


if __name__=='__main__':main()
