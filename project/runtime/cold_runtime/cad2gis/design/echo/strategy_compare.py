"""Select engineering alternatives, not differently numbered near-optimal maps."""

from shapely.geometry import GeometryCollection, shape

from cad2gis.commands.v1_12 import EchoPreviewData
from cad2gis.scene.models import fingerprint

from .layers import solution_layers
from .projection import project_echo
from .strategy_metrics import strategy_metrics
from .strategy_models import StrategyCandidate, StrategyComparison

ORDER = ('ECONOMY', 'CONSTRUCTION', 'EXPANSION')


def route_difference(first, second, *, tolerance_m=0.05):
    a = shape(first.to_record()) if first else GeometryCollection()
    b = shape(second.to_record()) if second else GeometryCollection()
    changed = a.difference(b.buffer(tolerance_m)).length + b.difference(a.buffer(tolerance_m)).length
    denominator = a.union(b).length
    return {'changed_route_m':float(changed),
            'route_change_fraction':min(1.0, float(changed / denominator)) if denominator else 0.0}


def metric_difference(first, second, rules):
    if first.metric_crs != second.metric_crs or first.assigned_units != second.assigned_units:
        raise ValueError('ECHO_STRATEGY_METRIC_BASIS_CHANGED')
    if first.building_configurations.keys() != second.building_configurations.keys():
        raise ValueError('ECHO_STRATEGY_BUILDING_BASIS_CHANGED')
    changed = sum(first.building_configurations[k] != second.building_configurations[k]
                  for k in first.building_configurations)
    difference = route_difference(first.trunk_geometry, second.trunk_geometry,
                                  tolerance_m=rules.geometry_tolerance_m)
    difference.update(
        device_count_change=abs(first.pbo_count+first.bpe_count-second.pbo_count-second.bpe_count),
        spare_service_units_change=abs(first.model_spare_service_units-second.model_spare_service_units),
        changed_buildings=changed,
        changed_building_fraction=changed / max(1,len(first.building_configurations)),
        peak_utilization_change=abs(first.peak_corridor_utilization-second.peak_corridor_utilization),
        reused_route_m_change=abs(first.confirmed_reused_route_m-second.confirmed_reused_route_m))
    total_route = max(first.new_route_m+first.confirmed_reused_route_m,
                      second.new_route_m+second.confirmed_reused_route_m, 1e-9)
    difference['meaningful'] = (
        difference['route_change_fraction'] >= rules.route_change_fraction
        or difference['device_count_change'] >= rules.device_count_change
        or (difference['spare_service_units_change'] >= rules.headroom_change_fraction * first.assigned_units
            and difference['changed_building_fraction'] >= rules.building_change_fraction)
        or difference['peak_utilization_change'] >= rules.utilization_change
        or difference['reused_route_m_change'] / total_route >= rules.route_change_fraction)
    return difference


def _dominates(first, second):
    def vector(row):
        return [row.common_research_score, row.new_route_m, row.pbo_count+row.bpe_count,
                -row.model_spare_service_units, -row.confirmed_reused_route_m, row.peak_corridor_utilization]
    pairs = list(zip(vector(first), vector(second)))
    return all(a <= b+1e-8 for a,b in pairs) and any(a < b-1e-8 for a,b in pairs)


def compare_strategies(package, family, candidates, *, requested_count=3):
    if type(requested_count) is not int or not 1 <= requested_count <= 3:
        raise ValueError('ECHO_STRATEGY_REQUEST_COUNT')
    keys = [c.profile for c in candidates]
    if len(keys) != len(set(keys)) or not set(keys) <= set(ORDER):
        raise ValueError('ECHO_STRATEGY_PROFILE_SET')
    if 'ECONOMY' not in keys:
        raise ValueError('ECHO_STRATEGY_ECONOMY_REQUIRED')
    metrics = {c.profile:strategy_metrics(package,family,c) for c in candidates}
    rejected = {}; differences = {}
    for i, key in enumerate(ORDER):
        if key not in metrics:
            continue
        for other in ORDER[i+1:]:
            if other in metrics:
                differences[key+':'+other] = metric_difference(metrics[key],metrics[other],family.rules)
    eligible = []
    # Keep the least expensive representative if a time-limited baseline was
    # rediscovered more cheaply by another preference; aliases do not fill slots.
    for key in sorted(metrics, key=lambda k:(metrics[k].common_research_score, ORDER.index(k))):
        duplicate = next((k for k in eligible if metrics[k].semantic_digest == metrics[key].semantic_digest),None)
        if duplicate:
            rejected[key] = ['SEMANTIC_DUPLICATE:'+duplicate]
        elif metrics[key].common_research_score > metrics['ECONOMY'].common_research_score * (
                1+family.rules.max_score_increase)+1e-8:
            rejected[key] = ['COMMON_RESEARCH_BUDGET_EXCEEDED']
        else:
            eligible.append(key)
    dominated = {key:next((k for k in eligible if k != key and _dominates(metrics[k],metrics[key])),None)
                 for key in eligible}
    accepted = []
    for key in ORDER:
        if key not in eligible:
            continue
        if dominated[key]:
            rejected[key] = ['KNOWN_METRIC_DOMINATED:'+dominated[key]]
            continue
        similar = next((k for k in accepted if not metric_difference(metrics[k],metrics[key],family.rules)['meaningful']),None)
        if similar:
            rejected[key] = ['ENGINEERING_DIFFERENCE_BELOW_THRESHOLD:'+similar]
        elif len(accepted) >= requested_count:
            rejected[key] = ['OUTSIDE_REQUESTED_COUNT']
        else:
            accepted.append(key)
    baseline = project_echo(package,family.base_policy,network=family.base_network)
    missing = {'ACTUAL_CONSTRUCTION_COST_UNKNOWN','CROSSING_DIFFICULTY_UNKNOWN','REUSE_SURVEY_COVERAGE_UNKNOWN'}
    missing.update(item for row in metrics.values() for item in row.missing_items)
    missing.update('STRATEGY_SEARCH_LIMITED:'+row.profile for row in candidates
                   if row.solution.optimality_scope == 'TIME_LIMIT_INCUMBENT')
    missing.update('STRATEGY_PROFILE_NOT_PROVIDED:'+k for k in ORDER if k not in metrics)
    if len(accepted) < requested_count:
        missing.add('ENGINEERING_DIVERSITY_SHORTFALL')
    return StrategyComparison(source_digest=baseline.problem.source_digest, family_digest=fingerprint(family),
        status='COMPLETE' if len(accepted) == requested_count else 'SHORTFALL',requested_count=requested_count,
        accepted=accepted, metrics=metrics, rejected=rejected, differences=differences, missing_items=sorted(missing))


def candidate_from_preview(package, family, key, data):
    """Read an existing count=1 payload; G3 still authenticates its exact artifact."""
    data = EchoPreviewData.model_validate(data)
    profile = family.profiles[key]
    projection = project_echo(package,profile.policy,network=profile.network)
    expected_policy = fingerprint({'policy':profile.policy.to_record(),'network':profile.network.to_record()})
    if (data.policy_ref != profile.policy.policy_ref or data.policy_digest != expected_policy
            or data.portfolio.requested_count != 1 or len(data.portfolio.solutions) != 1
            or data.portfolio.problem_digest != fingerprint(projection.problem)):
        raise ValueError('ECHO_STRATEGY_PREVIEW_BINDING')
    solution = data.portfolio.solutions[0]
    layers = [solution_layers(projection,solution,data.artifact_ref,package.manifest.project_uuid)]
    if layers != [layer.to_record() for layer in data.layers]:
        raise ValueError('ECHO_STRATEGY_PREVIEW_LAYERS_CHANGED')
    row = StrategyCandidate(profile=key, family_digest=fingerprint(family), projection=projection, solution=solution,
        artifact_ref=data.artifact_ref, artifact_manifest_sha256=data.artifact_manifest_sha256)
    strategy_metrics(package,family,row)
    return row
