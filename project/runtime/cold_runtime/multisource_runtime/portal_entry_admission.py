"""Pure admission of exact shared-boundary public routes and optional PBO leads.

No files, graph, surface polygons, fixed points or caller caches are mutated.
The caller still selects portals and audits the configured physical entry limit per group.
Engine entry/road predicates are injected so this module does not load a runtime.
"""
from entry_quota import maximum_shared_entries, portfolio_variant, entry_can_be_selected, physical_entry_counts, counted_entry
from shared_entry_policy import shared_entry_enabled
from copy import deepcopy
import math
import re

from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import substring, unary_union
from shapely.prepared import prep


def admit_source_portal(feature, policy, *, source_roofs, group_members,
                        buildings, graph_points, main_nodes, entry_line,
                        road_route_allowed, road,
                        host_fractions=(0.0, .25, .5, .75, 1.0),
                        max_public_lead_m=15.0, maximum_leads_per_end=4):
    """Return a legacy-compatible gate plus public leads and owned terminals.

    ``graph_points`` maps existing node names to Shapely Points. ``main_nodes``
    must be the existing fixed-site public component, never isolated islands.
    Every new non-public graph segment must remain a subset of ``core_geometry``.
    Entry options in terminal_hosts are additional candidates for that owner;
    their selection is not performed here. Only selected exact core lines may
    be unioned into the downstream allowed geometry (without buffering).
    """
    if road.get('verge_m') != 1.0:
        raise ValueError('ROAD_ONE_METRE_POLICY_REQUIRED')
    if not 0 < max_public_lead_m <= 15 or type(maximum_leads_per_end) is not int or maximum_leads_per_end < 1:
        raise ValueError('PUBLIC_LEAD_POLICY')
    fractions = sorted(set(float(v) for v in host_fractions))
    if not fractions or any(not math.isfinite(v) or not 0 <= v <= 1 for v in fractions):
        raise ValueError('CORE_HOST_FRACTIONS')
    attrs = feature.get('properties', {})
    identifier = str(attrs.get('id', attrs.get('CODE', '')))
    owners = list(attrs.get('owners', []))
    group = attrs.get('group_id')
    line = shape(feature['geometry'])
    core = shape(attrs.get('shared_wall_geometry', feature['geometry']))
    reasons = []
    gate = dict(id=identifier, group_id=group, owners=owners,
                coordinates=[list(xy) for xy in line.coords] if line.geom_type == 'LineString' else [],
                shared_wall_coordinates=[list(xy) for xy in core.coords] if core.geom_type == 'LineString' else [],
                core_geometry=mapping(core), length_m=line.length,
                source='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE',
                source_refs=deepcopy(attrs.get('source_refs', [])),
                physical_entry_id=str(attrs.get('physical_entry_id', identifier)),
                maximum_entries_per_group=maximum_shared_entries(policy),
                topology='PUBLIC_BACKBONE_WITH_OPTIONAL_OWNED_FIXED_TERMINALS',
                status='PROPOSED_NEW_DUCT_ENTRY',
                construction_permission_confirmed=False, field_verified=False,
                requires_review=True, registry_eligible=False, graph_usable=False,
                registry_rejection_reasons=reasons,
                public_end_leads=[], terminal_hosts=[],
                nodes=[f'portal:{identifier}:0', f'portal:{identifier}:1'])

    if not shared_entry_enabled(policy):
        reasons.append('SHARED_BOUNDARY_ENTRY_DISABLED')
    if attrs.get('authorization') != 'USER_CONFIRMED_SHARED_BOUNDARY_ENTRY':
        reasons.append('EXPLICIT_SHARED_ENTRY_AUTHORIZATION_REQUIRED')
    if attrs.get('geometry_role') != 'SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE':
        reasons.append('SOURCE_SHARED_CORE_ROLE_REQUIRED')
    if not identifier or line.geom_type != 'LineString' or core.geom_type != 'LineString' or line.is_empty or not line.is_valid or line.length < .3:
        reasons.append('VALID_SOURCE_CORE_LINE_REQUIRED')
    elif not line.equals(core):
        reasons.append('EXACT_SOURCE_CORE_GEOMETRY_REQUIRED')
    if len(owners) != 2 or len(set(owners)) != 2 or not set(owners) <= set(group_members.get(group, ())):
        reasons.append('CONFIRMED_GROUP_AND_TWO_OWNERS_REQUIRED')
    refs = attrs.get('source_refs', [])
    if not refs or any(not isinstance(ref, dict) or not ref.get('path') or not re.fullmatch(r'[0-9a-fA-F]{64}', ref.get('sha256', ref.get('analysis_sha256', ''))) for ref in refs):
        reasons.append('TRACEABLE_HASHED_SOURCE_REQUIRED')
    if not set(owners) <= set(source_roofs):
        reasons.append('COMPLETE_SOURCE_ROOF_BOUNDARIES_REQUIRED')
    elif core.geom_type == 'LineString' and any(core.difference(source_roofs[owner].boundary.buffer(.003)).length > .01 for owner in owners):
        reasons.append('CORE_NOT_ON_BOTH_SOURCE_BOUNDARIES')
    if not set(owners) <= set(policy['buildings']) or not set(owners) <= set(buildings):
        reasons.append('COMPLETE_FIXED_OWNER_FACTS_REQUIRED')
    if reasons:
        return gate

    # Erode each individual polygon before union: eroding an already united
    # terrace would incorrectly classify the user-authorized shared seam as roof.
    source_interiors = unary_union([g.buffer(-.002) for g in source_roofs.values()])
    research_interiors = unary_union([g.buffer(-.002) for g in policy['buildings'].values()])
    static_unknown = unary_union(policy['other_buildings'])
    if core.intersection(source_interiors).length > .005:
        reasons.append('CORE_INTERSECTS_SOURCE_BUILDING_INTERIOR')
    if core.intersection(research_interiors).length > .005:
        reasons.append('CORE_INTERSECTS_RESEARCH_BUILDING_INTERIOR')
    if core.intersection(static_unknown).length > .001:
        reasons.append('CORE_STATIC_OR_UNKNOWN_INTERSECTION')
    if not policy['scope'].buffer(.003).covers(core):
        reasons.append('SOURCE_CORE_OUTSIDE_RESEARCH_SCOPE')
    if not road_route_allowed(core, road):
        reasons.append('SOURCE_CORE_ROAD_POLICY_FAILURE')
    public = policy['public_allowed']
    if public.is_empty:
        gate['source_core_endpoint_public_gaps_m'] = [None, None]
        reasons.append('NO_ADMITTED_PUBLIC_MAIN_GRAPH_LEAD')
        return gate
    public_prepared = prep(public.buffer(.002))
    gate['source_core_endpoint_public_gaps_m'] = [Point(xy).distance(public) for xy in (core.coords[0], core.coords[-1])]
    if reasons:
        return gate

    for end, xy in enumerate((core.coords[0], core.coords[-1])):
        point = Point(xy)
        if point.distance(public) > .002:
            continue
        leads = []
        nearest = sorted((node not in main_nodes,point.distance(p),str(node),node) for node,p in graph_points.items() if point.distance(p)<=max_public_lead_m)
        for _,distance,__,node in nearest:
            if distance <= .01:
                continue  # legacy graph uses positive-length connector edges
            lead = LineString([point, graph_points[node]])
            if public_prepared.covers(lead) and lead.intersection(static_unknown).length <= .001 and road_route_allowed(lead, road):
                leads.append(dict(node=node, length_m=lead.length, geometry=mapping(lead),existing_main_anchor=node in main_nodes))
            if len(leads) >= maximum_leads_per_end:
                break
        if leads:
            gate['public_end_leads'].append(dict(end=end, node=gate['nodes'][end], coordinates=list(xy), graph_leads=leads))
    if not any(lead['existing_main_anchor'] for end in gate['public_end_leads'] for lead in end['graph_leads']):
        gate['public_end_leads']=[]
        reasons.append('NO_ADMITTED_PUBLIC_MAIN_GRAPH_LEAD')
        return gate

    public_exit=any(a['end']!=b['end'] and any(lead['existing_main_anchor'] for lead in a['graph_leads']) for a in gate['public_end_leads'] for b in gate['public_end_leads'])
    traverses_core=core.difference(public).length>.05
    gate['public_distribution_proof']=dict(main_anchor_verified=True,distinct_public_endpoints_connected=public_exit,uses_authorized_nonpublic_core=public_exit and traverses_core,courtyard_component_connected=public_exit and any(not lead['existing_main_anchor'] for end in gate['public_end_leads'] for lead in end['graph_leads']),owned_fixed_terminal_not_required_for_public_distribution=True)

    augmented = policy.copy()
    augmented['public_allowed'] = public.union(core)  # exact line only; no new polygon
    augmented['_prepared_allowed'] = prep(augmented['public_allowed'].buffer(.002))
    augmented['_entry_cache'] = {}
    augmented['fixed_entry_points'] = {
        code: [shape(slot['geometry']) for slot in facts.get('slots', [])]
        for code, facts in buildings.items()
    }
    available = {owner: unary_union([policy['buildings'][owner], public, core]).buffer(.002) for owner in owners}
    forbidden = {owner: unary_union([g.buffer(-.002) for code, g in policy['buildings'].items() if code != owner] + policy['other_buildings']) for owner in owners}
    for index, fraction in enumerate(fractions):
        point = core.interpolate(fraction, normalized=True)
        entries = []
        for owner in owners:
            slots = buildings[owner].get('slots', [])
            if not slots:
                continue
            target = shape(slots[0]['geometry'])
            private = entry_line(point, target, owner, augmented)
            if private is None or private.geom_type != 'LineString' or private.is_empty:
                continue
            if Point(private.coords[0]).distance(point) > .001 or Point(private.coords[-1]).distance(target) > .001:
                continue
            if private.difference(available[owner]).length > .005 or private.intersection(forbidden[owner]).length > .005:
                continue
            if private.intersection(static_unknown).length > .001:
                continue
            if private.intersection(road['_audit_core']).length > .01 or not road_route_allowed(private, road):
                continue
            entries.append(dict(owner=owner, geometry=mapping(private), length_m=private.length,
                                target_geometry=mapping(target), owned_roof_indices=deepcopy(buildings[owner].get('owned_roof_indices', []))))
        uses_core = any(substring(core, min(fraction, lead['end']) * core.length, max(fraction, lead['end']) * core.length).difference(public).length > .05 for lead in gate['public_end_leads'] if any(row['existing_main_anchor'] for row in lead['graph_leads']))
        node = gate['nodes'][int(fraction)] if fraction in (0.0, 1.0) else f'portal:{identifier}:host:{index}'
        if entries:
            gate['terminal_hosts'].append(dict(node=node, fraction=fraction, coordinates=list(point.coords[0]), entries=entries, uses_authorized_core=uses_core))
    if not any(host['uses_authorized_core'] for host in gate['terminal_hosts']) and not (public_exit and traverses_core):
        reasons.append('NO_OWNED_FIXED_TERMINAL_VIA_AUTHORIZED_CORE')
        return gate
    gate.update(registry_eligible=True, graph_usable=True)
    return gate
