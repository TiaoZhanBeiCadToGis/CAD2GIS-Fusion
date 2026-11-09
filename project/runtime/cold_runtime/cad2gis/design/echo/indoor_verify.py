"""Independent arithmetic/topology checks; never use the planner to validate itself."""

import math
from collections import Counter
from decimal import Decimal, InvalidOperation

from cad2gis.scene.models import fingerprint

from .indoor_models import INDOOR_PENDING, IndoorBuildingPlan, IndoorRules


def _source_assertions(plan, rules):
    from .projection import _hidden, _units

    errors = []
    fact = plan.source_fact
    if (fact.fw_uuid != plan.building_uuid or fact.state != 'FACT' or fact.object_type != 'IMB'
            or fingerprint(fact) != plan.source_fact_digest):
        errors.append('INDOOR_SOURCE_BINDING')
    try:
        _hidden(fact.properties)
        if _units(fact.properties.get('NB_LOC_TOT')) != plan.total_units:
            errors.append('INDOOR_SOURCE_DEMAND')
    except ValueError:
        errors.append('INDOOR_SOURCE_DEMAND')
    observation = rules.observations.get(plan.building_uuid)
    pending = set(INDOOR_PENDING)
    if observation:
        basis = 'REGISTERED_OBSERVATION'; evidence = observation.evidence_ref
        expected = [g.to_record() for g in observation.groups]
        if not observation.confirmed:
            pending.add('INDOOR_FLOOR_DISTRIBUTION_ASSUMED')
    else:
        raw = fact.properties.get('NB_ETAGE')
        try:
            count = Decimal(0) if raw is None or str(raw).strip() == '' else Decimal(str(raw))
            if (isinstance(raw, bool) or not count.is_finite() or count != count.to_integral_value()
                    or not 0 <= count <= 128):
                return [*errors, 'INDOOR_SOURCE_FLOOR_COUNT']
        except InvalidOperation:
            return [*errors, 'INDOOR_SOURCE_FLOOR_COUNT']
        count = int(count); evidence = rules.provenance_ref
        pending.add('INDOOR_FLOOR_DISTRIBUTION_ASSUMED')
        if count:
            basis = 'RESEARCH_EQUAL_GROUPS'
            pending.add('INDOOR_FLOOR_COUNT_INTERPRETATION_UNCONFIRMED')
            if rules.synthetic_group_policy == 'CAPACITY_ONLY':
                pending.add('INDOOR_SYNTHETIC_GROUP_SPAN_RELAXED_REVIEW_REQUIRED')
            expected = [{'group_id': f'research-level-{i+1}', 'label': f'待确认楼层组 {i+1}',
                         'units': plan.total_units // count + int(i < plan.total_units % count)}
                        for i in range(count)]
        else:
            basis = 'UNKNOWN_LEVEL'; pending.add('INDOOR_FLOOR_COUNT_UNKNOWN')
            expected = [{'group_id': 'UNKNOWN_LEVEL', 'label': '楼层未确认', 'units': plan.total_units}]
    if (plan.group_basis != basis or plan.group_evidence_ref != evidence
            or [g.to_record() for g in plan.groups] != expected):
        errors.append('INDOOR_GROUP_PROVENANCE')
    if set(plan.missing_items) != pending:
        errors.append('INDOOR_PENDING_ASSERTIONS')
    return errors


def verify_indoor(plan, rules):
    plan = IndoorBuildingPlan.model_validate(plan.to_record())
    rules = IndoorRules.model_validate(rules.to_record())
    errors = _source_assertions(plan, rules)
    if plan.rules_digest != fingerprint(rules) or plan.service_unit != rules.service_unit:
        errors.append('INDOOR_RULE_BINDING')
    groups = {g.group_id: g.units for g in plan.groups}
    if len(groups) != len(plan.groups) or sum(groups.values()) != plan.total_units:
        errors.append('INDOOR_GROUP_CONSERVATION')
    if plan.total_units > rules.riser_capacity:
        errors.append('INDOOR_RISER_CAPACITY')
    indices = {g.group_id: i for i,g in enumerate(plan.groups)}
    specifications = {s.spec_id: s for s in rules.specifications}
    for layout_id, layout in plan.layouts.items():
        if layout_id != 'indoor:' + fingerprint(layout):
            errors.append('INDOOR_LAYOUT_DIGEST')
        spec = specifications.get(layout.specification)
        if spec is None:
            errors.append('INDOOR_SPECIFICATION'); continue
        ids = [b.box_id for b in layout.boxes]
        if len(set(ids)) != len(ids) or 'ENTRY' in ids or len(ids) > rules.max_pbos:
            errors.append('INDOOR_BOX_IDENTITIES_OR_LIMIT')
        used = Counter(); loads = []
        for box in layout.boxes:
            if (box.specification != spec.spec_id or box.capacity != spec.capacity
                    or box.reserve != spec.reserve):
                errors.append('INDOOR_BOX_SPECIFICATION')
            allocations = box.allocations
            if not allocations or any(k not in groups or type(v) is not int or v <= 0 for k,v in allocations.items()):
                errors.append('INDOOR_ALLOCATION'); continue
            span = [indices[k] for k in allocations]
            synthetic_relaxation = (rules.synthetic_group_policy == 'CAPACITY_ONLY'
                                    and plan.group_basis == 'RESEARCH_EQUAL_GROUPS'
                                    and plan.building_uuid not in rules.observations)
            if not synthetic_relaxation and max(span)-min(span)+1 > rules.max_group_span:
                errors.append('INDOOR_GROUP_SPAN')
            used.update(allocations)
            load = sum(allocations.values()); loads.append(load)
            if load > spec.capacity - spec.reserve:
                errors.append('INDOOR_BOX_CAPACITY')
        if any(used[k] != v for k,v in groups.items()) or any(k not in groups for k in used):
            errors.append('INDOOR_DEMAND_CONSERVATION')
        if len(layout.connections) != len(ids) or len(loads) != len(ids):
            errors.append('INDOOR_CONNECTION_COVERAGE'); continue
        for i, connection in enumerate(layout.connections):
            upstream = 'ENTRY' if rules.connection_mode == 'PARALLEL' or i == 0 else ids[i-1]
            units = loads[i] if rules.connection_mode == 'PARALLEL' else sum(loads[i:])
            if (connection.from_id != upstream or connection.to_id != ids[i]
                    or connection.units != units or connection.capacity != rules.riser_capacity
                    or connection.units > connection.capacity):
                errors.append('INDOOR_CONNECTION_FLOW')
        if layout.service_capacity != len(ids) * (spec.capacity-spec.reserve):
            errors.append('INDOOR_AGGREGATE_CAPACITY')
        if not math.isclose(layout.cost,len(ids)*(float(spec.cost)+float(rules.connection_cost)),abs_tol=1e-8):
            errors.append('INDOOR_AGGREGATE_COST')
    return sorted(set(errors))
