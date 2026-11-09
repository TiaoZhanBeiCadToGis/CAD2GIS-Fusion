"""Explicit installation-specific INF pricing; legacy quotes remain replayable."""
import math
from shapely.ops import unary_union
from .full_service_geometry import canonical_line_union

def quote_infrastructure(rows,*,unit_prices=None):
    rows=list(rows)
    if unit_prices is None:
        metres=unary_union([g for _,g in rows]).length
        return dict(cost_mad=340*metres,physical_m=metres,by_mode={},basis='LEGACY_UNIFORM_340_ALL_INSTALLATIONS')
    if any(type(v) not in (float,int) or not math.isfinite(v) or v<=0 for v in unit_prices.values()):
        raise ValueError('INFRASTRUCTURE_PRICE_POLICY')
    modes=sorted({mode for mode,_ in rows})
    if set(modes)-set(unit_prices):raise ValueError('INFRASTRUCTURE_PRICE_MISSING_MODE:'+str(set(modes)-set(unit_prices)))
    by_mode={}
    for mode in modes:
        metres=canonical_line_union([g for m,g in rows if m==mode]).length
        by_mode[mode]=dict(unique_m=metres,unit_price_mad=unit_prices[mode],cost_mad=metres*unit_prices[mode])
    return dict(cost_mad=sum(v['cost_mad'] for v in by_mode.values()),physical_m=sum(v['unique_m'] for v in by_mode.values()),
        by_mode=by_mode,basis='UNIQUE_WITHIN_INSTALLATION_MODE;DISTINCT_LEVELS_SEPARATE')
