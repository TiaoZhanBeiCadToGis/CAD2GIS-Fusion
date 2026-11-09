"""Filter aggregate choices by registered indoor placement feasibility."""

from .indoor_spatial import plan_spatial
from .spatial_verify import verify_spatial


def project_spatial(package, policy, plans, rules, graph, node_ids, obstacles=()):
    spatial, specifications, gaps = {}, {}, set()
    for site, plan in sorted(plans.items()):
        approaches = []
        for edge in graph.edges:
            if edge.usage != 'BUILDING_LEAD' or site not in {node_ids[edge.from_node], node_ids[edge.to_node]}:
                continue
            curve = edge.geometry.model_copy(deep=True)
            if node_ids[edge.from_node] == site:
                curve.coordinates.reverse()
            approaches.append(curve)
        if len(approaches) > 1:
            raise ValueError('ECHO_SPATIAL_APPROACH_AMBIGUOUS')
        proposed = plan_spatial(package, policy, plan, rules, approaches[0] if approaches else None,
                                obstacles=obstacles)
        if verify_spatial(proposed, plan, rules):
            raise ValueError('ECHO_SPATIAL_VERIFICATION_FAILED')
        spatial[site] = proposed
        specifications[site] = [{'spec_id':k, 'capacity':plan.layouts[k].service_capacity,
                                'cost':plan.layouts[k].cost} for k in sorted(proposed.layouts)]
        gaps.update(proposed.missing_items)
    return spatial, specifications, sorted(gaps)
