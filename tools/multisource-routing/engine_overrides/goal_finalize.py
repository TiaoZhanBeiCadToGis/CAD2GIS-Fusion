"""Full candidate replay after shared-carrier noding and source enrichment."""
from .design_metric_context import metric_crs
from collections import Counter
from copy import deepcopy
from pyproj import Transformer
from shapely.geometry import shape,Point
from shapely.ops import transform,unary_union

from .full_service_geometry import stabilize_underground
from .full_service_candidates import verify_and_quote
from .design_field_convergence import enrich_design_fields
from .design_service_zones import build_service_zones
from .source_attribute_migration import migrate_source_attributes
from .construction_support_choices import propose_building_supports
from .service_roles import verify_source_roles


def finalize_goal_candidate(package,original,profile,raw):
    p=deepcopy(package);oldzone=deepcopy(p['service_zone_design'])
    evidence={(r['layer'],r['code'],r['field']):r for r in p['field_evidence']}
    p.pop('field_convergence',None);p.pop('quality',None)
    geometry=stabilize_underground(p,building_roofs=raw['access_evidence']['__surface__']['roofs'])
    paths=p['association_expectations']['cable_paths']
    p['relationships']['cable_infrastructure']=[dict(cable_code=c,infrastructure_code=k,order=j) for c,keys in paths.items() for j,k in enumerate(keys)]
    p['relationships']['model_codes']=[dict(layer=layer,code=r['properties']['CODE'],model_id='G60:'+r['properties']['CODE']) for layer,rows in p['layers'].items() for r in rows]
    p['relationships']['service_roles']=[dict(boite_code=r['pbo_code'],role='PRIVATE_TERMINAL',premise_code=r['premise_code'],role_status='DECLARED_NEW_DESIGN') for r in p['relationships']['premise_pbo']]
    p['field_evidence']=[]
    for layer,rows in p['layers'].items():
        for r in rows:
            for field,value in r['properties'].items():
                prior=evidence.get((layer,r['properties']['CODE'],field))
                p['field_evidence'].append(deepcopy(prior) if prior and prior['value']==value else dict(layer=layer,code=r['properties']['CODE'],field=field,value=value,
                    basis='GENERATED_DESIGN' if value is not None else 'MISSING',rule_id='GOAL_NODED_SHARED_CARRIER',source_refs=profile.get('project_source_refs') or ['G60_REAL_ENTRY_NETWORK'],
                    confidence=.7 if value is not None else 0.,scope='GENERATED_DESIGN',review_status='UNCONFIRMED_DESIGN'))
    tf=Transformer.from_crs(p['crs'],metric_crs(),always_xy=True).transform
    counts=Counter(r['properties']['TYPE'] for r in p['layers']['PTECH']);civil=unary_union([transform(tf,shape(r['geometry'])) for r in p['layers']['INFRASTRUCTURE']]).length
    p['physical_design'].update(counts=dict(counts),civil_m=civil,cost=dict(civil_base=civil*340,technical_points=sum({'CHAMBRE':6000.,'IMMEUBLE':150.,'ANCRAGE FACADE':100.}[k]*n for k,n in counts.items()),chamber_amortization=0.))
    p=enrich_design_fields(p,profile)
    p.pop('field_convergence');p.pop('quality',None);p.pop('service_zone_design',None);p['layers']['ZPM']=[];p['layers']['ZNRO']=[]
    p,zone_audit=build_service_zones(p,oldzone['boundary_geometry'],boundary_crs=oldzone['boundary_crs'],boundary_basis=oldzone['boundary_basis'],source_refs=oldzone['source_refs'],metric_crs=metric_crs())
    p=enrich_design_fields(p,profile)
    p,migration=migrate_source_attributes(p,original,profile)
    support_profile=deepcopy(profile);support_profile['construction_support_policy']=dict(new_bpe_closed_housing_assumed=True)
    p,support=propose_building_supports(p,raw,support_profile,near_m=profile.get('support_image_tolerance_m',1.),source_original=original)
    quote=verify_and_quote(p);roles=verify_source_roles(p,tolerance=1e-8)
    if roles['status']=='FAIL':raise ValueError('GOAL_ROLE_CONTRACT:'+str(roles['errors'][:2]))
    zones={r['properties']['CODE']:shape(r['geometry']) for r in p['layers']['ZPM']};outside=[]
    for layer in ['BOITE','CABLE']:
        for r in p['layers'][layer]:
            props=r['properties'];pm=props.get('REF_PM')
            if layer=='BOITE' and props['TYPE']!='PBO' or layer=='CABLE' and props['TYPE_CABLE']!='DISTRIBUTION':continue
            if pm not in zones:outside.append(dict(layer=layer,code=props['CODE'],reason='MISSING_PM'));continue
            g=shape(r['geometry']);points=[g] if layer=='BOITE' else [Point(xy) for xy in g.coords]
            if any(not zones[pm].buffer(1e-10).covers(pt) for pt in points):outside.append(dict(layer=layer,code=props['CODE'],reason='ZONE_VERTEX_OUTSIDE'))
    # Keep failed drawings for diagnosis but never select them as accepted.
    audit=dict(geometry=geometry,source_attribute_migration=migration,construction_supports=support,
        roles=roles,zone_seed_audit=zone_audit,official_6_4_6_5_violations=outside,
        status='PASS' if not outside else 'ZONE_REVIEW_REQUIRED',official_acceptance=False)
    return p,quote,audit
