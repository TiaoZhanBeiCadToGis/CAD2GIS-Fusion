"""Freeze incomplete observed upstream assets outside the verified design graph.

The explicit pending-context policy changes delivery scope, never observations,
carrier relationships, routing permission, or the strict candidate verifier.
"""
from copy import deepcopy
import hashlib
import json

from pyproj import CRS,Transformer
from shapely.geometry import shape
from shapely.ops import transform

LAYERS=('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO')
STRICT='STRICT_VERIFIED'
PENDING='PRESERVE_PENDING_CONTEXT'
PENDING_SCOPE='PM_TO_IMB_WITH_SOURCE_UPSTREAM_PENDING'
STRICT_SCOPE='FULL_NETWORK_STRICT'
INDOOR={'COLONNE MONTANTE','IMMEUBLE','FACADE'}


def context_sha256(value):
    payload=json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(payload.encode('utf8')).hexdigest()


def source_upstream_policy(value=STRICT):
    if value not in (STRICT,PENDING):raise ValueError('SOURCE_UPSTREAM_POLICY_INVALID')
    return value


def _props(row):return row.get('properties',row)


def build_source_context(original,metric_crs,policy=STRICT,*,active_pbo_codes=()):
    """Return complete original facts plus their explicit upstream closure.

    Every quantity is a separate derived observation. Original ``LONGUEUR``
    and falsy attribute values stay untouched, including in background rows.
    No spatial proximity is used to find a carrier or missing endpoint.
    """
    policy=source_upstream_policy(policy);metric=CRS.from_user_input(metric_crs)
    if not metric.is_projected or len(metric.axis_info)<2 or any(abs(a.unit_conversion_factor-1.)>1e-9 for a in metric.axis_info[:2]):
        raise ValueError('SOURCE_CONTEXT_PROJECTED_METRES_REQUIRED')
    project=Transformer.from_crs(original['crs'],metric,always_xy=True).transform
    index={layer:{_props(row)['CODE']:row for row in original['layers'][layer]}for layer in LAYERS}
    source_pbos={code for code,row in index['BOITE'].items()if _props(row).get('TYPE')=='PBO'}
    if active_pbo_codes and set(active_pbo_codes)!=source_pbos:raise ValueError('SOURCE_CONTEXT_ACTIVE_PBO_COVERAGE')
    active_pbo_codes=source_pbos
    selected={layer:set()for layer in LAYERS};issues=[]
    cables=[row for row in original['layers']['CABLE']if _props(row).get('TYPE_CABLE')=='TRANSPORT']
    links=original.get('relationships',{}).get('cable_infrastructure',[])
    for row in cables:
        p=_props(row);code=p['CODE'];selected['CABLE'].add(code)
        carriers=[link.get('infrastructure_code')for link in links if link.get('cable_code')==code]
        if not carriers and p.get('CODE_INFRA'):carriers=[p['CODE_INFRA']]
        if policy==PENDING:
            issues.append(dict(code='SOURCE_UPSTREAM_CARRIER_CONTINUITY_NOT_VERIFIED',source_code=code,
                explicit_carrier_codes=deepcopy(carriers),status='PENDING_SOURCE_REVIEW'))
        if not carriers:issues.append(dict(code='SOURCE_UPSTREAM_MISSING_EXPLICIT_CARRIER',source_code=code))
        for carrier in carriers:
            if carrier not in index['INFRASTRUCTURE']:
                issues.append(dict(code='SOURCE_UPSTREAM_MISSING_EXPLICIT_CARRIER',source_code=code,carrier_code=carrier));continue
            selected['INFRASTRUCTURE'].add(carrier)
        for field in ('ORIGINE','EXTREMITE'):
            endpoint=p.get(field)
            if endpoint in index['SITE']:selected['SITE'].add(endpoint)
            elif endpoint in index['BOITE']:selected['BOITE'].add(endpoint)
            else:issues.append(dict(code='SOURCE_UPSTREAM_ENDPOINT_REFERENCE_PENDING',source_code=code,field=field,value=endpoint))
    for code in selected['BOITE']:
        support=_props(index['BOITE'][code]).get('CODE_PTC')
        if support in index['PTECH']:selected['PTECH'].add(support)
        elif support:issues.append(dict(code='SOURCE_UPSTREAM_SUPPORT_REFERENCE_PENDING',source_code=code,value=support))
    for code in selected['INFRASTRUCTURE']:
        for field in ('ORIGINE','EXTREMITE'):
            endpoint=_props(index['INFRASTRUCTURE'][code]).get(field)
            if endpoint in index['PTECH']:selected['PTECH'].add(endpoint)
            else:issues.append(dict(code='SOURCE_UPSTREAM_TECHNICAL_ENDPOINT_PENDING',source_code=code,field=field,value=endpoint))
    # Source interfaces and all owned indoor observations remain protected.
    protected={layer:set()for layer in LAYERS};protected['SITE']=set(index['SITE']);protected['IMB']=set(index['IMB'])
    protected['BOITE']=set(active_pbo_codes)
    for code in protected['BOITE']:
        support=_props(index['BOITE'].get(code,{})).get('CODE_PTC')
        if support in index['PTECH']:protected['PTECH'].add(support)
    for layer,field in [('CABLE','MODE_POSE'),('INFRASTRUCTURE','TYPE')]:
        for code,row in index[layer].items():
            if _props(row).get(field)not in INDOOR:continue
            protected[layer].add(code)
            for endpoint in (_props(row).get(f)for f in ('ORIGINE','EXTREMITE')):
                for kind in ('SITE','BOITE','PTECH','IMB'):
                    if endpoint in index[kind]:protected[kind].add(endpoint)
            if layer=='CABLE':
                carriers=[link.get('infrastructure_code')for link in links if link.get('cable_code')==code]
                if not carriers and _props(row).get('CODE_INFRA'):carriers=[_props(row)['CODE_INFRA']]
                protected['INFRASTRUCTURE'].update(c for c in carriers if c in index['INFRASTRUCTURE'])
    for code in protected['BOITE']:
        support=_props(index['BOITE'][code]).get('CODE_PTC')
        if support in index['PTECH']:protected['PTECH'].add(support)
    for code in protected['INFRASTRUCTURE']:
        protected['PTECH'].update(_props(index['INFRASTRUCTURE'][code]).get(f)
            for f in ('ORIGINE','EXTREMITE')if _props(index['INFRASTRUCTURE'][code]).get(f)in index['PTECH'])
    layers={layer:[deepcopy(row)for row in original['layers'][layer]if _props(row)['CODE']in selected[layer]]for layer in LAYERS}
    retained={layer:sorted(selected[layer]&protected[layer])for layer in LAYERS}
    excluded={layer:sorted(selected[layer]-protected[layer])if policy==PENDING else []for layer in LAYERS}
    quantities={}
    for layer,key in [('CABLE','cables'),('INFRASTRUCTURE','infrastructure')]:
        quantities[key]=[dict(code=_props(row)['CODE'],source_declared_longueur=_props(row).get('LONGUEUR'),
            metric_geometry_m=transform(project,shape(row['geometry'])).length,
            original_properties_modified=False)for row in layers[layer]]
    pending=policy==PENDING and bool(cables)
    return dict(format='fiberweave.source-upstream-context.v1',policy=policy,
        status='SOURCE_PENDING_REVIEW'if pending else'SOURCE_REQUIRES_STANDARD_VERIFICATION'if cables else'NO_SOURCE_UPSTREAM_ASSETS',
        crs=original['crs'],metric_crs=metric.to_string(),layers=layers,
        original_records=deepcopy(original),original_records_sha256=context_sha256(original),
        original_records_hash_scope='CANONICAL_JSON_PAYLOAD',active_pbo_codes=sorted(set(active_pbo_codes)),
        inventory={layer:len(rows)for layer,rows in layers.items()},excluded_design_codes=excluded,
        retained_interface_codes=retained,excluded_from_design_estimate=pending,upstream_connectivity_verified=False,
        design_scope=PENDING_SCOPE if pending else STRICT_SCOPE,
        source_quantities=quantities,source_reference_accounting=dict(status='SOURCE_REFERENCE_ONLY_NOT_A_VERIFIED_UPSTREAM_ESTIMATE',
            included_in_design_objective=False,verified_total_cost=None),pending_issues=issues,
        missing_carrier_relationships_inferred=False,source_properties_or_geometries_modified=False,
        routing_permission_created=False,original_scope_geometry_modified=False)


def validate_source_context(context,original,*,policy=None):
    """Rebuild against the external frozen source, not a self-supplied hash."""
    expected_policy=context.get('policy')if policy is None else source_upstream_policy(policy)
    if original.get('metric_crs')and CRS.from_user_input(original['metric_crs'])!=CRS.from_user_input(context['metric_crs']):
        raise ValueError('SOURCE_UPSTREAM_CONTEXT_CHANGED')
    try:
        expected=build_source_context(original,context['metric_crs'],expected_policy,
            active_pbo_codes=context.get('active_pbo_codes',()))
    except ValueError as error:raise ValueError('SOURCE_UPSTREAM_CONTEXT_CHANGED:'+str(error))from error
    if context_sha256(expected)!=context_sha256(context):raise ValueError('SOURCE_UPSTREAM_CONTEXT_CHANGED')
    return dict(status='PASS',policy=expected_policy,context_sha256=context_sha256(context),
        original_records_sha256=context_sha256(original),source_observations_preserved=True,
        context_does_not_authorize_routes=True,upstream_connectivity_verified=False)


def source_context_metadata(context):
    names=('policy','status','design_scope','original_records_sha256','excluded_design_codes','retained_interface_codes',
           'excluded_from_design_estimate','upstream_connectivity_verified')
    return dict({key:deepcopy(context[key])for key in names},context_sha256=context_sha256(context))
