"""Bounded source-aware 2D placement proposals, never confirmed installations."""

import math
from collections import Counter, defaultdict, deque

from shapely.geometry import LineString, Point

from cad2gis.scene.models import Geometry, fingerprint

from .network import line_length
from .spatial_geometry import (
    assumed_area,
    bearing,
    compact_footprints,
    geometry,
    pending,
    reference,
    transforms,
)
from .spatial_models import SpatialBuildingPlan, SpatialInputs


def _layout(inputs, indoor, rules, entry, area, obstacles, angle, scale):
    forward,inverse = transforms(inputs);spatial = rules.spatial_layout
    step = spatial.step_m*scale;lateral = spatial.lateral_m*scale
    if step*len(indoor.boxes)>spatial.max_depth_m or min(step,lateral)<spatial.clearance_m:
        return None
    coords = {'ENTRY':inputs.entry.coordinates};edges = [];previous = 'ENTRY'
    for i,box in enumerate(indoor.boxes):
        depth=(i+1)*step;ux,uy=math.cos(angle),math.sin(angle);vx,vy=-uy,ux
        hub = Point(entry.x+depth*ux,entry.y+depth*uy)
        if rules.connection_mode=='CHAIN':
            hub_id=box.box_id;point=hub
        else:
            hub_id=f'RISER-{i+1:03d}';side=lateral*(-1 if i%2==0 else 1)
            point=Point(hub.x+side*vx,hub.y+side*vy)
        coords[hub_id]=geometry(hub,inverse).coordinates
        coords[box.box_id]=geometry(point,inverse).coordinates
        edges.append((previous,hub_id));previous=hub_id
        if hub_id!=box.box_id:edges.append((hub_id,box.box_id))
    positions={k:Point(forward.transform(*p)) for k,p in coords.items()}
    inner=area.buffer(-spatial.clearance_m)
    if any(not inner.buffer(1e-6).covers(p) for k,p in positions.items() if k!='ENTRY'):return None
    other=[Point(forward.transform(*p.coordinates)) for p in inputs.other_building_points.values()]
    for a,b in edges:
        line=LineString([positions[a],positions[b]])
        if (line.length<spatial.clearance_m or not area.buffer(1e-6).covers(line)
                or any(line.intersects(o) for o in obstacles)
                or any(line.distance(p)<spatial.clearance_m for p in other)):
            return None
    carriers=[];adjacency=defaultdict(list)
    for i,(a,b) in enumerate(edges):
        identity=f'carrier-{i+1:03d}';curve={'type':'LineString','coordinates':[coords[a],coords[b]]}
        carriers.append({'segment_id':identity,'from_id':a,'to_id':b,'geometry':curve,
            'drawing_length_m':line_length(Geometry.model_validate(curve),forward),'service_units':0})
        adjacency[a].append((b,identity));adjacency[b].append((a,identity))
    by_id={c['segment_id']:c for c in carriers};feeds={};usage=Counter()
    for feed in indoor.connections:
        reached={feed.from_id:None};queue=deque([feed.from_id])
        while queue and feed.to_id not in reached:
            current=queue.popleft()
            for neighbor,key in adjacency[current]:
                if neighbor not in reached:reached[neighbor]=(current,key);queue.append(neighbor)
        path=[];node=feed.to_id
        while node!=feed.from_id:
            parent,key=reached[node];path.append(key);node=parent
        path.reverse();points=[coords[feed.from_id]];current=feed.from_id
        for key in path:
            edge=by_id[key];current=edge['to_id'] if edge['from_id']==current else edge['from_id']
            points.append(coords[current]);usage[key]+=feed.units
        curve={'type':'LineString','coordinates':points}
        feeds[feed.to_id]={'from_id':feed.from_id,'to_id':feed.to_id,'segments':path,'geometry':curve,
            'drawing_length_m':line_length(Geometry.model_validate(curve),forward),'service_units':feed.units}
    if any(units>rules.riser_capacity for units in usage.values()):return None
    for c in carriers:c['service_units']=usage[c['segment_id']]
    return {'area':geometry(area,inverse),'orientation_degrees':math.degrees(angle),'scale_factor':scale,
            'nodes':{k:{'type':'Point','coordinates':p} for k,p in coords.items()},'carriers':carriers,'feeds':feeds}


def plan_spatial(package, policy, indoor_plan, rules, approach=None, *, obstacles=()):
    if rules.spatial_layout is None:raise ValueError('ECHO_SPATIAL_RULES_REQUIRED')
    if not package.manifest.crs_confirmed:raise ValueError('ECHO_CRS_REQUIRED')
    footprints=sorted([c for c in package.context if c.role=='buildings' and c.stage=='NORMALIZED'],
                      key=lambda c:str(c.fw_uuid))
    fact_ids={o.fw_uuid for o in package.objects if o.state=='FACT'}
    # A transferred candidate adds a source receipt. Only input references belong
    # to this spatial problem; its own output receipt must never become input.
    source_ids={c.source_uuid for c in footprints} | {
        e.source_uuid for e in package.evidence if e.object_uuid in fact_ids}
    inputs=SpatialInputs(project_uuid=package.manifest.project_uuid,scene_uuid=package.manifest.scene_uuid,
        sample_kind=package.manifest.sample_kind,project_crs=package.manifest.project_crs,
        metric_crs=policy.metric_crs,entry=indoor_plan.source_fact.geometry,approach=approach,
        obstacles=list(obstacles),
        source_digests={s.source_uuid:s.sha256 for s in package.manifest.sources if s.source_uuid in source_ids},
        footprints=footprints,
        other_building_points={o.fw_uuid:o.geometry for o in package.objects if o.state=='FACT'
            and o.object_type=='IMB' and o.fw_uuid!=indoor_plan.building_uuid and o.geometry is not None})
    inputs = SpatialInputs.model_validate(inputs.to_record())
    inputs.footprints = compact_footprints(inputs, rules.spatial_layout)
    entry,ref_id,area,obstacles=reference(inputs);base=bearing(inputs,rules.spatial_layout)
    basis='NORMALIZED_FOOTPRINT_REFERENCE' if area is not None else 'ASSUMED_LOCAL_BUILDING_AREA'
    spatial=rules.spatial_layout;angles=[0]
    for a in range(spatial.angle_step_degrees,181,spatial.angle_step_degrees):
        angles.append(a)
        if a!=180:angles.append(-a)
    layouts={};excluded={}
    for key,indoor in sorted(indoor_plan.layouts.items()):
        result=None
        for scale in sorted(spatial.scale_factors,reverse=True):
            for delta in angles:
                angle=base+math.radians(delta)
                allowed=area if area is not None else assumed_area(entry,angle,spatial)
                result=_layout(inputs,indoor,rules,entry,allowed,obstacles,angle,scale)
                if result:break
            if result:break
        if result:layouts[key]=result
        else:excluded[key]='NO_REGISTERED_GEOMETRIC_PLACEMENT'
    if not layouts:raise ValueError('ECHO_SPATIAL_LAYOUT_INFEASIBLE')
    return SpatialBuildingPlan(building_uuid=indoor_plan.building_uuid,
        indoor_source_digest=indoor_plan.source_fact_digest,indoor_rules_digest=indoor_plan.rules_digest,
        inputs=inputs,input_digest=fingerprint(inputs),basis=basis,reference_uuid=ref_id,
        layouts=layouts,excluded_layouts=excluded,missing_items=pending(basis,approach))
