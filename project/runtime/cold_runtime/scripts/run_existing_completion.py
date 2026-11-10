"""Pinned country completion runs and exact eight-layer research records."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import sys,argparse,json,hashlib
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.scene.models import fingerprint
from cad2gis.design.network_completion import solve_completion
from cad2gis.design.eight_layer_output import load_schema,normalise_properties


def dump(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')


def build_records(baseline,result,mode):
    schema=load_schema();layers={k:[] for k in schema};ids={};old_rows={};evidence=[]
    imbs={r['id']:r for r in result['premises']};updates={(e['id'],e['field']):e for e in result['field_evidence']}
    for obj in baseline['baseline_package']['objects']:
        layer=obj['object_type'];source=normalise_properties(obj['properties'],layer=layer);props={k:source.get(k) for k in schema[layer]}
        if layer=='IMB':props={k:imbs[obj['fw_uuid']]['properties'].get(k) for k in schema[layer]}
        row=dict(geometry=deepcopy(obj['geometry']),properties=props);layers[layer].append(row);ids[layer,props['CODE']]=obj['fw_uuid'];old_rows[obj['fw_uuid']]=row
        for field,value in props.items():
            changed=updates.get((obj['fw_uuid'],field));evidence.append(dict(layer=layer,code=props['CODE'],object_id=obj['fw_uuid'],field=field,value=value,basis=changed['basis'] if changed else 'MISSING' if value is None else 'PINNED_CONVERTED_SOURCE',rule_id=changed['rule_id'] if changed else 'SOURCE_VALUE_UNCHANGED',source_refs=[obj['source_identity']['native_id']],review_status='PROPOSED_NOT_SURVEYED' if changed else 'SOURCE_CONVERSION_EVIDENCE_RETAINED'))
        if obj['geometry']!=row['geometry']:raise ValueError('COMPLETION_EXISTING_GEOMETRY_CHANGED')
        for field,value in source.items():
            if field in schema[layer] and row['properties'][field]!=value and (layer!='IMB' or value not in (None,'','NA','NR')):
                raise ValueError('COMPLETION_NONEMPTY_SOURCE_FIELD_OVERWRITTEN:'+layer+'.'+field)
    scheme=result['schemes'][mode];relations=[];reservations=[]
    for layer,key in [('CABLE','proposed_cables'),('INFRASTRUCTURE','proposed_infrastructure'),('PTECH','proposed_ptech')]:
        for obj in scheme[key]:
            row=dict(geometry=deepcopy(obj['geometry']),properties=deepcopy(obj['properties']));layers[layer].append(row);ids[layer,row['properties']['CODE']]=obj['id']
            if layer=='CABLE':
                reservations.append(dict(cable_code=row['properties']['CODE'],capacity=row['properties']['CAPACITE'],planned_reserved_cores=obj['planned_reserved_cores']))
                carrier=next((c for c in scheme['proposed_infrastructure'] if c['premise_id']==obj['premise_id']),None)
                if carrier:
                    relations.append(dict(cable_code=row['properties']['CODE'],infrastructure_code=carrier['properties']['CODE'],order=0,scope='LAST_NEW_AERIAL_SPAN_ONLY_NOT_FULL_ROUTE'))
            for field,value in row['properties'].items():evidence.append(dict(layer=layer,code=row['properties']['CODE'],object_id=obj['id'],field=field,value=value,basis='MISSING' if value is None else 'GENERATED_DESIGN',rule_id='PROVISIONAL_AERIAL_COMPLETION_'+field,source_refs=[obj['premise_id']],review_status='PROPOSED_NOT_SURVEYED'))
    for layer,rows in layers.items():
        codes=[r['properties']['CODE'] for r in rows]
        if None in codes or len(codes)!=len(set(codes)):raise ValueError('COMPLETION_DELIVERY_CODE_AMBIGUOUS:'+layer)
    return dict(version='EIGHT_LAYER_EXISTING_COMPLETION_1',crs=baseline['design_input']['crs'],project_crs=result['metric_crs'],schema=schema,layers=layers,field_evidence=evidence,relationships=dict(cable_infrastructure=relations),identity_map=[dict(layer=k[0],code=k[1],object_id=v) for k,v in ids.items()],planned_core_reservations=reservations,source_pins=baseline['source_pins'],quality=dict(counts={k:len(v) for k,v in layers.items()},official_field_counts={k:len(v) for k,v in schema.items()},source_asset_count_preserved=baseline['verification']['asset_count'],publication_status='PROVISIONAL_RESEARCH',missing_required_count=sum(r['properties'][f] is None for k,rows in layers.items() for r in rows for f,m in schema[k].items() if m.get('required'))),pending=['AERIAL_RIGHTS_CLEARANCE_AND_POLE_LOAD_UNCONFIRMED','FULL_OLT_TO_CUSTOMER_OPTICAL_BUDGET_UNCONFIRMED','NO_LOCAL_PROCUREMENT_COST_FOR_UNPRICED_NEW_SPANS','UNMEASURED_INDOOR_WORK_NOT_ZERO_LENGTH_CABLE'])


def run(source,output):
    output.mkdir(exist_ok=False);rows=[]
    for country in ['Morocco','Indonesia']:
        path=source/country/'baseline.json';raw=path.read_bytes();baseline=json.loads(raw);target=output/country;target.mkdir()
        (target/'source-baseline.json').write_bytes(raw)
        assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==h for p,h in baseline['source_pins'].items())
        print('START '+country+' immutable baseline completion; simulated supports authorized',flush=True)
        result=solve_completion(baseline,minimum_units=1,allow_simulated_supports=True);dump(target/'completion-result.json',result)
        for mode in ['COST','LENGTH']:
            package=build_records(baseline,result,mode);folder=target/(mode+'-records');folder.mkdir();dump(folder/'design-records.json',package);dump(folder/'audit.json',dict(quality=package['quality'],pending=package['pending'],source_baseline_digest=result['source_digest'],mode=mode));dump(folder/'planned-core-reservations.json',package['planned_core_reservations'])
        assert raw==path.read_bytes();assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==h for p,h in baseline['source_pins'].items())
        row=dict(country=country,premises=len(result['premises']),total_service_units=sum(p['units'] or 0 for p in result['premises']),service_status=dict(Counter(s['status'] for s in result['services'])),owned_cable_contacts=len(result['topology']['accepted_owned_contacts']),schemes={k:{f:s[f] for f in ['new_cables','new_spans','service_cable_m','new_access_corridor_m','weighted_objective','support_checks']} for k,s in result['schemes'].items()},terminal_overloads=sum(r['service_port_capacity_check']=='OVER_CAPACITY' for r in result['capacity']['terminals']),feeder_overloads=sum(r['capacity_check']=='OVER_CAPACITY' for r in result['capacity']['feeders']),source_files_unchanged=True,formal_status='PROVISIONAL_RESEARCH_NOT_CONSTRUCTION_APPROVAL');rows.append(row);print(json.dumps(row,ensure_ascii=True),flush=True)
    dump(output/'comparison.json',dict(cases=rows,not_cold_survey_reconstruction=True,existing_planned_baseline_cost_not_assumed_zero=True))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();run(a.source,a.output)
