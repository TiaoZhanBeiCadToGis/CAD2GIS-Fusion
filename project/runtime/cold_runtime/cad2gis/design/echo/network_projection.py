"""Project reviewed corridors and dedicated access into the existing joint model."""

from collections import defaultdict
from uuid import uuid5

from cad2gis.scene.models import fingerprint

from .controls import FlowControls
from .indoor_projection import project_indoor
from .models import EchoProblem
from .network import (
    NetworkReview,
    ReviewedPath,
    compile_network,
    line_length,
    metric_transform,
)
from .spatial_projection import project_spatial


def project_network(package, policy, network, root, demands, zero, points, facts):
    from .projection import EchoProjection

    review = NetworkReview.model_validate(network.to_record())
    physical = review.physical_access
    if physical and physical.service_unit != policy.service_unit:
        raise ValueError('ECHO_LOCAL_SERVICE_UNIT_MISMATCH')
    if review.policy_ref != policy.policy_ref:
        raise ValueError("ECHO_NETWORK_POLICY_MISMATCH")
    if len(review.site_nodes) > policy.max_sites:
        raise ValueError("ECHO_NETWORK_SITE_LIMIT")
    graph = compile_network(package, review, metric_crs=policy.metric_crs)
    if graph.points[review.root_node].coordinates != points[root].coordinates:
        raise ValueError("ECHO_NETWORK_ROOT_ACCESS_REQUIRED")
    namespace = uuid5(package.manifest.scene_uuid, "ECHO_NETWORK:" + policy.policy_ref)
    node_ids = {key: root if key == review.root_node else str(uuid5(namespace, key))
                for key in graph.points}
    projected_points = {**points, **{node_ids[k]: p for k, p in graph.points.items()}}
    transform = metric_transform(package.manifest.project_crs, policy.metric_crs)
    routes, corridors = {}, []
    adjacency = defaultdict(set)
    incident_degree = defaultdict(int)
    for edge in graph.edges:
        if physical and edge.usage == 'BUILDING_LEAD' and edge.length_m > physical.max_lead_m:
            raise ValueError('ECHO_LOCAL_LEAD_LIMIT')
        refs = [review.review_ref, edge.topology_ref]
        if edge.source_uuid is not None:
            refs.append("SOURCE_FEATURE:" + str(edge.source_uuid))
        if edge.mode == "REUSE":
            if edge.capacity_unit != policy.service_unit:
                raise ValueError("ECHO_NETWORK_CAPACITY_UNIT_MISMATCH")
            refs.append(edge.capacity_evidence_ref)
            specs = [{"spec_id": "reviewed-reuse", "capacity": edge.capacity_units,
                          "cost": edge.length_m * edge.reuse_cost_per_m}]
            fixed = 0.0
        else:
            specs = [{**s.to_record(), "cost": s.cost * edge.length_m} for s in policy.corridor_specs]
            fixed = edge.length_m * policy.fixed_charge_per_m
        corridors.append({
            "corridor_id": edge.corridor_id, "from_node": node_ids[edge.from_node],
            "to_node": node_ids[edge.to_node], "fixed_cost": fixed, "specifications": specs,
            "evidence_refs": refs,
            "evidence_status": "SOURCE_CONFIRMED" if edge.mode == "REUSE" else "RESEARCH_ASSUMPTION",
        })
        adjacency[edge.from_node].add(edge.to_node)
        adjacency[edge.to_node].add(edge.from_node)
        incident_degree[edge.from_node] += 1
        incident_degree[edge.to_node] += 1
        routes[edge.corridor_id] = ReviewedPath(
            geometry=edge.geometry, mode=edge.mode, review_ref=review.review_ref,
            source_feature_uuids=[] if edge.source_uuid is None else [edge.source_uuid],
            evidence_refs=refs, capacity_units=edge.capacity_units,
            capacity_unit=edge.capacity_unit, capacity_evidence_ref=edge.capacity_evidence_ref,
            usage=edge.usage,
        )
    reachable, todo = {review.root_node}, [review.root_node]
    while todo:
        for other in adjacency[todo.pop()]:
            if other not in reachable:
                reachable.add(other)
                todo.append(other)
    demand_ids = {d["demand_id"] for d in demands}
    access_paths, links, seen, covered, reachable_demands = {}, [], set(), set(), set()
    for access in review.access:
        demand, site = str(access.demand_uuid), access.site_node
        if demand not in demand_ids or site not in review.site_nodes:
            raise ValueError("ECHO_NETWORK_ACCESS_TARGET_UNKNOWN")
        if not access.dedicated:
            raise ValueError("ECHO_NETWORK_DEDICATED_ACCESS_REQUIRED")
        pair = (demand, site)
        if pair in seen:
            raise ValueError("ECHO_NETWORK_DUPLICATE_ACCESS")
        seen.add(pair)
        geometry = access.geometry.model_copy(deep=True)
        length = line_length(geometry, transform)
        start, end = graph.points[site].coordinates, points[demand].coordinates
        if geometry.coordinates[0] == end and geometry.coordinates[-1] == start:
            geometry.coordinates.reverse()
        if geometry.coordinates[0] != start or geometry.coordinates[-1] != end:
            raise ValueError("ECHO_NETWORK_ACCESS_ENDPOINT_MISMATCH")
        if physical and (length > 1e-9 or start != end):
            raise ValueError('ECHO_LOCAL_TERMINAL_ASSOCIATION_REQUIRED')
        site_id = node_ids[site]
        refs = [review.review_ref, access.evidence_ref, "PUBLIC_FACT:" + demand]
        links.append({"demand_id": demand, "site_id": site_id,
                          "cost": length * policy.access_cost_per_m, "evidence_refs": refs})
        access_paths[fingerprint([demand, site_id])] = ReviewedPath(
            geometry=geometry, mode="DEDICATED_ACCESS", review_ref=review.review_ref,
            evidence_refs=refs,
        )
        covered.add(demand)
        if site in reachable:
            reachable_demands.add(demand)
    if covered != demand_ids:
        raise ValueError("ECHO_NETWORK_ACCESS_COVERAGE_REQUIRED")
    if reachable_demands != demand_ids:
        raise ValueError("ECHO_NETWORK_ACCESS_UNREACHABLE")
    missing = ["ENGINEERING_SPECIFICATIONS_UNCONFIRMED", "COST_IS_RESEARCH_SCORE",
               "PHYSICAL_FIBRE_AND_PORTS_NOT_ALLOCATED", "OPTIMUM_ONLY_WITHIN_REDUCED_MODEL",
               "FINITE_REVIEWED_NETWORK_SCOPE"]
    if physical:
        missing.extend(['BUILDING_ENTRANCE_UNCONFIRMED', 'VERTICAL_PBO_SPLIT_NOT_MODELED',
                        'OBSTACLE_DATA_INCOMPLETE'])
    else:
        missing.extend(['ACCESS_RESOURCE_CAPACITY_NOT_MODELED', 'ACCESS_ROUTE_UNVERIFIED'])
    if review.permission_status != "SOURCE_CONFIRMED":
        missing.append("LEGAL_CORRIDORS_UNVERIFIED")
    indoor = physical.indoor if physical else None
    indoor_plans, indoor_specs, indoor_spatial = {}, {}, {}
    if indoor:
        indoor_plans, indoor_specs, indoor_gaps = project_indoor(
            indoor, demands, links, facts, [node_ids[s] for s in review.site_nodes], policy.service_unit)
        missing.remove('VERTICAL_PBO_SPLIT_NOT_MODELED')
        missing.extend(indoor_gaps)
        if indoor.spatial_layout:
            indoor_spatial, indoor_specs, spatial_gaps = project_spatial(
                package, policy, indoor_plans, indoor, graph, node_ids, physical.extra_obstacles)
            missing.extend(spatial_gaps)
    problem = EchoProblem(
        problem_id="ECHO_NETWORK:" + str(package.manifest.project_uuid),
        source_digest=fingerprint({
            "facts": [x.to_record() for x in facts if x.object_type == "IMB" or str(x.fw_uuid) == root],
            "crs": package.manifest.project_crs, "policy": policy.to_record(), "review": review.to_record(),
            **({'indoor_spatial_inputs': {k:v.input_digest for k,v in indoor_spatial.items()}}
               if indoor_spatial else {}),
        }), policy_ref=policy.policy_ref, policy_version=policy.version,
        cost_unit=policy.cost_unit, service_unit=policy.service_unit,
        root=root, nodes=sorted(node_ids.values()), demands=demands,
        sites=[{"site_id": node_ids[s], "node_id": node_ids[s],
                    "specifications": indoor_specs.get(node_ids[s], [x.to_record() for x in (
                        physical.site_specifications if physical else policy.device_specs)]),
                    "evidence_refs": [review.review_ref, "NETWORK_NODE:" + s]}
               for s in sorted(review.site_nodes)],
        links=links, corridors=corridors, missing_items=missing,
    ).canonical()
    controls = None
    if physical:
        if any(incident_degree[s] >= 3 for s in review.site_nodes):
            raise ValueError('ECHO_LOCAL_BRANCH_AT_SERVICE_REQUIRES_ADAPTER')
        controls = FlowControls(source_digest=problem.source_digest, branches=[{
            'site_id': node_ids[node], 'node_id': node_ids[node],
            'specifications': [s.to_record() for s in physical.branch_specifications],
            'evidence_refs': [review.review_ref, physical.provenance_ref, 'NETWORK_NODE:' + node],
        } for node in sorted(adjacency) if incident_degree[node] >= 3
            and node not in {review.root_node, *review.site_nodes}])
    return EchoProjection(
        problem=problem, source_crs=package.manifest.project_crs, points=projected_points,
        zero_demand_ids=zero, network_digest=graph.review_digest,
        network_node_keys={node_ids[k]: k for k in graph.points}, routes=routes,
        access_paths=access_paths,
        flow_controls=controls, physical_access=bool(physical),
        indoor_rules=indoor, indoor_plans=indoor_plans, indoor_spatial=indoor_spatial,
    )
