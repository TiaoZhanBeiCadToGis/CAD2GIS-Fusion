"""Bind building-local layouts to existing aggregate exterior service sites."""

from collections import defaultdict

from .indoor import plan_indoor
from .indoor_verify import verify_indoor


def project_indoor(rules, demands, links, facts, site_ids, service_unit):
    if rules.service_unit != service_unit:
        raise ValueError('ECHO_INDOOR_SERVICE_UNIT_MISMATCH')
    ids = {d['demand_id'] for d in demands}
    if not {str(k) for k in rules.observations} <= ids:
        raise ValueError('ECHO_INDOOR_OBSERVATION_TARGET_UNKNOWN')
    by_demand = defaultdict(set)
    for link in links:
        by_demand[link['demand_id']].add(link['site_id'])
    if any(len(by_demand[d]) != 1 for d in ids):
        raise ValueError('ECHO_INDOOR_ONE_ENTRY_PER_BUILDING_REQUIRED')
    entries = [next(iter(by_demand[d])) for d in sorted(ids)]
    if len(set(entries)) != len(ids) or set(entries) != set(site_ids):
        raise ValueError('ECHO_INDOOR_UNIQUE_BUILDING_ENTRY_REQUIRED')
    objects = {str(x.fw_uuid): x for x in facts}
    plans, specifications, gaps = {}, {}, set()
    for demand in demands:
        identity = demand['demand_id']; site = next(iter(by_demand[identity]))
        plan = plan_indoor(objects[identity], rules)
        if plan.total_units != demand['units'] or verify_indoor(plan, rules):
            raise ValueError('ECHO_INDOOR_VERIFICATION_FAILED')
        plans[site] = plan
        specifications[site] = [{'spec_id': key, 'capacity': layout.service_capacity, 'cost': layout.cost}
                                for key,layout in sorted(plan.layouts.items())]
        gaps.update(plan.missing_items)
    if sum(max(len(layout.boxes) for layout in p.layouts.values()) for p in plans.values()) > 2048:
        raise ValueError('ECHO_INDOOR_PROJECT_BOX_LIMIT')
    return plans, specifications, sorted(gaps)
