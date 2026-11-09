"""Export checked logical connections and optional explicit spatial proposals."""

import math
from uuid import UUID

from cad2gis.scene.models import EngineeringObject, TopologyRelation, fingerprint

from .indoor_verify import verify_indoor
from .spatial_layers import spatial_conflicts, spatial_objects
from .spatial_verify import verify_spatial


def checked_layouts(projection, solution):
    if not projection.indoor_plans:
        if projection.indoor_rules is not None or projection.indoor_spatial:
            raise ValueError('ECHO_INDOOR_PLANS_REQUIRED')
        return {}
    if projection.indoor_rules is None:
        raise ValueError('ECHO_INDOOR_RULES_REQUIRED')
    enabled = projection.indoor_rules.spatial_layout is not None
    if (enabled and projection.indoor_spatial.keys() != projection.indoor_plans.keys()
            or not enabled and projection.indoor_spatial):
        raise ValueError('ECHO_SPATIAL_PLAN_BINDING')
    sites = {s.site_id: s for s in projection.problem.sites}
    demands = {d.demand_id: d.units for d in projection.problem.demands}
    if sites.keys() != projection.indoor_plans.keys():
        raise ValueError('ECHO_INDOOR_SITE_BINDING')
    selected = {}
    for site, plan in projection.indoor_plans.items():
        if verify_indoor(plan, projection.indoor_rules):
            raise ValueError('ECHO_INDOOR_VERIFICATION_FAILED')
        assigned = [d for d,s in solution.assignments.items() if s == site]
        if assigned != [str(plan.building_uuid)] or demands.get(str(plan.building_uuid)) != plan.total_units:
            raise ValueError('ECHO_INDOOR_DEMAND_BINDING')
        spatial = projection.indoor_spatial.get(site)
        if spatial and (verify_spatial(spatial, plan, projection.indoor_rules)
                        or spatial.inputs.project_crs != projection.source_crs):
            raise ValueError('ECHO_SPATIAL_VERIFICATION_FAILED')
        available = set(spatial.layouts) if spatial else set(plan.layouts)
        if {s.spec_id for s in sites[site].specifications} != available:
            raise ValueError('ECHO_INDOOR_LAYOUT_BINDING')
        for spec in sites[site].specifications:
            layout = plan.layouts[spec.spec_id]
            if spec.capacity != layout.service_capacity or not math.isclose(spec.cost, layout.cost, abs_tol=1e-8):
                raise ValueError('ECHO_INDOOR_AGGREGATE_BINDING')
        chosen = plan.layouts.get(solution.devices.get(site))
        if chosen is None or solution.devices.get(site) not in available:
            raise ValueError('ECHO_INDOOR_SELECTED_LAYOUT_REQUIRED')
        selected[site] = chosen
    return selected


def indoor_objects(projection, selected, node_ids, sites, key, common):
    objects, relations = [], []
    rules = projection.indoor_rules
    conflicts = spatial_conflicts(projection, selected)
    for site, layout in sorted(selected.items()):
        plan = projection.indoor_plans[site]
        building = str(plan.building_uuid)
        ids = {'ENTRY': node_ids[sites[site].node_id],
               **{b.box_id: key('indoor-box', building + ':' + b.box_id) for b in layout.boxes}}
        props = {**common, 'source_building_uuid': building, 'indoor_layout_id': solution_key(plan,layout),
                 'source_fact_digest': plan.source_fact_digest, 'indoor_rules_digest': plan.rules_digest,
                 'group_basis': plan.group_basis, 'group_evidence_ref': plan.group_evidence_ref,
                 'pending_items': plan.missing_items, 'requires_human_review': True}
        spatial = projection.indoor_spatial.get(site)
        spatial_layout = spatial.layouts[props['indoor_layout_id']] if spatial else None
        feed_refs = {}
        if spatial:
            props.update(pending_items=sorted(set(plan.missing_items + spatial.missing_items)),
                geographic_position_status='PROPOSED_UNCONFIRMED', installation_position_status='UNCONFIRMED',
                geometry_role='PROPOSED_2D', placement_basis=spatial.basis,
                spatial_input_digest=spatial.input_digest,
                overlapping_building_layouts=conflicts.get(site,[]),
                model_riser_capacity=rules.riser_capacity,
                reference_footprint_uuid=str(spatial.reference_uuid) if spatial.reference_uuid else None)
            if conflicts.get(site):
                props['pending_items'].append('INDOOR_INTERBUILDING_LAYOUT_OVERLAP_REVIEW_REQUIRED')
            rows, feed_refs = spatial_objects(spatial, props['indoor_layout_id'], building, ids, key, props)
            objects.extend(rows)
        labels = {g.group_id: g.label for g in plan.groups}
        for box in layout.boxes:
            objects.append(EngineeringObject(fw_uuid=ids[box.box_id],object_type='BOITE',state='CANDIDATE',
                geometry=spatial_layout.nodes[box.box_id] if spatial_layout else None,
                properties={**props,'device_role':'PBO','indoor_box_id':box.box_id,
                    'specification':box.specification,'nominal_service_capacity':box.capacity,
                    'reserved_service_capacity':box.reserve,'model_service_capacity':box.capacity-box.reserve,
                    'assigned_units':sum(box.allocations.values()),'group_allocations':box.allocations,
                    'group_labels':{g:labels[g] for g in box.allocations},
                    'installation_position_status':'UNCONFIRMED',
                    'geographic_position_status':'PROPOSED_UNCONFIRMED' if spatial else 'NOT_AVAILABLE'}))
            relations.append(TopologyRelation(fw_uuid=key('indoor-service',building+':'+box.box_id),
                from_uuid=ids[box.box_id],to_uuid=UUID(building),relation_type='SERVICE',state='CANDIDATE',
                **props,model_demand_id=building,assigned_units=sum(box.allocations.values()),
                group_allocations=box.allocations,access_route_status=(
                    'INDOOR_SPATIAL_PROPOSAL' if spatial else 'INDOOR_LOGICAL_CANDIDATE')))
        for connection in layout.connections:
            relations.append(TopologyRelation(fw_uuid=key('indoor-feed',building+':'+connection.to_id),
                from_uuid=ids[connection.from_id],to_uuid=ids[connection.to_id],relation_type='ECHO_INDOOR_FEED',
                state='CANDIDATE',**props,connection_mode=rules.connection_mode,
                **feed_refs.get(connection.to_id,{}),
                connection_status='LOGICAL_RESEARCH_CANDIDATE',model_service_flow=connection.units,
                model_service_capacity=connection.capacity,physical_fibre_capacity=None,length_m=None,
                geometry_status='PROPOSED_2D' if spatial else 'UNCONFIRMED'))
    return objects, relations


def solution_key(plan, layout):
    return next(k for k,v in plan.layouts.items() if fingerprint(v) == fingerprint(layout))
