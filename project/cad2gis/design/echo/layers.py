"""Map joint decisions to review-only objects and relations without fake stages."""

from uuid import UUID, uuid5

from cad2gis.scene.models import EngineeringObject, Geometry, TopologyRelation


def solution_layers(projection, solution, artifact_ref, project_uuid):
    problem = projection.problem
    namespace = uuid5(
        UUID(str(project_uuid)),
        "ECHO:" + str(artifact_ref) + ":" + solution.structure_digest,
    )

    def key(kind, identity):
        return uuid5(namespace, kind + ":" + identity)

    common = {
        "echo_artifact_ref": str(artifact_ref),
        "echo_structure_digest": solution.structure_digest,
        "algorithm": "ECHO_JOINT_FINITE_MODEL",
        "service_unit": problem.service_unit,
        "evidence_status": "RESEARCH_ASSUMPTION",
        "construction_grade": False,
    }
    objects, relations = [], []
    sites = {x.site_id: x for x in problem.sites}
    edges = {x.corridor_id: x for x in problem.corridors}
    nodes = {problem.root}
    for edge_id in solution.corridors:
        nodes.update((edges[edge_id].from_node, edges[edge_id].to_node))
    nodes.update(sites[x].node_id for x in solution.devices)
    node_ids = {problem.root: UUID(problem.root)}
    active_sites = {sites[x].node_id: x for x in solution.devices}
    for node in sorted(nodes - {problem.root}):
        site = active_sites.get(node)
        object_type = "BOITE" if site else "PTECH"
        identity = key("node", node)
        node_ids[node] = identity
        props = {**common, "source_position_uuid": node, "model_node_id": node}
        if site:
            spec = next(
                x
                for x in sites[site].specifications
                if x.spec_id == solution.devices[site]
            )
            props.update(
                model_site_id=site,
                specification=spec.spec_id,
                model_service_capacity=spec.capacity,
                device_role="RESEARCH_SERVICE_FACILITY",
            )
        objects.append(
            EngineeringObject(
                fw_uuid=identity,
                object_type=object_type,
                state="CANDIDATE",
                geometry=projection.points[node],
                properties=props,
            )
        )
    for edge_id, spec_id in sorted(solution.corridors.items()):
        edge = edges[edge_id]
        a, b = edge.from_node, edge.to_node
        geometry = Geometry(
            type="LineString",
            coordinates=[
                projection.points[a].coordinates,
                projection.points[b].coordinates,
            ],
        )
        spec = next(x for x in edge.specifications if x.spec_id == spec_id)
        route_uuid, cable_uuid = key("route", edge_id), key("cable", edge_id)
        props = {
            **common,
            "model_corridor_id": edge_id,
            "from_uuid": str(node_ids[a]),
            "to_uuid": str(node_ids[b]),
            "model_service_capacity": spec.capacity,
            "model_service_flow": solution.corridor_flows[edge_id],
            "specification": spec_id,
            "physical_fibre_capacity": None,
            "legal_use": None,
        }
        objects.append(
            EngineeringObject(
                fw_uuid=route_uuid,
                object_type="INFRASTRUCTURE",
                state="CANDIDATE",
                geometry=geometry,
                properties=props,
            )
        )
        objects.append(
            EngineeringObject(
                fw_uuid=cable_uuid,
                object_type="CABLE",
                state="CANDIDATE",
                geometry=geometry,
                properties={**props, "candidate_route_uuid": str(route_uuid)},
            )
        )
        relations.append(
            TopologyRelation(
                fw_uuid=key("edge", edge_id),
                from_uuid=node_ids[a],
                to_uuid=node_ids[b],
                relation_type="ECHO_SERVICE_FLOW",
                state="CANDIDATE",
                **common,
                cable_uuid=str(cable_uuid),
                route_uuid=str(route_uuid),
                requires_human_review=True,
            )
        )
    for demand, site in sorted(solution.assignments.items()):
        relations.append(
            TopologyRelation(
                fw_uuid=key("service", demand),
                from_uuid=node_ids[sites[site].node_id],
                to_uuid=UUID(demand),
                relation_type="SERVICE",
                state="CANDIDATE",
                **common,
                model_demand_id=demand,
                requires_human_review=True,
            )
        )
    return {
        "structure_digest": solution.structure_digest,
        "objects": [x.to_record() for x in objects],
        "topology": [x.to_record() for x in relations],
    }
