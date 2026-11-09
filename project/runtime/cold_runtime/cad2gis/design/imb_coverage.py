"""Explicit IMB denominators; routed candidates are never as-built households."""


def audit_coverage(facts, assigned, *, rooted_buildings, indoor_valid):
    unknown=set(assigned)-set(facts)
    if unknown:raise ValueError('COVERAGE_UNKNOWN_IMB')
    rows={};routed=0;complete=0
    for b,fact in sorted(facts.items()):
        units=fact['units'];amount=assigned.get(b,0)
        if type(units) is not int or units<0 or type(amount) is not int or amount<0:raise ValueError('COVERAGE_UNITS')
        rooted=amount if b in rooted_buildings else 0
        routed+=min(rooted,units)
        full=rooted==units and units>0
        complete+=int(full)
        status=('ZERO_DEMAND' if units==0 else 'UNROUTED_PENDING' if rooted==0 else
                'ROUTED_CANDIDATE_INDOOR_PENDING' if full and indoor_valid.get(b,False) else 'PARTIAL_OR_INVALID_PENDING')
        rows[b]=dict(**fact,assigned_units=amount,rooted_units=rooted,indoor_constraints_valid=indoor_valid.get(b,False),status=status)
    return dict(total_buildings=len(facts),total_units=sum(f['units'] for f in facts.values()),routed_units=routed,
                fully_routed_buildings=complete,by_building=rows,confirmed_household_connectivity=False)
