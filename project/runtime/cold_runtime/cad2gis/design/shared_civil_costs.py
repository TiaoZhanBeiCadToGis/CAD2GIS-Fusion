"""Unit-normalized midpoint averages, one equal vote per independent supplier."""
import math
from collections import defaultdict
from statistics import mean


def average_quotes(quotes):
    if not quotes:
        raise ValueError('QUOTE_EMPTY')
    fields = ('currency', 'unit', 'specification', 'scope', 'tax')
    signature = tuple(quotes[0][f] for f in fields)
    vendors, lows, highs = defaultdict(list), [], []
    for q in quotes:
        if tuple(q[f] for f in fields) != signature:
            raise ValueError('QUOTE_INCOMPATIBLE_GROUP')
        low, high, quantity = q['low'], q['high'], q['quantity']
        if (any(not math.isfinite(v) for v in [low, high, quantity])
                or low < 0 or high < low or quantity <= 0):
            raise ValueError('QUOTE_INVALID_RANGE_OR_QUANTITY')
        vendors[q['vendor']].append((low+high)/2/quantity)
        lows.append(low/quantity); highs.append(high/quantity)
    return {'mean': mean(mean(v) for v in vendors.values()), 'low': min(lows), 'high': max(highs),
            'vendors': len(vendors), 'quotes': len(quotes), **dict(zip(fields, signature)),
            'method': 'RANGE_MIDPOINT_NORMALIZED_THEN_EQUAL_VENDOR_MEAN'}
