"""Fixed-geometry building support options with explicit research assumptions.

Roof proximity supplies context, never surveyed permission or a certified box
specification. No optical topology, source support, route or capacity is edited.
"""
from .design_metric_context import metric_crs
from collections import Counter, defaultdict
from copy import deepcopy
import math

from pyproj import CRS, Transformer
from shapely.geometry import shape
from shapely.ops import transform

from .boite_support_semantics import validate_boite_support_semantics
from .design_field_convergence import enrich_design_fields, validate_field_convergence
from ..scene.models import fingerprint


PRICES = {'CHAMBRE': 6000., 'IMMEUBLE': 150., 'ANCRAGE FACADE': 100.}
SOURCE_BASES = {'SURVEY_FACT', 'SOURCE_FACT', 'SOURCE_IDENTITY', 'SOURCE_REUSED',
                'SURVEY_SOURCE', 'REUSED_SOURCE', 'SOURCE_DRAWING_ATTRIBUTE'}


def _g(value):
    if isinstance(value, dict):
        value = value.get('geometry', value)
        return shape(value) if value is not None else None
    return value


def _props(row):
    return row.get('properties', row)


def propose_building_supports(package, surface, profile, near_m=1., *, source_original=None):
    """Return a detached proposal and decision audit, bounded to one metre.

    ``surface`` accepts the raw catalog or its ``access_evidence.__surface__``
    value. Original source identity can be supplied as ``source_original`` or
    ``profile.source_properties``. Underground new BPE mounting requires the
    explicit profile policy ``construction_support_policy`` with
    ``new_bpe_closed_housing_assumed=True`` (or ``closed_housing_boite_codes``).
    Source BOITE mounting fields are preserved. Unknown maintenance/access
    requirements retain their chambers; degree alone never demands a chamber.
    """
    if type(near_m) not in (int, float) or not math.isfinite(near_m) or not 0 < near_m <= 1.5:
        raise ValueError('CONSTRUCTION_SUPPORT_OFFSET')
    validate_field_convergence(package)
    raw = surface
    surface = raw.get('access_evidence', {}).get('__surface__', raw)
    metric = raw.get('metric_crs', surface.get('metric_crs',
                     package.get('physical_design', {}).get('metric_crs', metric_crs())))
    crs = CRS.from_user_input(metric)
    if not crs.is_projected or not crs.axis_info or abs(crs.axis_info[0].unit_conversion_factor - 1.) > 1e-9:
        raise ValueError('CONSTRUCTION_SUPPORT_METRIC_CRS')
    project = Transformer.from_crs(package['crs'], crs, always_xy=True).transform
    original = source_original or {}
    source_project = Transformer.from_crs(original.get('crs', package['crs']), crs, always_xy=True).transform
    source_index = {layer: {_props(r)['CODE']: r for r in rows}
                    for layer, rows in original.get('layers', {}).items()}
    evidence = {(e['layer'], e['code'], e['field']): e for e in package['field_evidence']}
    identities = {(r['layer'], r['code']): r for r in package['relationships'].get('model_codes', [])}

    def source(layer, code):
        return (code in source_index.get(layer, {}) or
                code in profile.get('source_properties', {}).get(layer, {}) or
                identities.get((layer, code), {}).get('identity_basis') in SOURCE_BASES or
                evidence.get((layer, code, 'TYPE'), {}).get('basis') in SOURCE_BASES)

    def generated(layer, row):
        code = row['properties']['CODE']
        event = evidence.get((layer, code, 'TYPE'), {})
        return (not source(layer, code) and
                (event.get('basis') in {'GENERATED_DESIGN', 'PROPOSED'}
                 or event.get('scope') == 'GENERATED_DESIGN'
                 or identities.get((layer, code), {}).get('identity_basis') in {'PROPOSED', 'TEMPLATE_DESIGN_SERIAL'}))

    points = defaultdict(list)
    for row in package['layers']['IMB']:
        code = row['properties']['CODE']
        points[code].append(transform(project, _g(row)))
        original_row = source_index.get('IMB', {}).get(code)
        if original_row is not None:
            if original_row.get('geometry') is not None:
                points[code].append(transform(source_project, _g(original_row)))
            pbo = source_index.get('BOITE', {}).get(_props(original_row).get('BPE_CODE'))
            if pbo is not None and pbo.get('geometry') is not None:
                points[code].append(transform(source_project, _g(pbo)))
    roof_rows = surface.get('roofs', [])
    roof_rows = roof_rows.items() if isinstance(roof_rows, dict) else enumerate(roof_rows)
    roofs = {}
    for key, value in roof_rows:
        geometry = _g(value)
        if geometry is None or geometry.is_empty or not geometry.is_valid or geometry.geom_type not in {'Polygon', 'MultiPolygon'}:
            raise ValueError('CONSTRUCTION_SUPPORT_ROOF')
        owners = sorted(code for code, values in points.items() if any(geometry.covers(p) for p in values))
        if owners:
            roofs[str(key)] = geometry, owners
    exclusions = [_g(surface[k]) for k in ('pavement', 'road_interpretation_surface')
                  if surface.get(k) is not None]
    sites = [transform(project, _g(r)) for r in package['layers']['SITE']]
    mounted = defaultdict(list)
    for row in package['layers']['BOITE']:
        mounted[row['properties'].get('CODE_PTC')].append(row)
    policy = profile.get('construction_support_policy', {})
    allowed_boxes = set(policy.get('closed_housing_boite_codes', []))
    required_access = set(policy.get('required_access_ptech_codes', []))
    required_access |= set(package.get('goal_network_adapter', {}).get('pulling_span_points', []))
    out = deepcopy(package)
    out.pop('field_convergence', None)
    out.pop('quality', None)
    out_index = {layer: {r['properties']['CODE']: r for r in rows} for layer, rows in out['layers'].items()}
    decisions, conversions, box_changes = [], [], []
    for row in package['layers']['PTECH']:
        props = row['properties']
        code = props['CODE']
        if props['TYPE'] != 'CHAMBRE':
            continue
        record = dict(ptech_code=code, prior_type='CHAMBRE')
        point = transform(project, _g(row))
        reasons = (str(props.get('COMMENT', '')) + ' ' + str(row.get('reasons', [])) +
                   ' ' + str(row.get('placement_justifications', [])))
        if source('PTECH', code):
            decision = 'RETAIN_SOURCE_SUPPORT'
        elif not generated('PTECH', row):
            decision = 'RETAIN_UNKNOWN_IDENTITY'
        elif any(point.distance(p) <= 1e-4 for p in sites):
            decision = 'RETAIN_SITE_SUPPORT'
        elif (code in required_access or 'PULLING_SPAN' in reasons or 'DECLARED_PULLING_ACCESS' in reasons or
              ('ROAD' in reasons and any(token in reasons for token in ('CROSS', 'ACCESS', 'INSPECT'))) or
              any(token in reasons for token in ('MAINTENANCE_REQUIRED', 'ACCESS_UNRESOLVED'))):
            decision = 'RETAIN_ACCESS_REQUIREMENT'
        elif any(point.distance(road) <= 1e-4 for road in exclusions):
            decision = 'RETAIN_PAVEMENT_OR_ROAD'
        else:
            distances = sorted((point.distance(g), key) for key, (g, _) in roofs.items())
            if not distances or distances[0][0] > near_m:
                decision = 'RETAIN_OUTSIDE_OWNED_BUILDING_CONTEXT'
            elif len(distances) > 1 and distances[1][0] - distances[0][0] <= .1:
                decision = 'RETAIN_AMBIGUOUS_OWNED_ROOF'
            else:
                distance, roof_id = distances[0]
                roof, owners = roofs[roof_id]
                inside = roof.covers(point)
                kind = 'IMMEUBLE' if inside else 'ANCRAGE FACADE'
                # Installation is an independent proposed box context, not a
                # mechanical copy from PTECH.TYPE and never a product fact.
                context = 'IMMEUBLE' if inside else 'ANCRAGE FACADE'
                box_updates, blocked = [], []
                for boite in mounted[code]:
                    bp = boite['properties']
                    if bp.get('MODE_POSE') not in {'CHAMBRE', 'SOUTERRAIN'}:
                        continue
                    assumed = (bp['CODE'] in allowed_boxes or
                               (bp.get('TYPE') == 'BPE' and policy.get('new_bpe_closed_housing_assumed') is True))
                    if not generated('BOITE', boite) or bp.get('STATUT') != 'EN PROJET' or not assumed:
                        blocked.append(bp['CODE'])
                    else:
                        box_updates.append(bp['CODE'])
                record.update(roof_id=roof_id, owner_imb_codes=owners,
                              distance_to_roof_m=distance, proposed_type=kind,
                              inside_interpreted_roof=inside,
                              ground_to_building_transition_feasible='ASSUMED',
                              specification_confirmed=False, permission_confirmed=False)
                if blocked:
                    decision = 'RETAIN_BOX_MOUNT_CONTEXT_UNRESOLVED'
                    record['blocked_boite_codes'] = blocked
                else:
                    decision = 'PROPOSE_BUILDING_SUPPORT'
                    target = out_index['PTECH'][code]['properties']
                    target.update(TYPE=kind, NATURE='AUTRE',
                                  COMMENT='PROPOSED_BUILDING_MOUNT;UNCONFIRMED')
                    conversions.append(code)
                    for boite_code in box_updates:
                        out_index['BOITE'][boite_code]['properties']['MODE_POSE'] = context
                        box_changes.append(dict(boite_code=boite_code, proposed_mount_context=context,
                                                ptech_code=code, closed_housing='RESEARCH_ASSUMPTION',
                                                specification_confirmed=False,
                                                installation_confirmed=False, permission_confirmed=False))
        record['decision'] = decision
        decisions.append(record)
    changed = {(layer, code, field) for layer in ('PTECH', 'BOITE')
               for code, row in out_index[layer].items()
               for field, value in row['properties'].items()
               if value != next(r for r in package['layers'][layer]
                                if r['properties']['CODE'] == code)['properties'][field]}
    digest = fingerprint(dict(package=package, surface=surface, profile=profile, source=original))
    for item in out['field_evidence']:
        key = item['layer'], item['code'], item['field']
        if key in changed:
            item.update(value=out_index[key[0]][key[1]]['properties'][key[2]], raw_value=item['value'],
                        basis='GENERATED_DESIGN', rule_id='PROPOSED_CONSTRUCTION_BUILDING_SUPPORT',
                        source_refs=['CONSTRUCTION_SUPPORT:' + digest], confidence=.45,
                        review_status='ASSUMED_SCENARIO_NOT_SURVEYED')
    counts = dict(Counter(r['properties']['TYPE'] for r in out['layers']['PTECH']))
    old_counts = Counter(r['properties']['TYPE'] for r in package['layers']['PTECH'])
    old_price = sum(PRICES[k] * n for k, n in old_counts.items())
    new_price = sum(PRICES[k] * n for k, n in counts.items())
    out.setdefault('physical_design', {}).update(counts=counts, permission_confirmed=False, construction_grade=False)
    out['physical_design'].setdefault('cost', {})['technical_points'] = new_price
    audit = dict(status='PROPOSED_BUILDING_CONTEXT_SCENARIO' if conversions else 'NO_ELIGIBLE_CHANGE',
                 converted_count=len(conversions), converted_ptech_codes=sorted(conversions),
                 decisions=decisions, owned_roof_count=len(roofs), box_mount_proposals=box_changes,
                 technical_points_saving_mad=old_price - new_price, near_m=float(near_m),
                 technical_points_before_mad=old_price, technical_points_after_mad=new_price,
                 counts_before=dict(old_counts), counts_after=counts,
                 near_tie_m=.1, geometry_moved=False, references_changed=False,
                 box_type_and_support_type_are_independent=True,
                 permission_confirmed=False, installation_confirmed=False,
                 specification_confirmed=False, construction_grade=False, global_optimum_claimed=False)
    out['construction_support_choices'] = deepcopy(audit)
    out = enrich_design_fields(out, profile)
    validate_field_convergence(out)
    audit['boite_support'] = validate_boite_support_semantics(out)
    for layer, rows in out['layers'].items():
        old = {r['properties']['CODE']: r for r in package['layers'][layer]}
        allowed = {'TYPE', 'NATURE', 'COMMENT'} if layer == 'PTECH' else {'MODE_POSE'} if layer == 'BOITE' else set()
        for row in rows:
            code = row['properties']['CODE']
            if row['geometry'] != old[code]['geometry'] or any(
                    value != old[code]['properties'][field] for field, value in row['properties'].items() if field not in allowed):
                raise ValueError('CONSTRUCTION_SUPPORT_FIXED_FACT_CHANGED:' + layer)
    return out, audit
