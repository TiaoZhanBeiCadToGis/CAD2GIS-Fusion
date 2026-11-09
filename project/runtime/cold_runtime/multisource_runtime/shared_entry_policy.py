"""Frozen research option for public use of actual adjacent-building seams.

This does not admit a portal, invent a lead, authorize building interiors or
change private/fixed indoor geometry. Shared lines are cached per geometry.
"""
from copy import deepcopy
from functools import lru_cache
from shapely import from_wkb
from shapely.geometry import shape
from shapely.ops import unary_union
from shapely.strtree import STRtree

KEY = 'allow_shared_boundary_entry'
NUMERIC_LINE_EPSILON_M = .001


def _options(context):
    values = []
    if not isinstance(context, dict):
        return values
    if KEY in context:
        if type(context[KEY]) is not bool:
            raise ValueError('SHARED_ENTRY_OPTION_REQUIRES_BOOLEAN')
        values.append(context[KEY])
    for key in ('routing_policy', 'config', 'geometry', 'contract'):
        values.extend(_options(context.get(key)))
    return values


def shared_entry_enabled(record, *, project_id=None):
    values = _options(record)
    if values and len(set(values)) != 1:
        raise ValueError('CONFLICTING_SHARED_ENTRY_OPTIONS')
    project = str(project_id or record.get('project_id', record.get('project', 'Plan'))).upper()
    return values[0] if values else not project.startswith('EJA')


def validate_frozen_shared_entry_option(request, record, *, project_id=None):
    enabled = shared_entry_enabled(record, project_id=project_id)
    values = _options(request)
    if any(value != enabled for value in values):
        raise ValueError('SHARED_ENTRY_OPTION_DIFFERS_FROM_FROZEN_PREPARED')
    return enabled


@lru_cache(maxsize=32)
def _shared_lines(wkbs):
    geometries = [from_wkb(wkb) for wkb in wkbs]
    if not geometries:
        return unary_union([])
    index = STRtree(geometries)
    lines = []
    for i, geometry in enumerate(geometries):
        for j in index.query(geometry, predicate='intersects'):
            if j <= i:
                continue
            shared = geometry.boundary.intersection(geometries[j].boundary)
            if shared.length > NUMERIC_LINE_EPSILON_M:
                lines.append(shared)
    return unary_union(lines)


def shared_entry_constraints(record, *, project_id=None):
    enabled = shared_entry_enabled(record, project_id=project_id)
    rows = []
    for key in ('buildings', 'obstacles_static'):
        collection = record.get('layers', {}).get(key, [])
        rows.extend(collection.get('features', []) if isinstance(collection, dict) else collection)
    wkbs = tuple(sorted(shape(row['geometry']).normalize().wkb for row in rows)) if not enabled else ()
    return dict(allow_shared_boundary_entry=enabled, shared_lines=_shared_lines(wkbs),
                numeric_line_epsilon_m=NUMERIC_LINE_EPSILON_M)


def public_shared_entry_allowed(geometry, constraints):
    return (constraints['allow_shared_boundary_entry'] or
            geometry.intersection(constraints['shared_lines']).length <= NUMERIC_LINE_EPSILON_M)


def public_policy_allowed(geometry, policy):
    constraints = policy.get('_shared_entry_constraints')
    if constraints is None:
        rows = [dict(geometry=g.__geo_interface__) for g in policy.get('buildings', {}).values()]
        other = [dict(geometry=g.__geo_interface__) for g in policy.get('other_buildings', [])]
        constraints = shared_entry_constraints(dict(allow_shared_boundary_entry=shared_entry_enabled(policy),
            layers=dict(buildings=rows, obstacles_static=other)))
        policy['_shared_entry_constraints'] = constraints
    return public_shared_entry_allowed(geometry, constraints)


def apply_shared_entry_policy(record, *, project_id=None):
    """Freeze the option and archive disabled cores without changing any face."""
    out = deepcopy(record)
    enabled = shared_entry_enabled(out, project_id=project_id)
    out.setdefault('routing_policy', {})[KEY] = enabled
    rows = out.get('layers', {}).get('shared_boundary_corridors', [])
    count = len(rows.get('features', [])) if isinstance(rows, dict) else len(rows)
    if not enabled and count:
        out.setdefault('shared_entry_disabled_source_evidence', []).append(deepcopy(rows))
        out['layers']['shared_boundary_corridors'] = []
    out['shared_entry_policy'] = dict(allow_shared_boundary_entry=enabled,
        disabled_source_core_count=count if not enabled else 0,
        actual_building_shared_line_guard_required=not enabled,
        private_owned_entries_exempt=True, fixed_indoor_geometry_changed=False,
        enabling_option_is_not_fresh_portal_evidence=True)
    return out
