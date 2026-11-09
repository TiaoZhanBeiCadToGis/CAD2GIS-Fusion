"""Bounded, sequential replay of explicit 5m/8m chamber review pairs.

The generic optimizer sees only one nominated pair at a time. All decisions
are proposals; point proximity alone never creates a new well or optical box.
"""
from .design_metric_context import metric_crs,using_metric_crs
from collections import Counter
from copy import deepcopy
import math
import time
import types

from pyproj import Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform,unary_union

from .full_service_candidates import verify_and_quote,CABLE_PRICES
from .service_roles import verify_source_roles
from .shared_well_optimization import optimize_shared_wells, package_from_shared_wells
from . import shared_well_optimization as _shared
from .installation_pricing import quote_infrastructure


def _physical(package, quote):
    """Use the real identity ledger, never an assumed G58/G60 ID prefix."""
    models = {(r['layer'], r['code']): r['model_id']
              for r in package['relationships']['model_codes']}
    metric = package.get('physical_design', {}).get('metric_crs', metric_crs())
    project = Transformer.from_crs(package['crs'], metric, always_xy=True).transform
    sidecar=_shared.immutable_indoor_sidecar(package,metric)
    points = {}
    for row in package['layers']['PTECH']:
        props = row['properties']
        key = models['PTECH', props['CODE']]
        if key in points:
            raise ValueError('GOAL_WELL_DUPLICATE_POINT_MODEL')
        points[key] = dict(type=props['TYPE'], geometry=mapping(transform(project, shape(row['geometry']))))
    links = []
    for row in package['layers']['INFRASTRUCTURE']:
        if sidecar is not None and row['properties']['CODE']in sidecar['infrastructure']:continue
        props = row['properties']
        line = transform(project, shape(row['geometry']))
        links.append(dict(link_id=models['INFRASTRUCTURE', props['CODE']],
            from_id=models['PTECH', props['ORIGINE']], to_id=models['PTECH', props['EXTREMITE']],
            geometry=mapping(line), length_m=line.length,
            installation_mode=props['TYPE'],
            source_carriers=[dict(parent_code=props['CODE'])]))
    policy = package.get('physical_design', {}).get('policy', {})
    span = policy.get('max_span_m', policy.get('max_pull_span_m', 100.))
    if sidecar is not None:
        return dict(status='PASS',points=points,links=links,metric_crs=metric,
            policy=dict(max_span_m=span),counts=dict(Counter(r['type']for r in points.values())),
            civil_m=quote['civil_unique_m'],cost=deepcopy(package['physical_design']['cost']),
            optical_splices_created=False,fixed_indoor_sidecar=sidecar)
    return dict(status='PASS', points=points, links=links, metric_crs=metric,
        policy=dict(max_span_m=span), counts=dict(Counter(r['type'] for r in points.values())),
        civil_m=quote['civil_unique_m'], cost=deepcopy(package['physical_design']['cost']),
        optical_splices_created=False)


def _pairs(package, physical):
    codes = {r['model_id']: r['code'] for r in package['relationships']['model_codes'] if r['layer'] == 'PTECH'}
    chambers = sorted(k for k, r in physical['points'].items() if r['type'] == 'CHAMBRE')
    result = []
    for i, a in enumerate(chambers):
        for b in chambers[i + 1:]:
            distance = shape(physical['points'][a]['geometry']).distance(shape(physical['points'][b]['geometry']))
            if distance <= 8.:
                result.append(dict(model_ids=[a, b], ptech_codes=[codes[a], codes[b]],
                                   distance_m=distance, priority=distance <= 5.))
    return sorted(result, key=lambda r: (not r['priority'], r['distance_m'], r['ptech_codes']))


def _workers(package,profile):
    """Isolate legacy optimizer globals when using an explicit project catalogue."""
    catalogue=profile.get('price_catalog',{})
    policy=package.get('cost_policy',{})
    if not catalogue and not policy.get('infrastructure_unit_prices_mad'):
        if package.get('fixed_indoor_contract'):
            explicit=deepcopy(profile);explicit['price_catalog']=dict(cable=deepcopy(CABLE_PRICES),ptech=deepcopy(_shared.POINT_PRICES))
            return _workers(package,explicit)
        return optimize_shared_wells,package_from_shared_wells
    namespace=dict(_shared.__dict__)
    for key,value in list(namespace.items()):
        if isinstance(value,types.FunctionType)and value.__module__==_shared.__name__:
            cloned=types.FunctionType(value.__code__,namespace,value.__name__,value.__defaults__,value.__closure__)
            cloned.__kwdefaults__=deepcopy(value.__kwdefaults__)
            namespace[key]=cloned
    cable_prices={int(k):float(v)for k,v in catalogue.get('cable',CABLE_PRICES).items()}
    point_prices=deepcopy(policy.get('technical_point_unit_prices_mad',catalogue.get('ptech',_shared.POINT_PRICES)))
    unit_prices=policy.get('infrastructure_unit_prices_mad',catalogue.get('infrastructure'))
    namespace['PRICES']=cable_prices;namespace['POINT_PRICES']=point_prices
    def complete_quote(candidate,parent,routes,fixed_costs):
        meta=candidate['shared_well_optimization'];links={r['link_id']:r for r in candidate['links']}
        changed=set(meta['changed_links']);cable=0.;length=0.
        for route in routes.values():
            affected=any(meta['link_aliases'][key]is None or key in changed for key in route['keys'])
            measured=namespace['_route_line'](route,links,meta['point_aliases'],meta['link_aliases']).length if affected else route['old_length']
            length+=measured;cable+=measured*cable_prices[route['capacity']]
        ptech=sum(point_prices[row['type']]for row in candidate['points'].values())
        civil=unary_union([shape(row['geometry'])for row in candidate['links']]).length
        quoted=quote_infrastructure([(row.get('installation_mode','SOUTERRAIN'),shape(row['geometry']))
            for row in candidate['links']],unit_prices=unit_prices)
        if parent.get('fixed_indoor_sidecar')is not None:
            fixed=parent['fixed_indoor_sidecar']['links'];all_links=[*candidate['links'],*fixed]
            civil=unary_union([shape(row['geometry'])for row in all_links]).length
            quoted=quote_infrastructure([(row.get('installation_mode','SOUTERRAIN'),shape(row['geometry']))for row in all_links],unit_prices=unit_prices)
            candidate['civil_m']=civil
        components=dict(civil=quoted['cost_mad'],ptech=ptech,cable=cable,**fixed_costs)
        total=sum(components.values())
        candidate['cost'].update(civil_base=components['civil'],technical_points=ptech,chamber_amortization=0.)
        return dict(cost_components=components,total_cost=total,total_mad_ht=total,
            line_excluding_pm_mad_ht=total-components.get('pm',0.),
            cable_m=length,civil_m=civil,length_objective_m=length+civil,
            point_count=len(candidate['points']),chamber_count=sum(row['type']=='CHAMBRE'for row in candidate['points'].values()),
            currency=policy.get('currency',catalogue.get('currency','MAD')),
            cost_basis='SUM_COMPLETE_COST_COMPONENTS_NO_CONTINGENCY')
    namespace['_quote']=complete_quote
    return namespace['optimize_shared_wells'],namespace['package_from_shared_wells']


def _fixed_routes(package):
    """Lock supplied indoor and upstream transport routes, including carriers."""
    indoor={'COLONNE MONTANTE','IMMEUBLE','FACADE'}
    cables={r['properties']['CODE']:deepcopy(r)for r in package['layers']['CABLE']
        if r['properties'].get('MODE_POSE')in indoor or r['properties'].get('TYPE_CABLE')=='TRANSPORT'}
    paths=package['association_expectations']['cable_paths']
    carriers={code for cable in cables for code in paths.get(cable,[])}
    infrastructure={r['properties']['CODE']:deepcopy(r)for r in package['layers']['INFRASTRUCTURE']
        if r['properties']['CODE']in carriers or r['properties'].get('TYPE')in indoor}
    return dict(CABLE=cables,INFRASTRUCTURE=infrastructure)


def _preserve_fixed(proposed,parent,fixed_sites,fixed_pbos,fixed_imbs,fixed_routes,metric):
    if proposed['layers']['SITE']!=fixed_sites:raise ValueError('GOAL_WELL_FIXED_SITE_CHANGED')
    if proposed['layers']['IMB']!=fixed_imbs:raise ValueError('GOAL_WELL_FIXED_IMB_CHANGED')
    pbos={r['properties']['CODE']:r for r in proposed['layers']['BOITE']if r['properties']['TYPE']=='PBO'}
    if pbos!=fixed_pbos:raise ValueError('GOAL_WELL_FIXED_PBO_CHANGED')
    project=Transformer.from_crs(parent['crs'],metric,always_xy=True).transform
    restored=set()
    for layer,locked in fixed_routes.items():
        actual={r['properties']['CODE']:r for r in proposed['layers'][layer]}
        for code,before in locked.items():
            after=actual.get(code)
            if after is None:raise ValueError('GOAL_WELL_FIXED_SOURCE_ROUTE_REMOVED:'+layer+':'+code)
            for field,value in before['properties'].items():
                other=after['properties'].get(field)
                if field=='LONGUEUR'and isinstance(value,(int,float))and isinstance(other,(int,float))and abs(value-other)<=.001:continue
                if value!=other:raise ValueError('GOAL_WELL_FIXED_SOURCE_ROUTE_CHANGED:'+layer+':'+code+':'+field)
            a,b=transform(project,shape(before['geometry'])),transform(project,shape(after['geometry']))
            if a.hausdorff_distance(b)>.0001 or abs(a.length-b.length)>.001:
                raise ValueError('GOAL_WELL_FIXED_SOURCE_ROUTE_CHANGED:'+layer+':'+code+':geometry')
            # Export reprojection noise is not a new source observation. Keep
            # exact source geometry, values and their original field evidence.
            after.clear();after.update(deepcopy(before));restored.add((layer,code))
    expected=parent['association_expectations']['cable_paths']
    if any(proposed['association_expectations']['cable_paths'].get(code)!=expected.get(code)for code in fixed_routes['CABLE']):
        raise ValueError('GOAL_WELL_FIXED_SOURCE_CARRIER_PATH_CHANGED')
    old_evidence=[deepcopy(row)for row in parent['field_evidence']if(row['layer'],row['code'])in restored]
    proposed['field_evidence']=[row for row in proposed['field_evidence']if(row['layer'],row['code'])not in restored]+old_evidence


def review_goal_wells(package, mode, raw, profile, seconds=90., maxpairs=30, on_progress=None,candidate_validator=None):
    metric=package.get('physical_design',{}).get('metric_crs',profile.get('metric_crs',metric_crs()))
    with using_metric_crs(metric):
        return _review_goal_wells(package,mode,raw,profile,seconds,maxpairs,on_progress,candidate_validator)


def _review_goal_wells(package, mode, raw, profile, seconds=90., maxpairs=30, on_progress=None,candidate_validator=None):
    """Return a package copy plus accepted/rejected/bounded pair ledger.

    Every accepted transaction replays quotation and formal service roles and
    preserves complete SITE/PBO rows. Pairs and IDs are rebuilt after acceptance.
    ``seconds`` is checked between candidates and inside generic enumeration /
    straightening; an individual geometry operation is not forcibly interrupted.
    No solver or source file is run, edited or read by this function.
    """
    if mode not in {'COST', 'LENGTH'}:
        raise ValueError('GOAL_WELL_MODE')
    if type(maxpairs) is not int or maxpairs < 0:
        raise ValueError('GOAL_WELL_PAIR_BUDGET')
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('GOAL_WELL_TIME_BUDGET')
    if candidate_validator is not None and not callable(candidate_validator):raise ValueError('GOAL_WELL_CANDIDATE_VALIDATOR')
    started = time.monotonic()
    deadline = started + seconds
    surface = raw.get('access_evidence', {}).get('__surface__', raw)
    current = deepcopy(package)
    quote = verify_and_quote(current)
    before = deepcopy(quote)
    roles = verify_source_roles(current)
    if roles['errors']:
        raise ValueError('GOAL_WELL_PARENT_SERVICE_ROLES')
    fixed_sites = deepcopy(current['layers']['SITE'])
    fixed_imbs=deepcopy(current['layers']['IMB']);fixed_routes=_fixed_routes(current)
    fixed_pbos = {r['properties']['CODE']: deepcopy(r) for r in current['layers']['BOITE']
                  if r['properties']['TYPE'] == 'PBO'}
    physical = _physical(current, quote)
    optimizer,exporter=_workers(current,profile)
    initial = _pairs(current, physical)
    ledger, seen, attempts, accepted, cycle = [], set(), 0, 0, 0

    def notify(event, **details):
        if on_progress is not None:
            on_progress(dict(event=event, elapsed_seconds=time.monotonic() - started,
                             accepted_count=accepted, attempted_pairs=attempts, **details))

    def objective(q, p):
        point_count = len(p['layers']['PTECH'])
        return ((sum(q['cost_components'].values()), q['length_objective_m'], point_count) if mode == 'COST'
                else (q['length_objective_m'], point_count))

    notify('STARTED', pair_count=len(initial), mode=mode)
    while attempts < maxpairs and time.monotonic() < deadline:
        available = [r for r in _pairs(current, physical) if tuple(r['model_ids']) not in seen]
        if not available:
            break
        pair = available[0]
        seen.add(tuple(pair['model_ids']))
        record = dict(pair, cycle=cycle)
        attempts += 1
        notify('PAIR_STARTED', ptech_codes=pair['ptech_codes'])
        try:
            candidate, optimization = optimizer(physical, current,
                roofs=surface['roofs'], pavement=surface.get('pavement'), mode=mode,
                fixed_costs={k: quote['cost_components'][k] for k in ('boxes', 'pm')},
                review_groups=[pair['model_ids']], max_enumerations=16, straighten=True,
                deadline_at=deadline)
            record['enumerated_candidates'] = optimization['evaluated_candidates']
            record['enumeration_exhausted'] = optimization['enumeration_exhausted']
            record['optimizer_rejections'] = optimization['rejected_candidates']
            record['optimizer_quote']=deepcopy(optimization['selected_quote'])
            if not candidate['shared_well_optimization']['clusters']:
                record.update(status='REJECTED' if optimization['enumeration_exhausted'] else 'BOUNDED',
                              reason='NO_NONWORSE_FEASIBLE_MERGE' if optimization['enumeration_exhausted'] else 'ENUMERATION_BUDGET')
            else:
                proposed, export = exporter(current, physical, candidate, profile)
                _preserve_fixed(proposed,current,fixed_sites,fixed_pbos,fixed_imbs,fixed_routes,physical['metric_crs'])
                candidate_roles = verify_source_roles(proposed)
                if candidate_roles['errors']:
                    raise ValueError('GOAL_WELL_SERVICE_ROLES_CHANGED')
                candidate_quote = verify_and_quote(proposed)
                if objective(candidate_quote, proposed) >= objective(quote, current):
                    record.update(status='REJECTED', reason='NO_STRICT_OBJECTIVE_GAIN')
                else:
                    if candidate_validator is not None:
                        validation=candidate_validator(proposed)
                        record['candidate_validation']=deepcopy(validation)
                        if not(validation is None or validation is True or isinstance(validation,dict)and validation.get('status')=='PASS'):
                            raise ValueError('GOAL_WELL_CANDIDATE_VALIDATOR_REJECTED:'+str(validation))
                        _preserve_fixed(proposed,current,fixed_sites,fixed_pbos,fixed_imbs,fixed_routes,physical['metric_crs'])
                        candidate_quote=verify_and_quote(proposed)
                        if objective(candidate_quote,proposed)>=objective(quote,current):
                            raise ValueError('GOAL_WELL_NO_OBJECTIVE_GAIN_AFTER_VALIDATION')
                        candidate_roles=verify_source_roles(proposed)
                        if candidate_roles['errors']:raise ValueError('GOAL_WELL_SERVICE_ROLES_CHANGED')
                    # Finish every operation that can reject the proposal before
                    # changing the current transaction or its physical ledger.
                    candidate_physical=_physical(proposed,candidate_quote)
                    record.update(status='ACCEPTED', objective_before=list(objective(quote, current)),
                                  objective_after=list(objective(candidate_quote, proposed)),
                                  retired_ptech_codes=export['retired_point_codes'],
                                  export=export, service_roles=candidate_roles)
                    current, quote, physical = proposed, candidate_quote, candidate_physical
                    current['full_service_contract']['verified_quote'] = deepcopy(quote)
                    accepted += 1
                    cycle += 1
                    seen.clear()
        except TimeoutError as error:
            record.update(status='BOUNDED', reason=str(error))
        except Exception as error:
            record.update(status='REJECTED', reason=str(error),error_type=type(error).__name__)
        ledger.append(record)
        notify('PAIR_FINISHED', ptech_codes=pair['ptech_codes'], status=record['status'])
    current_pairs = _pairs(current, physical)
    for pair in current_pairs:
        if tuple(pair['model_ids']) not in seen:
            ledger.append(dict(pair, cycle=cycle, status='BOUNDED',
                               reason='TIME_BUDGET' if time.monotonic() >= deadline else 'PAIR_BUDGET'))
    covered = {tuple(r['model_ids']) for r in ledger}
    retired_status='NOT_APPLICABLE_RETIRED'if candidate_validator is not None else 'REJECTED'
    for pair in initial:
        if tuple(pair['model_ids']) not in covered:
            ledger.append(dict(pair, cycle=cycle, status=retired_status,resolved=True,reason='RETIRED_OR_REDIRECTED_AFTER_ACCEPTANCE'))
    current_ids={tuple(pair['model_ids'])for pair in current_pairs}
    for row in ledger:
        if row['status']=='BOUNDED'and tuple(row['model_ids'])not in current_ids:
            row.update(status=retired_status,resolved=True,resolved_reason='PAIR_RETIRED_AFTER_ACCEPTANCE')
    latest={tuple(row['model_ids']):row for row in ledger}
    pending=[row for key,row in latest.items()if row['status']=='BOUNDED'or
        key in current_ids and row.get('enumeration_exhausted')is False]
    # Refresh after the final transaction, including the zero-review path.
    quote = verify_and_quote(current)
    current['full_service_contract']['verified_quote'] = deepcopy(quote)
    audit = dict(status='PASS'if not pending else 'PASS_WITH_PENDING_REVIEW',safety_status='PASS',metric_crs=physical['metric_crs'],
                 review_complete=not pending,pending_pair_count=len(pending),pending_pairs=deepcopy(pending),
                 pending_reason_counts=dict(Counter(row.get('reason','ENUMERATION_BUDGET')for row in pending)),
                 currency=current.get('cost_policy',{}).get('currency',profile.get('price_catalog',{}).get('currency','MAD')),
                 cost_objective_basis='SUM_COMPLETE_COST_COMPONENTS_NO_CONTINGENCY',
                 mode=mode, accepted_count=accepted, attempted_pairs=attempts,
                 pairs=ledger, initial_pair_count=len(initial), remaining_pair_count=len(current_pairs),
                 maxpairs=maxpairs, seconds=float(seconds), elapsed_seconds=time.monotonic() - started,
                 baseline_quote=before, selected_quote=quote, fixed_sites_and_pbos_preserved=True,
                 fixed_imbs_preserved=True,fixed_indoor_and_transport_preserved=True,
                 source_roles=verify_source_roles(current), installation_confirmed=False,
                 permission_confirmed=False, global_optimum_claimed=False)
    current['goal_well_review'] = deepcopy(audit)
    if physical.get('fixed_indoor_sidecar')is not None:
        audit['fixed_indoor_sidecar']=dict(cable_count=len(physical['fixed_indoor_sidecar']['cables']),
            carrier_count=len(physical['fixed_indoor_sidecar']['infrastructure']),all_real_ptech_in_review_scope=True,
            fixed_source_geometry_and_ordered_associations_preserved=True,complete_cable_and_mode_civil_price_included=True,
            invented_technical_points=0)
        current['goal_well_review']=deepcopy(audit)
    notify('FINISHED', remaining_pair_count=len(current_pairs))
    return current, audit
