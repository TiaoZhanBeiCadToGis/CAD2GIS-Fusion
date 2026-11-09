"""Explicit single-PM distribution scope with an unchanged off-map NRO region."""
from .design_metric_context import metric_crs as context_metric_crs
from collections import Counter,defaultdict
from copy import deepcopy
from pyproj import Transformer
from shapely.geometry import mapping,shape
from shapely.ops import transform
from .eight_layer_output import load_schema


def _facts(p):
    scope=p['design_scope'];sites=p['layers']['SITE']
    if len(sites)!=1 or sites[0]['properties']['TYPE']!='PM':raise ValueError('PM_SCOPE_SINGLE_PM_REQUIRED')
    pm=sites[0];parent=scope.get('parent_znro');ref=scope.get('external_nro_ref')
    if not parent or not ref or parent['properties']['REF_NRO']!=ref or pm['properties']['REF_NRO']!=ref:
        raise ValueError('PM_SCOPE_NRO_IDENTITY')
    index={r['properties']['CODE']:r for r in p['layers']['IMB']}
    boxes={r['properties']['CODE']:r for r in p['layers']['BOITE']};counts=Counter();owners=defaultdict(set)
    for rel in p['relationships']['premise_pbo']:
        c,b=rel['premise_code'],rel['pbo_code']
        if c not in index or b not in boxes:raise ValueError('PM_SCOPE_SERVICE_REFERENCE')
        owner=boxes[b]['properties']['REF_PM']
        if owner!=pm['properties']['CODE']:raise ValueError('PM_SCOPE_SERVICE_OWNER')
        counts[c]+=rel['allocated_units'];owners[c].add(owner)
    if set(counts)!=set(index) or any(counts[c]!=r['properties']['NB_LOC_TOT'] for c,r in index.items()):
        raise ValueError('PM_SCOPE_DEMAND_CONSERVATION')
    return pm,parent,index,{c:next(iter(v)) for c,v in owners.items()}


def build_pm_boundary_zones(package,boundary,*,boundary_crs,boundary_basis,source_refs,metric_crs=None):
    out=deepcopy(package);pm,parent,premises,owners=_facts(out);schema=load_schema()
    boundary=shape(boundary) if isinstance(boundary,dict) else boundary
    if not boundary.is_valid or boundary.is_empty or boundary.geom_type!='Polygon':raise ValueError('PM_SCOPE_BOUNDARY')
    convert=Transformer.from_crs(boundary_crs,out['crs'],always_xy=True).transform
    bound=transform(convert,boundary)
    props=dict.fromkeys(schema['ZPM']);props.update(CODE=pm['properties']['CODE'],REF_PLAQUE=pm['properties']['REF_PLAQUE'],
        REF_NRO=pm['properties']['REF_NRO'],REF_SRO=pm['properties']['CODE'],STATUT='EN PROJET',
        NB_PRISES=sum(r['properties']['NB_LOC_TOT'] for r in premises.values()),COMMENT='PM_SCOPE_DISTRIBUTION_ONLY')
    out['layers']['ZPM']=[dict(properties=props,geometry=mapping(bound))]
    out['layers']['ZNRO']=[deepcopy(parent)]
    for layer in ('ZPM','ZNRO'):
        out['absence_reasons'].pop(layer,None)
        for r in out['layers'][layer]:
            for f,v in r['properties'].items():
                out.setdefault('field_evidence',[]).append(dict(layer=layer,code=r['properties']['CODE'],field=f,value=v,
                    basis='SURVEY_FACT' if layer=='ZNRO' else 'GENERATED_DESIGN',rule_id='SOURCE_PARENT_NRO_REGION' if layer=='ZNRO' else 'PM_BOUNDARY_SCOPE',
                    source_refs=list(source_refs),confidence=1.,scope='OBJECT',review_status='SOURCE_DRAWING' if layer=='ZNRO' else 'UNCONFIRMED_DESIGN'))
    out['service_zone_design']=dict(boundary_geometry=mapping(boundary),boundary_crs=str(boundary_crs),
        boundary_basis=boundary_basis,source_refs=list(source_refs),ownership=owners,scope='PM_BOUNDARY',
        parent_region_unchanged=True,nro_site_not_invented=True)
    audit=validate_pm_boundary_zones(out);return out,audit


def validate_pm_boundary_zones(p):
    pm,parent,premises,owners=_facts(p)
    if len(p['layers']['ZPM'])!=1 or p['layers']['ZNRO']!=[parent]:raise ValueError('PM_SCOPE_PARENT_CHANGED')
    zone=p['layers']['ZPM'][0];v=zone['properties'];code=pm['properties']['CODE']
    if v['CODE']!=code or v['REF_SRO']!=code or v['REF_NRO']!=p['design_scope']['external_nro_ref']:
        raise ValueError('PM_SCOPE_ZONE_IDENTITY')
    if v['NB_PRISES']!=sum(r['properties']['NB_LOC_TOT'] for r in premises.values()):raise ValueError('PM_SCOPE_DEMAND_CHANGED')
    project=Transformer.from_crs(p['crs'],context_metric_crs(),always_xy=True).transform
    boundary=transform(project,shape(zone['geometry']));region=transform(project,shape(parent['geometry']))
    if not region.buffer(.001).covers(boundary):raise ValueError('PM_SCOPE_OUTSIDE_PARENT')
    for r in [pm,*premises.values(),*p['layers']['BOITE'],*p['layers']['CABLE']]:
        if r['geometry'] is not None and not boundary.buffer(.001).covers(transform(project,shape(r['geometry']))):
            raise ValueError('PM_SCOPE_OUTSIDE:'+r['properties']['CODE'])
    return dict(status='PASS',scope='PM_BOUNDARY',checks=['EXTERNAL_NRO_IDENTITY','PARENT_REGION_PRESERVED',
        'NO_INVENTED_NRO_SITE','FULL_GEOMETRY_PM_COVERAGE','DEMAND_CONSERVATION'],nro_uplink_verified=False)
