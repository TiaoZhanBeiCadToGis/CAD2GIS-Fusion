"""Post-freeze field pass: fixed SITE/geometry and independently solved design."""
from pathlib import Path
from collections import Counter
from copy import deepcopy
import sys,argparse,json
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha
from cad2gis.scene.models import fingerprint


def converge(repo,output):
    import geopandas as gpd
    import pandas as pd
    from cad2gis.design.eight_layer_output import load_schema,normalise_properties
    from cad2gis.design.design_field_convergence import enrich_design_fields,validate_field_convergence
    from cad2gis.design.site_permissions import require_site_layer_permissions
    base=repo/'project/data/output/local_confidential/plugin_demo_analysis';parent=base/'g47_permitted_pm_sites_20261031';proof=read(parent/'independent-verification.json');assert proof['status']=='PASS';schema=load_schema();oldpins=read(base/'g40_full_graph_20261030/comparison.json')['manual_pins'];manual=next(Path(p).parent for p in oldpins if p.endswith('SITE.shp'));source={};pins={}
    for layer in schema:
        path=manual/(layer+'.shp')
        if not path.is_file():continue
        frame=gpd.read_file(path);rows={}
        for _,row in frame.iterrows():
            props=normalise_properties({k:None if pd.isna(v) else v.item() if hasattr(v,'item') else v for k,v in row.items() if k!='geometry'});props={k:v for k,v in props.items() if k in schema[layer]};rows[props['CODE']]=props
        source[layer]=rows
        for ext in ['.shp','.shx','.dbf','.prj','.cpg']:
            p=path.with_suffix(ext)
            if p.is_file():pins[str(p)]=sha(p)
    project={};project_refs={}
    for field in ['REF_PLAQUE','REF_NRO','PROPRIETAIRE','GESTIONNAIRE','CODE_POSTAL']:
        values={str(p[field]):p[field] for p in source['SITE'].values() if p.get(field) is not None and str(p[field]).upper() not in {'NA','NR','NULL',''}}
        if len(values)==1:project[field]=next(iter(values.values()));project_refs[field]=[f'SITE:{code}' for code,p in source['SITE'].items() if p.get(field) is not None]
    cities={p['VILLE'] for p in source.get('BOITE',{}).values() if p.get('VILLE') not in (None,'NA','NR','')}
    if len(cities)==1:project['VILLE']=next(iter(cities))
    profile=dict(version='1',source_pins=pins,source_properties={k:source[k] for k in ['SITE','IMB']},project_values=project,project_source_refs=project_refs,planned_status='EN PROJET',source_source_status_not_a_new_installation_claim=True,manufacturer_not_inherited_for_new_assets=True,planned_fibre_defaults='PLANNED_UNALLOCATED_FIBRES; deployed-used=0; available=capacity; planned core demand retained separately')
    dump(output/'source-field-profile.json',profile);registry=read(parent/'formal-site-registry.json');reports=[];parent_pins={}
    selections=read(parent/'final-selection.json')
    for mode in ['COST','LENGTH']:
        p=parent/(mode+'-records/design-records.json');parent_pins[str(p)]=sha(p);old=read(p);new=enrich_design_fields(old,profile);target=output/(mode+'-records');target.mkdir(exist_ok=False)
        require_site_layer_permissions(new['layers']['SITE'],registry)
        again=enrich_design_fields(old,profile);assert again==new
        report=validate_field_convergence(new);report.update(mode=mode,before_missing_required=old['quality']['missing_required_count'],after_missing_required=new['quality']['missing_required_count'],before_populated=sum(v is not None for rows in old['layers'].values() for r in rows for v in r['properties'].values()),after_populated=sum(v is not None for rows in new['layers'].values() for r in rows for v in r['properties'].values()),source_profile_digest=fingerprint(profile),unknown_manufacturer_and_unmeasured_indoor_geometry_retained=True)
        for name,obj in [('design-records.json',new),('field-verification.json',report),('independent-verification.json',proof),('audit.json',dict(quality=new['quality'],field_convergence=new['field_convergence'],site_permission_gate=require_site_layer_permissions(new['layers']['SITE'],registry)))]:dump(target/name,obj)
        for name,rows in new['relationships'].items():dump(target/(name+'.json'),rows)
        case=Path(selections[mode]['case']);loads={}
        for d in sorted(case.glob('pm-*')):
            r=read(d/'result.json')
            for key,value in r['check']['budget']['cable_loads'].items():
                if key in loads and loads[key]!=value:raise ValueError('PLANNED_CORE_ID_AMBIGUOUS')
                loads[key]=value
        transport=read(case/'transport.json');code_to_model={r['code']:r['model_id'] for r in new['relationships']['model_codes'] if r['layer']=='CABLE'};reservations=[]
        for row in new['layers']['CABLE']:
            props=row['properties'];model=code_to_model[props['CODE']];load=transport['segments'][int(model.split(':')[1])]['cores'] if model.startswith('transport:') else loads[model]
            if not 0<=load<=props['CAPACITE']:raise ValueError('PLANNED_CORE_RESERVATION_CAPACITY')
            reservations.append(dict(cable_code=props['CODE'],capacity=props['CAPACITE'],planned_reserved_cores=load,remaining_after_planned_allocation=props['CAPACITE']-load,basis='MODEL_PLANNED_ALLOCATION_NOT_DEPLOYED_USAGE'))
        dump(target/'planned-core-reservations.json',dict(status='PASS',separate_from_deployed_fibre_fields=True,source_case=str(case),reservations=reservations))
        reports.append(report);print(json.dumps(report,ensure_ascii=True),flush=True)
    assert all(sha(Path(p))==h for p,h in parent_pins.items());assert all(sha(Path(p))==h for p,h in pins.items());dump(output/'parent-pins.json',parent_pins);dump(output/'field-convergence-verification.json',dict(status='PASS',source_profile_digest=fingerprint(profile),cases=reports,source_files_unchanged=True,parent_designs_unchanged=True,source_site_codes_preserved=True,route_geometry_topology_and_cost_unchanged=True))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();converge(a.repo,a.output)
