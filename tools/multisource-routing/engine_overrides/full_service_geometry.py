"""Node proposed underground sharing and erase route loops without new chords.

New junctions are explicit proposed physical facilities, not optical splices.
Riser/underground crossings retain their distinct installation levels.
"""
from .design_metric_context import metric_crs
from collections import Counter
from copy import deepcopy

import networkx as nx
import re
from pyproj import Transformer
from shapely.geometry import LineString, Point, MultiPoint, mapping, shape
from shapely.ops import transform, unary_union,snap
from shapely.strtree import STRtree


def canonical_line_union(lines,*,tolerance_m=1e-4,anchor_points=(),building_roofs=()):
    """Node shared metric runs despite sub-millimetre reprojection noise.

    Snap nearly coincident vertices and insert nearly collinear endpoints
    before unioning. Real centimetre-scale parallel alignments remain distinct.
    """
    if not 0<tolerance_m<=.001:raise ValueError('CIVIL_NUMERICAL_TOLERANCE')
    if building_roofs:
        return _roof_safe_line_union(lines,tolerance_m=tolerance_m,anchor_points=anchor_points,building_roofs=building_roofs)
    lines=list(lines)
    if not lines:return unary_union([])
    anchors={tuple(p[:2]) for p in anchor_points}
    coords=sorted({tuple(p[:2]) for g in lines for p in g.coords}|anchors,key=lambda p:(p not in anchors,p));points=[Point(x) for x in coords];index=STRtree(points);representatives={}
    for i,c in enumerate(coords):
        if c in representatives:continue
        group=[int(j) for j in index.query(points[i],predicate='dwithin',distance=tolerance_m)]
        for j in group:representatives.setdefault(coords[j],c)
    refs=MultiPoint(sorted(set(representatives.values())));normalized=[]
    for g in lines:
        xy=[]
        for p in g.coords:
            p=representatives[tuple(p[:2])]
            if not xy or p!=xy[-1]:xy.append(p)
        if len(xy)>1:normalized.append(snap(LineString(xy),refs,tolerance_m))
    return unary_union(normalized)


def _roof_interiors(building_roofs):
    # This is the existing coordinate-identity allowance, never permission to
    # route within a building. Existing private leads remain original facts.
    return STRtree([(shape(g)if isinstance(g,dict)else g).buffer(-1e-7,join_style=2)for g in building_roofs])


def _no_new_roof_interior(before,after,interiors):
    if after.equals_exact(before,0):return True
    for i in interiors.query(after):
        interior=interiors.geometries[int(i)]
        after_inside=after.intersection(interior)
        if after_inside.is_empty:continue
        before_inside=before.intersection(interior)
        if before_inside.is_empty or not after_inside.difference(before_inside.buffer(1e-7)).is_empty:return False
    return True


def _roof_safe_line_union(lines,*,tolerance_m,anchor_points,building_roofs):
    """Keep lawful original bends if numerical snapping creates roof transit.

    The default union above remains the quotation algorithm. Only physical
    noding with explicit frozen roofs activates this guarded proposal path.
    """
    lines=list(lines)
    if not lines:return unary_union([])
    anchors={tuple(p[:2])for p in anchor_points}
    coords=sorted({tuple(p[:2])for g in lines for p in g.coords}|anchors,key=lambda p:(p not in anchors,p))
    points=[Point(x)for x in coords];index=STRtree(points);representatives={}
    for i,c in enumerate(coords):
        if c in representatives:continue
        for j in index.query(points[i],predicate='dwithin',distance=tolerance_m):
            representatives.setdefault(coords[int(j)],c)
    refs=MultiPoint(sorted(set(representatives.values())));normalized=[];interiors=_roof_interiors(building_roofs)
    for before in lines:
        xy=[]
        for p in before.coords:
            value=representatives[tuple(p[:2])]
            if not xy or value!=xy[-1]:xy.append(value)
        after=snap(LineString(xy),refs,tolerance_m)if len(xy)>1 else None
        if after is None or not _no_new_roof_interior(before,after,interiors):after=before
        normalized.append(after)
    return unary_union(normalized)


def stabilize_underground(package,*,building_roofs=(),max_passes=4,tolerance_m=.001):
    """Reach a billed-carrier geometry that survives metric reprojection.

    Optical group cuts can leave almost collinear shared carriers after the
    first pass. Re-node before enrichment/typing/quotation, so added physical
    facilities are retained and priced rather than merely discounting metres.
    Fail closed if bounded replay cannot remove numerical double-counting.
    """
    if not 1<=max_passes<=4 or not 0<tolerance_m<=.001:
        raise ValueError('UNDERGROUND_STABILIZATION_POLICY')
    if building_roofs:building_roofs=tuple(building_roofs)
    project=Transformer.from_crs(package['crs'],metric_crs(),always_xy=True).transform
    audits=[]
    for _ in range(max_passes):
        rows=[r for r in package['layers']['INFRASTRUCTURE'] if r['properties']['TYPE']=='SOUTERRAIN']
        if not rows:
            return dict(new_physical_junctions=[],loop_erased=[],retired_unused_supports=[],noding_passes=0,physical_union_error_m=0.)
        audits.append(node_underground(package,building_roofs=building_roofs))
        lines=[transform(project,shape(r['geometry'])) for r in package['layers']['INFRASTRUCTURE'] if r['properties']['TYPE']=='SOUTERRAIN']
        error=abs(unary_union(lines).length-canonical_line_union(lines).length)
        if error<=tolerance_m:
            result=deepcopy(audits[-1])
            for field in ['new_physical_junctions','loop_erased','retired_unused_supports','numerical_endpoint_aliases']:
                result[field]=[item for audit in audits for item in audit[field]]
            result.update(noding_passes=len(audits),physical_union_error_m=error)
            return result
    raise ValueError('UNDERGROUND_UNSTABLE_PHYSICAL_UNION:'+str(error))


def node_underground(package, *, building_roofs=()):
    if building_roofs:building_roofs=tuple(building_roofs)
    p=package;project=Transformer.from_crs(p['crs'],metric_crs(),always_xy=True).transform
    unproject=Transformer.from_crs(metric_crs(),p['crs'],always_xy=True).transform
    underground=[r for r in p['layers']['INFRASTRUCTURE'] if r['properties']['TYPE']=='SOUTERRAIN']
    other=[r for r in p['layers']['INFRASTRUCTURE'] if r['properties']['TYPE']!='SOUTERRAIN']
    paths=p['association_expectations']['cable_paths']
    underground_codes={r['properties']['CODE']for r in underground}
    infrastructure_index={r['properties']['CODE']:r for r in p['layers']['INFRASTRUCTURE']}
    source_mapping=deepcopy(p.get('source_infrastructure_carrier_mapping',{}))
    mapped_current={code for record in source_mapping.values()for code in record['replacement_carrier_codes']}
    source_transport_geometries={r['properties']['CODE']:deepcopy(r['geometry'])for r in p['layers']['CABLE']
        if r['properties'].get('TYPE_CABLE')=='TRANSPORT'}
    for cable_code in source_transport_geometries:
        for carrier in paths.get(cable_code,[]):
            if carrier not in mapped_current and carrier not in source_mapping:
                source=infrastructure_index[carrier]
                source_mapping[carrier]=dict(source_layer='INFRASTRUCTURE',source_code=carrier,
                    source_geometry=deepcopy(source['geometry']),source_type=source['properties']['TYPE'],
                    replacement_carrier_codes=[carrier],source_geometry_preserved=True)
    used_codes={r['properties']['CODE']for rows in p['layers'].values()for r in rows}
    points={r['properties']['CODE']:r for r in p['layers']['PTECH']}
    point_keys={};positions={}
    interiors=_roof_interiors(building_roofs)if building_roofs else None
    def key(xy):
        if interiors is not None:return tuple(xy[:2])
        return (round(xy[0],5),round(xy[1],5))
    for code,row in points.items():
        xy=transform(project,shape(row['geometry'])).coords[0];k=key(xy)
        if k in point_keys:raise ValueError('UNDERGROUND_DUPLICATE_SUPPORT_LOCATION')
        point_keys[k]=code;positions[k]=xy
    merged=canonical_line_union([transform(project,shape(r['geometry'])) for r in underground],anchor_points=positions.values(),building_roofs=building_roofs)
    lines=list(merged.geoms) if merged.geom_type=='MultiLineString' else [merged]
    graph=nx.Graph()
    for line in lines:
        xy=list(line.coords)
        for a,b in zip(xy,xy[1:]):
            ka,kb=key(a),key(b)
            if ka==kb:continue
            positions.setdefault(ka,a);positions.setdefault(kb,b)
            geometry=LineString([positions[ka],positions[kb]])
            graph.add_edge(ka,kb,weight=geometry.length,geometry=geometry)
    routes={};used=set();before_lengths={};loop_erased=[];endpoint_aliases=[]
    def endpoint_node(sub,location,cable_code):
        original=key(location)
        if original in sub:return original
        # Canonical union may merge two proposed/support vertices differing by
        # tens of micrometres. Resolve only inside this cable's existing carrier
        # corridor; retain the exact equipment and source-support coordinates.
        nearby=[(Point(positions[k]).distance(Point(location)),k) for k in sub
                if Point(positions[k]).distance(Point(location))<=1e-4]
        if not nearby:raise ValueError('UNDERGROUND_ENDPOINT_NOT_ON_CARRIER:'+cable_code)
        if len(nearby)!=1:raise ValueError('UNDERGROUND_ENDPOINT_ALIAS_AMBIGUOUS:'+cable_code)
        distance,node=nearby[0]
        endpoint_aliases.append(dict(cable=cable_code,source_position_m=list(location),
            canonical_position_m=list(positions[node]),distance_m=distance,
            tolerance_m=1e-4,equipment_geometry_changed=False,new_corridor_created=False))
        return node
    devices={r['properties']['CODE']:r for layer in ['SITE','BOITE'] for r in p['layers'][layer]}
    for row in p['layers']['CABLE']:
        props=row['properties'];code=props['CODE']
        associated=paths.get(code,[])
        if not any(carrier in underground_codes for carrier in associated):continue
        if any(carrier not in underground_codes for carrier in associated):raise ValueError('UNDERGROUND_MIXED_CARRIER_POSES:'+code)
        before=transform(project,shape(row['geometry']));before_lengths[code]=before.length
        start=transform(project,shape(devices[props['ORIGINE']]['geometry'])).coords[0]
        end=transform(project,shape(devices[props['EXTREMITE']]['geometry'])).coords[0]
        corridor=before.buffer(.0001)
        eligible=[(x,y) for x,y,data in graph.edges(data=True) if corridor.covers(data['geometry'])]
        sub=graph.edge_subgraph(eligible)
        a=endpoint_node(sub,start,code);b=endpoint_node(sub,end,code)
        route=nx.shortest_path(sub,a,b,weight='weight');routes[code]=route
        used.update(frozenset((x,y)) for x,y in zip(route,route[1:]))
        after=LineString([positions[k] for k in route])
        if interiors is not None and not _no_new_roof_interior(before,after,interiors):raise ValueError('UNDERGROUND_NEW_BUILDING_INTERIOR:'+code)
        if not after.is_simple:raise ValueError('LOOP_ERASURE_FAILED')
        if not before.is_simple:loop_erased.append(dict(cable=code,before_m=before.length,after_m=after.length))
        # This replay may discard a loop but may never invent a new corridor.
        if not corridor.covers(after) or after.length>before.length+.001:raise ValueError('UNDERGROUND_NEW_ROUTE')
    graph=graph.edge_subgraph([(a,b) for a,b in graph.edges if frozenset((a,b)) in used]).copy()
    protected={k for k in graph if k in point_keys or graph.degree(k)!=2}
    roofs=[shape(g) if isinstance(g,dict) else g for g in building_roofs]
    maxpt=max((int(match.group(1))for c in points
        if (match:=re.fullmatch(r'UNF-(?:CHA|IMM)-([0-9]+)',c))),default=0)
    new_junctions=[];model_point=deepcopy(p['layers']['PTECH'][0])
    for k in sorted(protected):
        if k in point_keys:continue
        point=Point(positions[k]);in_building=any(r.covers(point) for r in roofs)
        while True:
            maxpt+=1;code=('UNF-IMM-' if in_building else 'UNF-CHA-')+f'{maxpt:04d}'
            if code not in used_codes:used_codes.add(code);break
        row=deepcopy(model_point);row['geometry']=mapping(transform(unproject,point));xy=row['geometry']['coordinates']
        row['properties'].update(CODE=code,NOM=code,TYPE='IMMEUBLE' if in_building else 'CHAMBRE',
            NATURE='PBOI' if in_building else None,NB_BOITIERS=0,X=xy[0],Y=xy[1],
            COMMENT='PROPOSED_SHARED_PIPE_JUNCTION;SPEC_PENDING')
        p['layers']['PTECH'].append(row);points[code]=row;point_keys[k]=code
        new_junctions.append(dict(ptech_code=code,type=row['properties']['TYPE'],location_m=list(positions[k]),
            physical_directions=graph.degree(k),optical_splices_created=False,installation_permission_confirmed=False))
    maxinfra=max((int(match.group(1))for r in p['layers']['INFRASTRUCTURE']
        if (match:=re.fullmatch(r'UNF-INF-([0-9]+)',r['properties']['CODE']))),default=0)
    template=deepcopy(underground[0]);new_links=[];edge_codes={};visited=set()
    for start in sorted(protected):
        for neighbor in sorted(graph.neighbors(start)):
            edge=frozenset((start,neighbor))
            if edge in visited:continue
            chain=[start,neighbor];visited.add(edge)
            while chain[-1] not in protected:
                choices=[n for n in graph.neighbors(chain[-1]) if n!=chain[-2]]
                if len(choices)!=1:raise ValueError('UNDERGROUND_CHAIN')
                chain.append(choices[0]);visited.add(frozenset(chain[-2:]))
            while True:
                maxinfra+=1;code=f'UNF-INF-{maxinfra:04d}'
                if code not in used_codes:used_codes.add(code);break
            line=LineString([positions[k] for k in chain]);row=deepcopy(template)
            row['geometry']=mapping(transform(unproject,line));row['properties'].update(CODE=code,NOM=code,
                ORIGINE=point_keys[chain[0]],EXTREMITE=point_keys[chain[-1]],TYPE_LOG=None,LONGUEUR=line.length,
                COMMENT='NODED_SHARED_UNDERGROUND;PARENT_CORRIDORS')
            new_links.append(row)
            for a,b in zip(chain,chain[1:]):edge_codes[frozenset((a,b))]=code
    for row in p['layers']['CABLE']:
        code=row['properties']['CODE']
        if code not in routes:continue
        route=routes[code];line=LineString([positions[k] for k in route]);keys=[]
        for a,b in zip(route,route[1:]):
            carrier=edge_codes[frozenset((a,b))]
            if not keys or keys[-1]!=carrier:keys.append(carrier)
        if len(keys)!=len(set(keys)):raise ValueError('UNDERGROUND_REPEATED_CARRIER')
        if code in source_transport_geometries:
            original_geometry=source_transport_geometries[code]
            original_line=transform(project,shape(original_geometry))
            if (not line.buffer(.0001).covers(original_line)or not original_line.buffer(.0001).covers(line)):
                raise ValueError('SOURCE_TRANSPORT_GEOMETRY_WOULD_CHANGE:'+code)
            row['geometry']=original_geometry;measured_length=original_line.length
        else:row['geometry']=mapping(transform(unproject,line));measured_length=line.length
        row['properties'].update(LONGUEUR=measured_length,
            CODE_INFRA=keys[0] if len(keys)==1 else None)
        paths[code]=keys
    p['layers']['INFRASTRUCTURE']=new_links+other
    # Preserve original observed carrier identities across all stabilization
    # passes. A source run can split into several shared physical carriers;
    # that must never erase its geometry or silently lose its source identity.
    for source_code,record in source_mapping.items():
        source_line=transform(project,shape(record['source_geometry']))
        replacements=[]
        for row in p['layers']['INFRASTRUCTURE']:
            if row['properties']['TYPE']!=record['source_type']:continue
            line=transform(project,shape(row['geometry']))
            if source_line.buffer(.0001).covers(line)and source_line.intersection(line.buffer(.0001)).length>.0001:
                replacements.append((row['properties']['CODE'],line))
        rebuilt=unary_union([line for _,line in replacements])
        if (not replacements or not rebuilt.buffer(.0001).covers(source_line)or
            not source_line.buffer(.0001).covers(rebuilt)):
            raise ValueError('SOURCE_TRANSPORT_CARRIER_GEOMETRY_CHANGED:'+source_code)
        replacements.sort(key=lambda item:(source_line.project(item[1].interpolate(.5,normalized=True)),item[0]))
        record.update(replacement_carrier_codes=[code for code,_ in replacements],source_geometry_preserved=True)
    if source_mapping:p['source_infrastructure_carrier_mapping']=source_mapping
    retained={r['properties'][f] for r in p['layers']['INFRASTRUCTURE'] for f in ['ORIGINE','EXTREMITE']}
    retained|={r['properties']['CODE_PTC'] for r in p['layers']['BOITE']}
    retired=[r['properties']['CODE'] for r in p['layers']['PTECH'] if r['properties']['CODE'] not in retained]
    p['layers']['PTECH']=[r for r in p['layers']['PTECH'] if r['properties']['CODE'] in retained]
    return dict(new_physical_junctions=new_junctions,loop_erased=loop_erased,retired_unused_supports=retired,
        numerical_endpoint_aliases=endpoint_aliases,
        source_transport_cable_geometry_preserved=True,source_infrastructure_mapping=deepcopy(source_mapping),
        optical_splices_created=False,source_service_locations_moved=False,
        carrier_price_basis='UNIQUE_NODED_UNDERGROUND_PLUS_DISTINCT_BUILDING_RISERS')
