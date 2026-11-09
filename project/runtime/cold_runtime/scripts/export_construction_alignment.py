"""Export independently replayed fixed-topology construction alignments into8layers."""
from copy import deepcopy
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cad2gis.design.independent_runs import read,dump
from cad2gis.design.eight_layer_output import adapt_design,validate_package,_new_code,_line_geometry
from verify_pm_hierarchy import check_freeze


def export(run,verification,output):
    from shapely.geometry import shape,mapping
    from shapely.ops import transform
    from pyproj import Transformer
    from cad2gis.scene.models import fingerprint
    f=check_freeze(run);v=read(verification)
    assert v['status']=='PASS' and v['freeze_digest']==f['digest'] and v['refinement_replayed_independently'] and v['parent_raw_source_rebuild_verified'] and not v['cold_generation']
    assert v['case_summaries_independently_reconstructed'] and v['selection_independently_bound_to_oracles']
    assert v['global_pm_attachment_check']['status']=='PASS'
    assert v['summary_binding_strict'] and v['parent_proof_gate_strict']
    bound=read(run/'selection.json')['bound'];base=read(run/'static-catalog.json');transport=read(run/'transport.json');value=read(run/'input.json');rules=read(run/'rules.json')
    points={n:shape(g) for n,g in base['points'].items()};geoms={k:shape(g) for k,g in base['geometries'].items()}
    to_geo=Transformer.from_crs(base['metric_crs'],4326,always_xy=True)
    geo=lambda g:mapping(transform(to_geo.transform,g))
    canonical={k:_new_code('INF','H44',k) for k in read(run/'selection.json')['selected_carriers']}
    packages=[]
    for j in (1,2):
        d=run/('downstream-'+str(bound))/('pm-'+str(j))
        pack=adapt_design(read(d/'input.json'),read(d/'catalog.json'),read(d/'result.json'),namespace='H44P'+str(j),outside_mode='SOUTERRAIN')
        remap={r['code']:canonical[r['model_id']] for r in pack['relationships']['model_codes'] if r['layer']=='INFRASTRUCTURE'}
        for layer,rows in pack['layers'].items():
            for row in rows:
                for key,x in row['properties'].items():
                    if isinstance(x,str) and x in remap:row['properties'][key]=remap[x]
                if layer=='SITE':row['properties'].update(TYPE='PM',COMMENT='SOURCE_SITE;PM_AGGREGATION_RESEARCH')
                elif 'REF_PM' in row['properties']:row['properties']['REF_PM']=pack['layers']['SITE'][0]['properties']['CODE']
        for rel in pack['relationships']['cable_infrastructure']:rel['infrastructure_code']=remap[rel['infrastructure_code']]
        for key,path in pack['association_expectations']['cable_paths'].items():pack['association_expectations']['cable_paths'][key]=[remap[k] for k in path]
        packages.append(pack)
    package=deepcopy(packages[0]);package['input_digest']=value['input_digest'];package['catalog_digest']=fingerprint([base['catalog_digest'],f['digest']])
    package['source_totals']=dict(premises=len(value['premises']),units=value['total_units'])
    for name in package['layers']:package['layers'][name]+=packages[1]['layers'][name]
    for name in package['relationships']:package['relationships'][name]+=packages[1]['relationships'][name]
    package['association_expectations']['cable_paths'].update(packages[1]['association_expectations']['cable_paths'])
    package['association_expectations']['premise_pbo']=deepcopy(package['relationships']['premise_pbo'])
    package['layers']['INFRASTRUCTURE']=[]
    package['relationships']['model_codes']=[r for r in package['relationships']['model_codes'] if r['layer']!='INFRASTRUCTURE']
    def emit(layer,model,code,g,props,basis='PROVISIONAL_GENERATED_DESIGN_ID'):
        p=dict.fromkeys(package['schema'][layer]);p.update(CODE=code,**props)
        if g is not None and 'X' in p:p['X'],p['Y']=g['coordinates'][:2]
        package['layers'][layer].append(dict(geometry=g,properties=p))
        package['relationships']['model_codes'].append(dict(layer=layer,model_id=model,code=code,identity_basis=basis))
    cs={c['carrier_id']:c for c in base['problem']['carriers']}
    for key,code in canonical.items():
        emit('INFRASTRUCTURE',key,code,geo(geoms[key]),dict(NOM=code,TYPE='SOUTERRAIN',LONGUEUR=cs[key]['length_m'],COMMENT='DRAFT;GLOBAL_SHARED_PHYSICAL_CARRIER'))
    sites={r['id']:r for r in value['known_sites']};nro=sites[rules['pm_hierarchy']['nro']]
    codes={'root':nro['code']}
    for pm,a in zip(rules['pm_hierarchy']['pms'],read(run/'anchors.json')):codes[a['node']]=sites[pm]['code']
    emit('SITE','root',nro['code'],nro['geometry'],dict(TYPE='NRO',COMMENT='SOURCE_SITE;SHARED_TRANSPORT_RESEARCH'),basis='SURVEY_SOURCE')
    for n in transport['junctions']:codes[n]=_new_code('BPE','H44T',n)
    cablecodes={i:_new_code('CBL','H44T',str(i)+str(s)) for i,s in enumerate(transport['segments'])}
    incoming={s['to_node']:cablecodes[i] for i,s in enumerate(transport['segments'])}
    for n in transport['junctions']:
        emit('BOITE','transport:'+n,codes[n],geo(points[n]),dict(TYPE='BPE',CAPACITE=144,CABLE_AMONT=incoming[n],COMMENT='DRAFT;TRANSPORT_AGGREGATION;PRODUCT_UNCONFIRMED'))
    for i,s in enumerate(transport['segments']):
        code=cablecodes[i];keys=[canonical[k] for k in s['carriers']]
        g=_line_geometry(base['problem'],points,geoms,s)
        emit('CABLE','transport:'+str(i),code,geo(g),dict(NOM=code,ORIGINE=codes[s['from_node']],EXTREMITE=codes[s['to_node']],CAPACITE=int(s['spec_id'][2:]),
            CODE_INFRA=keys[0] if len(keys)==1 else None,MODE_POSE='SOUTERRAIN',LONGUEUR=s['length_m'],COMMENT='DRAFT;10PCT_P2P_PLUS_1TO32_RESEARCH'))
        package['association_expectations']['cable_paths'][code]=keys
        for order,k in enumerate(s['carriers']):
            package['relationships']['cable_infrastructure'].append(dict(cable_code=code,infrastructure_code=canonical[k],order=order,model_carrier_kind=cs[k].get('surface_kind'),proposed_mode='SOUTERRAIN',model_core_demand=s['cores'],capacity_basis='10PCT_DIRECT_PLUS_DECLARED_1_TO_32_AGGREGATION',installation_confirmed=False))
    # Rebuild field evidence after code merging; do not retain stale references.
    package['field_evidence']=[]
    source_codes={r['code'] for r in value['premises']}|{r['code'] for r in value['known_sites']}
    for layer,rows in package['layers'].items():
        for row in rows:
            for field,x in row['properties'].items():
                basis='MISSING' if x is None else 'SURVEY_FACT' if row['properties']['CODE'] in source_codes and field in {'CODE','TYPE','NB_LOC_TOT'} else 'GENERATED_DESIGN'
                package['field_evidence'].append(dict(layer=layer,code=row['properties']['CODE'],field=field,value=x,basis=basis,source_model_id=None,review_status='UNCONFIRMED_DESIGN' if basis=='GENERATED_DESIGN' else basis))
    package['pending']=sorted(set(package['pending']+['PM_576_SERVICE_BUDGET_AND_1TO32_SPLITTER_ARE_RESEARCH_ASSUMPTIONS','TRANSPORT_OPTICAL_POWER_AND_PM_PRODUCT_UNCONFIRMED','GLOBAL_PM_ATTACHMENTS_EIGHT_DISTRIBUTION_PLUS_ONE_TRANSPORT_RESEARCH']))
    package['quality']=validate_package(package)
    output.mkdir(exist_ok=False);dump(output/'design-records.json',package);dump(output/'independent-verification.json',v);dump(output/'audit.json',dict(quality=package['quality'],freeze_digest=f['digest'],source_sites=3,assumptions=rules['pm_hierarchy']))
    for name,rows in package['relationships'].items():dump(output/(name+'.json'),rows)
    print(package['quality']['counts'],flush=True)


if __name__=='__main__':export(*map(Path,sys.argv[1:]))
