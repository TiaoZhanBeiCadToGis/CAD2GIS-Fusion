"""Map proposed PBO positions, shared carrier sections and complete cable curves."""

from cad2gis.scene.models import EngineeringObject


def spatial_conflicts(projection, selected):
    from shapely.geometry import shape
    from shapely.ops import transform

    from .spatial_geometry import transforms

    areas = {}
    for site, layout in selected.items():
        spatial = projection.indoor_spatial.get(site)
        if spatial is None:
            continue
        from .indoor_layers import solution_key
        forward, _ = transforms(spatial.inputs)
        area = spatial.layouts[solution_key(projection.indoor_plans[site], layout)].area
        areas[site] = transform(forward.transform, shape(area.to_record()))
    conflicts = {site:[] for site in areas}
    for i, (site, area) in enumerate(sorted(areas.items())):
        for other, second in sorted(areas.items())[i+1:]:
            if area.intersection(second).area > 1e-6:
                conflicts[site].append(str(projection.indoor_plans[other].building_uuid))
                conflicts[other].append(str(projection.indoor_plans[site].building_uuid))
    return conflicts


def spatial_objects(spatial, layout_id, building, ids, key, props):
    layout = spatial.layouts[layout_id]
    objects = []
    for node, point in sorted(layout.nodes.items()):
        if node in ids:
            continue
        ids[node] = key('indoor-hub', building + ':' + node)
        objects.append(EngineeringObject(fw_uuid=ids[node], object_type='PTECH', state='CANDIDATE',
            geometry=point, properties={**props, 'device_role':'INDOOR_RISER_CANDIDATE',
                                        'indoor_node_id':node}))
    routes = {}
    for section in layout.carriers:
        identity = key('indoor-carrier', building + ':' + section.segment_id)
        routes[section.segment_id] = str(identity)
        objects.append(EngineeringObject(fw_uuid=identity, object_type='INFRASTRUCTURE', state='CANDIDATE',
            geometry=section.geometry, properties={**props, 'route_usage':'INDOOR_CARRIER_PROPOSAL',
                'from_uuid':str(ids[section.from_id]), 'to_uuid':str(ids[section.to_id]),
                'drawing_length_m':section.drawing_length_m, 'length_m':None,
                'model_service_capacity':props['model_riser_capacity'],
                'model_service_flow':section.service_units, 'physical_fibre_capacity':None}))
    feeds = {}
    for node, feed in sorted(layout.feeds.items()):
        identity = key('indoor-cable', building + ':' + node)
        refs = [routes[k] for k in feed.segments]
        feeds[node] = {'cable_uuid':str(identity), 'candidate_route_uuids':refs}
        objects.append(EngineeringObject(fw_uuid=identity, object_type='CABLE', state='CANDIDATE',
            geometry=feed.geometry, properties={**props, 'route_usage':'INDOOR_CABLE_PROPOSAL',
                'from_uuid':str(ids[feed.from_id]), 'to_uuid':str(ids[feed.to_id]),
                'candidate_route_uuids':refs, 'drawing_length_m':feed.drawing_length_m,
                'model_service_capacity':props['model_riser_capacity'],
                'length_m':None, 'physical_fibre_capacity':None, 'model_service_flow':feed.service_units}))
    return objects, feeds
