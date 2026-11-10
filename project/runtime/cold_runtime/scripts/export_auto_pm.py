"""Merge variable-count generated PM districts into field-controlled eight layers."""
from pathlib import Path
from copy import deepcopy
import sys,argparse
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump
from cad2gis.design.eight_layer_output import adapt_design,validate_package,_new_code,_line_geometry
from scripts.verify_auto_pm import frozen


def export(case,proof,output,site_registry=None,field_profile=None):
    if site_registry is None:raise ValueError('FORMAL_PM_SITE_REGISTRY_REQUIRED')
    from shapely.geometry import shape,mapping
    from shapely.ops import transform
    from pyproj import Transformer
    from cad2gis.scene.models import fingerprint
    from cad2gis.design.site_permissions import require_site_layer_permissions
    registry=read(site_registry)
    if not registry.get('manually_selected_site_codes'):raise ValueError('FORMAL_MANUAL_SITE_SELECTION_REQUIRED')
    run=case.parent;f=frozen(run);v=read(proof);summary=read(case/'summary.json')
    assert v['status']=='PASS' and any(r['freeze_digest']==f['digest'] for r in v['run_freezes'])
    assert any(r['mode']==summary['mode'] and r['k']==summary['k'] and r['status']=='PASS' for r in v['cases'])
    base=read(case/'static-catalog.json');sites=read(case/'sites.json');transport=read(case/'transport.json');value=read(run/'source-input.json');points={n:shape(g) for n,g in base['points'].items()};geoms={n:shape(g) for n,g in base['geometries'].items()};tf=Transformer.from_crs(base['metric_crs'],4326,always_xy=True);geo=lambda g:mapping(transform(tf.transform,g))
    canonical={k:_new_code('INF','A46',k) for k in summary['selected_carriers']};packs=[]
    for j,site in enumerate(sites,1):
        d=case/('pm-'+str(j));pack=adapt_design(read(d/'input.json'),read(d/'catalog.json'),read(d/'result.json'),namespace='A46P'+str(j),outside_mode='SOUTERRAIN');remap={r['code']:canonical[r['model_id']] for r in pack['relationships']['model_codes'] if r['layer']=='INFRASTRUCTURE'}
        for layer,rows in pack['layers'].items():
            for row in rows:
                for key,x in row['properties'].items():
                    if isinstance(x,str) and x in remap:row['properties'][key]=remap[x]
                if layer=='SITE':row['properties'].update(TYPE='PM',COMMENT='USER_CONFIRMED_SITE;DESIGN_DRAFT')
                elif 'REF_PM' in row['properties']:row['properties']['REF_PM']=site['site']['code']
        for rel in pack['relationships']['cable_infrastructure']:rel['infrastructure_code']=remap[rel['infrastructure_code']]
        for code,path in pack['association_expectations']['cable_paths'].items():pack['association_expectations']['cable_paths'][code]=[remap[k] for k in path]
        for rel in pack['relationships']['model_codes']:
            if rel['layer']=='SITE':rel['identity_basis']='USER_CONFIRMED_SURVEY_AND_PERMISSION_SOURCE_SITE'
        packs.append(pack)
    package=deepcopy(packs[0]);package['input_digest']=value['input_digest'];package['catalog_digest']=fingerprint([base['catalog_digest'],f['digest']]);package['source_totals']=dict(premises=len(value['premises']),units=value['total_units'])
    for other in packs[1:]:
        for layer in package['layers']:package['layers'][layer].extend(other['layers'][layer])
        for key in package['relationships']:package['relationships'][key].extend(other['relationships'][key])
        package['association_expectations']['cable_paths'].update(other['association_expectations']['cable_paths'])
    package['association_expectations']['premise_pbo']=deepcopy(package['relationships']['premise_pbo']);package['layers']['INFRASTRUCTURE']=[];package['relationships']['model_codes']=[r for r in package['relationships']['model_codes'] if r['layer']!='INFRASTRUCTURE']
    def emit(layer,model,code,g,props,basis='PROVISIONAL_GENERATED_DESIGN_ID'):
        p=dict.fromkeys(package['schema'][layer]);p.update(CODE=code,**props)
        if g is not None and 'X' in p:p['X'],p['Y']=g['coordinates'][:2]
        package['layers'][layer].append(dict(geometry=g,properties=p));package['relationships']['model_codes'].append(dict(layer=layer,model_id=model,code=code,identity_basis=basis))
    cs={c['carrier_id']:c for c in base['problem']['carriers']}
    for key,code in canonical.items():emit('INFRASTRUCTURE',key,code,geo(geoms[key]),dict(NOM=code,TYPE='SOUTERRAIN',LONGUEUR=cs[key]['length_m'],COMMENT='DRAFT;SHARED;FILL_UNCONFIRMED'))
    nro=value['known_sites'][0];codes={base['problem']['root']:nro['code'],**{s['node']:s['site']['code'] for s in sites}}
    emit('SITE',base['problem']['root'],nro['code'],nro['geometry'],dict(TYPE='NRO',COMMENT='SOURCE_SITE;AUTO_PM_TRANSPORT_RESEARCH'),basis='SURVEY_SOURCE')
    for n in transport['junctions']:codes[n]=_new_code('BPE','A46T',n)
    cablecodes={i:_new_code('CBL','A46T',str(i)+str(s)) for i,s in enumerate(transport['segments'])};incoming={s['to_node']:cablecodes[i] for i,s in enumerate(transport['segments'])}
    for n in transport['junctions']:emit('BOITE','transport:'+n,codes[n],geo(points[n]),dict(TYPE='BPE',CAPACITE=144,CABLE_AMONT=incoming[n],COMMENT='DRAFT;TRANSPORT_AGGREGATION_RESEARCH'))
    for i,s in enumerate(transport['segments']):
        code=cablecodes[i];keys=[canonical[k] for k in s['carriers']];g=_line_geometry(base['problem'],points,geoms,s)
        emit('CABLE','transport:'+str(i),code,geo(g),dict(NOM=code,ORIGINE=codes[s['from_node']],EXTREMITE=codes[s['to_node']],CAPACITE=int(s['spec_id'][2:]),CODE_INFRA=keys[0] if len(keys)==1 else None,MODE_POSE='SOUTERRAIN',LONGUEUR=s['length_m'],COMMENT='DRAFT;10PCT_DIRECT_PLUS_1TO32_RESEARCH'))
        package['association_expectations']['cable_paths'][code]=keys
        for order,k in enumerate(s['carriers']):package['relationships']['cable_infrastructure'].append(dict(cable_code=code,infrastructure_code=canonical[k],order=order,model_carrier_kind=cs[k].get('surface_kind'),proposed_mode='SOUTERRAIN',model_core_demand=s['cores'],capacity_basis='10PCT_DIRECT_PLUS_DECLARED_1_TO_32_AGGREGATION',installation_confirmed=False))
    permission_gate=require_site_layer_permissions(package['layers']['SITE'],registry)
    package['field_evidence']=[];sourcecodes={p['code'] for p in value['premises']}|{nro['code']}|{s['code'] for s in registry['sites']}
    for layer,rows in package['layers'].items():
        for row in rows:
            for field,x in row['properties'].items():
                basis='MISSING' if x is None else 'SURVEY_FACT' if row['properties']['CODE'] in sourcecodes and field in {'CODE','TYPE','NB_LOC_TOT'} else 'GENERATED_DESIGN'
                package['field_evidence'].append(dict(layer=layer,code=row['properties']['CODE'],field=field,value=x,basis=basis,source_model_id=None,review_status='UNCONFIRMED_DESIGN' if basis=='GENERATED_DESIGN' else basis))
    package['pending']=sorted(set(package['pending']+['PM_CAPACITY_PRICE_AND_OPTICAL_REMAIN_RESEARCH_PARAMETERS','PUBLIC_CONTACTS_PROPOSED_NOT_OPTICAL_SPLICES','EXHAUSTIVE_PERMITTED_LOCATION_SUBSETS_WITH_BOUNDED_ROUTE_SEARCH']))
    package['quality']=validate_package(package)
    if field_profile is not None:
        from cad2gis.design.design_field_convergence import enrich_design_fields
        package=enrich_design_fields(package,read(field_profile))
    output.mkdir(exist_ok=False);dump(output/'design-records.json',package);dump(output/'independent-verification.json',v);dump(output/'audit.json',dict(quality=package['quality'],source_freeze=f['digest'],mode=summary['mode'],pm_count=len(sites),selected_source_pm_sites=sites,site_permission_gate=permission_gate,source_pm_coordinates_used=True,manual_optical_routes_used=False))
    for n,rows in package['relationships'].items():dump(output/(n+'.json'),rows)
    print('AUTO_PM_EIGHT_LAYER_READY',package['quality']['counts'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['case','proof','output','site-registry']:p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--field-profile',type=Path);a=p.parse_args();export(a.case,a.proof,a.output,a.site_registry,a.field_profile)
