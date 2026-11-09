"""Lossless degree-two compression with explicit source/constraint boundaries."""

from collections import Counter
from itertools import pairwise

from cad2gis.scene.models import Geometry, fingerprint


def compress_lines(prepared, review, transform):
    from .network import CompiledNetwork, NetworkEdge, line_length

    positions, active = {}, []
    degree = Counter()
    retained = {review.root_node, *review.site_nodes}
    for line, geometry in prepared:
        for key, point in zip(line.node_keys, geometry.coordinates):
            if key in positions and positions[key] != point:
                raise ValueError("ECHO_NETWORK_NODE_POSITION_CONFLICT")
            positions[key] = point
        if not line.allowed or (line.mode == "REUSE" and line.capacity_units == 0):
            continue
        if any(a == b for a, b in zip(line.node_keys, line.node_keys[1:])):
            raise ValueError("ECHO_NETWORK_DEGENERATE_NODE")
        active.append((line, geometry))
        retained.update([line.node_keys[0], line.node_keys[-1]])
        for a, b in zip(line.node_keys, line.node_keys[1:]):
            degree[a] += 1
            degree[b] += 1
    if not retained <= positions.keys():
        raise ValueError("ECHO_NETWORK_UNKNOWN_ANCHOR")
    retained.update(k for k, count in degree.items() if count != 2)
    edges = []
    for line, geometry in active:
        # A closed ring still needs two distinct model nodes; parallel curved
        # corridors retain both alternatives without a forbidden self-edge.
        if line.node_keys[0] == line.node_keys[-1] and not any(
            k in retained for k in line.node_keys[1:-1]
        ):
            retained.add(line.node_keys[1])
        cuts = [i for i, k in enumerate(line.node_keys) if k in retained]
        for first, last in pairwise(cuts):
            a, b = line.node_keys[first], line.node_keys[last]
            if a == b:
                raise ValueError("ECHO_NETWORK_SELF_LOOP_REQUIRES_REVIEW")
            shape = Geometry(type="LineString", coordinates=geometry.coordinates[first:last + 1])
            edges.append(NetworkEdge(
                corridor_id=fingerprint([line.line_id, first, last]), line_id=line.line_id,
                from_node=a, to_node=b, geometry=shape, length_m=line_length(shape, transform),
                mode=line.mode, source_uuid=line.feature_uuid, capacity_units=line.capacity_units,
                capacity_unit=line.capacity_unit, capacity_evidence_ref=line.capacity_evidence_ref,
                reuse_cost_per_m=line.reuse_cost_per_m, topology_ref=line.topology_ref,
                usage=line.usage,
            ))
    used = {review.root_node, *review.site_nodes}
    used.update(k for e in edges for k in (e.from_node, e.to_node))
    if len(used) > 256 or len(edges) > 2048:
        raise ValueError("ECHO_NETWORK_MODEL_LIMIT")
    return CompiledNetwork(
        points={k: Geometry(type="Point", coordinates=positions[k]) for k in sorted(used)},
        edges=sorted(edges, key=lambda x: x.corridor_id), review_digest=fingerprint(review),
    )
