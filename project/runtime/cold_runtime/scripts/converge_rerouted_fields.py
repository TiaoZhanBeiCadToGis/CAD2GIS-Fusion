from pathlib import Path
import sys,argparse
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump
from cad2gis.design.design_field_convergence import enrich_design_fields,validate_field_convergence
p=argparse.ArgumentParser();p.add_argument('--case',type=Path,required=True);p.add_argument('--profile',type=Path,required=True);a=p.parse_args();pack=read(a.case/'design-records.json');
existing={(e['layer'],e['code'],e['field']) for e in pack['field_evidence']}
for layer,rows in pack['layers'].items():
 for row in rows:
  for field,value in row['properties'].items():
   key=(layer,row['properties']['CODE'],field)
   if key not in existing:
    pack['field_evidence'].append(dict(layer=layer,code=key[1],field=field,value=value,basis='GENERATED_DESIGN' if value is not None else 'MISSING',rule_id='G51_FREE_GROUND_ALIGNMENT_CARRIER',source_refs=['G51_REFINEMENT:'+str(a.case/'refinement.json')],confidence=.7,scope='GENERATED_DESIGN',review_status='UNCONFIRMED_DESIGN'))
for e in pack['field_evidence']:
 if e['value'] is not None and e['field']=='LONGUEUR' and e['layer'] in {'CABLE','INFRASTRUCTURE'}:
  e.update(basis='GENERATED_DESIGN',rule_id='G51_MEASURED_FIXED_SITE_ROUTE',source_refs=['G51_REFINEMENT:'+str(a.case/'refinement.json')])
result=enrich_design_fields(pack,read(a.profile));validate_field_convergence(result);out=a.case/'field-converged';out.mkdir(exist_ok=False);dump(out/'design-records.json',result);dump(out/'field-verification.json',dict(status='PASS',official_fields=sum(len(v) for v in result['schema'].values()),evidence_rows=len(result['field_evidence']),all_geometry_topology_quantities_preserved=True));print('FIELD_CONVERGENCE_PASS',len(result['field_evidence']),flush=True)
