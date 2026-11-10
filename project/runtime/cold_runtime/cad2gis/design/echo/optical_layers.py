"""Read-only staged view: whole optical cables and separate once-only carriers."""

from uuid import UUID, uuid5

from cad2gis.scene.models import fingerprint

from .layers import solution_layers
from .optical_models import OPTICAL_PENDING
from .optical_projection import build_optical_problem
from .optical_verify import verify_optical


def optical_layers(projection, baseline, problem, solution, view_ref, project_uuid):
    if problem.source_digest!=fingerprint([fingerprint(projection),fingerprint(baseline)]):
        raise ValueError('OPTICAL_SOURCE_BINDING')
    expected=build_optical_problem(projection,baseline,problem.rules,fixed_branches=problem.fixed_branches,
        fixed_cables=problem.fixed_cables,fixed_cable_loads=problem.fixed_cable_loads)
    if expected.to_record()!=problem.to_record():raise ValueError('OPTICAL_CATALOG_BINDING')
    checked=verify_optical(problem,solution)
    if checked.status!='PASS':raise ValueError('OPTICAL_VERIFICATION_FAILED:'+','.join(checked.conflicts))
    rows=solution_layers(projection,baseline,'OPTICAL_VIEW:'+str(view_ref),project_uuid)
    problem_digest=fingerprint(problem);solution_digest=fingerprint(solution)
    common={'algorithm': 'OPTICAL_STAGED_FIXED_CARRIER','optical_problem_digest': problem_digest,
        'optical_solution_digest': solution_digest,'optical_view_ref': str(view_ref),'construction_grade': False,
        'evidence_status': 'RESEARCH_ASSUMPTION','g3_transfer_ready': False,
        'service_unit':problem.rules.service_unit,'cost_unit':'STAGED_OPTICAL_RESEARCH_SCORE',
        'publication_status':'NOT_PUBLISHED','geographic_position_status':'PROPOSED_UNCONFIRMED',
        'pending_items': sorted(set(OPTICAL_PENDING)|set(projection.problem.missing_items))}
    objects=[];topology=[];nodes={problem.root:str(UUID(problem.root))};routes={}
    for row in rows['objects']:
        props=row['properties'];usage=props.get('route_usage')
        if row['object_type']=='CABLE' and usage!='INDOOR_CABLE_PROPOSAL':continue
        if row['object_type']=='INFRASTRUCTURE' and usage!='INDOOR_CARRIER_PROPOSAL':
            key=props['model_corridor_id'];routes[key]=row['fw_uuid']
            props.pop('model_service_flow',None)
            props['aggregate_cable_model_service_load']=checked.carrier_loads.get(key,0)
        node=props.get('model_node_id')
        if node:
            nodes[node]=row['fw_uuid']
            if props.get('device_role')=='BPE':
                row['object_type']='PTECH'
                for key in ['device_role','model_site_id','specification','model_service_capacity']:props.pop(key,None)
            if node in solution.devices:
                spec=next(s for s in problem.rules.branch_specs if s.spec_id==solution.devices[node])
                row['object_type']='BOITE';props.update(device_role='BPE',specification=spec.spec_id,
                    model_service_capacity=spec.capacity,optical_operation='LOGICAL_BRANCH_PROPOSAL')
        for key in ['echo_artifact_ref','echo_structure_digest']:props.pop(key,None)
        props.update({**common,'pending_items':sorted(set(common['pending_items'])|set(props.get('pending_items',[])))})
        objects.append(row)
    for row in rows['topology']:
        if row['relation_type']=='ECHO_SERVICE_FLOW':continue
        for key in ['echo_artifact_ref','echo_structure_digest']:row.pop(key,None)
        row.update(common);topology.append(row)
    namespace=uuid5(UUID(str(project_uuid)),'OPTICAL:'+str(view_ref)+':'+problem_digest+':'+solution_digest)
    arcs={a.arc_id:a for a in problem.arcs};carriers={c.carrier_id:c for c in problem.carriers}
    for key,spec_id in sorted(solution.cables.items()):
        arc=arcs[key];coords=[];node=arc.from_node
        for identity in arc.carriers:
            carrier=carriers[identity];points=projection.routes[identity].geometry.coordinates
            if node==carrier.to_node:points=list(reversed(points));node=carrier.from_node
            else:node=carrier.to_node
            if coords and coords[-1]!=points[0]:raise ValueError('OPTICAL_GEOMETRY_DISCONTINUOUS')
            coords.extend(points if not coords else points[1:])
        spec=next(s for s in problem.rules.cable_specs if s.spec_id==spec_id)
        identity=str(uuid5(namespace,key));a,b=nodes[arc.from_node],nodes[arc.to_node]
        props={**common,'optical_arc_id':key,'route_usage':'OPTICAL_COMPLETE_CABLE_PROPOSAL',
            'from_uuid':a,'to_uuid':b,'candidate_route_uuids':[routes[c] for c in arc.carriers],
            'model_service_capacity':spec.capacity,'model_service_flow':solution.cable_loads[key],
            'physical_fibre_capacity':None,'length_m':None,'drawing_length_m':arc.length_m,
            'specification':spec_id,'geometry_role':'PROPOSED_2D','requires_human_review':True}
        objects.append({'fw_uuid': identity,'object_type': 'CABLE','state': 'CANDIDATE',
                            'geometry': {'type': 'LineString','coordinates': coords},'properties': props})
        topology.append(dict(fw_uuid=str(uuid5(namespace,'feed:'+key)),from_uuid=a,to_uuid=b,
            relation_type='OPTICAL_LOGICAL_CABLE',state='CANDIDATE',cable_uuid=identity,**common))
    return {'problem_digest': problem_digest,'solution_digest': solution_digest,'objects': objects,'topology': topology,
                'scope': 'FIXED_CARRIER_RESEARCH_VIEW','g3_transfer_ready': False,'construction_grade': False}
