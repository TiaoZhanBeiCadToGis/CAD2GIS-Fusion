"""Reproject, independently verify and revalue actual choices on a common basis."""

import json

from shapely import line_merge
from shapely.geometry import mapping
from shapely.ops import unary_union

from cad2gis.scene.models import Geometry, fingerprint

from .indoor_layers import checked_layouts
from .network import line_length, metric_transform
from .oracle import verify_echo
from .projection import project_echo
from .strategy_models import StrategyCandidate, StrategyFamily, StrategyMetrics
from .strategy_profiles import make_strategy_family


def _corridor_semantics(rows):
    grouped = {}
    for key, geometry in rows:
        grouped.setdefault(key, []).append(geometry)
    return [
        {'capacity':key[0], 'resources':list(key[1]), 'mode':key[2],
         'geometry':json.loads(json.dumps(mapping(
             line_merge(unary_union(parts)).simplify(0).normalize())))}
        for key, parts in sorted(grouped.items())
    ]


def checked_candidate(package, family, candidate):
    family = StrategyFamily.model_validate(family.to_record())
    candidate = StrategyCandidate.model_validate(candidate.to_record())
    expected = make_strategy_family(family.base_policy, family.base_network, family.rules)
    if fingerprint(family) != fingerprint(expected) or candidate.family_digest != fingerprint(family):
        raise ValueError('ECHO_STRATEGY_FAMILY_CHANGED')
    profile = family.profiles[candidate.profile]
    current = project_echo(package, profile.policy, network=profile.network)
    if current.to_record() != candidate.projection.to_record():
        raise ValueError('ECHO_STRATEGY_CURRENT_PROJECTION_CHANGED')
    if verify_echo(current.problem, candidate.solution, controls=current.flow_controls).status != 'PASS':
        raise ValueError('ECHO_STRATEGY_ORACLE_REJECTED')
    return current, candidate


def strategy_metrics(package, family, candidate):
    from shapely.geometry import LineString

    projection, candidate = checked_candidate(package, family, candidate)
    baseline = project_echo(package, family.base_policy, network=family.base_network)
    layouts = checked_layouts(projection, candidate.solution)
    transform = metric_transform(projection.source_crs, family.base_policy.metric_crs)
    original_edges = {e.corridor_id:e for e in baseline.problem.corridors}
    original_branches = {s.spec_id:s for s in family.base_network.physical_access.branch_specifications}
    original_boxes = {s.spec_id:s for s in family.base_network.physical_access.indoor.specifications}
    common_score = 0.0; new_length = reused_length = peak = 0.0
    trunks = []; corridor_choices = []
    for identity, spec_id in candidate.solution.corridors.items():
        edge = original_edges[identity]; route = projection.routes[identity]
        spec = next(s for s in edge.specifications if s.spec_id == spec_id)
        common_score += edge.fixed_cost + spec.cost
        length = line_length(route.geometry, transform)
        if route.mode == 'REUSE':
            if edge.evidence_status != 'SOURCE_CONFIRMED' or not route.capacity_evidence_ref:
                raise ValueError('ECHO_STRATEGY_UNCONFIRMED_REUSE')
            reused_length += length
        else:
            new_length += length
        peak = max(peak, abs(candidate.solution.corridor_flows[identity]) / spec.capacity)
        curve = LineString([transform.transform(*xy) for xy in route.geometry.coordinates])
        corridor_choices.append(((spec.capacity,
            tuple(sorted(str(x) for x in route.source_feature_uuids)), route.mode), curve))
        if route.usage == 'TRUNK':
            trunks.append(curve)
    buildings = {}; assigned = capacity = pbos = bpes = 0
    for site, layout in layouts.items():
        plan = projection.indoor_plans[site]; config = []
        spatial = projection.indoor_spatial.get(site)
        positions = spatial.layouts[candidate.solution.devices[site]].nodes if spatial else {}
        for box in layout.boxes:
            specification = original_boxes[box.specification]
            common_score += specification.cost + family.base_network.physical_access.indoor.connection_cost
            assigned += sum(box.allocations.values()); capacity += box.capacity-box.reserve; pbos += 1
            config.append({'capacity':box.capacity, 'reserve':box.reserve, 'allocations':box.allocations,
                'coordinates':positions[box.box_id].coordinates if positions else None})
        buildings[str(plan.building_uuid)] = sorted(config, key=fingerprint)
    branches = {b.site_id:b for b in projection.flow_controls.branches}
    branch_config = []
    for site, spec_id in candidate.solution.devices.items():
        if site not in branches:
            continue
        spec = original_branches[spec_id]; common_score += spec.cost; bpes += 1
        branch_config.append([projection.network_node_keys[branches[site].node_id], spec.capacity])
    common_score += sum(l.cost for l in baseline.problem.links)
    trunk = line_merge(unary_union(trunks)).simplify(0).normalize() if trunks else None
    geometry = Geometry.model_validate(json.loads(json.dumps(mapping(trunk)))) if trunk else None
    semantic = fingerprint({'trunk':geometry.to_record() if geometry else None,
        'corridor_choices':_corridor_semantics(corridor_choices),
        'buildings':buildings, 'branches':sorted(branch_config)})
    return StrategyMetrics(profile=candidate.profile, semantic_digest=semantic, assigned_units=assigned,
        pbo_count=pbos, bpe_count=bpes, usable_service_capacity=capacity, model_spare_service_units=capacity-assigned,
        new_route_m=new_length, confirmed_reused_route_m=reused_length, peak_corridor_utilization=peak,
        common_research_score=common_score, preference_score=candidate.solution.total_cost,
        trunk_geometry=geometry, metric_crs=family.base_policy.metric_crs, building_configurations=buildings,
        missing_items=sorted(set(projection.problem.missing_items) | {
            'ACTUAL_CONSTRUCTION_COST_UNKNOWN','CROSSING_DIFFICULTY_UNKNOWN','REUSE_SURVEY_COVERAGE_UNKNOWN',
            'CAPACITY_IS_MODEL_SERVICE_UNITS_NOT_PHYSICAL_PORTS'}))
