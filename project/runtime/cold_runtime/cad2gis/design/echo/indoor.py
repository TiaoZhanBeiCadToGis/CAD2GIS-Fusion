"""Bounded per-building layouts; geometry and actual floor assignments stay pending."""

from decimal import Decimal, InvalidOperation

from cad2gis.scene.models import fingerprint

from .indoor_models import INDOOR_PENDING, IndoorBuildingPlan, IndoorRules


def _finish(boxes, spec, allocation):
    if allocation:
        boxes.append({'box_id': f'pbo-{len(boxes)+1:03d}', 'specification': spec.spec_id,
            'capacity': spec.capacity, 'reserve': spec.reserve, 'allocations': dict(allocation)})


def plan_indoor(fact, rules):
    from .projection import _hidden, _units

    rules = IndoorRules.model_validate(rules.to_record())
    _hidden(fact.properties)
    if fact.object_type != 'IMB' or fact.state != 'FACT':
        raise ValueError('ECHO_INDOOR_PUBLIC_BUILDING_REQUIRED')
    total = _units(fact.properties.get('NB_LOC_TOT'))
    if total <= 0:
        raise ValueError('ECHO_INDOOR_POSITIVE_DEMAND_REQUIRED')
    if total > rules.riser_capacity:
        raise ValueError('ECHO_INDOOR_RISER_CAPACITY')
    gaps = list(INDOOR_PENDING)
    observation = rules.observations.get(fact.fw_uuid)
    evidence = rules.provenance_ref
    if observation:
        groups = [g.to_record() for g in observation.groups]
        if sum(g['units'] for g in groups) != total:
            raise ValueError('ECHO_INDOOR_GROUP_DEMAND_MISMATCH')
        basis = 'REGISTERED_OBSERVATION'
        evidence = observation.evidence_ref
        if not observation.confirmed:
            gaps.append('INDOOR_FLOOR_DISTRIBUTION_ASSUMED')
    else:
        value = fact.properties.get('NB_ETAGE')
        if value is None or str(value).strip() == '':
            count = 0
        else:
            try:
                number = Decimal(str(value))
            except InvalidOperation as exc:
                raise ValueError('ECHO_INDOOR_FLOOR_COUNT_INVALID') from exc
            if (isinstance(value, bool) or not number.is_finite()
                    or number != number.to_integral_value() or not 0 <= number <= 128):
                raise ValueError('ECHO_INDOOR_FLOOR_COUNT_INVALID')
            count = int(number)
        gaps.append('INDOOR_FLOOR_DISTRIBUTION_ASSUMED')
        if count:
            basis = 'RESEARCH_EQUAL_GROUPS'
            gaps.append('INDOOR_FLOOR_COUNT_INTERPRETATION_UNCONFIRMED')
            quotient, remainder = divmod(total, count)
            groups = [{'group_id': f'research-level-{i+1}', 'label': f'待确认楼层组 {i+1}',
                       'units': quotient + int(i < remainder)} for i in range(count)]
        else:
            basis = 'UNKNOWN_LEVEL'
            gaps.append('INDOOR_FLOOR_COUNT_UNKNOWN')
            groups = [{'group_id': 'UNKNOWN_LEVEL', 'label': '楼层未确认', 'units': total}]
    relaxed_span = basis == 'RESEARCH_EQUAL_GROUPS' and rules.synthetic_group_policy == 'CAPACITY_ONLY'
    if relaxed_span:
        gaps.append('INDOOR_SYNTHETIC_GROUP_SPAN_RELAXED_REVIEW_REQUIRED')
    layouts = {}
    for spec in sorted(rules.specifications, key=lambda x: x.spec_id):
        usable = spec.capacity - spec.reserve
        if total > usable * rules.max_pbos:
            continue
        boxes, allocation, load, first = [], {}, 0, 0

        for index, group in enumerate(groups):
            remaining = group['units']
            while remaining:
                if allocation and (load == usable or (not relaxed_span and index - first >= rules.max_group_span)):
                    _finish(boxes, spec, allocation); allocation, load = {}, 0
                if not allocation:
                    first = index
                amount = min(remaining, usable - load)
                allocation[group['group_id']] = allocation.get(group['group_id'], 0) + amount
                load += amount; remaining -= amount
        _finish(boxes, spec, allocation)
        if len(boxes) > rules.max_pbos:
            continue
        loads = [sum(b['allocations'].values()) for b in boxes]
        connections = [{'from_id': 'ENTRY' if rules.connection_mode == 'PARALLEL' or i == 0 else boxes[i-1]['box_id'],
            'to_id': b['box_id'], 'units': loads[i] if rules.connection_mode == 'PARALLEL' else sum(loads[i:]),
            'capacity': rules.riser_capacity} for i,b in enumerate(boxes)]
        layout = {'specification': spec.spec_id, 'boxes': boxes, 'connections': connections,
                  'service_capacity': usable * len(boxes),
                  'cost': len(boxes) * (float(spec.cost) + float(rules.connection_cost))}
        layouts['indoor:' + fingerprint(layout)] = layout
    if not layouts:
        raise ValueError('ECHO_INDOOR_NO_LAYOUT_WITHIN_LIMIT')
    return IndoorBuildingPlan(building_uuid=fact.fw_uuid, source_fact=fact.model_copy(deep=True),
        source_fact_digest=fingerprint(fact),
        rules_digest=fingerprint(rules), service_unit=rules.service_unit, total_units=total,
        groups=groups, group_basis=basis, group_evidence_ref=evidence, layouts=layouts,
        missing_items=sorted(gaps))
