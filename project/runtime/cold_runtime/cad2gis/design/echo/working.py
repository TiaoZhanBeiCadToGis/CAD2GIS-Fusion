"""Verified optical proposals mapped to project-stable working identities."""

from uuid import UUID, uuid5

from cad2gis.commands.v1_13 import OpticalLayer
from cad2gis.scene.models import EngineeringObject, TopologyRelation, fingerprint

from .optical_layers import optical_layers


def working_layer(projection, baseline, problem, solution, project_uuid):
    raw = optical_layers(projection, baseline, problem, solution, "WORKING_SEMANTIC", project_uuid)
    namespace = uuid5(UUID(str(project_uuid)), "OPTICAL_WORKING:1")
    remap, identities = {}, {}

    def register(row, key):
        semantic = fingerprint(key)
        if semantic in identities or row["fw_uuid"] in remap:
            raise ValueError("OPTICAL_WORKING_IDENTITY_AMBIGUOUS")
        target = str(uuid5(namespace, semantic))
        identities[semantic] = target
        remap[row["fw_uuid"]] = target
        row["properties"]["optical_identity_key"] = semantic

    objects = raw["objects"]
    # Resolve point identities before the cables/carriers which reference them.
    for row in objects:
        p = row["properties"]
        if p.get("model_node_id"):
            register(row, ["node", p["model_node_id"]])
        elif p.get("indoor_box_id") or p.get("indoor_node_id"):
            register(row, ["indoor-node", p["source_building_uuid"],
                           p.get("indoor_box_id") or p["indoor_node_id"]])
    for kind in ["INFRASTRUCTURE", "CABLE"]:
        for row in objects:
            if row["object_type"] != kind:
                continue
            p = row["properties"]
            if p.get("model_corridor_id"):
                key = ["carrier", p["model_corridor_id"]]
            elif p.get("optical_arc_id"):
                key = ["cable", p["optical_arc_id"]]
            else:
                key = ["indoor", kind, p["source_building_uuid"],
                       remap.get(p["from_uuid"], p["from_uuid"]),
                       remap.get(p["to_uuid"], p["to_uuid"])]
            register(row, key)
    if len(remap) != len(objects):
        raise ValueError("OPTICAL_WORKING_UNMAPPED_OBJECT")
    for row in raw["topology"]:
        # Topology extras are flattened in EngineeringPackage records.
        row["properties"] = {}
        register(row, ["relation", row["relation_type"],
                       remap.get(row["from_uuid"], row["from_uuid"]),
                       remap.get(row["to_uuid"], row["to_uuid"])])
        row["optical_identity_key"] = row.pop("properties")["optical_identity_key"]

    references = {"fw_uuid", "from_uuid", "to_uuid", "cable_uuid", "route_uuid",
                  "candidate_route_uuid", "candidate_route_uuids"}

    def rewrite(value, field=None):
        if isinstance(value, dict):
            return {k: rewrite(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [rewrite(v, field) for v in value]
        return remap.get(value, value) if field in references and isinstance(value, str) else value

    for row in [*objects, *raw["topology"]]:
        props = row.get("properties", row)
        props["g3_transfer_ready"] = True
        props["installation_contract"] = "1.13"
        props["pending_items"] = [x for x in props["pending_items"] if x != "OPTICAL_G3_TRANSFER_NOT_ADAPTED"]
    return OpticalLayer(
        solution_digest=fingerprint(solution), identity_map=identities,
        objects=[EngineeringObject.model_validate(rewrite(o)) for o in objects],
        topology=[TopologyRelation.model_validate(rewrite(r)) for r in raw["topology"]],
    )
